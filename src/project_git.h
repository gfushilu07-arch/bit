// Immutable Git package identities for bit.lock.
#pragma once

namespace goose {

inline string GitObjectFormat(string_view oid) {
    if (!std::all_of(oid.begin(), oid.end(), [](char c) {
        return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f');
    })) return "";
    if (oid.size() == 40) return "sha1";
    if (oid.size() == 64) return "sha256";
    return "";
}

inline string ProjectGit() {
    auto git = FindOnPath("git");
    if (git.empty()) throw CompileError { "Git is required to verify a locked Git package" };
    return git;
}

inline string ResolveGitCommit(const PackageSource &s, bool index = false) {
    // A full object ID needs no ref lookup. The checkout below verifies it
    // names a commit, including for an ID provided in the manifest itself.
    auto oid = s.ref;
    for (auto &c : oid) c = (char)tolower((unsigned char)c);
    if (!GitObjectFormat(oid).empty()) return oid;
    if (package_nofetch)
        throw CompileError { cat("cannot resolve ", s.text, " without a lock while offline") };
    if (!index && MirrorFor("source", s.url))
        throw CompileError { "a source mirror cannot select a branch or tag. Pin a full commit or remove the source rule" };
    auto head = s.ref == "HEAD" || s.ref.starts_with("refs/") ? s.ref : cat("refs/heads/", s.ref);
    auto tag = s.ref.starts_with("refs/") ? s.ref : cat("refs/tags/", s.ref);
    auto peeled = tag + "^{}";
    auto lines = RunGit(ProjectGit(), { "ls-remote", "--", s.url, head, tag, peeled });
    map<string, string> refs;
    std::istringstream input(lines);
    for (string line; std::getline(input, line);) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        auto tab = line.find('\t');
        if (tab == string::npos) continue;
        auto value = line.substr(0, tab);
        if (!GitObjectFormat(value).empty()) refs.emplace(line.substr(tab + 1), value);
    }
    if (head != tag && refs.count(head)) return refs.at(head);
    if (refs.count(peeled)) return refs.at(peeled);
    if (refs.count(tag)) return refs.at(tag);
    throw CompileError { cat("Git did not advertise a commit for ", s.text) };
}

// Hex8 is only the bucket name. Keep a full URL marker per slot so even
// repositories whose hashes collide have independent source and build dirs.
inline string ProjectRepoKey(const string &url, bool create) {
    auto prefix = cat("locked/", Hex8(url));
    auto base = cat(CacheDir(), "/pkg/", prefix);
    std::error_code ec;
    optional<FileLock> lock;
    if (create) {
        filesystem::create_directories(base, ec);
        if (ec) throw CompileError { cat("cannot create Git package cache ", base, ": ", ec.message()) };
        lock.emplace(base + "/repos.lock", "waiting for the Git package cache");
    }
    for (size_t slot = 0;; slot++) {
        auto key = cat(prefix, "/", slot);
        auto marker = cat(CacheDir(), "/pkg/", key, "/url");
        string value;
        if (LoadFile(marker, value)) {
            if (value == url) return key;
        } else {
            if (PathExists(marker)) throw CompileError { cat("cannot read Git URL marker ", marker) };
            if (!create) return "";
            if (!WriteFileIfChanged(marker, url)) throw CompileError { cat("cannot record Git URL at ", marker, ": ", strerror(errno)) };
            return key;
        }
    }
}

// Parse "H <mode> <object> 0\t<path>\0" from ls-files -v --stage -z.
// A path can contain tabs and newlines. Lowercase and S flags can hide
// modifications from status (assume-unchanged and skip-worktree).
inline bool OrdinaryGitIndex(string_view entries, size_t oid_size, bool &check_modules) {
    if (entries.empty()) return false;
    while (!entries.empty()) {
        auto end = entries.find('\0');
        if (end == string_view::npos) return false;
        auto row = entries.substr(0, end);
        entries.remove_prefix(end + 1);
        if (!row.starts_with("H ") || row.size() <= 9 + oid_size + 3 || row[8] != ' ' ||
            GitObjectFormat(row.substr(9, oid_size)).empty() || row.substr(9 + oid_size, 3) != " 0\t")
            return false;
        auto mode = row.substr(2, 6);
        // Only a gitlink pins a child. An empty .gitmodules can outlive it.
        if (mode == "160000") check_modules = true;
        else if (mode != "100644" && mode != "100755" && mode != "120000") return false;
    }
    return true;
}

inline bool CleanGitCheckout(const string &git, const string &dir, const PackageSource &s, const string &oid,
                             bool mirrored = false) {
    auto line = [&](const vector<string> &args) {
        vector<string> command { "--no-optional-locks", "-C", dir };
        command.insert(command.end(), args.begin(), args.end());
        auto out = RunGit(git, command);
        while (!out.empty() && (out.back() == '\r' || out.back() == '\n')) out.pop_back();
        return out;
    };
    if (line({ "config", "--local", "--get", "remote.origin.url" }) != s.url) return false;
    auto format = GitObjectFormat(oid);
    string identity;
    try {
        identity = line({ "rev-parse", "--show-object-format", "--verify", "HEAD^{commit}" });
    } catch (CompileError &) {
        // Some Git versions cannot combine these queries. Retry both below.
    }
    if (identity != cat(format, "\n", oid) && identity != cat(format, "\r\n", oid)) {
        if (line({ "rev-parse", "--verify", "HEAD^{commit}" }) != oid ||
            line({ "rev-parse", "--show-object-format" }) != format) return false;
    }
    if (!line({ "status", "--porcelain", "--untracked-files=all", "--ignored",
                "--ignore-submodules=none" }).empty()) return false;
    bool check_modules = false;
    if (!OrdinaryGitIndex(line({ "ls-files", "-v", "--stage", "-z" }), oid.size(), check_modules))
        return false;
    if (!check_modules) return true;
    if (mirrored) throw CompileError { "mirror checkout needs separate submodule routes, unsupported in this build" };
    std::istringstream modules(line({ "submodule", "status", "--recursive" }));
    for (string row; std::getline(modules, row);)
        if (row.empty() || row.front() != ' ') return false;
    // The parent's status does not report ignored build inputs inside a
    // submodule. Check each initialized worktree using the same rules.
    if (modules.str().empty()) return true;
    if (!line({ "submodule", "foreach", "--quiet", "--recursive",
                "git --no-optional-locks status --porcelain --untracked-files=all --ignored --ignore-submodules=none" }).empty())
        return false;
    auto nested = line({ "submodule", "foreach", "--quiet", "--recursive", "git ls-files -v --stage -z" });
    // A submodule can point at a commit with an empty tree.
    return nested.empty() || OrdinaryGitIndex(nested, oid.size(), check_modules);
}

// Git provides no portable structured error for an arbitrary fetch. Match
// only complete, known failures for this endpoint or this exact object.
// Extra diagnostics, translations and ambiguous failures all stop here.
inline bool MirrorUnavailable(string_view output, const string &url, const string &oid) {
    while (!output.empty() && (output.back() == '\r' || output.back() == '\n')) output.remove_suffix(1);
    auto host = url.substr(8, url.find_first_of("/:", 8) - 8);
    return output == cat("fatal: remote error: upload-pack: not our ref ", oid) ||
           output == cat("fatal: unable to access '", url, "/': Could not resolve host: ", host);
}

inline void FetchMirrorCommit(const string &git, const string &tmp, const RegistryMirror &rule,
                              const string &format, const string &oid) {
    auto attempts = rule.to;
    if (rule.allow_origin) attempts.push_back(rule.from);
    for (auto &url : attempts) {
        RemoveTree(tmp);
        if (PathExists(tmp)) throw CompileError { "cannot clear temporary mirror checkout" };
        RunGit(git, { "init", "-q", "--template=", cat("--object-format=", format), tmp });
        // Use the same Git working directory for this local probe and fetch.
        // Never echo rewritten URLs or remote diagnostics to the progress line.
        auto probe = RunQuietProcess({ git, "-C", tmp, "ls-remote", "--get-url", "--", url });
        if (!probe.started || probe.code || (probe.output != url + "\n" && probe.output != url + "\r\n"))
            throw CompileError { "cannot confirm mirror destination. Check Git insteadOf settings or change the mirror" };
        auto result = RunQuietProcess({
            git, "-C", tmp, "-c", "core.longpaths=true", "-c", "fetch.fsckObjects=true",
            "-c", "http.followRedirects=false", "-c", cat("http.", url, ".followRedirects=false"),
            "-c", cat("url.", url, ".insteadOf=", url),
            "fetch", "-q", "--no-tags", "--no-recurse-submodules", "--depth=1", "--", url, oid
        });
        if (result.started && result.code == 0) {
            auto type = RunGit(git, { "--no-replace-objects", "-C", tmp, "cat-file", "-t", oid });
            if (type != "commit\n" && type != "commit\r\n") throw CompileError { "mirror object is not a commit" };
            RunGit(git, { "-C", tmp, "remote", "add", "origin", rule.from });
            // Secondary downloads are not covered by this repository rule.
            // Refuse LFS content instead of letting checkout contact origin.
            RunGit(git, { "-C", tmp, "-c", "submodule.recurse=false", "-c", "filter.lfs.process=",
                          "-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=true",
                          "checkout", "-q", "--detach", oid });
            return;
        }
        if (!result.started || result.code != 128 || !MirrorUnavailable(result.output, url, oid))
            throw CompileError { cat("Git mirror fetch failed at ", url, " (redirects disabled). "
                                     "No retry. Check access or change --to with bit registry mirror set") };
    }
    throw CompileError { "commit unavailable at all permitted destinations. Change --to with bit registry mirror set" };
}

inline string LockedGitRoot(const PackageSource &s, const string &name, const string &oid, string &cachekey) {
    auto format = GitObjectFormat(oid);
    if (format.empty()) throw CompileError { cat("invalid locked commit for ", name) };
    auto missing = cat("missing ", name, " from ", s.url, " at ", oid, " in ", CacheDir(), ": run bit fetch");
    auto repo = ProjectRepoKey(s.url, !package_nofetch);
    if (repo.empty()) throw CompileError { missing };
    auto key = cat(repo, "/", format, "/", oid);
    auto base = cat(CacheDir(), "/pkg/", key);
    if (package_nofetch && !PathExists(base) && !PathExists(base + ".repair1")) throw CompileError { missing };
    auto git = ProjectGit();
    std::error_code ec;
    optional<FileLock> lock;
    if (!package_nofetch) {
        filesystem::create_directories(filesystem::path(base).parent_path(), ec);
        if (ec) throw CompileError { cat("cannot create cache for ", name, " at ", base, ": ", ec.message()) };
        lock.emplace(base + ".lock", cat("waiting for ", name, " at ", oid));
    }
    // Keep old directories in place: a compile that already selected one
    // still owns that snapshot. Publish a clean sibling after a repair.
    unsigned generation = 0;
    while (PathExists(cat(base, ".repair", generation + 1))) ++generation;
    auto suffix = generation ? cat(".repair", generation) : string();
    auto dest = base + suffix;
    bool clean = false;
    if (PathExists(dest)) {
        try { clean = CleanGitCheckout(git, dest, s, oid); }
        catch (CompileError &) { /* Refetch a damaged checkout or report it offline. */ }
        if (!clean) {
            if (package_nofetch)
                throw CompileError { cat("modified checkout for ", name, " from ", s.url, " at ", oid, " in ", CacheDir(), ": run bit fetch") };
            suffix = cat(".repair", generation + 1);
            dest = base + suffix;
        }
    }
    auto require_entry = [&](const string &dir) {
        auto entry = cat(dir, "/", name, ".goose");
        std::error_code error;
        if (!filesystem::is_regular_file(filesystem::path(entry), error))
            throw CompileError { cat("missing package entry for ", name, " at ", oid) };
    };
    if (clean) {
        require_entry(dest);
    } else {
        if (package_nofetch)
            throw CompileError { missing };
        auto tmp = dest + ".tmp";
        try {
            auto mirror = MirrorFor("source", s.url);
            if (mirror) {
                FetchMirrorCommit(git, tmp, *mirror, format, oid);
            } else {
                RemoveTree(tmp);
                RunGit(git, { "init", "-q", cat("--object-format=", format), tmp });
                RunGit(git, { "-C", tmp, "remote", "add", "origin", s.url });
                RunGit(git, { "-C", tmp, "fetch", "-q", "--depth=1", "origin", oid });
                RunGit(git, { "-C", tmp, "checkout", "-q", "--detach", oid });
                RunGit(git, { "-C", tmp, "submodule", "update", "--init", "--recursive", "--depth=1" });
            }
            if (!CleanGitCheckout(git, tmp, s, oid, mirror.has_value()))
                throw CompileError { cat("checkout does not match locked commit ", oid) };
            require_entry(tmp);
            if (auto err = RenamePath(tmp, dest)) throw CompileError { err.message() };
        } catch (CompileError &e) {
            RemoveTree(tmp);
            throw CompileError { cat("cannot fetch ", name, " from ", s.url, " at ", oid, " into ", dest, ": ", e.msg) };
        }
    }
    cachekey = key + suffix;
    return PackageDir(dest);
}

}  // namespace goose

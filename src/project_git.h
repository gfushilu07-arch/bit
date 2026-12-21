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
    auto head = s.ref == "HEAD" || s.ref.starts_with("refs/") ? s.ref : cat("refs/heads/", s.ref);
    auto tag = s.ref.starts_with("refs/") ? s.ref : cat("refs/tags/", s.ref);
    auto peeled = tag + "^{}";
    vector<string> args { "ls-remote", "--", s.url, head, tag, peeled };
    string lines;
    if (auto rule = index ? nullptr : MirrorFor("source", s.url)) {
        if (!rule->allow_origin)
            throw CompileError { "a source mirror cannot select a branch or tag. Pin a full commit or allow the origin" };
        auto refs = MirrorGit(ProjectGit(), ".", s.url, args);
        if (!refs.started || refs.code)
            throw CompileError { "cannot resolve branch or tag at the canonical origin. Pin a full commit" };
        lines = std::move(refs.output);
    } else lines = RunGit(ProjectGit(), args);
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
inline bool OrdinaryGitIndex(string_view entries, size_t oid_size, vector<GitLink> *links) {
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
        if (mode == "160000") {
            if (links) links->push_back({ string(row.substr(9 + oid_size + 3)), string(row.substr(9, oid_size)) });
        } else if (mode != "100644" && mode != "100755" && mode != "120000") return false;
    }
    return true;
}

// Only a private stage may populate children. A published cache hit checks
// the same pinned graph without consulting the user's current mirror rules.
inline bool VerifyGitCheckout(const string &git, const string &dir, const PackageSource &s, const string &oid,
                              MirrorStage *stage = nullptr, unsigned depth = 0, const atomic<bool> *cancel = nullptr) {
    auto line = [&](const vector<string> &args) {
        vector<string> command { "--no-optional-locks", "-C", dir };
        command.insert(command.end(), args.begin(), args.end());
        auto out = RunGit(git, command, cancel);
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
    auto entries = line({ "ls-files", "-v", "--stage", "-z" });
    if (entries.empty() && depth) return true;  // A child can pin an empty tree.
    vector<GitLink> links;
    if (!OrdinaryGitIndex(entries, oid.size(), &links)) return false;
    if (links.empty()) return true;
    // Git can absorb embedded .git directories into the parent at any time.
    // Select verification from the pinned URLs, never from the storage layout.
    map<string, string> urls;
    bool verify_urls = stage || MirrorUrl(s.url);
    if (verify_urls) {
        urls = SubmoduleUrls(git, dir, s.url, cancel);
        string missing;
        for (auto &link : links) {
            auto &url = urls[link.path];
            if (!MirrorUrl(url)) {
                if (stage) throw CompileError { "submodule requires an unambiguous HTTPS URL in .gitmodules" };
                verify_urls = false;
                break;
            }
            if (stage) {
                link.rule = MirrorFor("source", url);
                if (!link.rule)
                    Append(missing, "\n  bit registry mirror set --kind source --from ", url, " --to <HTTPS-URL>");
            }
        }
        if (!missing.empty()) throw CompileError { cat("missing submodule mirror rules:", missing) };
    }
    if (verify_urls) {
        std::error_code ec;
        if (depth >= 32) throw CompileError { "mirror submodule nesting exceeds 32 levels" };
        if (stage) {
            auto init = RunQuietProcess({ git, "-C", dir, "submodule", "init", "-q" });
            if (!init.started || init.code) throw CompileError { "cannot initialize submodule metadata" };
        }
        for (auto &link : links) {
            auto child = cat(dir, "/", link.path);
            auto &url = urls.at(link.path);
            try {
                if (stage) {
                    auto repo = stage->Fetch(git, *link.rule, format, link.oid);
                    // Git creates an empty directory for each gitlink.
                    if (!filesystem::is_directory(filesystem::symlink_status(child, ec)) ||
                        !filesystem::remove(child, ec))
                        throw CompileError { "expected an empty submodule directory" };
                    if (auto error = RenamePath(repo, child)) throw CompileError { error.message() };
                }
                auto metadata = filesystem::symlink_status(child + "/.git", ec);
                if ((!filesystem::is_directory(metadata) && !filesystem::is_regular_file(metadata)) ||
                    !VerifyGitCheckout(git, child, GitPackageSource(url, link.oid), link.oid, stage, depth + 1, cancel))
                    throw CompileError { "submodule checkout differs from the pinned source" };
            } catch (const CompileError &error) {
                throw CompileError { cat("submodule ", url, " at ", link.oid, ": ", error.msg) };
            }
        }
        return true;
    }
    // Ordinary Git also supports transports outside the mirror URL grammar.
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
    return nested.empty() || OrdinaryGitIndex(nested, oid.size(), nullptr);
}

inline string LockedGitRoot(const PackageSource &s, const string &name, const string &oid, string &cachekey,
                            const atomic<bool> *cancel = nullptr) {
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
        try { clean = VerifyGitCheckout(git, dest, s, oid, nullptr, 0, cancel); }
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
            RemoveTree(tmp);
            optional<MirrorStage> stage;
            auto checkout = tmp;
            if (auto mirror = MirrorFor("source", s.url)) {
                stage.emplace(tmp);
                checkout = stage->Fetch(git, *mirror, format, oid);
            } else {
                RunGit(git, { "init", "-q", cat("--object-format=", format), tmp });
                RunGit(git, { "-C", tmp, "remote", "add", "origin", s.url });
                RunGit(git, { "-C", tmp, "fetch", "-q", "--depth=1", "origin", oid });
                RunGit(git, { "-C", tmp, "checkout", "-q", "--detach", oid });
                RunGit(git, { "-C", tmp, "submodule", "update", "--init", "--recursive", "--depth=1" });
            }
            if (!VerifyGitCheckout(git, checkout, s, oid, stage ? &*stage : nullptr))
                throw CompileError { cat("checkout does not match locked commit ", oid) };
            require_entry(checkout);
            if (auto err = RenamePath(checkout, dest)) throw CompileError { err.message() };
            if (stage) RemoveTree(tmp);
        } catch (CompileError &e) {
            RemoveTree(tmp);
            throw CompileError { cat("cannot fetch ", name, " from ", s.url, " at ", oid, " into ", dest, ": ", e.msg) };
        }
    }
    cachekey = key + suffix;
    // The checkout already exists and was verified at this exact path.
    // A cache under link/../dir must resolve through the link before any
    // package or sidecar paths are normalized by the compiler.
    if (dest.find("/../") != string::npos) {
        auto resolved = filesystem::canonical(dest, ec);
        if (ec) throw CompileError { cat("cannot resolve checkout ", dest, ": ", ec.message()) };
        return resolved.generic_string() + "/";
    }
    return PackageDir(dest);
}

}  // namespace goose

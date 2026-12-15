// Immutable metadata from an explicitly configured Git index.
#pragma once

namespace goose {

struct RegistrySnapshot {
    string dir, commit;

    // A replica may lag a withdrawal or contain an unpublished release.
    // Only the canonical main can select a new snapshot, even on a cache hit.
    static string ConfirmMain(const RegistryMirror &rule) {
        if (!rule.allow_origin)
            throw CompileError { cat("index mirror requires a confirmed snapshot for ", rule.from,
                ". Mirrors alone cannot select releases. Use an existing lock or set --allow-origin") };
        ProcessResult result;
        try {
            result = MirrorGit(ProjectGit(), ".", rule.from,
                               { "ls-remote", "--refs", "--", rule.from, "refs/heads/main" });
        } catch (const CompileError &e) {
            throw CompileError { cat("cannot confirm registry main at ", rule.from, ": ", e.msg) };
        }
        // ls-remote matches patterns at any slash boundary, so an archive
        // branch ending in /refs/heads/main can appear alongside main.
        string oid;
        std::istringstream lines(result.output);
        for (string line; std::getline(lines, line);) {
            if (!line.empty() && line.back() == '\r') line.pop_back();
            auto tab = line.find('\t');
            if (tab == string::npos || line.substr(tab + 1) != "refs/heads/main") continue;
            if (!oid.empty() || GitObjectFormat(line.substr(0, tab)).empty())
                throw CompileError { cat("cannot confirm registry main at ", rule.from, ": ambiguous or invalid ref") };
            oid = line.substr(0, tab);
        }
        if (!result.started || result.code || oid.empty())
            throw CompileError { cat("cannot confirm registry main at ", rule.from,
                                     ". Check access to refs/heads/main or use an existing lock") };
        return oid;
    }

    void Validate() const {
        auto type = RunGit(ProjectGit(), { "--no-replace-objects", "-C", dir, "cat-file", "-t", commit });
        if (type != "commit\n" && type != "commit\r\n") throw CompileError { "registry ref must name a commit" };
        string header_blob;
        Files({ "registry.json" }, [&](const string &path, const string &blob) {
            if (path == "registry.json") header_blob = blob;
        });
        auto header = Record("registry.json", header_blob, { "format" });
        if (header.Get("format")->exact_digit != 1)
            throw CompileError { "unsupported registry index format" };
    }

    // Only read-only discovery can use this hint. Selection always goes
    // through Fetch, including when the requested snapshot is already local.
    static RegistrySnapshot Cached(const string &url) {
        auto key = ProjectRepoKey(url, false);
        auto base = cat(CacheDir(), "/pkg/", key, "/index/");
        auto oid = key.empty() ? nullopt : ReadFileSnapshot(base + "last-confirmed");
        if (!oid || GitObjectFormat(*oid).empty() || !PathExists(base + *oid))
            throw CompileError { cat("no confirmed index cached for ", url,
                                     ". Run the query online without --offline first") };
        RegistrySnapshot snapshot { base + *oid, *oid };
        snapshot.Validate();
        return snapshot;
    }

    static RegistrySnapshot Fetch(const string &url) {
        if (package_nofetch)
            throw CompileError { cat("cannot select a release from ", url, " while offline") };
        auto base = cat(CacheDir(), "/pkg/", ProjectRepoKey(url, true), "/index");
        std::error_code ec;
        filesystem::create_directories(base, ec);
        if (ec) throw CompileError { cat("cannot create registry cache ", base, ": ", ec.message()) };
        // Serialize confirmations per origin so an older, slower transfer
        // cannot overwrite the offline hint for a later confirmation.
        FileLock refresh(base + "/refresh.lock", "waiting for registry confirmation");
        auto rule = MirrorFor("index", url);
        auto oid = rule ? ConfirmMain(*rule) : ResolveGitCommit(GitPackageSource(url, "HEAD"), true);
        auto snapshot = Materialize(base, url, oid, rule);
        if (!WriteFileIfChanged(base + "/last-confirmed", oid))
            fprintf(stderr, "warning: could not remember index for offline queries\n");
        return snapshot;
    }

    static RegistrySnapshot Materialize(const string &base, const string &url, const string &oid,
                                        const RegistryMirror *rule) {
        auto dest = cat(base, "/", oid);
        FileLock lock(dest + ".lock", "waiting for the registry index");
        RegistrySnapshot snapshot { dest, oid };
        if (PathExists(dest)) {
            snapshot.Validate();
            return snapshot;
        }
        // refresh.lock serializes this index. Keep the temporary root short:
        // Git for Windows may fail to rename a pack under a 64-digit staging
        // directory even with core.longpaths. Only the published path needs
        // the full commit ID. Each attempt still has its own child directory.
        auto git = ProjectGit(), tmp = base + "/fetch.tmp";
        RemoveTree(tmp);
        try {
            MirrorStage stage(tmp);
            auto staged = rule ? stage.Fetch(git, *rule, GitObjectFormat(oid), oid) : stage.root;
            if (!rule) {
                RunGit(git, { "init", "--bare", "-q", cat("--object-format=", GitObjectFormat(oid)), staged });
                RunGit(git, { "-C", staged, "-c", "fetch.fsckObjects=true", "fetch", "--no-tags", "--depth=1",
                              "-q", "--", url, cat(oid, ":refs/bit/index") });
            }
            RegistrySnapshot { staged, oid }.Validate();
            if (auto err = RenamePath(staged, dest)) throw CompileError { err.message() };
            RemoveTree(tmp);
        } catch (const CompileError &e) {
            RemoveTree(tmp);
            if (!rule) throw;
            throw CompileError { cat("cannot fetch confirmed index ", url, " at ", oid, ": ", e.msg) };
        }
        return snapshot;
    }

    // Read both trees from the same immutable snapshot. Git lists direct
    // children for trailing-slash paths and single files for exact paths.
    void Files(const vector<string> &paths, const function<void(const string &, const string &)> &visit,
               bool recursive = false) const {
        vector<string> args { "--no-replace-objects", "-C", dir, "ls-tree", "-z" };
        if (recursive) args.push_back("-r");
        args.insert(args.end(), { commit, "--" });
        args.insert(args.end(), paths.begin(), paths.end());
        auto listing = RunGit(ProjectGit(), args);
        string_view rows = listing;
        while (!rows.empty()) {
            auto end = rows.find('\0');
            if (end == string_view::npos) throw CompileError { "incomplete registry tree listing" };
            auto row = rows.substr(0, end);
            rows.remove_prefix(end + 1);
            auto tab = row.find('\t');
            if (tab == string_view::npos) throw CompileError { "invalid registry tree entry" };
            auto path = string(row.substr(tab + 1));
            if ((!row.starts_with("100644 blob ") && !row.starts_with("100755 blob ")) || tab < 12)
                throw CompileError { cat("expected an ordinary registry file: ", path) };
            auto blob = row.substr(12, tab - 12);
            if (GitObjectFormat(blob) != GitObjectFormat(commit))
                throw CompileError { cat("invalid registry entry: ", path) };
            visit(path, string(blob));
        }
    }

    Json Record(const string &path, const string &blob, const set<string> &keys) const {
        if (blob.empty()) throw CompileError { cat("missing registry entry ", path, " at ", commit) };
        auto body = RunGit(ProjectGit(), { "--no-replace-objects", "-C", dir, "cat-file", "blob", blob });
        return Decode(path, body, keys);
    }

    static Json Decode(const string &path, const string &body, const set<string> &keys) {
        if (body.find('\0') != string::npos) throw CompileError { cat("NUL in registry entry ", path) };
        auto record = ParseJson(body);
        set<string> found;
        for (auto &[key, value] : record.obj) found.insert(key);
        if (record.kind != Json::OBJECT || found != keys || record.obj.size() != keys.size())
            throw CompileError { cat("missing, duplicate or unexpected keys in registry entry ", path) };
        return record;
    }

    PackageSource Select(const string &name, const string &requirement, string &selected) const {
        const bool exact = ReleaseVersion(requirement);
        auto packages = cat("packages/", name, "/"), yanked = cat("yanked/", name, "/");
        auto file = exact ? requirement + ".json" : string();
        vector<pair<string, string>> versions;
        unordered_set<string> withdrawn;
        Files({ packages + file, yanked + file }, [&](const string &path, const string &blob) {
            bool withdrawal = path.starts_with(yanked);
            if ((!withdrawal && !path.starts_with(packages)) || !path.ends_with(".json")) return;
            auto prefix = withdrawal ? yanked.size() : packages.size();
            auto version = path.substr(prefix, path.size() - prefix - 5);
            if (!ReleaseVersion(version) || !MatchesRelease(requirement, version)) return;
            if (withdrawal) withdrawn.insert(std::move(version));
            else versions.emplace_back(std::move(version), blob);
        });
        if (exact && withdrawn.contains(requirement))
            throw CompileError { cat("registry release ", name, "@", requirement, " was withdrawn at ", commit) };
        string best, id;
        for (auto &[version, blob] : versions)
            if (!withdrawn.contains(version) && (best.empty() || CompareReleaseVersions(version, best) > 0)) {
                best = std::move(version);
                id = std::move(blob);
            }
        if (best.empty() && !exact)
            throw CompileError { cat("no active release of ", name, " satisfies ", requirement, " at ", commit) };
        selected = exact ? requirement : best;
        auto path = cat(packages, selected, ".json");
        auto record = Record(path, id, { "name", "version", "url", "objectFormat", "commit" });
        return Source(path, record, name, selected);
    }

    static PackageSource Source(const string &path, const Json &record, const string &name, const string &version) {
        auto url = record.Str("url"), oid = record.Str("commit");
        if (record.Str("name") != name || record.Str("version") != version ||
            !RegistryUrl(url) || GitObjectFormat(oid).empty() || GitObjectFormat(oid) != record.Str("objectFormat"))
            throw CompileError { cat("invalid release identity in ", path) };
        return GitPackageSource(url, oid);
    }
};

}  // namespace goose

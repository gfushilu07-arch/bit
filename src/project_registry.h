// Immutable metadata from an explicitly configured Git index.
#pragma once

namespace goose {

struct RegistrySnapshot {
    string dir, commit;

    static RegistrySnapshot Fetch(const string &url) {
        // A replica's HEAD cannot establish freshness (in particular after
        // withdrawal). Never route this through the source rule for this URL.
        if (MirrorFor("index", url))
            throw CompileError { "index mirror requires a confirmed snapshot, unavailable in this build. "
                                 "Use an existing lock or remove the index rule with bit registry mirror remove" };
        auto source = GitPackageSource(url, "HEAD");
        auto oid = ResolveGitCommit(source, true);
        auto base = cat(CacheDir(), "/pkg/", ProjectRepoKey(url, true), "/index");
        std::error_code ec;
        filesystem::create_directories(base, ec);
        if (ec) throw CompileError { cat("cannot create registry cache ", base, ": ", ec.message()) };
        auto dest = cat(base, "/", oid);
        FileLock lock(dest + ".lock", "waiting for the registry index");
        if (!PathExists(dest)) {
            auto git = ProjectGit(), tmp = dest + ".tmp";
            RemoveTree(tmp);
            try {
                RunGit(git, { "init", "--bare", "-q", cat("--object-format=", GitObjectFormat(oid)), tmp });
                RunGit(git, { "-C", tmp, "-c", "fetch.fsckObjects=true", "fetch", "--no-tags", "--depth=1",
                              "-q", "--", url, cat(oid, ":refs/bit/index") });
                if (auto err = RenamePath(tmp, dest)) throw CompileError { err.message() };
            } catch (CompileError &) { RemoveTree(tmp); throw; }
        }
        auto type = RunGit(ProjectGit(), { "--no-replace-objects", "-C", dest, "cat-file", "-t", oid });
        if (type != "commit\n" && type != "commit\r\n") throw CompileError { "registry HEAD must name a commit" };
        RegistrySnapshot snapshot { dest, oid };
        auto header = snapshot.Record("registry.json", { "format" });
        auto format = header.Get("format");
        if (format->exact_digit != 1)
            throw CompileError { "unsupported registry index format" };
        return snapshot;
    }

    string Entry(const string &path) const {
        auto row = RunGit(ProjectGit(), { "--no-replace-objects", "-C", dir, "ls-tree", "-z", commit, "--", path });
        if (row.empty()) return {};
        auto tab = row.find('\t');
        if ((!row.starts_with("100644 blob ") && !row.starts_with("100755 blob ")) || tab == string::npos ||
            row.substr(tab + 1) != path + '\0')
            throw CompileError { cat("expected an ordinary registry file: ", path) };
        auto oid = row.substr(12, tab - 12);
        if (GitObjectFormat(oid) != GitObjectFormat(commit))
            throw CompileError { cat("invalid registry entry: ", path) };
        return oid;
    }

    Json Record(const string &path, const set<string> &keys) const {
        auto blob = Entry(path);
        if (blob.empty()) throw CompileError { cat("missing registry entry ", path, " at ", commit) };
        auto body = RunGit(ProjectGit(), { "--no-replace-objects", "-C", dir, "cat-file", "blob", blob });
        if (body.find('\0') != string::npos) throw CompileError { cat("NUL in registry entry ", path) };
        auto record = ParseJson(body);
        set<string> found;
        for (auto &[key, value] : record.obj) found.insert(key);
        if (record.kind != Json::OBJECT || found != keys || record.obj.size() != keys.size())
            throw CompileError { cat("missing, duplicate or unexpected keys in registry entry ", path) };
        return record;
    }

    string SelectVersion(const string &name, const string &requirement) const {
        if (ReleaseVersion(requirement)) return requirement;
        auto packages = cat("packages/", name, "/"), yanked = cat("yanked/", name, "/");
        auto rows = RunGit(ProjectGit(), { "--no-replace-objects", "-C", dir, "ls-tree", "-z",
                                           commit, "--", packages, yanked });
        vector<string> versions;
        unordered_set<string> withdrawn;
        for (size_t start = 0; start < rows.size();) {
            auto end = rows.find('\0', start);
            if (end == string::npos) throw CompileError { "incomplete registry tree listing" };
            string_view row(rows.data() + start, end - start);
            start = end + 1;
            auto tab = row.find('\t');
            if (tab == string_view::npos) throw CompileError { "invalid registry tree entry" };
            auto path = row.substr(tab + 1);
            bool withdrawal = path.starts_with(yanked);
            if ((!withdrawal && !path.starts_with(packages)) || !path.ends_with(".json")) continue;
            auto prefix = withdrawal ? yanked.size() : packages.size();
            auto version = string(path.substr(prefix, path.size() - prefix - 5));
            if (!ReleaseVersion(version) || !MatchesRelease(requirement, version)) continue;
            if (withdrawal) {
                if (!row.starts_with("100644 blob ") && !row.starts_with("100755 blob "))
                    throw CompileError { cat("expected an ordinary registry file: ", path) };
                withdrawn.insert(std::move(version));
            } else versions.push_back(std::move(version));
        }
        string best;
        for (auto &version : versions)
            if (!withdrawn.contains(version) && (best.empty() || CompareReleaseVersions(version, best) > 0))
                best = std::move(version);
        if (!best.empty()) return best;
        throw CompileError { cat("no active release of ", name, " satisfies ", requirement, " at ", commit) };
    }

    PackageSource Release(const string &name, const string &version) const {
        auto suffix = cat(name, "/", version, ".json");
        if (!Entry("yanked/" + suffix).empty())
            throw CompileError { cat("registry release ", name, "@", version, " was withdrawn at ", commit) };
        auto path = "packages/" + suffix;
        auto record = Record(path, { "name", "version", "url", "objectFormat", "commit" });
        auto url = record.Str("url"), oid = record.Str("commit");
        if (record.Str("name") != name || record.Str("version") != version ||
            !RegistryUrl(url) || GitObjectFormat(oid).empty() || GitObjectFormat(oid) != record.Str("objectFormat"))
            throw CompileError { cat("invalid release identity in ", path) };
        return GitPackageSource(url, oid);
    }
};

}  // namespace goose

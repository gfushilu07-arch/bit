// Metadata-only package discovery. No package checkout, lock resolution or
// build phase participates. Search terms never enter Git's remote requests.
#pragma once

namespace goose {

inline string ProjectManifestPath(const string &path) {
    return ForwardSlashes(AbsolutePath(path.empty() ? "bit.project" : path));
}

struct RegistryQuery {
    bool info, offline = false, json = false;
    string term, url, alias, version, project;
    size_t limit;

    RegistryQuery(bool detail, const vector<string> &args) : info(detail), limit(detail ? 100 : 10) {
        set<string> seen;
        for (size_t i = 0; i < args.size(); ++i) {
            auto &arg = args[i];
            if (arg.empty()) throw CompileError { "empty argument" };
            if (arg.front() != '-') {
                if (!term.empty()) throw CompileError { "expected one query" };
                term = arg;
                continue;
            }
            if (!seen.insert(arg).second) throw CompileError { cat("duplicate option ", arg) };
            if (arg == "--json") json = true;
            else if (arg == "--offline") offline = true;
            else {
                if (arg != "--registry" && arg != "--index" && arg != "--project" && arg != "--limit" &&
                    !(info && arg == "--version")) throw CompileError { cat("unknown option ", arg) };
                if (++i == args.size() || args[i].empty() || args[i].front() == '-')
                    throw CompileError { cat("missing value for ", arg) };
                auto &value = args[i];
                if (arg == "--index") url = value;
                else if (arg == "--registry") alias = value;
                else if (arg == "--project") project = value;
                else if (arg == "--version") version = value;
                else {
                    auto end = value.data() + value.size();
                    auto parsed = std::from_chars(value.data(), end, limit);
                    if (parsed.ec != errc() || parsed.ptr != end || !limit || limit > 100)
                        throw CompileError { "expected --limit in 1..100" };
                }
            }
        }
        if (info && (!RegistryName(term) || !ProjectImportName(term)))
            throw CompileError { "expected a lowercase, non-reserved package name" };
        if (!info && (term.empty() || term.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789_") != string::npos))
            throw CompileError { "expected a nonempty search term using lowercase letters, digits or underscores" };
        if (!version.empty() && !ReleaseVersion(version))
            throw CompileError { "expected --version MAJOR.MINOR.PATCH" };
        if (alias.empty() == url.empty()) throw CompileError { "choose exactly one of --index URL or --registry ALIAS" };
        if (alias.empty()) {
            if (!project.empty()) throw CompileError { "--project requires --registry ALIAS" };
            if (!RegistryUrl(url)) throw CompileError { "expected an index URL without embedded credentials" };
            alias = "index";
        } else {
            if (!RegistryName(alias)) throw CompileError { "invalid registry alias" };
            auto manifest = ReadProject(ProjectManifestPath(project), {}, ProjectFiles::ManifestOnly);
            auto found = manifest.registries.find(alias);
            if (found == manifest.registries.end()) throw CompileError { cat("unknown registry alias: ", alias) };
            url = found->second;
        }
    }

    struct Release {
        string name, version, blob, withdrawal;
        PackageSource source;
    };

    // The same ordered rows feed the terminal and JSON. Read the tree once,
    // then ask for the object bodies of only the rows we will display.
    vector<Release> Select(const RegistrySnapshot &snapshot, bool &truncated) const {
        struct Objects { string blob, withdrawal; };
        map<string, map<string, Objects>> packages;
        auto suffix = info ? term + "/" + (version.empty() ? string() : version + ".json") : string();
        snapshot.Files({ "packages/" + suffix, "yanked/" + suffix }, [&](const string &path, const string &blob) {
            auto start = path.find('/') + 1;
            auto slash = path.find('/', start);
            auto name = path.substr(start, slash - start);
            if (info ? name != term : name.find(term) == string::npos) return;
            if (!start || slash == string::npos || !path.ends_with(".json") || !RegistryName(name))
                throw CompileError { "invalid registry path" };
            auto v = path.substr(slash + 1, path.size() - slash - 6);
            if (!ReleaseVersion(v)) throw CompileError { cat("invalid release version for ", name) };
            auto &versions = packages[name];
            if (versions.empty() && !ProjectImportName(name))
                throw CompileError { cat("reserved registry name ", name) };
            auto &row = versions[v];
            (path.starts_with("yanked/") ? row.withdrawal : row.blob) = blob;
        }, !info);
        vector<Release> results;
        for (auto &[name, entries] : packages) {
            auto best = entries.end();
            for (auto it = entries.begin(); it != entries.end(); ++it) {
                auto &[v, row] = *it;
                if (row.blob.empty()) throw CompileError { cat("withdrawal has no release: ", name, "@", v) };
                if (info) results.push_back({ name, v, std::move(row.blob), std::move(row.withdrawal), {} });
                else if (best == entries.end() || (row.withdrawal.empty() != best->second.withdrawal.empty()
                         ? row.withdrawal.empty() : CompareReleaseVersions(v, best->first) > 0)) best = it;
            }
            if (best != entries.end())
                results.push_back({ name, best->first, std::move(best->second.blob), std::move(best->second.withdrawal), {} });
        }
        if (info && results.empty()) throw CompileError { cat("no such release for ", term, " at ", snapshot.commit) };
        auto rank = [&](const string &name) { return name == term ? 0 : name.starts_with(term) ? 1 : 2; };
        sort(results.begin(), results.end(), [&](const Release &a, const Release &b) {
            if (info) return CompareReleaseVersions(a.version, b.version) > 0;
            auto x = rank(a.name), y = rank(b.name);
            return x != y ? x < y : a.name < b.name;
        });
        truncated = results.size() > limit;
        if (truncated) {
            // Never let a run of withdrawals hide the highest available
            // release. Exact-version queries have at most one result.
            if (info) {
                auto active = std::find_if(results.begin(), results.end(),
                                           [](const Release &r) { return r.withdrawal.empty(); });
                if (active != results.end() && active >= results.begin() + limit)
                    results[limit - 1] = std::move(*active);
            }
            results.resize(limit);
        }
        return results;
    }

    // Git's batch protocol frames each blob by byte count. A single request
    // and reply at a time keeps both pipes bounded on every host.
    static string Blob(FILE *in, FILE *out, const string &id) {
        char header[128];
        auto prefix = id + " blob ";
        if (fprintf(in, "%s\n", id.c_str()) < 0 || fflush(in) || !fgets(header, sizeof header, out) ||
            !string_view(header).starts_with(prefix)) throw CompileError { "cannot read registry blob" };
        size_t size = 0;
        auto end = header + strlen(header);
        auto parsed = std::from_chars(header + prefix.size(), end, size);
        if (parsed.ec != errc() || parsed.ptr != end - 1 || *parsed.ptr != '\n' || size > 1024 * 1024)
            throw CompileError { "invalid registry blob size (maximum 1 MiB)" };
        string body(size, '\0');
        if (fread(body.data(), 1, size, out) != size || fgetc(out) != '\n')
            throw CompileError { "truncated registry blob" };
        return body;
    }

    static void Read(const RegistrySnapshot &snapshot, vector<Release> &results) {
        if (results.empty()) return;
        RunProcessSession({ ProjectGit(), "--no-replace-objects", "-c", "core.longpaths=true",
                            "-C", snapshot.dir, "cat-file", "--batch" },
            [&](FILE *in, FILE *out) {
                for (auto &row : results) {
                    auto suffix = cat(row.name, "/", row.version, ".json");
                    auto path = "packages/" + suffix;
                    auto data = RegistrySnapshot::Decode(path, Blob(in, out, row.blob),
                                                         { "name", "version", "url", "objectFormat", "commit" });
                    row.source = RegistrySnapshot::Source(path, data, row.name, row.version);
                    if (!row.withdrawal.empty()) {
                        auto marker = RegistrySnapshot::Decode("yanked/" + suffix, Blob(in, out, row.withdrawal),
                                                               { "name", "version" });
                        if (marker.Str("name") != row.name || marker.Str("version") != row.version)
                            throw CompileError { cat("invalid withdrawal identity in yanked/", suffix) };
                    }
                }
            });
    }

    vector<string> Add(const vector<Release> &results) const {
        if (info) for (auto &row : results) {
            if (!row.withdrawal.empty()) continue;
            vector<string> args { "bit", "add", row.name, "--registry", alias, "--index", url, "--version", row.version };
            if (!project.empty()) args.insert(args.end(), { "--project", project });
            return args;
        }
        return {};
    }

    static string ShellCommand(const vector<string> &args) {
        string text;
        for (size_t i = 0; i < args.size(); ++i) {
            if (i) text += ' ';
            auto &arg = args[i];
            if (arg.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._/:@") == string::npos)
                text += arg;
            else {
                text += '\'';
                for (auto c : arg) {
#ifdef _WIN32
                    if (c == '\'') text += "''";  // PowerShell
#else
                    if (c == '\'') text += "'\\''";
#endif
                    else text += c;
                }
                text += '\'';
            }
        }
        return text;
    }

    string Report(const RegistrySnapshot &snapshot, const vector<Release> &results, bool truncated) const {
        auto add = Add(results);
        if (json) {
            JsonOut out;
            out.BeginObject();
            out.Member("format", 1);
            out.Member("registry", url);
            out.Member("indexCommit", snapshot.commit);
            out.Member("freshness", offline ? "offline-possibly-stale" : "online");
            out.Member("truncated", truncated);
            out.Key("results");
            out.BeginArray();
            for (auto &r : results) {
                out.BeginObject();
                out.Member("name", r.name);
                out.Member("version", r.version);
                out.Member("withdrawn", !r.withdrawal.empty());
                out.Member("url", r.source.url);
                out.Member("objectFormat", GitObjectFormat(r.source.ref));
                out.Member("commit", r.source.ref);
                out.EndObject();
            }
            out.EndArray();
            out.Key("add");
            if (add.empty()) out.Null();
            else {
                out.BeginArray();
                for (auto &arg : add) out.Str(arg);
                out.EndArray();
            }
            out.EndObject();
            return out.s + "\n";
        }
        auto text = cat("registry ", url, "\nindex ", snapshot.commit,
                        offline ? " (offline, possibly stale)\n" : " (online)\n");
        if (results.empty()) text += "No matching packages.\n";
        for (auto &r : results) {
            Append(text, r.name, " ", r.version, r.withdrawal.empty() ? " available\n" : " withdrawn\n");
            if (info) Append(text, "  ", r.source.url, " ", r.source.ref, "\n");
        }
        if (truncated) text += "Results truncated. Narrow the query or use --limit.\n";
        if (!add.empty()) {
            text += "Review compatibility before adding this exact version.\n";
            vector<string> lock { "bit", "lock" };
            if (!project.empty()) lock.insert(lock.end(), { "--project", project });
            Append(text, ShellCommand(add), "\nAdd 'import ", term, ";' to your source, then run ", ShellCommand(lock), ".\n");
        }
        return text;
    }
};

inline int RunRegistryQuery(const string &verb, const vector<string> &args) try {
    RegistryQuery query(verb == "info", args);
    auto index = query.offline ? RegistrySnapshot::Cached(query.url) : RegistrySnapshot::Fetch(query.url);
    bool truncated = false;
    auto results = query.Select(index, truncated);
    RegistryQuery::Read(index, results);
    auto report = query.Report(index, results, truncated);
    if (fputs(report.c_str(), stdout) == EOF || fflush(stdout) || ferror(stdout))
        throw CompileError { "cannot write registry results" };
    return 0;
} catch (const CompileError &e) {
    fprintf(stderr, "bit %s: %s\n", verb.c_str(), e.msg.c_str());
    return 1;
}

}  // namespace goose

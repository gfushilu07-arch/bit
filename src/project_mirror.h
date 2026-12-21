// A mirror changes only the transport for a specific, pinned Git object.
#pragma once

namespace goose {

inline ProcessResult MirrorGit(const string &git, const string &dir, const string &url,
                               const vector<string> &args) {
    // Probe in the same directory as the request. Do not echo rewritten
    // URLs or remote messages, even on an interactive progress line.
    auto probe = RunQuietProcess({ git, "-C", dir, "ls-remote", "--get-url", "--", url });
    if (!probe.started || probe.code || (probe.output != url + "\n" && probe.output != url + "\r\n"))
        throw CompileError { "cannot confirm mirror destination. Check Git insteadOf settings or change the mirror" };
    vector<string> command {
        git, "-C", dir, "-c", "core.longpaths=true", "-c", "fetch.fsckObjects=true",
        "-c", "http.followRedirects=false", "-c", cat("http.", url, ".followRedirects=false"),
        "-c", cat("url.", url, ".insteadOf=", url)
    };
    command.insert(command.end(), args.begin(), args.end());
    return RunQuietProcess(command);
}

// Git provides no portable structured error for an arbitrary fetch. Match
// only complete, known failures for this endpoint or this exact object.
inline bool MirrorUnavailable(string_view output, const string &url, const string &oid) {
    while (!output.empty() && (output.back() == '\r' || output.back() == '\n')) output.remove_suffix(1);
    auto host = url.substr(8, url.find_first_of("/:", 8) - 8);
    return output == cat("fatal: remote error: upload-pack: not our ref ", oid) ||
           output == cat("fatal: unable to access '", url, "/': Could not resolve host: ", host);
}

// All attempts and children share the root's cache lock, never a worktree.
// Even a Git child outliving an interrupted driver cannot write into the
// next attempt by reopening the old path.
struct MirrorStage {
    string root;
    size_t serial = 0;

    explicit MirrorStage(const string &tmp)
        : root(cat(tmp, "/", (long long)chrono::steady_clock::now().time_since_epoch().count())) {
        std::error_code ec;
        if (!filesystem::create_directories(root, ec))
            throw CompileError { cat("cannot create mirror staging directory ", root, ": ", ec.message()) };
    }

    string Fetch(const string &git, const RegistryMirror &rule, const string &format, const string &oid) {
        const bool index = rule.kind == "index";
        for (size_t i = 0; i < rule.to.size() + rule.allow_origin; ++i) {
            auto &url = i < rule.to.size() ? rule.to[i] : rule.from;
            auto dir = cat(root, "/", ++serial);
            vector<string> init { "init", "-q", "--template=", cat("--object-format=", format) };
            if (index) init.push_back("--bare");
            init.push_back(dir);
            RunGit(git, init);
            auto result = MirrorGit(git, dir, url, {
                "fetch", "-q", "--no-tags", "--no-recurse-submodules", "--depth=1", "--", url,
                index ? oid + ":refs/bit/index" : oid
            });
            if (!result.started || result.code != 0) {
                if (result.started && result.code == 128 && MirrorUnavailable(result.output, url, oid)) {
                    RemoveTree(dir);
                    continue;
                }
                throw CompileError { cat("Git mirror fetch failed at ", url, " (redirects disabled). "
                                         "No retry. Check access or change --to with bit registry mirror set") };
            }
            // RegistrySnapshot verifies both the commit and registry header
            // in this bare staging directory before publishing it.
            if (index) return dir;
            auto type = RunGit(git, { "--no-replace-objects", "-C", dir, "cat-file", "-t", oid });
            if (type != "commit\n" && type != "commit\r\n") throw CompileError { "mirror object is not a commit" };
            RunGit(git, { "-C", dir, "remote", "add", "origin", rule.from });
            // Child URLs require their own rules. LFS is a separate transport.
            RunGit(git, { "-C", dir, "-c", "submodule.recurse=false", "-c", "filter.lfs.process=",
                          "-c", "filter.lfs.smudge=", "-c", "filter.lfs.required=true",
                          "checkout", "-q", "--detach", oid });
            return dir;
        }
        throw CompileError { "commit unavailable at all permitted destinations. Change --to with bit registry mirror set" };
    }
};

struct GitLink {
    string path, oid;
    const RegistryMirror *rule = nullptr;
};

// Git treats the complete superproject repository URL as a directory.
// Resolve against the canonical parent, never the transport destination.
inline string SubmoduleUrl(const string &parent, string_view url) {
    if (url.starts_with("../") || url.starts_with("./")) {
        auto base = parent;
        while (url.starts_with("../") || url.starts_with("./")) {
            if (url.starts_with("../")) {
                auto slash = base.rfind('/');
                if (slash == string::npos || slash < 8) return "";
                base.resize(slash);
                url.remove_prefix(3);
            } else url.remove_prefix(2);
        }
        return cat(base, "/", url);
    }
    return string(url);
}

// Parse committed metadata using Git's config grammar. Match by path, not
// subsection name. A path can contain spaces, tabs or newlines.
inline map<string, string> SubmoduleUrls(const string &git, const string &dir, const string &parent,
                                        const atomic<bool> *cancel = nullptr) {
    vector<string> command { git, "--no-replace-objects", "-C", dir, "config", "--no-includes",
                             "--blob", "HEAD:.gitmodules", "--null", "--list" };
    auto result = cancel ? WatchProcess::Capture(command, *cancel) : RunQuietProcess(command);
    auto invalid = CompileError { "invalid or missing submodule metadata in .gitmodules" };
    if (!result.started || result.code) throw invalid;
    map<string, string> fields, urls;
    string_view data = result.output;
    while (!data.empty()) {
        auto end = data.find('\0');
        if (end == string_view::npos) throw invalid;
        auto row = data.substr(0, end);
        data.remove_prefix(end + 1);
        auto sep = row.find('\n');
        auto key = row.substr(0, sep);
        if (!key.starts_with("submodule.") || !(key.ends_with(".path") || key.ends_with(".url"))) continue;
        if (sep == string_view::npos || !fields.emplace(key, row.substr(sep + 1)).second) throw invalid;
    }
    for (auto &[key, path] : fields) {
        if (!key.ends_with(".path")) continue;
        auto name = key.substr(0, key.size() - 5);
        auto url = fields.find(name + ".url");
        if (url == fields.end() || path.empty() || !urls.emplace(path, SubmoduleUrl(parent, url->second)).second)
            throw invalid;
    }
    return urls;
}

}  // namespace goose

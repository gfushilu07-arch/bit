// User-owned transport policy. Project files and locks only name canonical URLs.
#pragma once

namespace goose {

struct RegistryMirror {
    string kind, from;
    vector<string> to;
    bool allow_origin = false;
};

inline string MirrorPath() {
    // Without a user profile GooseHome defaults to a directory in the
    // current project. Never take transport policy from that fallback.
    if (auto env = getenv("SUNBIT_HOME"); !env || !*env) {
#ifdef _WIN32
        auto profile = getenv("USERPROFILE");
#else
        auto profile = getenv("HOME");
#endif
        if (!profile || !*profile) return "";
    }
    return cat(GooseHome(), "/", mirror_filename);
}

// Accept an unambiguous subset of HTTPS URLs, not patterns or Git shorthands.
// Never decode escapes, fold paths or silently remove a trailing slash.
inline bool MirrorUrl(string_view url) {
    if (!url.starts_with("https://")) return false;
    url.remove_prefix(8);
    auto slash = url.find('/');
    if (slash == string_view::npos) return false;
    auto host = url.substr(0, slash);
    auto colon = host.find(':');
    if (colon != string_view::npos) {
        auto port = host.substr(colon + 1);
        if (port.empty() || port.size() > 5 || port.front() == '0' || port == "443" ||
            port.find_first_not_of("0123456789") != string_view::npos ||
            (port.size() == 5 && port > "65535")) return false;
        host = host.substr(0, colon);
    }
    if (host.size() > 253 || host.find('.') == string_view::npos) return false;
    for (;;) {
        auto dot = host.find('.');
        auto label = host.substr(0, dot);
        if (label.empty() || label.size() > 63 || label.front() == '-' || label.back() == '-' ||
            label.find_first_not_of("abcdefghijklmnopqrstuvwxyz0123456789-") != string_view::npos) return false;
        if (dot == string_view::npos) {
            if (label.front() < 'a' || label.front() > 'z') return false;
            break;
        }
        host.remove_prefix(dot + 1);
    }
    while (slash != string_view::npos) {
        url.remove_prefix(slash + 1);
        slash = url.find('/');
        auto part = url.substr(0, slash);
        if (part.empty() || part == "." || part == ".." ||
            part.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-._~") != string_view::npos)
            return false;
    }
    return true;
}

inline void CheckMirrorKey(const RegistryMirror &m) {
    if (m.kind != "index" && m.kind != "source")
        throw CompileError { "expected --kind index or --kind source" };
    if (!MirrorUrl(m.from))
        throw CompileError { "expected --from with a canonical HTTPS repository URL without credentials or parameters" };
}

inline void CheckMirrors(const vector<RegistryMirror> &rules) {
    set<pair<string, string>> keys;
    for (auto &m : rules) {
        CheckMirrorKey(m);
        if (!keys.emplace(m.kind, m.from).second) throw CompileError { "duplicate mirror rule" };
    }
    for (auto &m : rules) {
        if (m.to.empty()) throw CompileError { "expected at least one --to URL" };
        set<string> seen;
        for (auto &url : m.to) {
            if (!MirrorUrl(url))
                throw CompileError { "expected --to with a canonical HTTPS repository URL without credentials or parameters" };
            if (!seen.insert(url).second) throw CompileError { "duplicate mirror destination" };
            if (keys.count({m.kind, url})) throw CompileError { "mirror chains and cycles are not allowed" };
        }
    }
}

inline string EncodeMirrors(const vector<RegistryMirror> &rules) {
    JsonOut out;
    out.BeginObject();
    out.Member("format", 1);
    out.Key("mirrors");
    out.BeginArray();
    for (auto &m : rules) {
        out.BeginObject();
        out.Member("kind", m.kind);
        out.Member("from", m.from);
        out.Key("to");
        out.BeginArray();
        for (auto &url : m.to) out.Str(url);
        out.EndArray();
        out.Member("allowOrigin", m.allow_origin);
        out.EndObject();
    }
    out.EndArray();
    out.EndObject();
    return out.s + "\n";
}

inline void CheckMirrorFile(const string &path) {
    auto file = CacheEntry(path);
    if (filesystem::exists(file) && !filesystem::is_regular_file(file))
        throw CompileError { cat("expected a regular file at ", path) };
}

inline vector<RegistryMirror> ReadMirrors() {
    auto path = MirrorPath();
    if (path.empty()) return {};
    CheckMirrorFile(path);
    auto text = ReadFileSnapshot(path);
    if (!text) return {};
    try {
        if (text->find('\0') != string::npos) throw CompileError { "unexpected NUL byte" };
        auto root = ParseJson(*text);
        auto format = root.Get("format"), entries = root.Get("mirrors");
        if (root.obj.size() != 2 || !format || format->exact_digit != 1 || !entries || entries->kind != Json::ARRAY)
            throw CompileError { "expected format 1 and a mirrors array" };
        vector<RegistryMirror> rules;
        for (auto &row : entries->arr) {
            auto allow = row.Get("allowOrigin"), to = row.Get("to");
            if (row.obj.size() != 4 || !allow || allow->kind != Json::BOOL || !to || to->kind != Json::ARRAY)
                throw CompileError { "expected kind, from, to array and allowOrigin boolean" };
            RegistryMirror m {row.Str("kind"), row.Str("from"), {}, allow->b};
            for (auto &url : to->arr) {
                if (url.kind != Json::STRING) throw CompileError { "expected a string destination" };
                m.to.push_back(url.str);
            }
            rules.push_back(std::move(m));
        }
        CheckMirrors(rules);
        return rules;
    } catch (const CompileError &e) {
        throw CompileError { cat("invalid ", path, ": ", e.msg, ". Fix the file before retrying") };
    }
}

inline const RegistryMirror *MirrorFor(const string &kind, const string &url) {
    if (!sunbit_driver || !url.starts_with("https://")) return nullptr;
    // Only online operations reach this lookup. Keep one settings generation
    // for the whole command, including a graph with multiple cold sources.
    static const auto rules = ReadMirrors();
    for (auto &m : rules)
        if (m.kind == kind && m.from == url) return &m;
    return nullptr;
}

inline int RunRegistry(const vector<string> &args) {
    try {
        auto usage = CompileError { "usage: bit registry mirror set|list|remove (see bit help registry)" };
        if (args.size() < 2 || args[0] != "mirror") throw usage;
        if (args[1] == "list") {
            if (args.size() != 2 && !(args.size() == 3 && args[2] == "--json")) throw usage;
            auto rules = ReadMirrors();
            if (args.size() == 3) fputs(EncodeMirrors(rules).c_str(), stdout);
            else if (rules.empty()) puts("No registry mirrors configured.");
            else for (auto &m : rules) {
                auto policy = m.kind == "index"
                    ? (m.allow_origin ? "confirm main at origin, allow origin last" : "mirrors only, no new selections")
                    : (m.allow_origin ? "allow origin last" : "mirrors only");
                printf("%s %s (%s)\n", m.kind.c_str(), m.from.c_str(), policy);
                for (size_t i = 0; i < m.to.size(); ++i) printf("  %zu. %s\n", i + 1, m.to[i].c_str());
            }
            return 0;
        }
        bool remove = args[1] == "remove";
        if (!remove && args[1] != "set") throw usage;
        RegistryMirror rule;
        set<string> seen;
        for (size_t i = 2; i < args.size(); ++i) {
            auto &arg = args[i];
            if (arg != "--to" && !seen.insert(arg).second) throw CompileError { "duplicate mirror option" };
            if (!remove && arg == "--allow-origin") { rule.allow_origin = true; continue; }
            if (++i == args.size() || args[i].starts_with("-")) throw usage;
            if (arg == "--kind") rule.kind = args[i];
            else if (arg == "--from") rule.from = args[i];
            else if (!remove && arg == "--to") rule.to.push_back(args[i]);
            else throw usage;
        }
        if (remove) CheckMirrorKey(rule);
        else CheckMirrors({rule});
        auto path = MirrorPath();
        if (path.empty()) throw CompileError { "set SUNBIT_HOME to a user settings directory" };
        CreateCacheDirectory(GooseHome());
        CheckMirrorFile(path + ".lock");
        FileLock lock(path + ".lock", "waiting for registry mirrors");
        auto rules = ReadMirrors();
        auto it = find_if(rules.begin(), rules.end(), [&](const RegistryMirror &m) {
            return m.kind == rule.kind && m.from == rule.from;
        });
        if (remove) {
            if (it == rules.end()) throw CompileError { "no matching mirror rule for this kind and exact URL" };
            rules.erase(it);
        } else if (it == rules.end()) rules.push_back(rule);
        else *it = rule;
        CheckMirrors(rules);
        ReplaceFileContents(path, EncodeMirrors(rules));
        printf("%s %s mirror rule for %s\n", remove ? "removed" : "saved", rule.kind.c_str(), rule.from.c_str());
        return 0;
    } catch (const CompileError &e) {
        fprintf(stderr, "bit registry: %s\n", e.msg.c_str());
        return 1;
    }
}

}  // namespace goose

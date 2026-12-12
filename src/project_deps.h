// Inspect the selected nodes and edges of an existing project lock.
#pragma once

namespace goose {

// Both renderers use the same reverse-reachable subgraph. Resolve each
// scope independently before merging: a shared package can import different
// children in the modules used by the application and its tests.
struct ProjectDeps {
    enum Scope : unsigned { Application = 1, Tests = 2 };
    struct Node {
        const LockedPackage *source = nullptr;  // Owned by the decoded lock.
        unsigned scopes = 0, direct = 0;
    };
    map<string, Node> nodes;
    // An empty parent denotes a root. Lock package names are nonempty.
    map<string, map<LockRequirement, unsigned>> edges;

    void Collect(const ProjectLock &graph, Scope scope, const string &why, bool json) {
        set<string> selected;
        if (!why.empty()) {
            if (!graph.packages.contains(why)) return;
            map<string, vector<string>> parents;
            for (const auto &[name, node] : graph.packages)
                for (const auto &edge : node.requires_packages) parents[edge.name].push_back(name);
            selected.insert(why);
            vector<string> pending { why };
            while (!pending.empty()) {
                auto name = std::move(pending.back());
                pending.pop_back();
                for (const auto &parent : parents[name])
                    if (selected.insert(parent).second) pending.push_back(parent);
            }
        }
        auto keep = [&](const string &name) { return why.empty() || selected.contains(name); };
        bool report_edges = json || !why.empty();
        for (const auto &[name, package] : graph.packages) {
            if (!keep(name)) continue;
            auto &node = nodes[name];
            node.source = &package;  // ProjectLock::Decode checked shared identities.
            node.scopes |= scope;
            if (report_edges)
                for (const auto &edge : package.requires_packages)
                    if (keep(edge.name)) edges[name][edge] |= scope;
        }
        for (const auto &edge : graph.roots) {
            if (!keep(edge.name)) continue;
            nodes.at(edge.name).direct |= scope;
            if (report_edges) edges[""][edge] |= scope;
        }
    }

    static string Quote(const string &value) {
        string text;
        JsonQuote(text, value);
        return text;
    }

    static string SourceText(const string &name, const LockedPackage &node) {
        auto out = Quote(name);
        if (!node.path.empty()) Append(out, " path ", Quote(node.path));
        else if (node.registry.empty()) Append(out, " git ", Quote(node.url), " ref ", Quote(node.ref),
                                               " commit ", node.commit);
        else Append(out, " release ", Quote(node.version), " source ", Quote(node.url), " commit ", node.commit,
                    " index ", Quote(node.registry), " index-commit ", node.index_commit);
        return out;
    }

    static string EdgeText(const string &from, const LockRequirement &edge) {
        auto out = cat(from, " -> ", Quote(edge.name));
        if (!edge.path.empty()) Append(out, " path ", Quote(edge.path));
        if (!edge.url.empty()) Append(out, " git ", Quote(edge.url), " ref ", Quote(edge.ref));
        return out;
    }

    string Text(const string &project, const string &why) const {
        string out = cat("project ", Quote(project), "\n");
        if (nodes.empty()) return out + "no locked dependencies\n";
        for (const auto &[name, item] : nodes) {
            if (!why.empty() && name != why) continue;
            if (!(item.scopes & Application)) out += "test-";
            Append(out, item.direct ? "direct " : "transitive ", SourceText(name, *item.source), "\n");
        }
        auto emit = [&](const string &from, const LockRequirement &edge) {
            Append(out, EdgeText(from, edge), "\n");
        };
        for (const auto &[parent, children] : edges) {
            if (parent.empty()) {
                for (auto scope : { Application, Tests })
                    for (const auto &[edge, scopes] : children)
                        if (scopes & scope) emit(scope == Application ? "project" : "tests", edge);
            } else {
                for (const auto &[edge, scopes] : children) emit(Quote(parent), edge);
            }
        }
        return out;
    }

    string JsonReport(const ProjectLock &app, const string &why, bool tests) const {
        JsonOut j;
        j.BeginObject();
        j.Member("format", 1);
        j.Key("project"); j.BeginObject();
        j.Member("name", app.name);
        j.Member("entry", app.entry);
        j.EndObject();
        j.Member("include_tests", tests);
        j.Key("why");
        if (why.empty()) j.Null(); else j.Str(why);
        j.Key("packages"); j.BeginArray();
        for (auto &[name, item] : nodes) {
            j.BeginObject();
            j.Member("name", name);
            ProjectLock::EncodeSource(j, *item.source);
            j.Key("scopes"); j.BeginObject();
            if (item.scopes & Application) j.Member("application", item.direct & Application ? "direct" : "transitive");
            if (item.scopes & Tests) j.Member("tests", item.direct & Tests ? "direct" : "transitive");
            j.EndObject();
            j.EndObject();
        }
        j.EndArray();
        j.Key("edges"); j.BeginArray();
        for (auto &[parent, children] : edges) {
            for (auto &[edge, scopes] : children) {
                j.BeginObject();
                j.Key("from");
                if (parent.empty()) j.Null(); else j.Str(parent);
                j.Member("to", edge.name);
                ProjectLock::EncodeQualifier(j, edge);
                j.Key("scopes"); j.BeginArray();
                if (scopes & Application) j.Str("application");
                if (scopes & Tests) j.Str("tests");
                j.EndArray();
                j.EndObject();
            }
        }
        j.EndArray();
        j.EndObject();
        j.s += '\n';
        return std::move(j.s);
    }
};

inline int RunProjectDeps(const vector<string> &args) {
    string manifest, why;
    bool tests = false, json = false;
    for (size_t i = 0; i < args.size(); ++i) {
        const auto &arg = args[i];
        if (arg == "--locked" || arg == "--offline") continue;
        if (arg == "--json" && !json) { json = true; continue; }
        if (arg == "--tests") { tests = true; continue; }
        if (arg == "--project" || arg == "--why") {
            auto &value = arg == "--why" ? why : manifest;
            if (value.empty() && i + 1 < args.size() && !args[i + 1].empty() && args[i + 1][0] != '-') {
                value = args[++i];
                continue;
            }
        }
        fprintf(stderr, "bit deps: invalid or repeated argument %s (see bit help deps)\n", arg.c_str());
        return 1;
    }
    try {
        auto project = ReadProject(manifest.empty() ? "bit.project" : manifest, {}, ProjectFiles::ManifestOnly);
        ProjectResolution reader(project, ProjectResolution::UseLock);
        reader.Read();
        ProjectDeps deps;
        deps.Collect(reader.previous, ProjectDeps::Application, why, json);
        if (tests) deps.Collect(reader.previous_tests, ProjectDeps::Tests, why, json);
        if (!why.empty() && deps.nodes.empty())
            throw CompileError { cat("no package ", ProjectDeps::Quote(why), " in bit.lock") };
        auto report = json ? deps.JsonReport(reader.previous, why, tests) : deps.Text(reader.previous.name, why);
        if (fputs(report.c_str(), stdout) == EOF || fflush(stdout) == EOF || ferror(stdout))
            throw CompileError { cat("cannot write dependency report: ", strerror(errno)) };
        return 0;
    } catch (const CompileError &e) {
        fprintf(stderr, "bit deps: %s\n", e.msg.c_str());
    } catch (const filesystem::filesystem_error &e) {
        fprintf(stderr, "bit deps: %s\n", e.what());
    }
    return 1;
}

}  // namespace goose

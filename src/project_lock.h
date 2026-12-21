// The resolved package graph, its portable disk format, and the selection
// made for each package as ParseProgram visits the program's imports.
#pragma once
#include "vendor.h"

namespace goose {

struct LockRequirement {
    string name, path, url, ref;
    auto operator<=>(const LockRequirement &) const = default;
};

struct LockedPackage {
    string path, url, ref, commit;
    string registry, index_commit, version;
#ifdef SUNBIT_SNAPSHOT_EXPERIMENT
    string snapshot;
#endif
    set<LockRequirement> requires_packages;
    bool operator==(const LockedPackage &) const = default;
    auto SourceIdentity() const { return tie(path, url, ref, commit, registry, index_commit, version); }
};

struct ProjectLock {
    string name, entry;
    set<LockRequirement> roots;
    map<string, LockedPackage> packages;

    // The lock and the dependency report describe the same selected source.
    static void EncodeSource(JsonOut &j, const LockedPackage &p) {
        if (p.url.empty()) {
            j.Member("kind", "path");
            j.Member("path", p.path);
        } else {
            j.Member("kind", p.registry.empty() ? "git" : "release");
            if (!p.registry.empty()) {
                j.Member("registry", p.registry);
                j.Member("indexCommit", p.index_commit);
                j.Member("version", p.version);
            }
            j.Member("url", p.url);
            if (p.registry.empty()) j.Member("ref", p.ref);
            j.Member("objectFormat", GitObjectFormat(p.commit));
            j.Member("commit", p.commit);
        }
    }

    static void EncodeQualifier(JsonOut &j, const LockRequirement &e) {
        if (!e.path.empty()) j.Member("path", e.path);
        if (!e.url.empty()) {
            j.Member("url", e.url);
            j.Member("ref", e.ref);
        }
    }

    static void EncodeEdges(JsonOut &j, const set<LockRequirement> &edges) {
        j.BeginArray();
        for (auto &e : edges) {
            if (e.url.empty() && e.path.empty()) {
                j.Str(e.name);
                continue;
            }
            j.BeginObject();
            j.Member("name", e.name);
            EncodeQualifier(j, e);
            j.EndObject();
        }
        j.EndArray();
    }

    static void CheckSharedSource(const string &key, const LockedPackage &a, const LockedPackage &b) {
        if (a.SourceIdentity() != b.SourceIdentity())
            throw CompileError { cat("conflicting application and test sources for ", key) };
    }

    // A package can be reached through different modules in the two scopes.
    // Preserve both sets of outgoing edges while enforcing one source per name.
    void Include(const ProjectLock &other) {
        roots.insert(other.roots.begin(), other.roots.end());
        for (auto &[key, node] : other.packages) {
            auto [it, inserted] = packages.emplace(key, node);
            if (inserted) continue;
            auto &existing = it->second;
            CheckSharedSource(key, existing, node);
            existing.requires_packages.insert(node.requires_packages.begin(), node.requires_packages.end());
        }
    }

    string Encode(const ProjectLock *tests = nullptr, const set<string> &test_names = {}) const {
        if (tests) {
            auto application = Encode(), test = tests->Encode();
            application.pop_back();
            test.pop_back();
            JsonOut names;
            names.BeginArray();
            for (auto &name : test_names) names.Str(name);
            names.EndArray();
            return cat("{\n  \"format\": 3,\n  \"testPackages\": ", names.s, ",\n  \"application\": ", application,
                       ",\n  \"tests\": ", test, "\n}\n");
        }
        JsonOut project, rootlist;
        project.BeginObject();
        project.Member("name", name);
        project.Member("entry", entry);
        project.EndObject();
        EncodeEdges(rootlist, roots);
        bool releases = std::any_of(packages.begin(), packages.end(), [](const auto &p) { return !p.second.registry.empty(); });
        string out = cat("{\n  \"format\": ", releases ? 2 : 1, ",\n  \"project\": ", project.s,
                         ",\n  \"roots\": ", rootlist.s, ",\n  \"packages\": [");
        for (auto &[key, p] : packages) {
            JsonOut j;
            j.BeginObject();
            j.Member("name", key);
            EncodeSource(j, p);
            j.Key("requires");
            EncodeEdges(j, p.requires_packages);
            j.EndObject();
            if (out.back() != '[') out += ',';
            Append(out, "\n    ", j.s);
        }
        if (!packages.empty()) out += "\n  ";
        return out + "]\n}\n";
    }

    void Save(const string &lockfile, const optional<string> &original, const ProjectLock *tests = nullptr,
              const set<string> &test_names = {}) const {
        if (ReadFileSnapshot(lockfile) != original)
            throw CompileError { cat(lockfile, " changed during dependency resolution: retry bit lock") };
        auto contents = Encode(tests, test_names);
        if (original && contents == *original) return;
        if (!sunbit_write_file_atomic(lockfile.c_str(), contents.data(), contents.size()))
            throw CompileError { cat("could not atomically write ", lockfile) };
    }

    static ProjectLock Decode(const Json &doc, ProjectLock *tests = nullptr, set<string> *test_names = nullptr) {
        auto keys = [](const Json &o, const set<string> &required) {
            set<string> found;
            for (auto &[key, v] : o.obj)
                if (!found.insert(key).second) throw CompileError { cat("duplicate lock key: ", key) };
            if (o.kind != Json::OBJECT || found != required)
                throw CompileError { "missing or unexpected lock keys" };
        };
        auto text = [](const Json &v) -> string {
            if (v.kind != Json::STRING || v.str.empty() || v.str.find('\0') != string::npos)
                throw CompileError { "expected a nonempty lock string" };
            // Distinct invalid byte sequences would collapse to the same
            // replacement character when reported or re-encoded as JSON.
            for (auto p = v.str.data(), end = p + v.str.size(); p < end;) {
                auto seq = Utf8CharAt(p, end);
                if (seq.empty()) throw CompileError { "invalid UTF-8 in lock string" };
                p += seq.size();
            }
            return v.str;
        };
        auto array = [](const Json &o, const string &key) -> const vector<Json> & {
            auto &v = *o.Get(key);
            if (v.kind != Json::ARRAY) throw CompileError { cat(key, " must be an array") };
            return v.arr;
        };
        auto path = [&](const Json &v) {
            auto p = text(v);
            if (IsAbsoluteSource(p) || p.find('\\') != string::npos ||
                filesystem::path(p).lexically_normal().generic_string() != p)
                throw CompileError { "expected a normalized relative lock path" };
            return p;
        };
        auto check_ref = [](string ref, const string &commit) {
            for (char &c : ref) c = (char)tolower((unsigned char)c);
            if (!GitObjectFormat(ref).empty() && ref != commit)
                throw CompileError { "locked Git commit differs from the requested object ID" };
        };
        auto read_edges = [&](const Json &o, const string &key) {
            set<LockRequirement> edges;
            for (auto &e : array(o, key)) {
                LockRequirement edge;
                if (e.kind == Json::STRING) edge.name = text(e);
                else if (e.Get("path")) {
                    keys(e, { "name", "path" });
                    edge.name = text(*e.Get("name"));
                    edge.path = path(*e.Get("path"));
                } else {
                    keys(e, { "name", "url", "ref" });
                    edge.name = text(*e.Get("name"));
                    edge.url = text(*e.Get("url"));
                    edge.ref = text(*e.Get("ref"));
                }
                if (!edges.insert(edge).second) throw CompileError { "duplicate lock requirement" };
            }
            return edges;
        };
        auto tag = doc.Get("format");
        if (tag && tag->exact_digit == 3 && tests && test_names) {
            keys(doc, { "format", "testPackages", "application", "tests" });
            auto application = Decode(*doc.Get("application"));
            *tests = Decode(*doc.Get("tests"));
            for (auto &value : array(doc, "testPackages")) {
                auto name = text(value);
                if (!test_names->insert(name).second || !tests->roots.contains(LockRequirement { name }) ||
                    application.packages.contains(name)) throw CompileError { cat("invalid test-only root: ", name) };
            }
            if (application.name != tests->name || application.entry != tests->entry || test_names->empty())
                throw CompileError { "invalid test graph identity or empty test roots" };
            // Validate overlaps in place. Readers that keep the two graphs
            // separate need neither a third copy nor a union of all edges.
            for (const auto &[key, node] : tests->packages) {
                auto other = application.packages.find(key);
                if (other != application.packages.end()) CheckSharedSource(key, other->second, node);
            }
            return application;
        }
        keys(doc, { "format", "project", "roots", "packages" });
        auto format = tag->exact_digit;
        if (format != 1 && format != 2) throw CompileError { "unsupported lock format" };
        auto &project = *doc.Get("project");
        keys(project, { "name", "entry" });
        ProjectLock lock;
        lock.name = text(*project.Get("name"));
        lock.entry = path(*project.Get("entry"));
        lock.roots = read_edges(doc, "roots");
        for (auto &node : array(doc, "packages")) {
            LockedPackage p;
            if (node.Str("kind") == "path") {
                keys(node, { "name", "kind", "path", "requires" });
                p.path = path(*node.Get("path"));
            } else if (node.Str("kind") == "git" || (format == 2 && node.Str("kind") == "release")) {
                if (node.Str("kind") == "release") {
                    keys(node, { "name", "kind", "url", "registry", "indexCommit", "version", "commit", "objectFormat", "requires" });
                    p.registry = text(*node.Get("registry"));
                    p.version = text(*node.Get("version"));
                    p.index_commit = text(*node.Get("indexCommit"));
                    if (!RegistryName(node.Str("name")) || !ReleaseVersion(p.version) || !RegistryUrl(p.registry) ||
                        !RegistryUrl(node.Str("url")) || GitObjectFormat(p.index_commit).empty())
                        throw CompileError { "invalid locked registry release" };
                } else keys(node, { "name", "kind", "url", "ref", "commit", "objectFormat", "requires" });
                p.url = text(*node.Get("url"));
                p.commit = text(*node.Get("commit"));
                p.ref = p.registry.empty() ? text(*node.Get("ref")) : p.commit;
                if (GitObjectFormat(p.commit) != text(*node.Get("objectFormat")))
                    throw CompileError { "invalid locked Git object format or commit" };
                check_ref(p.ref, p.commit);
                if (ProjectUrlHasCredentials(p.url)) throw CompileError { "embedded credentials in lock" };
            } else throw CompileError { "unknown lock package kind" };
            p.requires_packages = read_edges(node, "requires");
            if (!lock.packages.emplace(text(*node.Get("name")), std::move(p)).second)
                throw CompileError { "duplicate package name in lock" };
        }
        vector<LockRequirement> pending(lock.roots.begin(), lock.roots.end());
        set<string> reachable;
        while (!pending.empty()) {
            auto edge = std::move(pending.back());
            pending.pop_back();
            auto to = lock.packages.find(edge.name);
            if (to == lock.packages.end()) throw CompileError { cat("missing lock target ", edge.name) };
            if ((!edge.path.empty() && edge.path != to->second.path) ||
                (!edge.url.empty() && edge.url != to->second.url))
                throw CompileError { cat("conflicting lock sources for ", edge.name) };
            if (!edge.url.empty()) check_ref(edge.ref, to->second.commit);
            if (reachable.insert(edge.name).second) {
                auto &children = to->second.requires_packages;
                pending.insert(pending.end(), children.begin(), children.end());
            }
        }
        if (reachable.size() != lock.packages.size()) throw CompileError { "unreachable package in lock" };
        return lock;
    }
};

#ifdef SUNBIT_SNAPSHOT_EXPERIMENT
// Experimental locks wrap an unmodified graph. A normal bit rejects the
// envelope, and even the experimental compiler cannot write or update one.
string VerifiedSnapshot(const string &cache, const string &name, const string &url,
                        const string &commit, const string &digest, string &cachekey);

inline void DecodeSnapshots(const Json &doc, ProjectLock &app, ProjectLock &tests) {
    auto digests = doc.Get("sha256");
    if (doc.obj.size() != 3 || !digests || digests->kind != Json::OBJECT || digests->obj.empty())
        throw CompileError { "invalid snapshot envelope" };
    for (auto &[name, value] : digests->obj) {
        bool found = false;
        for (auto graph : { &app, &tests }) {
            auto it = graph->packages.find(name);
            if (it == graph->packages.end()) continue;
            auto &node = it->second;
            if (!node.snapshot.empty() || node.url.empty() || GitObjectFormat(value.str) != "sha256")
                throw CompileError { cat("invalid snapshot for ", name) };
            node.snapshot = value.str;
            found = true;
        }
        if (!found) throw CompileError { cat("unknown snapshot package ", name) };
    }
}
#endif

struct ProjectResolution {
    enum Mode { WriteLock, UseLock, TestLock };
    const ProjectManifest &project;
    Mode mode;
    ProjectLock previous, current, previous_tests;
    set<string> previous_test_names;
    set<string> test_imports;  // Names a test file can import directly.
    const ProjectLock *application_inputs = nullptr;  // Fresh application declarations while resolving test roots.
    set<string> updates;
    map<string, RegistrySnapshot> indexes;
    string lockfile;
    string removing;  // Diagnose live imports of a declaration about to be removed.
    optional<string> original;
    VendorSources vendor;
    const atomic<bool> *cancel = nullptr;  // Offline checkout verification during a watch check.

    ProjectResolution(const ProjectManifest &manifest, Mode mode) : project(manifest), mode(mode) {
        lockfile = cat(DirOf(project.path), "bit.lock");
        current.name = project.name;
        current.entry = Relative(project.entry);
    }

    bool IncludesTestPackages() const { return mode == TestLock || application_inputs; }

    // The application and tests share one selected revision. Keep all requested
    // names for selective-update checks even after the first graph resolves one.
    bool Updating(const string &name) const {
        return updates.count(name) && !(application_inputs && application_inputs->packages.contains(name));
    }

    string Relative(const string &path) const {
        auto relative = filesystem::path(path).lexically_normal().lexically_relative(
            filesystem::path(project.path).parent_path()).generic_string();
        if (relative.size() > 1 && relative.back() == '/') relative.pop_back();
        if (relative.empty() || IsAbsoluteSource(relative))
            throw CompileError { cat("cannot store a portable path for ", path) };
        return relative;
    }

    // Metadata errors have no source-file index. Preserve their target for
    // JSON and LSP; an error while resolving an import still belongs to it.
    [[noreturn]] static void FileError(const string &path, const string &message) {
        Diagnostic d;
        d.externalfile = path;
        d.text = d.message = message;
        throw CompileError { message, { std::move(d) } };
    }

    [[noreturn]] void StaleLock(const string &what) const {
        FileError(lockfile, cat(lockfile, " is stale (", what, "): run bit lock"));
    }

    void Read(bool for_export = false, const optional<string> *snapshot = nullptr) {
        optional<string> contents;
        try { contents = snapshot ? *snapshot : ReadFileSnapshot(lockfile); }
        catch (CompileError &e) { FileError(lockfile, e.msg); }
        CheckProjectEdit(project.path);
        if (!contents) {
            if (mode != WriteLock) FileError(project.path, cat("missing ", lockfile, ": run bit lock"));
            return;
        }
        try {
            if (contents->find('\0') != string::npos) throw CompileError { "NUL in lock file" };
            auto doc = ParseJson(*contents);
#ifdef SUNBIT_SNAPSHOT_EXPERIMENT
            if (doc.Str("format") == "sunbit-snapshot-v1") {
                if (for_export || !vendor.directory.empty())
                    throw CompileError { "vendor operations require the original non-experimental bit.lock" };
                if (mode == WriteLock || !doc.Get("graph"))
                    throw CompileError { "experimental snapshots require an existing read-only graph" };
                previous = ProjectLock::Decode(*doc.Get("graph"), &previous_tests, &previous_test_names);
                DecodeSnapshots(doc, previous, previous_tests);
            } else
#endif
            previous = ProjectLock::Decode(doc, &previous_tests, &previous_test_names);
        }
        catch (CompileError &e) { FileError(lockfile, cat(lockfile, ": ", e.msg)); }
        if (mode != WriteLock && (previous.name != current.name || previous.entry != current.entry))
            StaleLock("project name or entry");
        if (!vendor.directory.empty()) {
            // Both scopes contribute bytes. Only TestLock may combine
            // their import edges, after verification.
            vector<VendorRoot> roots;
            for (auto &[name, node] : previous.packages)
                if (!node.url.empty()) roots.push_back({ name, node.commit, node.url });
            for (auto &[name, node] : previous_tests.packages)
                if (!node.url.empty() && !previous.packages.contains(name))
                    roots.push_back({ name, node.commit, node.url });
            try { vendor.Verify(*contents, roots); }
            catch (const CompileError &e) { FileError(project.path, e.msg); }
            if (ReadFileSnapshot(lockfile) != contents)
                FileError(lockfile, cat(lockfile, " changed during vendor verification: retry"));
            CheckProjectEdit(project.path);
        }
        if (mode == WriteLock || for_export) original = std::move(contents);
        if (mode == TestLock) {
            VerifyTestRoots();
            SetTestImports(previous);
            previous.Include(previous_tests);
        }
    }

    void SetTestImports(const ProjectLock &application) {
        test_imports = project.test_packages;
        for (const auto &edge : application.roots) test_imports.insert(edge.name);
    }

    void VerifyTestRoots() const {
        if (previous_test_names != project.test_packages) StaleLock("test_packages changed");
    }

    [[noreturn]] void Stale(const string &what) const {
        if (mode == TestLock)
            throw CompileError { cat(project.test_packages.empty() ? "test dependency outside the application lock: "
                                                                    : "test dependency outside the locked application and test graphs: ", what) };
        throw CompileError { cat(lockfile, " is stale (", what, "): run bit lock") };
    }

    void VerifyGraph() const {
        if (mode == TestLock) {
            auto contains = [](const auto &locked, const auto &used) {
                return std::includes(locked.begin(), locked.end(), used.begin(), used.end());
            };
            for (auto &edge : current.roots)
                if (!previous.roots.contains(edge)) Stale(cat("direct import ", edge.name));
            for (auto &[name, used] : current.packages) {
                auto old = previous.packages.find(name);
                if (old == previous.packages.end() || old->second.SourceIdentity() != used.SourceIdentity() ||
                    !contains(old->second.requires_packages, used.requires_packages)) Stale(name);
            }
            return;
        }
        if (previous.roots != current.roots || previous.packages != current.packages)
            StaleLock("reachable packages or import requirements changed");
    }

    void CheckUpdates(const ProjectLock &graph) const {
        for (auto &name : updates) {
            auto node = graph.packages.find(name);
            if (node == graph.packages.end())
                throw CompileError { cat("cannot update ", name, ": no reachable package with that name") };
            if (node->second.url.empty())
                throw CompileError { cat("cannot update ", name, ": a path package uses the working tree") };
        }
    }

    static void VerifySource(const string &path, const string &snapshot) {
        string contents;
        if (!LoadSource(path, contents) || contents != snapshot)
            throw CompileError { cat("source changed during dependency resolution: ", path, ". Retry the command") };
    }

    static void VerifySources(const Ast &ast, const string &synthetic = {}) {
        for (auto &[path, source] : ast.sources)
            if (path != synthetic) VerifySource(path, *source);
    }

    PackageSource SelectRelease(const string &name, const ProjectPackage &declaration) {
        auto old = previous.packages.find(name);
        bool same = old != previous.packages.end() && old->second.registry == declaration.registry &&
                    MatchesRelease(declaration.version, old->second.version);
        auto &node = current.packages[name];
        node.registry = declaration.registry;
        if (same && !Updating(name)) {
            node.version = old->second.version;
            node.index_commit = old->second.index_commit;
            node.commit = old->second.commit;
            return GitPackageSource(old->second.url, node.commit);
        }
        if (mode != WriteLock) Stale(name);
        if (!updates.empty() && !Updating(name) && old != previous.packages.end())
            throw CompileError { cat("the source of ", name, " also changed: include --update ", name) };
        auto index = indexes.find(node.registry);
        if (index == indexes.end())
            index = indexes.emplace(node.registry, RegistrySnapshot::Fetch(node.registry)).first;
        auto source = index->second.Select(name, declaration.version, node.version);
        if (old != previous.packages.end() && old->second.registry == node.registry && old->second.version == node.version &&
            (source.url != old->second.url || source.ref != old->second.commit))
            throw CompileError { cat("registry changed the immutable release ", name, "@", node.version) };
        node.index_commit = index->second.commit;
        node.commit = source.ref;
        return source;
    }

    string Load(const PackageSource &s, const string &name, string &cachekey) {
        auto &node = current.packages[name];
        auto old = previous.packages.find(name);
        if (s.ispath) {
            if (IsAbsoluteSource(s.text)) throw CompileError { cat("absolute path for ", name, " cannot be locked") };
            node.path = Relative(s.dir);
            if (mode != WriteLock && (old == previous.packages.end() || old->second.path != node.path))
                Stale(name);
            return PackageRoot(s, name);
        }
        if (ProjectUrlHasCredentials(s.url)) throw CompileError { cat("embedded credentials for ", name) };
        node.url = s.url;
        node.ref = s.ref;
        if (node.registry.empty()) {
            if (!Updating(name) && old != previous.packages.end() &&
                old->second.url == s.url && old->second.ref == s.ref)
                node.commit = old->second.commit;
            else {
                if (mode != WriteLock) Stale(name);
                if (!updates.empty() && !Updating(name) && old != previous.packages.end())
                    throw CompileError { cat("the source of ", name, " also changed: include --update ", name) };
                node.commit = ResolveGitCommit(s);
            }
        }
        if (!vendor.directory.empty()) {
            auto &slot = vendor.slots.at(name);
            cachekey = cat("vendor-v1/", slot);
            return cat(vendor.directory, "/src/", slot, "/");
        }
#ifdef SUNBIT_SNAPSHOT_EXPERIMENT
        if (old != previous.packages.end() && !old->second.snapshot.empty()) {
            node.snapshot = old->second.snapshot;
            return PackageDir(VerifiedSnapshot(CacheDir(), name, node.url, node.commit, node.snapshot, cachekey));
        }
#endif
        return LockedGitRoot(s, name, node.commit, cachekey, cancel);
    }

    void Edge(const string &from, const string &to, const PackageSource *request, bool from_program) {
        auto target = current.packages.find(to);
        if (target == current.packages.end()) return;  // A toolchain-provided module.
        // Resolving a standard library module can also record a graph root.
        // Only a production root or an explicit test grant authorizes source
        // in the test program to import that package directly.
        if (mode == TestLock && from_program && !test_imports.contains(to)) Stale(cat("direct import ", to));
        auto parent = current.packages.find(from);
        LockRequirement edge { to };
        if (parent == current.packages.end()) {
            // The selected source is already in the node; preserve any other
            // ref required by a module in the program's own source tree.
            if (request && !request->ispath && request->ref != target->second.ref) {
                edge.url = request->url;
                edge.ref = request->ref;
            }
            current.roots.insert(std::move(edge));
            return;
        }
        if (request && request->ispath) edge.path = Relative(request->dir);
        if (request && !request->ispath) {
            edge.url = request->url;
            edge.ref = request->ref;
        }
        parent->second.requires_packages.insert(std::move(edge));
    }

    void CheckRef(const string &parent, const string &name, const PackageSource &request) const {
        auto target = current.packages.find(name);
        if (target == current.packages.end()) throw CompileError { cat("no Git selection for ", name) };
        auto old = previous.packages.find(name);
        auto consumer = previous.packages.find(parent);
        LockRequirement edge { name, "", request.url, request.ref };
        if (!Updating(name) && old != previous.packages.end() && old->second.commit == target->second.commit &&
            (parent.empty() ? previous.roots.count(edge) :
             consumer != previous.packages.end() && consumer->second.requires_packages.count(edge))) return;
        if (mode != WriteLock) Stale(cat("new ref ", request.ref, " for ", name));
        if (ResolveGitCommit(request) != target->second.commit) {
            auto why = cat("conflicting commits for ", name, " at ", request.ref, " and ", target->second.ref);
            if (!updates.empty() && !Updating(name)) Append(why, ": also check --update ", name);
            throw CompileError { why };
        }
    }
};

}  // namespace goose

// Private native test handoff. The owner retains the original evidence in
// memory. Never reconstruct launch authority from a cache or a disk manifest.
#pragma once
#include "debug_report.h"
#include "debug_symbols.h"
#include "debug_values.h"

namespace goose {

const char *CompilerVersion();
const char *SunbitVersion();
const char *GooseBaseline();
static bool CanLaunchArtifact(const string &path);

// Pin the directory itself. A pathname and a matching manifest alone
// cannot prove that a directory still belongs to this request.
struct ArtifactDirectory {
    intptr_t handle = -1;
    bool Open(const string &path);
    bool Owns(const string &path) const;
    ~ArtifactDirectory();
};

struct DebugArtifacts {
    struct Failure { const char *outcome; };
    struct Source { string path, name; };
    ArtifactDirectory owner;
    DebugReport &report;
    const DebugRequest &request;
    ProjectInputs inputs;
    string project, cache, id, directory, program, source, manifest;
    string dependencies;
    vector<Source> sources;
    vector<DebugFunctionInfo> functions;
    map<string, string> outputs;
    ProcessDeadline start = chrono::steady_clock::now(), deadline;
    bool published = false;

    explicit DebugArtifacts(DebugReport &r) : report(r), request(*r.request),
        deadline(start + chrono::milliseconds(request.timeout_ms)) {
        inputs.native = inputs.exact = true;
    }
    DebugArtifacts(const DebugArtifacts &) = delete;
    ~DebugArtifacts() { Cleanup(); }

    bool Cleanup() {
        if (directory.empty()) return true;
        error_code ec;
        bool removed = owner.Owns(directory) && filesystem::remove_all(directory, ec) && !ec;
        report.cleanup = removed ? "confirmed" : "unconfirmed";
        directory.clear();
        return removed;
    }

    void CheckTime() const {
        if (watch_interrupted) throw Failure { "cancelled" };
        if (chrono::steady_clock::now() >= deadline) throw Failure { "timeout" };
    }

    static void CheckPath(const string &path) {
        if (!debug_detail::Text(path) || path.find('\\') != string::npos)
            throw Failure { "unsupported_source_path" };
    }

    // Removing "link/.." can select a different test root even when
    // both roots share a hard-linked manifest. Recheck the caller's
    // spelling at every handoff in case the link was redirected.
    void CheckProjectPath() const {
        if (request.project.empty()) return;
        auto raw = filesystem::absolute(request.project);
        if (raw == raw.lexically_normal()) return;
        error_code ec;
        if (!filesystem::equivalent(raw.parent_path(), filesystem::path(project).parent_path(), ec) ||
            !filesystem::equivalent(raw, project, ec))
            throw Failure { "unsupported_source_path" };
    }

    // Capture these before parsing either root. Negative lookups can also
    // change the meaning of an import without changing any existing file.
    ProjectManifest Open() {
        PinDriverHome();
        project = ProjectManifestPath(request.project);
        CheckPath(project);
        CheckProjectPath();
        cache = CacheDir();
        CheckPath(cache);
        inputs.Track(ProjectEditJournal(project), false);
        if (SelectedCache().source != "SUNBIT_CACHE_DIR") inputs.Track(CacheSettingPath());
        if (SelectedCache().source == "setting") inputs.Track(cache + "/.sunbit-cache-id");
        if (!inputs.Track(project)) throw Failure { "build_failed" };
        return ReadProject(project, [&](const string &path) { return inputs.Track(path); });
    }

    // Use the exact file table and package ownership of the compiled test.
    // A project-relative spelling never aliases a direct dependency.
    void SelectSource(const Ast &ast, const ProjectResolution &resolution) {
        dependencies = ContentDigest(resolution.current.Encode());
        set<string> names;
        for (size_t i = 0; i < ast.sources.size(); ++i) {
            const auto &[path, text] = ast.sources[i];
            CheckPath(path);
            auto index = ast.filepkg[i];
            const auto &pkg = ast.packages[index];
            auto &item = sources.emplace_back(Source { ForwardSlashes(AbsolutePath(path)), {} });
            const auto &physical = inputs.files.at(path).resolved;
            if (physical.empty() || filesystem::canonical(item.path).generic_string() != physical)
                throw Failure { "unsupported_source_path" };
            string root = DirOf(project), prefix;
            if (index) {
                auto selected = resolution.current.packages.find(pkg.name);
                if (pkg.stdlib || !resolution.test_imports.contains(pkg.name) ||
                    selected == resolution.current.packages.end() || selected->second.path.empty()) continue;
                root = pkg.root;
                prefix = cat("@", pkg.name, "/");
            }
            auto relative = filesystem::path(item.path).lexically_relative(root).generic_string();
            if (!debug_detail::Path(relative) || relative.front() == '@')
                throw Failure { "unsupported_source_path" };
            auto real = filesystem::path(physical).lexically_relative(filesystem::canonical(root));
            if (real.empty() || *real.begin() == "..") throw Failure { "unsupported_source_path" };
            item.name = prefix + relative;
            if (!names.insert(item.name).second) throw Failure { "breakpoint_unresolved" };
            if (item.name != request.location.path) continue;
            auto lines = count(text->begin(), text->end(), '\n') + (!text->empty() && text->back() != '\n');
            if (request.location.line > lines) throw Failure { "breakpoint_unresolved" };
            source = item.path;
        }
        if (source.empty()) throw Failure { "breakpoint_unresolved" };
    }

    // Called with both locks held. Keep MSVC's intermediate PDB in obj/,
    // separate from the linker's final PDB beside the executable.
    void Reserve(const string &parent) {
        CheckTime();
        auto stamp = chrono::steady_clock::now().time_since_epoch().count();
        auto base = filesystem::canonical(parent).generic_string();
        CheckPath(base);
        for (;;) {
            CheckTime();
            id = ContentDigest(cat(base, "\n", project, "\n", request.test, "\n", stamp++)).substr(0, 24);
            auto candidate = cat(base, "/debug-", id);
            if (!filesystem::create_directory(candidate)) continue;
            directory = std::move(candidate);
            break;
        }
        report.cleanup = "unconfirmed";
        if (!owner.Open(directory)) throw Failure { "build_failed" };
#ifndef _WIN32
        filesystem::permissions(directory, filesystem::perms::owner_all);
#endif
        program = NativeTestBuild::Program(directory);
    }

    // A copied executable and its own matching symbols are still the wrong
    // build. Carry this private invocation's identity through the C compiler.
    string Marker() const { return "SunbitDebugBuildId:" + id + ":"; }

    void Mark(string &code) const {
#ifdef _WIN32
        // Generated #include paths are UTF-8. Let MSVC detect this file's
        // encoding independently of the active code page and user headers.
        code.insert(0, "\xEF\xBB\xBF");
#endif
        Append(code, "\n#ifdef _MSC_VER\n__declspec(dllexport)\n#else\n__attribute__((used))\n#endif\n",
               "const char sunbit_debug_build_", id, "[] = \"", Marker(), "\";\n");
    }

    static string ReadOutput(const string &path) {
        auto file = ProjectInputs::Read(path, false);
        if (!file.bytes || file.bytes->empty() || filesystem::canonical(path).generic_string() != path)
            throw Failure { "build_failed" };
        return std::move(*file.bytes);
    }

    // Also used after forced shutdown. An expired request still must not
    // publish observations for source text that has since been replaced.
    void VerifyGeneration() const {
        try {
            CheckProjectPath();
            auto location = ResolveCache();
            if (location.dir != cache || location.source != SelectedCache().source)
                throw Failure { "stale_source" };
            if (!owner.Owns(directory) || !CanLaunchArtifact(program)) throw Failure { "stale_source" };
            for (const auto &[path, captured] : inputs.files)
                if (ProjectInputs::Read(path, captured.follow, true) != captured) throw Failure { "stale_source" };
            for (const auto &[path, digest] : outputs)
                if (ContentDigest(ReadOutput(path)) != digest) throw Failure { "stale_source" };
            if (published && ReadOutput(directory + "/manifest.json") != manifest)
                throw Failure { "stale_source" };
        } catch (const CompileError &) {
            throw Failure { "stale_source" };
        } catch (const filesystem::filesystem_error &) {
            throw Failure { "stale_source" };
        } catch (const Failure &) {
            throw Failure { "stale_source" };
        }
    }

    void Verify() const {
        CheckTime();
        VerifyGeneration();
        CheckTime();
    }

    // Borrow for one verified stop. Obtain a fresh view after resuming and
    // verify again before emitting the report.
    DebugValues Values() const & {
        if (!published) throw Failure { "build_failed" };
        Verify();
        return DebugValues { id, functions, request.watch };
    }

    string Encode(const Toolchain &tc, const vector<string> &command) const {
        JsonOut out;
        out.BeginObject();
        out.Member("format", 1);
        out.Member("id", id);
        out.Member("compiler", CompilerVersion());
        out.Member("sunbit", SunbitVersion());
        out.Member("baseline", GooseBaseline());
        out.Member("runtime", RuntimeVersion());
#ifdef _WIN32
        out.Member("platform", "windows");
#elif defined(__APPLE__)
        out.Member("platform", "macos");
#else
        out.Member("platform", "linux");
#endif
#if defined(__aarch64__) || defined(_M_ARM64)
        out.Member("arch", "arm64");
#elif defined(__x86_64__) || defined(_M_X64)
        out.Member("arch", "x64");
#endif
        out.Member("cache", cache);
        out.Member("project", project);
        out.Member("test", request.test);
        out.Member("path", request.location.path);
        out.Member("line", request.location.line);
        out.Member("next", request.next);
        out.Member("timeout_ms", request.timeout_ms);
        out.Member("locked", request.locked);
        out.Member("offline", request.offline);
        out.Member("toolchain", tc.id);
        out.Member("graph_sha256", dependencies);
        auto strings = [&](const char *key, const vector<string> &values) {
            out.Key(key); out.BeginArray();
            for (auto &value : values) out.Str(value);
            out.EndArray();
        };
        strings("watch", request.watch);
        strings("flags", request.flags);
        strings("link", command);
        out.Key("sources"); out.BeginArray();
        for (auto &file : sources) {
            out.BeginObject();
            out.Member("path", file.path);
            out.Member("name", file.name);
            out.EndObject();
        }
        out.EndArray();
        WriteDebugDeclarations(out, functions);
        auto record = [&](const string &path, const string &digest) {
            CheckPath(path);
            out.BeginObject();
            out.Member("path", path);
            out.Member("sha256", digest);
            out.EndObject();
        };
        out.Key("inputs"); out.BeginArray();
        set<string> recorded;
        for (auto &[path, input] : inputs.files) {
            if (input.type == filesystem::file_type::directory) continue;
            // './' can be omitted, but 'link/..' can cross a symlink.
            // Keep the actual spelling for that lookup, even when absent.
            filesystem::path name;
            for (const auto &part : filesystem::absolute(path))
                if (part != ".") name /= part;
            if (recorded.insert(name.generic_string()).second)
                record(name.generic_string(), input.bytes ? ContentDigest(*input.bytes) : string());
        }
        out.EndArray();
        out.Key("outputs"); out.BeginArray();
        for (auto &[path, digest] : outputs) record(path, digest);
        out.EndArray();
        out.EndObject();
        return out.s + "\n";
    }

    // The link must have returned success inside program.lock. Compare C
    // and map against the bytes produced by codegen, not post-link copies.
    void Publish(const Toolchain &tc, const vector<string> &command) {
        if (command.empty() || outputs.size() != 2 || !CanLaunchArtifact(program))
            throw Failure { "build_failed" };
        auto image = ReadOutput(program);
        string symbols, symbol_path;
#ifdef _WIN32
        symbol_path = directory + "/test-program.pdb";
#elif defined(__APPLE__)
        symbol_path = program + ".dSYM/Contents/Resources/DWARF/test-program";
#endif
        if (!symbol_path.empty()) {
            symbols = ReadOutput(symbol_path);
            outputs.emplace(symbol_path, ContentDigest(symbols));
        }
        if (image.find(Marker()) == string::npos ||
            !DebugSymbolsMatch(image, symbols, cat("sunbit_debug_build_", id), symbol_path))
            throw Failure { "build_failed" };
        outputs.emplace(program, ContentDigest(image));
        // Keep only the files in the request's source namespace. A standard
        // library or transitive dependency cannot masquerade as a local.
        map<string, string> names;
        for (const auto &s : sources)
            if (!s.name.empty()) names.emplace(s.path, s.name);
        erase_if(functions, [&](const auto &fn) { return !names.contains(fn.file); });
        for (auto &fn : functions) fn.file = names.at(fn.file);
        manifest = Encode(tc, command);
        Verify();
        ReplaceFileContents(directory + "/manifest.json", manifest);
        published = true;
    }

    // Preflight and compilation use the same immutable input generation.
    // No executable is started, and no shared lock survives the handoff.
    void Build(const function<int(const string &)> &compile, string &testentry) {
        auto root = DirOf(project);
        auto name = request.test.substr(6);
        try { SelectProjectTests(root, { name }); }
        catch (const CompileError &) { throw Failure { "invalid_request" }; }
        auto path = root + request.test;
        inputs.Track(root + "tests", false);
        if (!inputs.Track(path, false)) throw Failure { "invalid_request" };
        NativeTestBuild test(path, deadline);
        if (!test.guard.acquired()) throw Failure { "timeout" };
        testentry = name;
        if (compile(path) || !published) throw Failure { "build_failed" };
        Verify();
        report.build_id = id;
    }
};

}  // namespace goose

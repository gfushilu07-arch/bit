// Application integration tests run compiler workers against the project's locked test scope.
#pragma once

namespace goose {

inline string ProjectTestDisplay(string path) {
    if (none_of(path.begin(), path.end(), [](unsigned char c) { return c < 32 || c == 127; }))
        return path;
    string quoted;
    EscapeString(quoted, path, '"');
    return quoted;
}

inline void FlushProjectTestReport() {
    if (fflush(stdout) == EOF || ferror(stdout))
        throw CompileError { "cannot write test report to stdout" };
}

// POSIX names may contain bytes that have no UTF-8 spelling. Retain their
// identity for selection instead of letting JSON replacement merge two paths.
inline void ProjectTestJsonPath(JsonOut &out, string_view path) {
    auto rest = path;
    while (!rest.empty()) {
        auto seq = Utf8CharAt(rest.data(), rest.data() + rest.size());
        if (seq.empty()) {
            out.Key("path"); out.Null();
            out.Key("path_bytes"); out.BeginArray();
            for (unsigned char c : path) out.Int(c);
            out.EndArray();
            return;
        }
        rest.remove_prefix(seq.size());
    }
    out.Member("path", path);
}

// The caller checks the project snapshot before publishing either document.
// A missing vector means discovery. A missing exit code means timeout,
// distinct from every possible worker exit (including 124).
inline void WriteProjectTestJson(const vector<string> &entries, int format,
                                 const vector<optional<int>> *codes = nullptr, int timeout_ms = 0) {
    JsonOut out;
    out.BeginObject();
    out.Member("format", format);
    out.Member("mode", codes ? "run" : "list");
    out.Key("tests"); out.BeginArray();
    size_t passed = 0;
    for (size_t i = 0; i < entries.size(); ++i) {
        out.BeginObject();
        ProjectTestJsonPath(out, cat("tests/", entries[i]));
        if (codes) {
            if (auto code = (*codes)[i]) {
                out.Member("status", *code == 0 ? "passed" : "failed");
                out.Member("exit_code", *code);
                if (*code == 0) ++passed;
            } else {
                out.Member("status", "timeout");
                out.Key("exit_code"); out.Null();
                out.Member("timeout_ms", timeout_ms);
            }
        }
        out.EndObject();
    }
    out.EndArray();
    if (codes) {
        out.Member("passed", (int64_t)passed);
        out.Member("failed", (int64_t)(entries.size() - passed));
    }
    out.EndObject();
    puts(out.s.c_str());
    FlushProjectTestReport();
}

using ProjectTestSelection = set<string, less<>>;

inline bool AddProjectTest(const string &arg, ProjectTestSelection &selected, const char *command) {
    auto path = ProjectSlashes(arg);
    string_view entry = path;
    if (entry.starts_with("./")) entry.remove_prefix(2);
    constexpr string_view prefix = "tests/";
    if (!entry.starts_with(prefix) || !ProjectTestName(entry.substr(prefix.size()))) {
        fprintf(stderr, "%s: expected tests/NAME_test.goose, got '%s'\n", command, ProjectTestDisplay(arg).c_str());
        return false;
    }
    selected.emplace(entry.substr(prefix.size()));
    return true;
}

inline vector<string> ProjectTestsIn(const string &root, const ProjectTestSelection &selected = {}) {
    vector<string> names;
    auto dir = filesystem::path(root) / "tests";
    auto status = filesystem::symlink_status(dir);
    if (!filesystem::exists(status)) return names;
    if (!filesystem::is_directory(status))
        throw CompileError { cat("expected a tests directory in ", root) };
    string invalid;
    for (const auto &item : filesystem::directory_iterator(dir)) {
        // This runs on every watch poll. Filter names before querying file
        // types and avoid copying unrelated paths on POSIX.
#ifdef _WIN32
        const auto name = item.path().filename().string();
#else
        string_view path = item.path().native();
        auto name = path.substr(path.rfind('/') + 1);
#endif
        if (!name.ends_with("_test.goose")) continue;
        bool valid = ProjectTestName(name);
        if (valid && !selected.empty() && !selected.contains(name)) continue;
        if (!filesystem::is_regular_file(item.symlink_status())) continue;
        if (valid) names.emplace_back(name);
        else if (invalid.empty() || name < invalid) invalid = name;
    }
    // Keep the diagnostic stable across directory enumeration orders.
    if (!invalid.empty())
        throw CompileError { cat("test entry contains a literal backslash: ", ProjectTestDisplay(invalid)) };
    sort(names.begin(), names.end());
    return names;
}

inline void RequireProjectTests(const vector<string> &entries, const ProjectTestSelection &selected) {
    for (const auto &name : selected)
        if (!binary_search(entries.begin(), entries.end(), name))
            throw CompileError { cat("test entry not found: ", ProjectTestDisplay(cat("tests/", name))) };
}

inline vector<string> SelectProjectTests(const string &root, const ProjectTestSelection &selected) {
    auto entries = ProjectTestsIn(root, selected);
    RequireProjectTests(entries, selected);
    return entries;
}

// Serialize the handoff for a single test. The regular driver keeps the
// shared executable locked through execution. A debug build leaves this
// scope with its own immutable copy of all outputs.
struct NativeTestBuild {
    string dir;
    FileLock guard;

    static string Directory(const string &path) {
        auto dir = ProgramBuildDir(path);
        CreateCacheDirectory(dir);
        return dir;
    }
    NativeTestBuild(const string &path, ProcessDeadline deadline)
        : dir(Directory(path)), guard(cat(dir, "/test.lock"), "waiting for another native test", deadline) {}

    static string Program(const string &directory) {
#ifdef _WIN32
        return cat(directory, "/test-program.exe");
#else
        return cat(directory, "/test-program");
#endif
    }
};

inline bool TakeTestTimeout(const vector<string> &args, size_t &i, int &timeout_ms) {
    if (timeout_ms || ++i >= args.size()) return false;
    const auto &s = args[i];
    auto [end, error] = from_chars(s.data(), s.data() + s.size(), timeout_ms);
    return error == errc{} && end == s.data() + s.size() && timeout_ms > 0;
}

inline int RunProjectTests(const string &exe, const vector<string> &args) {
    string manifest, backend, vendored;
    vector<string> compiler_options;
    ProjectTestSelection selected;
    bool offline = false, list = false;
    int json = 0, timeout_ms = 0;
    for (size_t i = 0; i < args.size(); ++i) {
        const auto &arg = args[i];
        if (arg == "--project" && manifest.empty() && i + 1 < args.size() &&
            !args[i + 1].empty() && args[i + 1].front() != '-') manifest = args[++i];
        else if (arg == "--offline") offline = true;
        else if (TakeVendorOption(arg, vendored)) offline = true;
        else if (arg == "--list") list = true;
        else if (arg == "--json" && json != 2) json = 1;
        else if (arg == "--json=2" && json != 1) json = 2;
        else if (arg == "--timeout-ms") {
            if (!TakeTestTimeout(args, i, timeout_ms)) {
                fprintf(stderr, "bit test: --timeout-ms expects one integer in 1..2147483647\n");
                return 1;
            }
        }
        else if (arg == "--locked") continue;
        else if ((arg == "--native" || arg == "--jit") && (backend.empty() || backend == arg)) backend = arg;
        // Let the regular compiler apply debug defaults and repeated -O flags.
        else if (OptimizationFlagLevel(arg) >= 0 || arg == "--debug" || arg == "-g" ||
                 arg == "--debug-info" || arg == "--stats") compiler_options.push_back(arg);
        else if (!arg.starts_with("-")) {
            if (!AddProjectTest(arg, selected, "bit test")) return 1;
        } else {
            fprintf(stderr, "bit test: invalid or conflicting argument %s (see bit help test)\n", ProjectTestDisplay(arg).c_str());
            return 1;
        }
    }
    if (timeout_ms && (list || json == 1)) {
        fprintf(stderr, "bit test: --timeout-ms %s\n",
                list ? "cannot be used with --list" : "requires --json=2 for JSON reports");
        return 1;
    }
    try {
        manifest = ForwardSlashes(AbsolutePath(manifest.empty() ? "bit.project" : manifest));
        const auto root = DirOf(manifest);
        const auto lockfile = cat(root, "bit.lock");
        const auto manifest_before = ReadFileSnapshot(manifest);
        const auto lock_before = ReadFileSnapshot(lockfile);
        // Resolve a relative SUNBIT_HOME before workers change directory.
        PinDriverHome();
        // A vendored list or JIT run needs no package cache. Native tests
        // still share a build directory and its lock between workers.
        optional<string> cache;
        if (vendored.empty() || (!list && backend == "--native")) cache = SelectedCache().dir;
        auto check_snapshot = [&] {
            if (cache && ResolveCache().dir != *cache)
                throw CompileError { "cache directory changed during bit test: rerun the suite" };
            if (ReadFileSnapshot(manifest) != manifest_before || ReadFileSnapshot(lockfile) != lock_before)
                throw CompileError { "manifest or lock changed during bit test: rerun the suite" };
        };
        auto invoke = [&](const vector<string> &command,
                          ProcessDeadline deadline = ProcessDeadline::max()) -> optional<int> {
            check_snapshot();
            auto result = deadline == ProcessDeadline::max() ? RunProcess(command, root, false, stderr)
                                                             : RunProcessUntil(command, root, stderr, deadline);
            if (!result.started && !result.timed_out) fprintf(stderr, "%s\n", result.output.c_str());
            if (ferror(stderr)) throw CompileError { "cannot write test diagnostics to stderr" };
            // Stop at the worker that changed the inputs, before a later
            // worker can consume that change or restore the original bytes.
            check_snapshot();
            if (result.timed_out) return nullopt;
            return result.code;
        };
        vector<string> options { "--project", manifest, "--locked" };
        if (offline) options.push_back("--offline");
        if (!vendored.empty()) options.push_back("--vendored=" + VendorDirectory(manifest, vendored));
        options.insert(options.end(), compiler_options.begin(), compiler_options.end());
        vector<string> check { exe, "check" };
        check.insert(check.end(), options.begin(), options.end());
        if (invoke(check) != 0) return 1;
        auto project = ReadProject(manifest);
        ProjectResolution test_lock(project, ProjectResolution::TestLock);
        test_lock.Read();

        auto entries = SelectProjectTests(root, selected);
        if (list) {
            check_snapshot();
            if (json) WriteProjectTestJson(entries, json);
            else {
                for (const auto &name : entries) puts(ProjectTestDisplay(cat("tests/", name)).c_str());
                FlushProjectTestReport();
            }
            return 0;
        }
        size_t failed = 0;
        vector<optional<int>> codes;
        if (json) codes.reserve(entries.size());
        for (const auto &name : entries) {
            auto deadline = timeout_ms ? chrono::steady_clock::now() + chrono::milliseconds(timeout_ms)
                                       : ProcessDeadline::max();
            bool native = backend == "--native";
            vector<string> command { exe, native ? "--sunbit-test-native" : "--sunbit-test-jit", name };
            command.insert(command.end(), options.begin(), options.end());
            optional<int> code;
            if (native) {
                NativeTestBuild build(cat(root, "tests/", name), deadline);
                if (build.guard.acquired()) {
                    auto binary = build.Program(build.dir);
                    command.insert(command.end(), { "-o", binary });
                    code = invoke(command, deadline);
                    if (code == 0) code = invoke({ binary }, deadline);
                } else check_snapshot();
            } else code = invoke(command, deadline);
            if (code != 0) ++failed;
            if (json) codes.push_back(code);
            else {
                auto path = ProjectTestDisplay(cat("tests/", name));
                if (!code) printf("FAIL %s (timeout after %d ms)\n", path.c_str(), timeout_ms);
                else if (*code != 0) printf("FAIL %s (exit %d)\n", path.c_str(), *code);
                else printf("ok %s\n", path.c_str());
                FlushProjectTestReport();
            }
        }
        check_snapshot();
        if (json) WriteProjectTestJson(entries, json, &codes, timeout_ms);
        else {
            printf("%zu passed, %zu failed\n", entries.size() - failed, failed);
            FlushProjectTestReport();
        }
        return failed ? 1 : 0;
    } catch (const CompileError &e) {
        fprintf(stderr, "bit test: %s\n", e.msg.c_str());
    } catch (const filesystem::filesystem_error &e) {
        fprintf(stderr, "bit test: %s\n", e.what());
    }
    return 1;
}

}  // namespace goose

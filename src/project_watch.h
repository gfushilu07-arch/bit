// Project inputs are discovered by the compiler, including unsuccessful
// lookups. Never recursively scan a workspace or a dependency checkout.
#pragma once

namespace goose {

static atomic<bool> watch_interrupted { false };
static_assert(atomic<bool>::is_always_lock_free);
static bool InstallWatchInterrupt();
static long long WatchCpuMicros();

struct ProjectInputs {
    struct Snapshot {
        filesystem::file_type type;
        optional<string> bytes;
        bool follow = true;
        string resolved;
        bool operator==(const Snapshot &) const = default;
    };
    map<string, Snapshot> files;
    bool native = false;
    bool exact = false;  // A debug build also snapshots non-local files and negative lookups.
    ProjectTestSelection selected_tests;  // Command-line selection persists across checks.
    string tests_root;
    struct TestSnapshot {
        vector<string> entries;
        string error;
        bool operator==(const TestSnapshot &) const = default;
    } tests;

    // A different discovery error must refresh the diagnostic even when
    // neither scan could produce a list of test files.
    TestSnapshot ReadTests() const {
        try { return { ProjectTestsIn(tests_root, selected_tests), {} }; }
        catch (const CompileError &e) { return { {}, e.msg }; }
        catch (const filesystem::filesystem_error &e) { return { {}, e.what() }; }
    }

    const vector<string> &DiscoverTests(const string &root) {
        tests_root = root;
        // Snapshot partial discovery before diagnosing a missing entry so
        // restoring even one of several missing files triggers a new check.
        tests = ReadTests();
        if (!tests.error.empty()) throw CompileError { tests.error };
        RequireProjectTests(tests.entries, selected_tests);
        return tests.entries;
    }

    void Reset() {
        files.clear();
        tests_root.clear();
        tests = {};
    }

    static Snapshot Read(const string &path, bool follow, bool exact = false) {
        Snapshot result { filesystem::file_type::none, nullopt, follow, {} };
        result.type = ReadWatchFile(path, follow, result.bytes);
        if (exact && result.bytes) result.resolved = filesystem::canonical(path).generic_string();
        return result;
    }

    // Record before consumption, not after the check. Supply the same bytes
    // to the parser so an edit during analysis is visible on the next scan.
    const string *Track(const string &path, bool follow = true) {
        auto [it, fresh] = files.try_emplace(path);
        if (fresh) it->second = Read(path, follow, exact);
        const auto &file = it->second;
        // Never fall back to opening a named pipe or device on the check
        // thread. Keep it in the map so a regular replacement recovers.
        using Type = filesystem::file_type;
        if (file.type == Type::fifo || file.type == Type::character ||
            file.type == Type::block || file.type == Type::socket)
            throw CompileError { cat("expected a regular file: ", path) };
        return file.bytes ? &*file.bytes : nullptr;
    }

    const optional<string> &Capture(const string &path) {
        Track(path);
        return files.at(path).bytes;
    }

    const string *Lookup(const string &path) const {
        auto it = files.find(path);
        return it != files.end() && it->second.bytes ? &*it->second.bytes : nullptr;
    }

    bool Changed() {
        bool changed = false;
        if (!tests_root.empty()) {
            auto current = ReadTests();
            if (current != tests) {
                tests = std::move(current);
                changed = true;
            }
        }
        for (auto &[path, old] : files) {
            auto now = Read(path, old.follow, exact);
            if (now == old) continue;
            old = std::move(now);
            changed = true;
        }
        return changed;
    }
};

struct ProjectWatch {
    ProjectInputs inputs;
    long long scans = 0, scan_us = 0, idle_us = 0, idle_cpu_us = 0;
    using Clock = chrono::steady_clock;
    static long long Micros(Clock::duration elapsed) {
        return chrono::duration_cast<chrono::microseconds>(elapsed).count();
    }

    enum Mode { RunApp, Check, Test } mode = RunApp;

    void Diagnostic(const string &message) const {
        WatchMessage(cat(stderrcolor ? ColorDiagnostics(message) : message, "\n"));
    }

    bool Scan() {
        auto before = Clock::now();
        bool changed = inputs.Changed();
        ++scans;
        scan_us += Micros(Clock::now() - before);
        return changed;
    }

    bool WaitForSave(WatchProcess &worker, bool dirty) {
        auto start = Clock::now();
        auto cpu = WatchCpuMicros();
        optional<Clock::time_point> deadline;
        while (!watch_interrupted) {
            // A natural exit also tears down any remaining descendants.
            // Neither success nor failure starts another invocation.
            if (auto code = worker.Poll()) WatchMessage(cat("bit dev: exited ", *code, "\n"));
            auto changed = Scan();
            auto now = Clock::now();
            if (dirty || changed) deadline = now + chrono::milliseconds(20);
            dirty = false;
            if (deadline && now >= *deadline) break;
            auto next = now + chrono::milliseconds(25);
            this_thread::sleep_until(deadline ? min(next, *deadline) : next);
        }
        idle_cpu_us += WatchCpuMicros() - cpu;
        idle_us += Micros(Clock::now() - start);
        worker.Stop();
        return !watch_interrupted;
    }

    int Run(const string &driver, const string &manifest, const string &vendored,
            const vector<string> &arguments, const function<int()> &check) try {
        if (!InstallWatchInterrupt()) {
            fputs("bit dev: cannot install interrupt handler\n", stderr);
            return 1;
        }
        inputs.native = mode != Check;
        const auto root = DirOf(manifest);
        vector<string> command { driver, mode == Test ? "test" : "run", "--project", manifest, "--locked", "--offline" };
        if (!vendored.empty()) command.push_back("--vendored=" + vendored);
        for (const auto &name : inputs.selected_tests) command.push_back("tests/" + name);
        if (!arguments.empty()) {
            command.push_back("--");
            command.insert(command.end(), arguments.begin(), arguments.end());
        }
        if (mode != Check) {
            PinDriverHome();
            if (auto stdlib = getenv("GOOSE_STDLIB"); stdlib && *stdlib)
                SetEnvVar("GOOSE_STDLIB", AbsolutePath(stdlib));
        }
        WatchProcess worker;
        auto start = Clock::now();
        auto cpu = WatchCpuMicros();
        bool dirty;
        do {
            WatchMessage("bit dev: checking\n", mode == Check ? stdout : stderr);
            inputs.Reset();
            // Each run/test worker reads the current cache setting too.
            selected_cache.reset();
            int code = 1;
            dirty = false;
            try {
                inputs.Track(manifest);
                inputs.Track(ProjectEditJournal(manifest));
                inputs.Track(root + "bit.lock");
                if (!vendored.empty()) {
                    auto dir = VendorDirectory(manifest, vendored);
                    // The export verifier rejects links even if their target
                    // contains exactly the expected bytes.
                    inputs.Track(dir, false);
                    inputs.Track(dir + "/FORMAT", false);
                    inputs.Track(dir + "/src", false);
                    inputs.Track(dir + "/objects", false);
                }
                code = check();
                if (mode != Check && !code && !watch_interrupted) {
                    // Do not start a generation already superseded during the
                    // check. Another edit during launch is caught by WaitForSave.
                    dirty = Scan();
                    if (!dirty && !watch_interrupted) {
                        WatchMessage(mode == Test ? "bit dev: testing\n" : "bit dev: running\n");
                        worker.Start(command, root);
                    }
                }
            } catch (const Cancelled &) {
                break;
            } catch (const CompileError &e) {
                Diagnostic(e.msg);
                code = 1;
            } catch (const filesystem::filesystem_error &e) {
                Diagnostic(e.what());
                code = 1;
            }
            if (mode == Check) WatchMessage(code ? "bit dev: failed\n" : "bit dev: ok\n", stdout);
            else if (code) WatchMessage("bit dev: failed\n");
        } while (WaitForSave(worker, dirty));
        WatchMessage(cat("bit dev: scans=", scans, " scan_us=", scan_us, " cpu_us=", WatchCpuMicros() - cpu,
                         " elapsed_ms=", Micros(Clock::now() - start) / 1000, " idle_us=", idle_us,
                         " idle_cpu_us=", idle_cpu_us, "\n"));
        return 0;
    } catch (const CompileError &e) {
        Diagnostic(e.msg);
        return 1;
    } catch (const filesystem::filesystem_error &e) {
        Diagnostic(e.what());
        return 1;
    }
};

}  // namespace goose

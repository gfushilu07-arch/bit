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
        bool operator==(const Snapshot &) const = default;
    };
    map<string, Snapshot> files;

    static Snapshot Read(const string &path) {
        error_code ec;
        auto type = filesystem::status(filesystem::path(u8string(path.begin(), path.end())), ec).type();
        if (type == filesystem::file_type::regular) {
            try {
                auto bytes = ReadFileSnapshot(path);
                // LoadFile's minimum allocation is 64 KiB even for a tiny module.
                if (bytes) bytes->shrink_to_fit();
                return { type, std::move(bytes) };
            }
            catch (const CompileError &) {} // Let the ordinary reader diagnose an inaccessible input.
        }
        return { type, nullopt };
    }

    // Record before consumption, not after the check. Supply the same bytes
    // to the parser so an edit during analysis is visible on the next scan.
    const string *Track(const string &path) {
        auto [it, fresh] = files.try_emplace(path);
        if (fresh) it->second = Read(path);
        const auto &file = it->second;
        // Never fall back to opening a named pipe or device on the check
        // thread. Keep it in the map so a regular replacement recovers.
        using Type = filesystem::file_type;
        if (file.type == Type::fifo || file.type == Type::character ||
            file.type == Type::block || file.type == Type::socket)
            throw CompileError { cat("expected a regular file: ", path) };
        return file.bytes ? &*file.bytes : nullptr;
    }

    const string *Lookup(const string &path) const {
        auto it = files.find(path);
        return it != files.end() && it->second.bytes ? &*it->second.bytes : nullptr;
    }

    bool Changed() {
        bool changed = false;
        for (auto &[path, old] : files) {
            auto now = Read(path);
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

    bool WaitForSave() {
        auto start = Clock::now();
        auto cpu = WatchCpuMicros();
        optional<Clock::time_point> deadline;
        while (!watch_interrupted) {
            auto before = Clock::now();
            auto changed = inputs.Changed();
            auto now = Clock::now();
            ++scans;
            scan_us += Micros(now - before);
            if (changed) deadline = now + chrono::milliseconds(20);
            if (deadline && now >= *deadline) break;
            auto next = now + chrono::milliseconds(25);
            this_thread::sleep_until(deadline ? min(next, *deadline) : next);
        }
        idle_cpu_us += WatchCpuMicros() - cpu;
        idle_us += Micros(Clock::now() - start);
        return !watch_interrupted;
    }

    int Run(const string &manifest, const string &vendored, const function<int()> &check) {
        if (!InstallWatchInterrupt()) {
            fputs("bit dev: cannot install interrupt handler\n", stderr);
            return 1;
        }
        auto start = Clock::now();
        auto cpu = WatchCpuMicros();
        do {
            puts("bit dev: checking");
            fflush(stdout);
            inputs.files.clear();
            int code = 1;
            try {
                inputs.Track(manifest);
                inputs.Track(ProjectEditJournal(manifest));
                inputs.Track(DirOf(manifest) + "bit.lock");
                if (!vendored.empty()) {
                    auto dir = VendorDirectory(manifest, vendored);
                    inputs.Track(dir + "/FORMAT");
                    inputs.Track(dir + "/src");
                    inputs.Track(dir + "/objects");
                }
                code = check();
            } catch (const CompileError &e) {
                PrintDiagnosticText(e.msg);
            } catch (const filesystem::filesystem_error &e) {
                PrintDiagnosticText(e.what());
            }
            fflush(stderr);
            puts(code ? "bit dev: failed" : "bit dev: ok");
            fflush(stdout);
        } while (WaitForSave());
        fprintf(stderr, "bit dev: scans=%lld scan_us=%lld cpu_us=%lld elapsed_ms=%lld idle_us=%lld idle_cpu_us=%lld\n",
                scans, scan_us, WatchCpuMicros() - cpu, Micros(Clock::now() - start) / 1000, idle_us, idle_cpu_us);
        return 0;
    }
};

}  // namespace goose

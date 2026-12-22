// One project test, one native build, one local debugger. The adapter
// owns the run until it has finished cleanup. A failed run is never retried.
#pragma once
#include "debug_artifacts.h"
#include "debug_dap.h"
#include "debug_mi.h"

namespace goose {

enum class DebugBackend { Unavailable, Dap, Mi };

inline DebugBackend HostDebugger() {
#if defined(__APPLE__)
    return DebugBackend::Dap;
#elif defined(__linux__)
    return DebugBackend::Mi;
#else
    return DebugBackend::Unavailable;
#endif
}

// Preserve a private report stream before discarding driver diagnostics.
// The test-only handoff must keep its ordinary stdin/stdout checkpoint pipe.
static FILE *OpenDebugOutput();

// Only after the debugger, compiler and artifact cleanup have finished.
// A client may keep its pipe open but stop reading either stream. Do not
// change the caller's shared descriptor flags or flush a blocked stream
// a second time during process exit.
inline int FinishDebugReport(DebugReport report, FILE *output = stdout) {
    try {
        auto result = async(launch::async, [&] { return WriteDebugReport(std::move(report), output); });
        if (result.wait_for(chrono::seconds(1)) != future_status::ready) _Exit(1);
        return result.get();
    } catch (const system_error &) {
        return 1;
    }
}

inline int RunProjectDebug(const vector<string> &args, const function<int(DebugArtifacts &)> &build,
                           DebugBackend backend, void (*probe)(const DebugArtifacts &) = nullptr) {
    SetBinaryStdio();
    // Also ignore SIGPIPE for reports rejected before a build starts.
    bool interrupts = InstallWatchInterrupt();
    DebugReport report;
    if (!ParseDebugRequest(args, report)) return FinishDebugReport(std::move(report));
    unique_ptr<FILE, decltype(&fclose)> stream(nullptr, fclose);
    if (!probe && HostDebugger() != DebugBackend::Unavailable) {
        stream.reset(OpenDebugOutput());
        if (!stream) {
            report.outcome = "protocol_error";
            return FinishDebugReport(std::move(report));
        }
    }
    auto output = stream ? stream.get() : stdout;
    DebugArtifacts artifacts(report);
    report.outcome = "build_failed";
    bool cleanup_unknown = false, session_started = false;
    try {
        if (!interrupts) throw DebugArtifacts::Failure { "cancelled" };
        ProcessBudget budget(artifacts.deadline, watch_interrupted);
        vector<string> debugger;
        if (!probe) {
            if (backend == DebugBackend::Dap) {
                report.adapter = "lldb-dap";
                debugger = AppleDapCommand();
            } else if (backend == DebugBackend::Mi) {
                report.adapter = "gdb-mi2";
                debugger = GdbMiCommand();
            }
            if (debugger.empty()) throw DebugArtifacts::Failure { "unsupported_backend" };
        }
        auto code = build(artifacts);
        artifacts.CheckTime();
        if (code || !artifacts.published) throw DebugArtifacts::Failure { "build_failed" };
        if (!probe) {
            DebugTarget target { report, artifacts.functions, artifacts.program, artifacts.source,
                                 DirOf(artifacts.project), artifacts.directory, {}, artifacts.deadline,
                                 watch_interrupted, [&] { artifacts.Verify(); } };
            for (auto &file : artifacts.sources)
                if (!file.name.empty()) target.sources.emplace(file.path, file.name);
            session_started = true;
            if (backend == DebugBackend::Dap) RunDebugDap(debugger, target);
            else RunDebugMi(debugger, target);
        } else {
            probe(artifacts);
            return artifacts.Cleanup() ? 0 : 1;
        }
    } catch (const ProcessBudget::Expired &expired) {
        report.outcome = expired.cancelled ? "cancelled" : "timeout";
        cleanup_unknown = expired.unconfirmed;
    } catch (const ProcessBudget::CleanupFailed &) {
        cleanup_unknown = true;
    } catch (const Cancelled &) {
        report.outcome = "cancelled";
    } catch (const DebugArtifacts::Failure &failure) {
        report.outcome = failure.outcome;
    } catch (const CompileError &) {
        report.outcome = "build_failed";
    } catch (const filesystem::filesystem_error &) {
        report.outcome = "build_failed";
    }
    if (session_started) {
        cleanup_unknown |= report.cleanup == "unconfirmed";
        try { artifacts.VerifyGeneration(); }
        catch (const DebugArtifacts::Failure &) { report.outcome = "stale_source"; }
    }
    artifacts.Cleanup();
    if (cleanup_unknown) report.cleanup = "unconfirmed";
    report.elapsed_ms = chrono::duration_cast<chrono::milliseconds>(chrono::steady_clock::now() - artifacts.start).count();
    return FinishDebugReport(std::move(report), output);
}

}  // namespace goose

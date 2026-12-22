// Internal integration-test entries. The artifact probe uses checkpoints
// without execution. Only the native adapter probes launch tests.
#pragma once

namespace goose {

static int ArtifactProbeByte(const DebugArtifacts &artifacts);

enum class DebugProbe { Artifacts, Dap, Mi };

inline int ProbeDebugArtifacts(const vector<string> &args, const function<int(DebugArtifacts &)> &build,
                               DebugProbe backend) {
    SetBinaryStdio();
    DebugReport report;
    if (!ParseDebugRequest(args, report)) return WriteDebugReport(report);
    DebugArtifacts artifacts(report);
    auto send = [&](const char *stage, bool ready = false) {
        JsonOut out;
        out.BeginObject();
        out.Member("stage", stage);
        out.Member("id", artifacts.id);
        if (ready) {
            out.Member("directory", artifacts.directory);
            out.Member("source", artifacts.source);
        }
        out.EndObject();
        if (puts(out.s.c_str()) == EOF || fflush(stdout)) throw DebugArtifacts::Failure { "protocol_error" };
    };
    report.outcome = "build_failed";
    bool cleanup_unknown = false, session_started = false;
    try {
        if (!InstallWatchInterrupt()) throw DebugArtifacts::Failure { "cancelled" };
        ProcessBudget budget(artifacts.deadline, watch_interrupted);
        vector<string> debugger;
        if (backend != DebugProbe::Artifacts) {
            report.adapter = backend == DebugProbe::Dap ? "lldb-dap" : "gdb-mi2";
            debugger = backend == DebugProbe::Dap ? AppleDapCommand() : GdbMiCommand();
            if (debugger.empty()) throw DebugArtifacts::Failure { "unsupported_backend" };
        }
        auto code = build(artifacts);
        artifacts.CheckTime();
        if (code || !artifacts.published) throw DebugArtifacts::Failure { "build_failed" };
        if (backend != DebugProbe::Artifacts) {
            DebugTarget target { report, artifacts.functions, artifacts.program, artifacts.source,
                               DirOf(artifacts.project), artifacts.directory, {}, artifacts.deadline,
                               watch_interrupted, [&] { artifacts.Verify(); } };
            for (auto &file : artifacts.sources)
                if (!file.name.empty()) target.sources.emplace(file.path, file.name);
            session_started = true;
            if (backend == DebugProbe::Dap) RunDebugDap(debugger, target);
            else RunDebugMi(debugger, target);
        } else {
            send("ready", true);
            for (auto stage : { "launch", "stop", "report" }) {
                for (auto expected : cat(stage, "\n")) {
                    auto byte = ArtifactProbeByte(artifacts);
                    if (byte == EOF) throw DebugArtifacts::Failure { "cancelled" };
                    if (byte != expected) throw DebugArtifacts::Failure { "protocol_error" };
                }
                artifacts.Verify();
                send(stage);
            }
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
    } catch (const CompileError &e) {
        fprintf(stderr, "%s\n", e.msg.c_str());
    } catch (const filesystem::filesystem_error &e) {
        fprintf(stderr, "%s\n", e.what());
    }
    if (session_started) {
        cleanup_unknown |= report.cleanup == "unconfirmed";
        try { artifacts.VerifyGeneration(); }
        catch (const DebugArtifacts::Failure &) { report.outcome = "stale_source"; }
    }
    artifacts.Cleanup();
    if (cleanup_unknown) report.cleanup = "unconfirmed";
    report.elapsed_ms = chrono::duration_cast<chrono::milliseconds>(chrono::steady_clock::now() - artifacts.start).count();
    return WriteDebugReport(report);
}

}  // namespace goose

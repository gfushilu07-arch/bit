// Internal integration-test entry. Checkpoints simulate a future consumer
// without launching a test or offering a debugger command on the user CLI.
#pragma once

namespace goose {

static int ArtifactProbeByte(const DebugArtifacts &artifacts);

inline int ProbeDebugArtifacts(const vector<string> &args, const function<int(DebugArtifacts &)> &build) {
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
    bool cleanup_unknown = false;
    try {
        if (!InstallWatchInterrupt()) throw DebugArtifacts::Failure { "cancelled" };
        ProcessBudget budget(artifacts.deadline, watch_interrupted);
        auto code = build(artifacts);
        artifacts.CheckTime();
        if (code || !artifacts.published) throw DebugArtifacts::Failure { "build_failed" };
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
    artifacts.Cleanup();
    if (cleanup_unknown) report.cleanup = "unconfirmed";
    report.elapsed_ms = chrono::duration_cast<chrono::milliseconds>(chrono::steady_clock::now() - artifacts.start).count();
    return WriteDebugReport(report);
}

}  // namespace goose

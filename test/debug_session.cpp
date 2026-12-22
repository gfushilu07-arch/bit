// Link the real process layer without exposing a backend command on the CLI.
#include "../src/includes.h"
#include "../src/process.h"
#include <fstream>

using namespace goose;
using namespace std::chrono_literals;
using Clock = chrono::steady_clock;

static auto Millis(Clock::time_point start) {
    return chrono::duration_cast<chrono::milliseconds>(Clock::now() - start).count();
}

// GOOSE_CC points at this executable for the build-deadline check.
static int SlowCompiler(int argc, char **argv, const char *dir) {
    if (argc == 2 && string_view(argv[1]) == "--version") {
        puts("clang version 19.0.0");
        return 0;
    }
    filesystem::path root(dir);
    ofstream(root / "started").close();
    for (int i = 0; i < 300; ++i) {
        if (filesystem::exists(root / "release")) {
            ofstream(root / "survived").close();
            break;
        }
        this_thread::sleep_for(20ms);
    }
    return 1;
}

static int Exercise(string python, string script, string mode, int budget) {
    atomic<bool> cancel { false };
    auto start = Clock::now();
    bool lines = mode.starts_with("line");
    DebugSession s(start + chrono::milliseconds(budget), cancel, lines);
    string result = "ok";
    constexpr size_t limit = 1024 * 1024;
    try {
        if (mode == "expired") this_thread::sleep_for(100ms);
        s.Start({ mode == "missing" ? python + ".missing" : python, "-B", script, "backend", mode });
        if (mode == "cancel" || mode == "flood" || mode == "roundtrip" || mode == "lines")
            s.StartProgram({ python, "-B", script, "program", mode });
        if (mode == "backlog" || mode == "limit") {
            // The reader must consume the entire burst while we are busy.
            while (!filesystem::exists("sent") && Millis(start) < budget) this_thread::sleep_for(5ms);
            this_thread::sleep_for(50ms);
            for (int i = 0; i < 4; ++i)
                if (s.Receive() != string(limit, 'x')) return 3;
        } else if (mode == "oversend" || mode == "blocked" || mode == "cleanup-partial") {
            s.Send(string(limit + (mode == "oversend"), 'x'));
        } else {
            if (s.Receive() != "ready") return 4;
            if (mode.starts_with("cleanup-")) {
                if (mode == "cleanup-cancel") cancel = true;
                if (mode != "cleanup-success") s.Receive();
            } else if (mode == "invalid-utf8" || mode == "raw-nul") {
                s.Receive();
            } else if (mode == "invalid-send") {
                s.Send("\xFF");
            } else if (mode == "unicode") {
                if (s.Receive() != "\xe8\xb0\x83\xe8\xaf\x95") return 10;
            } else if (mode.starts_with("closed-")) {
                while (!filesystem::exists("sent") && Millis(start) < budget) this_thread::sleep_for(5ms);
                this_thread::sleep_for(100ms);
                if (mode == "closed-send") s.Send("ack");
                else if (mode == "closed-launch") s.StartProgram({python, "-B", script, "program", mode});
                else if (s.Receive() != "last") return 9;
            } else if (mode == "trailing") {
                s.Send("ack");
                while (!filesystem::exists("sent") && Millis(start) < budget) this_thread::sleep_for(5ms);
                this_thread::sleep_for(100ms);
            } else if (mode == "roundtrip" || mode == "lines") {
                string payload(limit, 'x');
                s.Send(payload);
                if (s.Receive() != payload || s.Receive() != "done") return 5;
            } else if (mode == "cancel") {
                jthread interrupt([&] { this_thread::sleep_for(75ms); cancel.store(true); });
                s.Receive();
            } else if (mode == "continue" || mode == "flood") {
                s.Send("continue");
                s.Receive();
            }
        }
    } catch (const DebugSession::Failure &failure) {
        result = failure.outcome;
    }
    auto stop = Clock::now();
    if (mode.starts_with("cleanup-")) {
        try {
            s.BeginCleanup();
            try { s.Send("other"); return 11; }
            catch (const DebugSession::Failure &e) { if (e.outcome != "protocol_error") return 12; }
            s.SendDisconnect(13);
            try { s.SendDisconnect(14); return 13; }
            catch (const DebugSession::Failure &e) { if (e.outcome != "protocol_error") return 14; }
            if (s.Receive() != "disconnected") return 15;
            if (mode == "cleanup-stall" || mode == "cleanup-partial") return 16;
        } catch (const DebugSession::Failure &e) {
            if (mode == "cleanup-stall") {
                if (e.outcome != "timeout" || Millis(stop) < 1699) return 17;
            } else if (mode != "cleanup-partial" || !s.ProtocolError() || e.outcome != "protocol_error") {
                return 18;
            }
        }
    }
    bool cleaned = s.Finish();
    if (s.Finish() != cleaned) return 6;
    if (result == "ok" && s.ProtocolError()) result = "protocol_error";
    printf("{\"result\":\"%s\",\"cleanup\":\"%s\",\"ms\":%lld,\"cleanup_ms\":%lld,"
           "\"program\":%llu,\"log\":%llu}\n", result.c_str(), cleaned ? "confirmed" : "unconfirmed",
           (long long)Millis(start), (long long)Millis(stop),
           (unsigned long long)s.ProgramBytes(), (unsigned long long)s.LogBytes());
    fflush(stdout);
    return cleaned && result == "ok" ? 0 : 1;
}

int main(int argc, char **argv) {
    if (auto dir = getenv("SUNBIT_FIXTURE_CC")) return SlowCompiler(argc, argv, dir);
    if (argc != 5) return 2;
    if (string_view(argv[3]) != "repeat") return Exercise(argv[1], argv[2], argv[3], atoi(argv[4]));
    for (int i = 0; i < 8; ++i) {
        if (Exercise(argv[1], argv[2], "ready", 5000) || Exercise(argv[1], argv[2], "bad", 5000) != 1)
            return 7;
        if ((i == 0 || i == 7) && getchar() == EOF) return 8;
    }
}

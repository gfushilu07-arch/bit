// Internal fixture only. Feed option bytes through stdin so even a Windows
// console with a legacy code page can exercise the UTF-8 wire contract.
#include "../src/includes.h"
#include "../src/utils.h"
#include "../src/lexer.h"
#include "../src/json.h"
#include "../src/debug_report.h"
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#else
#include <signal.h>
#endif

using namespace goose;

int main(int argc, char **argv) {
    if (argc != 3) return 3;
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);
#else
    signal(SIGPIPE, SIG_IGN);
#endif
    string input;
    for (int c; (c = getchar()) != EOF;) input += char(c);
    auto list = ParseJson(input);
    vector<string> args;
    for (auto &v : list.arr) args.push_back(v.str);
    string mode = argv[1];
    if (mode == "bad-path") args[2] += char(0xff);

    DebugReport r;
    if (mode == "pad" || mode == "direct-pad") {
        // Vary a request path by exact byte counts without changing the
        // identity of either observed function.
        int n = atoi(argv[2]);
        string prefix;
        for (; n >= 3; n -= 3) prefix += "算";
        prefix.append(n, 'a');
        args.at(2).insert(6, prefix);
    }
    if (!ParseDebugRequest(args, r)) return WriteDebugReport(r);
    const auto &q = *r.request;
    if (!q.locked || !q.offline || q.flags != vector<string>{"-g", "-O0"}) return 3;
    r.elapsed_ms = 820;
    r.cleanup = "confirmed";
    r.outcome = mode;
    if (mode == "unsupported_backend" || mode == "cancelled" || mode == "unsupported_dirty") {
        if (mode == "unsupported_dirty") r.outcome = "unsupported_backend";
        r.cleanup = mode == "unsupported_dirty" ? "unconfirmed" : "not_needed";
        return WriteDebugReport(r);
    }
    if (mode == "build_failed") return WriteDebugReport(r);

    r.build_id = "demo-1";
    r.adapter = "lldb-dap";
    if (mode == "launch_failed") return WriteDebugReport(r);
    r.resolved = q.location;
    int nextline = q.location.line == INT32_MAX ? 1 : q.location.line + 1;
    if (mode == "breakpoint_unresolved") {
        r.resolved->line = nextline;
        r.program = {"terminated"};
        return WriteDebugReport(r);
    }
    r.program = {"exited", 124};
    if (mode == "not_hit") return WriteDebugReport(r);

    r.outcome = "observed";
    r.program = {"exited", mode == "exit124" ? 124 : 1};
    for (int i = 0; i <= q.next; i++) {
        DebugStop stop;
        stop.thread = "t1";
        stop.reason = i ? "step" : "breakpoint";
        stop.frames.push_back({"area", q.location.path, i ? nextline : q.location.line});
        if (mode == "deep")
            for (int j = 0; j < 9; ++j) stop.frames.push_back({cat("caller", j), q.test, j + 1});
        for (size_t j = 0; j < q.watch.size(); ++j) {
            DebugVariable v {q.watch[j], cat("v", j + 1), "i64", "known", "", j == 0 ? "6" : "7"};
            if (j == 2) {
                if (!i) v.state = "unknown", v.reason = "declaration_line", v.value.reset();
                else v.value = "48";
            }
            stop.variables.push_back(v);
        }
        r.stops.push_back(stop);
    }
    if (r.stops.size() == 2 && q.watch.size() >= 3)
        r.changes.push_back({"v3", "first_readable"});

    if (mode == "direct-pad") return DebugExitCode(r);
    if (mode == "cross" || mode == "reuse") {
        r.changes.clear();
        r.stops[1].frames[0].function = "other";
        if (mode == "cross")
            for (auto &v : r.stops[1].variables) v.binding += "_other";
    } else if (mode == "scalars") {
        r.adapter = "gdb-mi2";
        r.changes = {{"v1", "changed"}};
        for (int i = 0; i < 2; i++) {
            r.stops[i].variables = {
                {"w", "v1", "bool", "known", "", i ? "true" : "false"},
                {"h", "v2", "u64", "known", "", "18446744073709551615"},
                {"a", "v3", "i64", "known", "", "-9223372036854775808"},
                {"b", "v4", "i8", "redacted", "policy", {}},
                {"c", "", "", "out_of_scope", "out_of_scope", {}},
                {"d", "v6", "u8", "optimized_out", "optimized_out", {}},
                {"e", "", "", "unknown", "ambiguous_binding", {}},
            };
        }
    } else if (mode == "ambiguous") {
        r.stops[0].variables[2].reason = "ambiguous_binding";
    } else if (mode == "policy-change") {
        r.stops[0].variables[2] = {"a", "v3", "i64", "redacted", "policy", {}};
    } else if (mode == "skipped-init") {
        r.stops[1].frames.front().line++;
    } else if (mode == "recursive-change") {
        for (auto &stop : r.stops) stop.frames.push_back({"area", q.location.path, 7});
    } else if (mode == "wrong-caller") {
        r.stops[0].frames.push_back({"main", q.test, 6});
        r.stops[1].frames.push_back({"other", q.test, 6});
    } else if (mode == "host-path") {
        for (auto &s : r.stops) s.frames[0].function = "/tmp/area";
    } else if (mode == "direct") {
        r.stops[1].thread = "t2";
        return DebugExitCode(r);
    } else if (mode == "interrupted" || mode == "signal") {
        r.outcome = "interrupted";
        r.stops.pop_back();
        r.changes.clear();
        r.interruption = mode == "signal" ? "signal" : "early_exit";
        r.program = mode == "signal" ? DebugProgram{"signaled", 11} : DebugProgram{"exited", 0};
    } else if (mode == "timeout") {
        r.outcome = mode;
        r.program = {"terminated"};
    } else if (mode == "terminated_only") {
        r.outcome = "protocol_error";
        r.program = {"unknown"};
        r.cleanup = "unconfirmed";
    } else if (mode == "dirty") r.cleanup = "unconfirmed";
    else if (mode == "stale_source") r.outcome = mode;
    else if (mode == "false-value") r.stops[0].variables[2].value = "0";
    else if (mode == "wrong-line") r.stops[0].frames[0].line = nextline;
    else if (mode == "same-line") r.stops[1].frames[0].line = q.location.line;
    else if (mode == "wrong-stop") r.stops[1].reason = "breakpoint";
    else if (mode == "lost-binding") r.changes[0].binding = "missing";
    else if (mode == "stolen-thread") r.stops[1].thread = "t2";
    else if (mode == "bad-range") r.stops[0].variables[0].value = "9223372036854775808";
    else if (mode == "wrong-state") r.program = {"terminated", 1};
    else if (mode == "wrong-name") r.stops[0].variables[0].name = "hidden";
    else if (mode == "wrong-count") r.stops[0].variables.pop_back();
    else if (mode == "unknown-exit") r.program = {"unknown"};
    else if (mode == "bad-text") r.stops[0].frames[0].function += char(0xff);
    return WriteDebugReport(r);
}

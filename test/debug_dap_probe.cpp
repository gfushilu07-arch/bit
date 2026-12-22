// Test-only adapter entry. No user-selected backend is exposed by the driver.
#include "../src/includes.h"
#include "../src/utils.h"
#include "../src/lexer.h"
#include "../src/json.h"
#include "../src/process.h"
#ifdef SUNBIT_MI_PROBE
#include "../src/debug_mi.h"
#else
#include "../src/debug_dap.h"
#endif
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#endif

using namespace goose;

int main(int argc, char **argv) {
    if (argc != 4) return 3;
#ifdef _WIN32
    _setmode(_fileno(stdout), _O_BINARY);
#endif
    DebugReport r;
    auto &q = r.request.emplace();
    q.test = "tests/area_test.goose";
    q.location = {q.test, 2};
    q.watch = {"w", "h", "a"};
    q.next = 1;
    q.timeout_ms = 5000;
    r.build_id = "replay";
#ifdef SUNBIT_MI_PROBE
    r.adapter = "gdb-mi2";
    auto run = RunDebugMi;
    auto project = "/调试 工程";
#else
    r.adapter = "lldb-dap";
    auto run = RunDebugDap;
    auto project = "";
#endif
    const vector<DebugFunctionInfo> functions {
        {"area_g", "area", q.test, 1, 4, {
            {"w", "w_g", "i64", 1, 9, 4, 1, 10, 1, true, true},
            {"h", "h_g", "i64", 1, 17, 4, 1, 18, 2, true, true},
            {"a", "a_g", "i64", 2, 5, 4, 2, 24, 3, false, true}
        }},
        {"main_g", "main", q.test, 5, 8, {}}
    };
    auto cwd = filesystem::current_path().generic_string();
    auto source = cwd + project + "/" + q.test;
    auto start = chrono::steady_clock::now();
    atomic<bool> cancel{false};
    jthread interrupt;
    if (string_view(argv[3]) == "cancel") {
        interrupt = jthread([&](stop_token stop) {
            while (!stop.stop_requested()) {
                if (filesystem::exists("cancel.ready")) {
                    cancel = true;
                    break;
                }
                this_thread::sleep_for(chrono::milliseconds(5));
            }
        });
    }
    DebugTarget target {r, functions, cwd + "/test-program", source, cwd + project, cwd, {{source, q.test}},
                      start + chrono::milliseconds(q.timeout_ms), cancel, [] {}};
    run({argv[1], argv[2], argv[3]}, target);
    r.elapsed_ms = chrono::duration_cast<chrono::milliseconds>(chrono::steady_clock::now() - start).count();
    return WriteDebugReport(r);
}

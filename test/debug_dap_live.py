"""Real Apple LLDB DAP checks. The driver selects the installed backend."""
import os
import signal
import subprocess
import sys
import time

from debug_artifacts import ENTRY, require, setup
from debug_validate import validate_report
from debug_values import AREA, variables


LOOP = r'''import os;
import calc;
import other.calc;
fn main() {
    assert(append_file("runs", "x"));
    var input: u8[>..] = [];
    assert(read_line_status(input) == 0);
    write_stdout("Content-Length: 4\r\n\r\nLEAK");
    write_stderr("LEAK");
    for i in 0..3 {
        assert(other::area(7, 6 + i) == calc::area(6 + i, 7));
        assert(append_file("runs", "."));
    }
}
'''

BYTES = """fn sample(negative: i8, positive: u8, hi: u8, t: bool, f: bool, newline: u8, zero: u8, escape: u8) {
    let value = positive + 1;
    print(value, negative, hi, t, f, newline, zero, escape);
}
fn main() {
    sample(-5, 65, 255, true, false, 10, 0, 27);
}
"""

SIGNAL = '''extern fn send_signal(sig: i32) -> i32 = "raise";
fn area(w: i64, h: i64) -> i64 {
    let a = send_signal(6);
    return w * h + a;
}
fn main() { print(area(6, 7)); }
'''

FORK = '''import os;
extern fn own_pid() -> i32 = "getpid";
extern fn group() -> i32 = "getpgrp";
extern fn duplicate() -> i32 = "fork";
fn main() {
    let parent = own_pid();
    assert(group() == parent);
    let child = duplicate();
    assert(child >= 0);
    if child == 0 {
        assert(group() == parent);
        var pid: u8[>..] = [];
        format_int(pid, own_pid());
        assert(write_file_atomic("pid", pid));
        sleep_ms(DELAY);
        assert(write_file_atomic("later", pid));
        exit(0);
    }
    for i in 0..200 {
        if file_exists("pid") { break; }
        sleep_ms(10);
    }
    assert(file_exists("pid"));
}
'''


MISSED = '''import os;
fn main() {
    assert(append_file("runs", "x"));
    if file_exists("absent") {
        print("never");
    }
    exit(124);
}
'''

WAIT = '''import os;
extern fn own_pid() -> i32 = "getpid";
fn main() {
    assert(append_file("runs", "x"));
    var pid: u8[>..] = [];
    format_int(pid, own_pid());
    assert(write_file_atomic("pid", pid));
    sleep_ms(60000);
}
'''


def debugger_skip_reason():
    xcrun = "/usr/bin/xcrun"
    if sys.platform != "darwin" or not os.path.isfile(xcrun):
        return "macOS with xcrun required"
    lookup = subprocess.run([xcrun, "--find", "lldb-dap"], capture_output=True, timeout=15)
    path = lookup.stdout.removesuffix(b"\n")
    if lookup.returncode or not os.path.isabs(path) or not os.access(path, os.X_OK):
        return "xcrun lldb-dap unavailable"
    version = subprocess.run([path, "--version"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
    if version.returncode or b"LLVM version 21." not in version.stdout or b"liblldb: lldb-" not in version.stdout:
        return "unsupported lldb-dap version, expected Apple LLVM 21.x"
    return None


def check_unavailable(bit, work):
    # Force the system lookup to fail on macOS. Other platforms must
    # reject this private adapter without even discovering a project.
    args = [bit, "--sunbit-debug-dap", "--json=1", "--test", ENTRY,
            "--break", f"{ENTRY}:2", "--watch", "w,h,a"]
    env = dict(os.environ, DEVELOPER_DIR=str(work / "missing-tools"))
    p = subprocess.run(args, cwd=work, env=env, capture_output=True, timeout=15)
    r = validate_report(p.stdout, p.returncode)
    require(r["outcome"] == "unsupported_backend" and r["cleanup"] == "not_needed"
            and r["program"] == {"state": "not_started"} and "build" not in r, r)
    print("Unavailable LLDB DAP rejected before build or launch", flush=True)


def check_live(bit, work, required):
    reason = debugger_skip_reason()
    if reason:
        require(not required, reason)
        print(f"Skipped live Apple LLDB DAP checks ({reason})")
        return

    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
    env.update(SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="")
    app, _, _ = setup(bit, work, env)
    init_marker = app / "init-ran"
    (app / ".lldbinit").write_text(f"script open({str(init_marker)!r}, 'w').close()\n")
    runs, pid = app / "runs", app / "pid"
    longest_ms = 0

    def run(source, line, outcome, *, path=ENTRY, step=0, watch="w,h,a", budget=30000, interrupt=False,
            edit_before_interrupt=False, cleanup="confirmed"):
        nonlocal longest_ms
        (app / ENTRY).write_text(source, encoding="utf-8")
        runs.unlink(missing_ok=True)
        pid.unlink(missing_ok=True)
        command = [bit, "--sunbit-debug-dap", "--json=1", "--test", ENTRY, "--break", f"{path}:{line}",
                   "--watch", watch, "--next", str(step), "--timeout-ms", str(budget)]
        start = time.monotonic()
        with subprocess.Popen(command, cwd=app, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as p:
            try:
                if interrupt:
                    while not pid.exists() and p.poll() is None and time.monotonic() - start < 25:
                        time.sleep(.02)
                    if pid.exists():
                        if edit_before_interrupt:
                            (app / ENTRY).write_text(source + "\n", encoding="utf-8")
                        p.send_signal(signal.SIGINT)
                        start = time.monotonic()
                # An inherited stdin would let the loop consume this line.
                out, err = p.communicate(input=b"not EOF\n" if source == LOOP else None,
                                         timeout=5 if interrupt else budget / 1000 + 5)
            finally:
                if p.poll() is None:
                    p.kill()
        elapsed = time.monotonic() - start
        require(not init_marker.exists(), "project .lldbinit ran")
        require(not list((work / "cache").glob("build/prog/*/debug-*")), "private outputs survived")
        require(out and b"LEAK" not in out + err and os.fsencode(work) not in out, (out[:600], err[-500:]))
        report = validate_report(out, p.returncode)
        require(report["outcome"] == outcome and report["cleanup"] == cleanup, (report, err[-500:]))
        longest_ms = max(longest_ms, report["elapsed_ms"])
        require(report["test"] == ENTRY and report["adapter"] == "lldb-dap"
                and report["requested"] == dict(path=path, line=line, next=step, watch=watch.split(",")), report)
        require(elapsed <= (0 if interrupt else budget / 1000) + 3, (elapsed, report))
        print(f"Apple LLDB DAP {path}:{line} next={step} {outcome} {report['program']} {cleanup} "
              f"{report['elapsed_ms']} ms", flush=True)
        return report

    r = run(AREA, 2, "observed", step=1)
    require(r["program"] == dict(state="exited", exit_code=1), r)
    first, second = r["stops"]
    require([s["frames"][0] for s in (first, second)] ==
            [dict(path=ENTRY, line=n, function="area") for n in (2, 3)], r)
    require(variables(r) == dict(w="6", h="7", a="declaration_line")
            and variables(r, 1) == dict(w="6", h="7", a="48"), r)
    key = first["variables"][2]["binding"]
    require(r.get("changes") == [{"binding": key, "kind": "first_readable", "from": 1, "to": 2}], r)
    print("area:2 w=6 h=7 a=declaration_line -> area:3 a=48 first_readable", flush=True)

    # LLDB renders uint8_t and int8_t as character literals, including
    # booleans stored in a single byte. The report uses source types.
    r = run(BYTES, 2, "observed", watch="negative,positive,hi,t,f,newline,zero,escape")
    require(variables(r) == dict(negative="-5", positive="65", hi="255", t="true",
                                 f="false", newline="10", zero="0", escape="27"), r)

    r = run(SIGNAL, 3, "interrupted", step=1)
    require(r["interruption"]["reason"] == "signal" and r["observation"] == "partial", r)
    require(r["program"] == {"state": "terminated"} and len(r["stops"]) == 1, r)

    # Two dependencies have the same filename and function. Only one is
    # requested. The other runs first with reversed arguments. Finish all
    # three iterations after removing the first hit.
    r = run(LOOP, 3, "observed", path="@calc/calc.goose")
    require(runs.read_text() == "x..." and r["program"] == dict(state="exited", exit_code=0), r)
    require(variables(r) == dict(w="6", h="7", a="declaration_line")
            and r["stops"][0]["frames"][0]["function"] == "calc::area", r)

    r = run(MISSED, 5, "not_hit")
    require(runs.read_text() == "x" and r["program"] == dict(state="exited", exit_code=124), r)
    moved = AREA.replace("    let a =", "    // no executable statement\n    let a =")
    r = run(moved, 2, "breakpoint_unresolved")
    require(not r["stops"] and r.get("resolved") == dict(path=ENTRY, line=3), r)

    # No captured location or value may survive a source edit after a stop,
    # whether the test exits normally or is interrupted.
    def check_stale(report):
        require(report["build"]["source"] == "stale" and report["observation"] == "none", report)
        require(not report["stops"] and not report.get("changes") and "resolved" not in report, report)

    stale = WAIT.replace("sleep_ms(60000);", f'assert(append_file("{ENTRY}", "\\n"));\n    sleep_ms(100);')
    r = run(stale, 4, "stale_source", watch="pid")
    require(runs.read_text() == "x" and (app / ENTRY).read_text() == stale + "\n", r)
    check_stale(r)
    require(r["program"] == dict(state="exited", exit_code=0), r)

    # The deadline also covers compilation and LLDB startup. Allow a slow
    # machine to reach the sleeping program before testing forced shutdown.
    timeout_ms = min(30000, max(8000, 2 * longest_ms))
    for outcome in ("stale_source", "cancelled", "timeout"):
        interrupt = outcome != "timeout"
        r = run(WAIT, 4, outcome, watch="pid", budget=30000 if interrupt else timeout_ms,
                interrupt=interrupt, edit_before_interrupt=outcome == "stale_source")
        require(runs.read_text() == "x" and pid.exists(), r)
        require(r["program"] == dict(state="terminated"), r)
        if outcome == "stale_source":
            check_stale(r)
        else:
            require(r["observation"] == "complete", r)
        if not interrupt:
            require(r["elapsed_ms"] >= timeout_ms, r)
        child = int(pid.read_text())
        require(child > 0, child)
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            pass
        else:
            raise AssertionError(f"{outcome} left test process {child} alive")

    # LLDB launches a separate group. Its leader can exit while another
    # member still writes to the project. Both children exit by themselves.
    later = app / "later"
    for delay, cleanup in ((550, "confirmed"), (4000, "unconfirmed")):
        later.unlink(missing_ok=True)
        try:
            r = run(FORK.replace("DELAY", str(delay)), 6, "observed", watch="parent", cleanup=cleanup)
            require(r["program"] == {"state": "exited", "exit_code": 0} and pid.exists(), r)
            require(later.exists() == (cleanup == "confirmed"), r)
        finally:
            if pid.exists():
                child = int(pid.read_text())
                require(child > 1, child)
                end = time.monotonic() + 6
                while time.monotonic() < end:
                    try:
                        os.kill(child, 0)
                    except ProcessLookupError:
                        break
                    time.sleep(.02)
                else:
                    raise AssertionError(f"fork fixture child {child} did not exit")
        require(later.read_bytes() == pid.read_bytes(), r)

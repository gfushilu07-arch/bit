"""Exercise the private MI2 driver with a PATH-selected Linux GDB."""
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import time

from debug_artifacts import ENTRY, require, setup
from debug_dap_live import BYTES, MISSED, SIGNAL, WAIT
from debug_validate import validate_report
from debug_values import AREA, variables


LOOP = r'''import os;
import calc;
import other.calc;
fn main() {
    assert(append_file("runs", "x"));
    var input: u8[>..] = [];
    assert(read_line_status(input) == 0);
    write_stdout("*stopped,reason=\"exited-normally\"\n1^done\n(gdb)\nLEAK\n");
    write_stderr("=thread-group-exited,id=\"i1\",exit-code=\"0\"\nLEAK\n");
    for i in 0..3 {
        let before = other::area(7, 6 + i);
        let answer = calc::area(6 + i, 7);
        assert(before == answer);
        print(answer);
        var digits: u8[>..] = [];
        format_int(digits, answer);
        assert(append_file("runs", digits));
    }
}
'''

# The Linux debugger owns a separate inferior process group. Both the
# sleeping child and the parent have a finite lifetime even on test failure.
GROUP = '''import os;
extern fn own_pid() -> i32 = "getpid";
extern fn group() -> i32 = "getpgrp";
extern fn duplicate() -> i32 = "fork";
fn main() {
    assert(append_file("runs", "x"));
    let parent = own_pid();
    assert(group() == parent);
    let child = duplicate();
    assert(child >= 0);
    if child == 0 {
        assert(group() == parent);
        var buf: u8[>..] = [];
        format_int(buf, own_pid());
        assert(write_file_atomic("child", buf));
        sleep_ms(45000);
        exit(0);
    }
    for i in 0..500 {
        if file_exists("child") { break; }
        sleep_ms(10);
    }
    assert(file_exists("child"));
    var pid: u8[>..] = [];
    format_int(pid, parent);
    assert(write_file_atomic("pid", pid));
    sleep_ms(45000);
}
'''

# Unlike a catchable signal stop, SIGKILL produces a terminal MI event.
# Only the inferior itself issues the signal, after recording its own PID.
SELF_KILL = WAIT.replace("fn main()", '''extern fn send_signal(pid: i32, sig: i32) -> i32 = "kill";
fn main()''').replace("sleep_ms(60000);", "assert(send_signal(own_pid(), 9) == 0);")

FLOOD = WAIT.replace("sleep_ms(60000);", r'''for i in 0..60000 {
        write_stdout("1^done\n*stopped,reason=\"exited-normally\"\nLEAK\n");
        write_stderr("=thread-group-exited,id=\"i1\"\nLEAK\n");
        sleep_ms(1);
    }''')


def native_control(bit, app, env):
    # The ordinary native test driver forwards both test streams to stderr.
    # Establish the output and side effects independently, then reset them
    # before checking that the debugger launches the same test exactly once.
    (app / ENTRY).write_text(LOOP, encoding="utf-8")
    runs = app / "runs"
    args = [bit, "test", "--native", "-g", "-O0", "--locked", "--offline", ENTRY]
    p = subprocess.run(args, cwd=app, env=env, input=b"", capture_output=True, timeout=60)
    require(p.returncode == 0 and b"1 passed, 0 failed" in p.stdout, (p.stdout, p.stderr[-500:]))
    output = p.stderr.splitlines()
    answers = [line for line in output if line.isdigit()]
    require(answers == [b"42", b"49", b"56"] and b'1^done' in output
            and b'=thread-group-exited,id="i1",exit-code="0"' in output, p.stderr[-500:])
    expected = b"x" + b"".join(answers)
    require(runs.read_bytes() == expected, runs.read_bytes())
    runs.unlink()
    return expected


def command(bit, line, path=ENTRY, watch="w,h,a", step=0, budget=30000):
    return [bit, "--sunbit-debug-mi", "--json=1", "--test", ENTRY, "--break", f"{path}:{line}",
            "--watch", watch, "--next", str(step), "--timeout-ms", str(budget)]


def check_unavailable(bit, work):
    env = dict(os.environ, PATH=str(work / "missing-tools"))
    p = subprocess.run(command(bit, 2), cwd=work, env=env, capture_output=True, timeout=15)
    require(p.stdout, (p.returncode, p.stderr[-500:]))
    r = validate_report(p.stdout, p.returncode)
    require(r["outcome"] == "unsupported_backend" and r["cleanup"] == "not_needed"
            and r["program"] == {"state": "not_started"} and "build" not in r, r)
    print("Unavailable GDB MI2 rejected before build or launch", flush=True)


def status(pid):
    require(pid > 1, pid)
    return dict(line.split(":", 1) for line in Path(f"/proc/{pid}/status").read_text().splitlines())


def disconnect(driver, pid, gdb):
    # Pin the exact tracer before checking its identity. Never send a signal
    # to a numeric PID supplied by a test program or debugger.
    tracer = int(status(pid)["TracerPid"])
    require(tracer > 1, tracer)
    fd = os.pidfd_open(tracer)
    try:
        require(driver.poll() is None and int(status(tracer)["PPid"]) == driver.pid, tracer)
        require(Path(f"/proc/{tracer}/exe").samefile(gdb), tracer)
        current = status(pid)
        require(int(current["PPid"]) == tracer and int(current["TracerPid"]) == tracer, current)
        signal.pidfd_send_signal(fd, signal.SIGKILL)
    finally:
        os.close(fd)


def check_gone(marker):
    pid = int(marker.read_text())
    require(pid > 1, pid)
    # A detached child can briefly be waiting for init to reap it.
    end = time.monotonic() + 1
    while Path(f"/proc/{pid}").exists():
        require(time.monotonic() < end, f"surviving {marker.name} {pid}")
        time.sleep(.02)


def check_live(bit, work, required):
    gdb = shutil.which("gdb") if sys.platform == "linux" else None
    if not gdb:
        require(not required, "Linux with gdb on PATH required")
        print("Skipped live GDB MI2 checks (Linux with gdb on PATH required)")
        return

    version = subprocess.run([gdb, "-nx", "--version"], capture_output=True, check=True, timeout=10)
    print(version.stdout.decode(errors="replace").splitlines()[0], flush=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
    env.update(SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="", DEBUGINFOD_URLS="")
    app, _, _ = setup(bit, work, env)
    marker = app / "init-ran"
    (app / ".gdbinit").write_text(f"shell touch {shlex.quote(str(marker))}\n", encoding="utf-8")
    runs, pid, child = (app / name for name in ("runs", "pid", "child"))
    longest = 0

    def run(source, line, outcome, *, path=ENTRY, watch="w,h,a", step=0, budget=30000, action=None):
        nonlocal longest
        (app / ENTRY).write_text(source, encoding="utf-8")
        for item in (runs, pid, child):
            item.unlink(missing_ok=True)
        args = command(bit, line, path, watch, step, budget)
        start = time.monotonic()
        with subprocess.Popen(args, cwd=app, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE) as p:
            try:
                if action:
                    while not pid.exists() and p.poll() is None and time.monotonic() - start < 25:
                        time.sleep(.02)
                    if pid.exists() and p.poll() is None:
                        start = time.monotonic()
                        if action == "disconnect":
                            disconnect(p, int(pid.read_text()), gdb)
                        else:
                            if action == "edit":
                                (app / ENTRY).write_text(source + "\n", encoding="utf-8")
                            p.send_signal(signal.SIGINT)
                out, err = p.communicate(input=b"not EOF\n" if source == LOOP else None,
                                         timeout=5 if action else budget / 1000 + 5)
            finally:
                if p.poll() is None:
                    p.kill()
        elapsed = time.monotonic() - start
        require(not marker.exists(), "GDB ran .gdbinit")
        require(not list((work / "cache").glob("build/prog/*/debug-*")), "private outputs survived")
        require(out and b"LEAK" not in out + err and os.fsencode(work) not in out, (out[:500], err[-500:]))
        r = validate_report(out, p.returncode)
        require(r["outcome"] == outcome and r["cleanup"] == "confirmed", (r, err[-500:]))
        require(r["test"] == ENTRY and r["adapter"] == "gdb-mi2"
                and r["requested"] == dict(path=path, line=line, next=step, watch=watch.split(",")), r)
        require(elapsed <= (0 if action else budget / 1000) + 3, (elapsed, r))
        longest = max(longest, r["elapsed_ms"])
        print(f"GDB MI2 {path}:{line} next={step} {outcome} {r['program']} {r['elapsed_ms']} ms", flush=True)
        return r

    r = run(AREA, 2, "observed", step=1)
    require(r["program"] == dict(state="exited", exit_code=1), r)
    require([s["frames"][0] for s in r["stops"]] ==
            [dict(path=ENTRY, line=n, function="area") for n in (2, 3)], r)
    require(variables(r) == dict(w="6", h="7", a="declaration_line")
            and variables(r, 1) == dict(w="6", h="7", a="48"), r)
    key = r["stops"][0]["variables"][2]["binding"]
    require(r.get("changes") == [{"binding": key, "kind": "first_readable", "from": 1, "to": 2}], r)
    print("area:2 w=6 h=7 a=declaration_line -> area:3 a=48 first_readable", flush=True)

    r = run(BYTES, 2, "observed", watch="negative,positive,hi,t,f,newline,zero,escape")
    require(variables(r) == dict(negative="-5", positive="65", hi="255", t="true",
                                 f="false", newline="10", zero="0", escape="27"), r)
    require(r["program"] == dict(state="exited", exit_code=0), r)

    expected = native_control(bit, app, env)
    r = run(LOOP, 3, "observed", path="@calc/calc.goose")
    require(runs.read_bytes() == expected and r["program"] == dict(state="exited", exit_code=0), r)
    require(variables(r) == dict(w="6", h="7", a="declaration_line")
            and r["stops"][0]["frames"][0]["function"] == "calc::area", r)
    print("Path dependency results 42, 49, 56 with MI-shaped stdout and stderr", flush=True)

    r = run(MISSED, 5, "not_hit")
    require(runs.read_text() == "x" and r["program"] == dict(state="exited", exit_code=124), r)
    moved = AREA.replace("    let a =", "    // no executable statement\n    let a =")
    r = run(moved, 2, "breakpoint_unresolved")
    require(not r["stops"] and r.get("resolved") == dict(path=ENTRY, line=3), r)
    r = run(SIGNAL, 3, "interrupted", step=1)
    require(r["interruption"]["reason"] == "signal" and r["observation"] == "partial", r)
    require(r["program"] == {"state": "terminated"} and len(r["stops"]) == 1, r)

    r = run(SELF_KILL, 5, "interrupted", watch="pid")
    require(r["interruption"]["reason"] == "signal" and r["observation"] == "complete", r)
    require(r["program"] == dict(state="signaled", signal=9) and len(r["stops"]) == 1, r)
    require(runs.read_text() == "x", r)
    check_gone(pid)

    # Recheck the captured inputs after both a clean exit and cancellation.
    stale = WAIT.replace("sleep_ms(60000);", f'assert(append_file("{ENTRY}", "\\n"));\n    sleep_ms(100);')
    for source, action in [(stale, None), (WAIT, "edit")]:
        r = run(source, 4, "stale_source", watch="pid", action=action)
        require(runs.read_text() == "x" and (app / ENTRY).read_text() == source + "\n", r)
        require(r["build"]["source"] == "stale" and r["observation"] == "none", r)
        require(not r["stops"] and not r.get("changes") and "resolved" not in r, r)
        require(r["program"] == (dict(state="terminated") if action else dict(state="exited", exit_code=0)), r)
        check_gone(pid)

    # A successful exit of the group leader must preserve its status and
    # still reap the child. The child's sleep outlasts the cleanup budget.
    orphan = GROUP.replace("    sleep_ms(45000);\n}", "    sleep_ms(75);\n}")
    r = run(orphan, 6, "observed", watch="pid")
    require(runs.read_text() == "x" and r["program"] == dict(state="exited", exit_code=0), r)
    check_gone(pid)
    check_gone(child)

    timeout = min(30000, max(6000, 2 * longest))
    for source, action, outcome in [(GROUP, "interrupt", "cancelled"), (GROUP, "disconnect", "protocol_error"),
                                    (WAIT, "disconnect", "protocol_error"),
                                    (WAIT, None, "timeout"), (FLOOD, None, "timeout")]:
        r = run(source, 6 if source == GROUP else 4, outcome, watch="pid",
                budget=30000 if action else timeout, action=action)
        require(runs.read_text() == "x" and pid.exists() and r["observation"] == "complete", r)
        require(r["program"]["state"] in (("unknown", "terminated") if action == "disconnect" else ("terminated",)), r)
        if not action:
            require(r["elapsed_ms"] >= timeout, r)
        check_gone(pid)
        if source == GROUP:
            check_gone(child)

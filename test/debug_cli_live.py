"""Run public bit debug against the local native debugger and recheck with bit test."""
import json
import os
import shutil
import subprocess
import sys
import time

from debug_artifacts import ENTRY, require, setup
from debug_dap_live import LOOP, WAIT, debugger_skip_reason
from debug_validate import validate_report
from debug_values import AREA, variables


def check_live(bit, work, required):
    if sys.platform == "darwin":
        adapter = "lldb-dap"
        reason = debugger_skip_reason()
    else:
        adapter = "gdb-mi2"
        reason = None if sys.platform == "linux" and shutil.which("gdb") else "Linux GDB or macOS Apple LLDB required"
    if reason:
        require(not required, reason)
        print(f"Skipped live bit debug checks ({reason})")
        return

    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
    env.update(SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="", DEBUGINFOD_URLS="")
    app, _, _ = setup(bit, work, env)
    test = app / ENTRY
    lock = app / "bit.lock"
    original = lock.read_bytes()
    runs = app / "runs"
    manifest = app / "bit.project"
    longest_ms = 0

    def run(args, *, external=False, timeout=45):
        p = subprocess.run([bit, *args], cwd=work if external else app, env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
        require(lock.read_bytes() == original, "bit.lock changed")
        return p

    # Keep the failing command and backend identical before and after debugging.
    def ordinary(source, failed):
        test.write_text(source, encoding="utf-8")
        p = run(["test", "--locked", "--offline", "--json=2", ENTRY])
        status = "failed" if failed else "passed"
        require(p.returncode == int(failed) and json.loads(p.stdout) == dict(
            format=2, mode="run", passed=int(not failed), failed=int(failed),
            tests=[dict(path=ENTRY, status=status, exit_code=int(failed))]), p)
        if failed:
            require(b"assert failed" in p.stderr, p)
        return p

    def debug(source, location, outcome, *, entry=ENTRY, watch="w,h,a", step=False,
              expected_runs=None, external=False, budget=30000):
        nonlocal longest_ms
        test.write_text(source, encoding="utf-8")
        runs.unlink(missing_ok=True)
        args = ["debug", "--test", entry, "--break", location, "--watch", watch]
        if step:
            args.extend(["--next", "1"])
        args.extend(["--timeout-ms", str(budget)])
        if external:
            args.extend(["--project", manifest])
        else:
            args.extend(["--locked", "--offline"])
        p = run([*args, "--json=1"], external=external, timeout=budget / 1000 + 6)
        require(not p.stderr and p.stdout.count(b"\n") == 1, p)
        r = validate_report(p.stdout, p.returncode)
        for private in (os.fsencode(work), b"LEAK", b"area_g", b"w_g", b"test-program", b"0x"):
            require(private not in p.stdout, p)
        require(r["outcome"] == outcome and not r["truncated"], r)
        require(r["cleanup"] != "unconfirmed", r)
        require(not list((work / "cache").glob("build/prog/*/debug-*")), "private outputs survived")
        if expected_runs is None:
            require(not runs.exists(), "unexpected test execution")
        else:
            require(runs.read_text() == expected_runs, "unexpected execution count")
        if r["program"]["state"] != "not_started":
            require(r["adapter"] == adapter and r["cleanup"] == "confirmed", r)
        longest_ms = max(longest_ms, r["elapsed_ms"])
        print(f"bit debug {adapter} {location} {outcome} {r['program']} tool={p.returncode}", flush=True)
        return r

    require(b"area_test.goose:7" in ordinary(AREA, True).stderr, "expected the original assertion on line 7")
    r = debug(AREA, ENTRY + ":2", "observed", step=True, budget=10000)
    require(test.read_text() == AREA and r["test"] == ENTRY and r["observation"] == "complete", r)
    require(r["program"] == dict(state="exited", exit_code=1), r)
    require(r["build"]["mode"] == "native" and r["build"]["flags"] == ["-g", "-O0"], r)
    require([s["frames"][0] for s in r["stops"]] ==
            [dict(path=ENTRY, line=line, function="area") for line in (2, 3)], r)
    require(variables(r) == dict(w="6", h="7", a="declaration_line")
            and variables(r, 1) == dict(w="6", h="7", a="48"), r)
    binding = r["stops"][0]["variables"][2]["binding"]
    require(r.get("changes") == [{"binding": binding, "kind": "first_readable", "from": 1, "to": 2}], r)
    print("area:2 w=6 h=7 a=declaration_line -> area:3 a=48 first_readable", flush=True)

    # A constant answer passes the original test but must fail the held-out input.
    # Both checks call the same implementation, with no debugger in the loop.
    def regression(source):
        return source.replace("assert(answer == 42);", "assert(answer == 42);\n    assert(area(2, 9) == 18);")

    wrong = AREA.replace("w * (h + 1)", "42")
    ordinary(wrong, False)
    ordinary(regression(wrong), True)
    fixed = AREA.replace("w * (h + 1)", "w * h")
    ordinary(fixed, False)
    ordinary(regression(fixed), False)
    print("Original bit test and held-out input passed after the arithmetic fix", flush=True)

    for entry, location, outcome in [
            ("tests/missing_test.goose", ENTRY + ":2", "invalid_request"),
            ("../" + ENTRY, ENTRY + ":2", "invalid_request"),
            (ENTRY, "../calc.goose:3", "invalid_request"),
            (ENTRY, str(test) + ":2", "invalid_request"),
            (ENTRY, "calc.goose:3", "breakpoint_unresolved")]:
        r = debug(LOOP, location, outcome, entry=entry, external=True)
        require(r["program"] == dict(state="not_started") and not r["stops"], r)

    broken = LOOP.replace("write_stderr", "LEAK_private_compile_error")
    r = debug(broken, ENTRY + ":5", "build_failed")
    require(r["program"] == dict(state="not_started") and not r["stops"], r)

    r = debug(LOOP, "@calc/calc.goose:3", "observed", external=True, expected_runs="x...")
    require(r["program"] == dict(state="exited", exit_code=0) and len(r["stops"]) == 1, r)
    require(r["stops"][0]["frames"][0] == dict(path="@calc/calc.goose", line=3, function="calc::area")
            and variables(r) == dict(w="6", h="7", a="declaration_line"), r)

    stale = WAIT.replace("sleep_ms(60000);", f'assert(append_file("{ENTRY}", "\\n"));')
    r = debug(stale, ENTRY + ":4", "stale_source", watch="pid", expected_runs="x")
    require(test.read_text() == stale + "\n" and r["program"] == dict(state="exited", exit_code=0), r)
    require(r["build"]["source"] == "stale" and not r["stops"] and "resolved" not in r and not r.get("changes"), r)

    marker = app / "pid"
    marker.unlink(missing_ok=True)
    budget = min(30000, max(6000, 2 * longest_ms))
    r = debug(WAIT, ENTRY + ":4", "timeout", watch="pid", budget=budget, expected_runs="x")
    require(r["observation"] == "complete" and r["program"] == dict(state="terminated")
            and r["elapsed_ms"] >= budget, r)
    # Verify cleanup independently of the report, using this run's PID.
    child = int(marker.read_text())
    require(child > 1, child)
    end = time.monotonic() + 1
    while True:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        require(time.monotonic() < end, f"surviving debug test {child}")
        time.sleep(.02)
    print("Timed-out test process no longer exists", flush=True)

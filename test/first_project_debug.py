"""Inspect the first failing assertion of the two-package starter project."""
import json
import os
from pathlib import Path
import sys

from debug_artifacts import require
from release_project import run

ENTRY = "tests/logic_test.goose"
BREAK_LINE = 7
DEBUG_ARGS = ("debug", "--json=1", "--test", ENTRY, "--break", f"logic.goose:{BREAK_LINE}",
              "--watch", "a,b,total", "--locked", "--offline", "--timeout-ms", "30000")


def exercise_debug(bit: Path, app: Path, env: dict) -> str:
    location = {"path": "logic.goose", "line": BREAK_LINE}
    lock = (app / "bit.lock").read_bytes()
    p = run([bit, *DEBUG_ARGS], app, env, expected_code=2 if os.name == "nt" else 0, timeout=40)
    require(not p.stderr and p.stdout.count(b"\n") == 1, p)
    require((app / "bit.lock").read_bytes() == lock, "debug changed bit.lock")
    leftovers = list(Path(env["SUNBIT_HOME"]).glob("build/prog/*/debug-*"))
    require(not leftovers, leftovers)

    report = json.loads(p.stdout)
    require(report["format"] == 1 and report["test"] == ENTRY and not report["truncated"], report)
    if os.name == "nt":
        require(report["outcome"] == "unsupported_backend" and report["observation"] == "none"
                and report["program"] == {"state": "not_started"} and report["cleanup"] == "not_needed"
                and not report["stops"] and "build" not in report, report)
        return report["outcome"]

    adapter = {"darwin": "lldb-dap", "linux": "gdb-mi2"}[sys.platform]
    # A successful observation must preserve the failing test's own exit status.
    require(report["adapter"] == adapter and report["outcome"] == "observed"
            and report["observation"] == "complete" and report["cleanup"] == "confirmed"
            and report["program"] == {"state": "exited", "exit_code": 1}
            and report["build"]["source"] == "matched" and report["resolved"] == location
            and len(report["stops"]) == 1, report)
    stop = report["stops"][0]
    require(stop["reason"] == "breakpoint" and stop["frames"][0] == dict(location, function="logic::add"), stop)
    values = [(v["name"], v["state"], v.get("type"), v.get("value")) for v in stop["variables"]]
    require(values == [("a", "known", "i64", "19"), ("b", "known", "i64", "23"),
                       ("total", "known", "i64", "-4")], stop)
    return adapter

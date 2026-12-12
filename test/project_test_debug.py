"""Run project tests with runtime checks and observe the level used by each compiler worker."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from project_test_levels import expect_report
from release_project import run

OVERFLOW = Path(__file__).resolve().parent / "runtime/overflow_abort_location.goose"


def check(bit, work):
    env = {**os.environ, "SUNBIT_HOME": str(work / "cache"), "GIT_ALLOW_PROTOCOL": ""}
    env.pop("SUNBIT_CACHE_DIR", None)
    project = work / "debug"
    run([bit, "init", project], work, env)
    lock = project / "bit.lock"
    original = lock.read_bytes()
    (project / "tests").mkdir()
    first = "tests/a_overflow_test.goose"
    second = "tests/z_ok_test.goose"
    (project / first).write_bytes(OVERFLOW.read_bytes())
    (project / second).write_text("fn main() { assert(1 + 1 == 2); }\n")

    def suite(*options, code=0):
        return run([bit, "test", "--project", project / "bit.project", "--locked", "--offline", *options],
                   work, env, expected_code=code)

    def stats(result, *expected):
        actual = re.findall(rb"optimized (-O[0-9]+):", result.stderr)
        if actual != list(expected):
            raise AssertionError(f"{result.args}: expected compiler levels {expected}, saw {actual}\n{result.stderr!r}")

    def overflow(result):
        lines = result.stdout.splitlines()
        if (len(lines) != 3 or not re.fullmatch(rb"FAIL tests/a_overflow_test\.goose \(exit -?[1-9][0-9]*\)", lines[0])
                or lines[1:] != [b"ok tests/z_ok_test.goose", b"1 passed, 1 failed"]
                or b"integer overflow (debug): 2000000000 + 1000000000 at i32" not in result.stderr
                or b"a_overflow_test.goose:6)" not in result.stderr):
            raise AssertionError(result)

    for backend in ("--jit", "--native"):
        # -O0 controls inlining independently of runtime overflow checks.
        plain = suite(backend, "-O0", first)
        expect_report(plain, [b"ok tests/a_overflow_test.goose", b"1 passed, 0 failed"])
        stats(plain)
        for flags, level in [(("--debug",), b"-O2"), (("-g",), b"-O0"),
                             (("-O1", "--debug-info", "--debug"), b"-O1")]:
            result = suite(backend, "--stats", *flags, code=1)
            overflow(result)
            if backend == "--jit" and flags == ("-g",):
                frames = [line for line in result.stderr.splitlines() if line.startswith(b"  at ")]
                if frames != [b"  at next (a_overflow_test.goose:6)", b"  at main (a_overflow_test.goose:13)"]:
                    raise AssertionError(f"unexpected JIT overflow backtrace: {frames!r}")
            stats(result, level, level, level)
        # Explicit optimization after -g also wins. Only preflight and the selected test compile.
        selected = suite(backend, "-g", "-O2", "--stats", second)
        expect_report(selected, [b"ok tests/z_ok_test.goose", b"1 passed, 0 failed"])
        stats(selected, b"-O2", b"-O2")
    listed = suite("--list", "--debug-info", "--stats")
    expect_report(listed, [first.encode(), second.encode()])
    stats(listed, b"-O0")
    # A plain native rebuild must preserve the generated source paired with a debug map.
    suite("--native", "-g", second)
    maps = list((work / "cache").rglob("z_ok_test.debug.json"))
    if len(maps) != 1:
        raise AssertionError(maps)
    debug_map = maps[0]
    debug_c = debug_map.with_name("z_ok_test.c")
    saved = (debug_c.read_bytes(), debug_map.read_bytes())
    if not json.loads(saved[1])["functions"] or b"z_ok_test.goose" not in saved[0]:
        raise AssertionError("missing source information in native debug build")
    (project / second).write_text('fn main() { print("ordinary build"); }\n')
    for flags in ((), ("--debug",)):
        expect_report(suite("--native", second, *flags), [b"ok tests/z_ok_test.goose", b"1 passed, 0 failed"],
                      b"ordinary build")
        if (debug_c.read_bytes(), debug_map.read_bytes()) != saved:
            raise AssertionError("native rebuild replaced the source or map of the preceding -g build")

    # Statistics must actually reach the requested stream, even during enumeration.
    with lock.open("rb") as readonly:
        r = subprocess.run([bit, "test", "--locked", "--offline", "--list", "--stats"], cwd=project,
                           env=env, stderr=readonly, stdout=subprocess.PIPE, timeout=30)
    if r.returncode != 1 or r.stdout:
        raise AssertionError(r)
    if lock.read_bytes() != original:
        raise AssertionError("debug runs changed bit.lock")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit project debug and compiler statistics checks passed")

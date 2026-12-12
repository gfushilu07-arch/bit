"""Verify that project preflight and test compilation both honor the requested inlining level."""
import argparse
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from release_project import run


def expect_report(result, lines, diagnostic=b""):
    if result.stdout.splitlines() != lines or diagnostic not in result.stderr:
        raise AssertionError(f"{result.args}: unexpected test report\n{result.stdout!r}\n{result.stderr!r}")


def optimization_levels(bit, work):
    project = work / "levels"
    env = {**os.environ, "SUNBIT_HOME": str(work / "cache"), "GIT_ALLOW_PROTOCOL": ""}
    env.pop("SUNBIT_CACHE_DIR", None)
    run([bit, "init", project], cwd=work, env=env)
    lock = project / "bit.lock"
    original = lock.read_bytes()
    tests = project / "tests"
    tests.mkdir()
    relative = "tests/level_test.goose"
    probe = project / relative
    # At -O0 both callers share read_at. Inlining lets total prove its own access.
    # This observes the actual compile, so silently dropping a flag can't pass.
    source = """import os;
fn read_at(xs: i64[:], i: i64) -> i64 { return xs[i]; }
checkfree fn total(xs: i64[:]) -> i64 {
    var n = 0;
    for i in xs.len { n += read_at(xs, i); }
    return n;
}
fn main() {
    let xs = [3, 4];
    assert(total(xs) == 7);
    assert(read_at(xs, args().len - 1) == 3);
}
"""
    probe.write_text(source)

    def suite(*args, code=0):
        return run([bit, "test", "--project", project / "bit.project", "--locked", "--offline", *args],
                   cwd=work, env=env, expected_code=code)

    failure = b"checkfree fn total calls read_at"
    for backend in ("--jit", "--native"):
        failed = suite(backend, relative, "-O2", "-O0", code=1)
        expect_report(failed, [b"FAIL tests/level_test.goose (exit 1)", b"0 passed, 1 failed"], failure)
        for level in ("-O1", "-O2"):
            ok = suite("-O0", backend, level)
            expect_report(ok, [b"ok tests/level_test.goose", b"1 passed, 0 failed"])
    # Listing checks the app at the selected level but never compiles the test.
    expect_report(suite("--list", "-O0"), [relative.encode()])
    (project / "main.goose").write_text(source)
    failed = suite("--list", "-O0", code=1)
    expect_report(failed, [], failure)
    expect_report(suite("--list"), [relative.encode()])
    for arg in ("-O", "-O3", "-O10"):
        failed = suite("--list", arg, code=1)
        expect_report(failed, [], b"invalid or conflicting argument " + arg.encode())
    if lock.read_bytes() != original:
        raise AssertionError("project tests modified bit.lock")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        optimization_levels(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit test optimization levels passed")

"""Check the machine-readable project test contract against real compiler workers."""
import argparse
import errno
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from release_project import run


def check(bit, work):
    env = {**os.environ, "SUNBIT_HOME": str(work / "cache"), "GIT_ALLOW_PROTOCOL": ""}
    env.pop("SUNBIT_CACHE_DIR", None)
    root = work / "json app"
    run([bit, "init", root], work, env)
    manifest = root / "bit.project"
    lock = root / "bit.lock"
    original = lock.read_bytes()
    cmd = [bit, "test", "--json", "--locked", "--offline", "--project", manifest]

    def suite(*args, code=0):
        return run([*cmd, *args], work, env, expected_code=code)

    def report(result, tests, listing=False):
        expected = {"format": 1, "mode": "list" if listing else "run", "tests": tests}
        if not listing:
            passed = sum(item["exit_code"] == 0 for item in tests)
            expected.update(passed=passed, failed=len(tests) - passed)
        if json.loads(result.stdout.decode("utf-8")) != expected:
            raise AssertionError((result, expected))

    def without_report(result, reason):
        if result.stdout or reason not in result.stderr:
            raise AssertionError(result)

    report(suite("--list"), [], listing=True)
    report(suite(), [])
    (root / "tests").mkdir()
    failed = "tests/a_exit_test.goose"
    invalid = "tests/b_invalid_test.goose"
    ok = "tests/z 中文_test.goose"
    (root / failed).write_text('fn main() { print("child output"); exit(7); }\n')
    (root / invalid).write_text('fn main() { missing_value(); }\n')
    (root / ok).write_text("fn main() {}\n")
    report(suite("--list", ok, failed, ok), [{"path": p} for p in [failed, ok]], listing=True)
    for backend in ("--jit", "--native"):
        r = suite(backend, "-O1", "--stats", code=1)
        report(r, [{"path": failed, "status": "failed", "exit_code": 7},
                   {"path": invalid, "status": "failed", "exit_code": 1},
                   {"path": ok, "status": "passed", "exit_code": 0}])
        if any(part not in r.stderr for part in (b"child output", b"missing_value", b"optimized -O1:")):
            raise AssertionError(r)
        report(suite(backend, ok, ok), [{"path": ok, "status": "passed", "exit_code": 0}])
    without_report(suite(ok, "tests/missing_test.goose", code=1), b"test entry not found")
    with lock.open("rb") as ro:
        r = subprocess.run([*cmd, "--list"], cwd=work, env=env, stdout=ro, stderr=subprocess.PIPE, timeout=30)
    if r.returncode != 1 or b"cannot write test report" not in r.stderr:
        raise AssertionError(r)
    if os.name != "nt":
        special = 'tests/line"\nbreak_test.goose'
        (root / special).write_text("fn main() {}\n")
        report(suite(special, "--list"), [{"path": special}], listing=True)
        report(suite(special), [{"path": special, "status": "passed", "exit_code": 0}])
        # A filesystem that accepts arbitrary bytes can have two names which
        # both become U+FFFD when decoded with replacement.
        raw = [b"tests/\xfe_test.goose", b"tests/\xff_test.goose"]
        try:
            for name in raw:
                (root / os.fsdecode(name)).write_text("fn main() {}\n")
        except OSError as exc:
            if exc.errno not in (errno.EILSEQ, errno.EINVAL):
                raise
        else:
            names = list(map(os.fsdecode, raw))
            report(suite("--list", *reversed(names)), [{"path": None, "path_bytes": list(p)} for p in raw],
                   listing=True)
            for name in raw:
                report(suite(os.fsdecode(name)), [
                    {"path": None, "path_bytes": list(name), "status": "passed", "exit_code": 0}])
    if lock.read_bytes() != original:
        raise AssertionError("test reporting modified bit.lock")
    changer = "tests/change_test.goose"
    (root / changer).write_text('import os;\nfn main() { assert(append_file("bit.lock", "\\n")); }\n')
    restorer = "tests/restore_test.goose"
    (root / "saved.lock").write_bytes(original)
    (root / restorer).write_text('import os;\nfn main() { var b: u8[>..] = []; '
                                 'assert(read_file("saved.lock", b)); assert(write_file("bit.lock", b)); }\n')
    for backend in ("--jit", "--native"):
        without_report(suite(backend, changer, restorer, code=1), b"manifest or lock changed")
        if lock.read_bytes() != original + b"\n":
            raise AssertionError("the second test ran after the first one changed the lock")
        lock.write_bytes(original)
    lock.unlink()
    without_report(suite("--list", code=1), b"bit.lock")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit project JSON test reports passed")

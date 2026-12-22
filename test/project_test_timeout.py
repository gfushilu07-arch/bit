"""Exercise per-file deadlines, native lock contention and descendant cleanup."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

from release_project import run


WAITER = """import os;
import process;
fn main() {
    if !file_exists("armed") { return; }
    var python: u8[>..] = [];
    assert(env("SUNBIT_TEST_PYTHON", python));
    var out: u8[1024] = [0; 1024];
    var err: u8[1024] = [0; 1024];
    let result = process::run(python, ["marker.py"], "", 30000, out, err);
    print("unexpected completion ", result.code);
}
"""

# Prove that the descendant actually started, then release it only after
# the test command has returned. A survivor would publish a delayed marker.
MARKER = """from pathlib import Path
import time
Path('started').touch()
for _ in range(1000):
    if Path('release').exists():
        Path('survived').touch()
        break
    time.sleep(0.02)
"""


def nested_timeout(bit, work, root, env, selection):
    # The outer capture times out while bit test still has almost all of
    # its per-file budget. Killing only the test driver leaves its worker alive.
    fixture = Path(__file__).resolve().parent / "runtime/fixtures/process_capture.goose"
    cmd = [bit, "run", fixture, "--offline", "--", work, bit, root, "3000", "65536",
           "test", "--locked", "--offline", "--timeout-ms", "30000", "--json=2", selection]
    (root / "armed").touch()
    try:
        result = subprocess.run(cmd, cwd=work, env=dict(env, SUNBIT_FIXTURE_MANAGED="1"),
                                capture_output=True, timeout=15)
        assert result.returncode == 0 and result.stdout.split()[:2] == [b"timeout", b"0"], result
        assert (root / "started").exists(), (work / "stderr.bin").read_bytes()
    finally:
        (root / "release").touch()
    time.sleep(.5)
    assert not (root / "survived").exists(), "timed worker survived the enclosing deadline"
    for path in ("started", "release", "armed"):
        (root / path).unlink()


def shared_budget(bit, work, root, env, selection):
    # Interpose on the native builder via the same alias path as
    # project_test_cli.py. Each phase alone fits. Giving the executable
    # another whole deadline would turn this timeout into a pass.
    driver, worker = work / "compiler", work / "bit"
    shutil.copy2(bit, driver)
    worker.write_text("""#!/bin/sh
if [ "$1" = check ]; then exec "$REAL_BIT" "$@"; fi
[ "$1" = --sunbit-test-native ] || exit 99
while [ "$1" != -o ]; do shift || exit 99; done
sleep 1
cat > "$2" <<'PROGRAM'
#!/bin/sh
echo running
sleep 1
PROGRAM
chmod +x "$2"
""")
    worker.chmod(0o755)
    p = subprocess.run([worker, "test", "--native", "--offline", "--timeout-ms", "1600", "--json=2", selection],
                       executable=driver, cwd=root, env={**env, "REAL_BIT": str(bit)}, capture_output=True, timeout=20)
    assert p.returncode == 1 and b"running" in p.stderr, p
    assert json.loads(p.stdout)["tests"] == [
        dict(path=selection, status="timeout", timeout_ms=1600, exit_code=None)], p


def check(bit, work):
    root = work / "timed project 中文"
    env = {**os.environ, "SUNBIT_HOME": str(work / "cache"), "GIT_ALLOW_PROTOCOL": "",
           "SUNBIT_TEST_PYTHON": sys.executable}
    env.pop("SUNBIT_CACHE_DIR", None)
    run([bit, "init", root], work, env)
    lock = root / "bit.lock"
    original = lock.read_bytes()
    (root / "tests").mkdir()
    slow, fail, ok = "tests/a wait_test.goose", "tests/b_exit_test.goose", "tests/z 好_test.goose"
    (root / slow).write_text(WAITER)
    (root / "marker.py").write_text(MARKER)
    (root / fail).write_text('fn main() { print("ordinary failure"); exit(124); }\n')
    (root / ok).write_text('fn main() { print("later test"); }\n')
    base = [bit, "test", "--locked", "--offline", "--project", root / "bit.project"]

    def suite(*args, code=1):
        return run([*base, *args], work, env, expected_code=code, timeout=60)

    for args in [(), ("0",), ("-1",), ("+2",), ("1ms",), ("2147483648",), ("",),
                 ("1", "--timeout-ms", "2"), ("1", "--list"), ("1", "--json")]:
        r = suite("--timeout-ms", *args)
        assert not r.stdout and b"--timeout-ms" in r.stderr, r
    for args in [("--json", "--json=2"), ("--json=2", "--json"), ("--json=3",)]:
        r = suite(*args)
        assert not r.stdout and b"invalid" in r.stderr, r
    listing = json.loads(suite("--list", "--json=2", code=0).stdout)
    assert listing == dict(format=2, mode="list", tests=[dict(path=p) for p in (slow, fail, ok)])
    for backend, limit in [("--jit", 2000), ("--native", 6000)]:
        # A directly inherited read-only stderr cannot deliver the child's
        # output. A successful report here would silently lose diagnostics.
        with lock.open("rb") as ro:
            r = subprocess.run([*base, backend, "--timeout-ms", str(limit), "--json=2", ok],
                               cwd=work, env=env, stdout=subprocess.PIPE, stderr=ro, timeout=30)
            assert r.returncode == 1 and not r.stdout, r
        # Warm compiler and runtime caches before measuring. The same source
        # returns immediately until armed.
        warm = suite(backend, "--json", slow, code=0)
        assert json.loads(warm.stdout)["format"] == 1
        (root / "armed").touch()
        r = suite(backend, "--timeout-ms", str(limit), "--json=2", ok, slow, fail, slow)
        assert json.loads(r.stdout) == dict(format=2, mode="run", passed=1, failed=2, tests=[
            dict(path=slow, status="timeout", exit_code=None, timeout_ms=limit),
            dict(path=fail, status="failed", exit_code=124),
            dict(path=ok, status="passed", exit_code=0)]), r
        assert b"ordinary failure" in r.stderr and b"later test" in r.stderr, r
        assert (root / "started").exists(), r
        (root / "release").touch()
        time.sleep(0.5)
        assert not (root / "survived").exists(), backend
        for path in ("started", "release", "armed"):
            (root / path).unlink()
        print(backend, "timeout, ordinary exit 124, pass, child cleanup verified", flush=True)

    nested_timeout(bit, work, root, env, slow)
    # The native build lock is part of the file's budget.
    guard, = (work / "cache").rglob(f"{Path(slow).stem}-*/test.lock")
    with guard.open("r+b") as stream:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
        r = suite("--native", "--timeout-ms", "150", slow)
        assert r.stdout.splitlines() == [f"FAIL {slow} (timeout after 150 ms)".encode(), b"0 passed, 1 failed"], r
    suite("--native", "--timeout-ms", "2147483647", slow, code=0)
    if os.name != "nt":
        shared_budget(bit, work, root, env, slow)

    # Leave the diagnostics pipe unread until the driver exits. The worker
    # must block on that pipe without blocking the driver's deadline.
    (root / slow).write_text('fn main() { while true { print("fill the pipe"); } }\n')
    with subprocess.Popen([*base, "--timeout-ms", "1000", "--json=2", slow],
                          cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        try:
            assert p.wait(timeout=15) == 1
        except subprocess.TimeoutExpired:
            p.kill()
            raise
        out, err = p.communicate(timeout=5)
        assert b"fill the pipe" in err and json.loads(out)["tests"] == [
            dict(path=slow, status="timeout", exit_code=None, timeout_ms=1000)], (out, err[:100])

    assert lock.read_bytes() == original
    (root / slow).write_text('import os;\nfn main() { assert(append_file("bit.lock", "\\n")); '
                             'sleep_ms(10000); print("finished sleep"); }\n')
    # The file budget includes JIT startup. Allow the worker to reach the
    # edit on a busy host, then prove it timed out before the snapshot check.
    edit_budget = 3000
    start = time.monotonic()
    r = suite("--timeout-ms", str(edit_budget), "--json=2")
    assert time.monotonic() - start >= edit_budget / 1000 and b"finished sleep" not in r.stderr, r
    assert not r.stdout and b"manifest or lock changed" in r.stderr and b"later test" not in r.stderr, r
    assert lock.read_bytes() == original + b"\n"
    lock.write_bytes(original)
    (root / "main.goose").write_text("fn main() { missing_app_symbol(); }\n")
    r = suite("--timeout-ms", "1000", "--json=2")
    assert not r.stdout and b"missing_app_symbol" in r.stderr, r


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit project test timeouts passed")

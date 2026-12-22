"""Exercise bit dev against real project edits and redirected output."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


def replace(path, data, *, keep_time=False):
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_bytes(data)
    if keep_time:
        before = path.stat()
        os.utime(tmp, ns=(before.st_atime_ns, before.st_mtime_ns))
    deadline = time.monotonic() + 2
    while True:
        try:
            tmp.replace(path)
            return
        except PermissionError:
            # Windows may deny renaming while a check has the file open.
            if os.name != "nt" or time.monotonic() >= deadline:
                raise
            time.sleep(0.005)


@contextmanager
def session(bit, env, cwd, *args):
    # Keep logs outside the project. Regular files cannot block the child
    # when stderr is busy, and expose a forgotten flush under redirection.
    out, err = cwd.parent / "out.log", cwd.parent / "err.log"
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with out.open("wb") as stdout, err.open("wb") as stderr:
        proc = subprocess.Popen([bit, "dev", *args], cwd=cwd, env=env,
                                stdout=stdout, stderr=stderr, creationflags=flags)
    try:
        yield proc, out, err
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        assert proc.wait(timeout=5) == 0, (args, proc.returncode, err.read_bytes()[-1500:])
        assert b"bit dev: scans=" in err.read_bytes()
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


@contextmanager
def watch(bit, env, cwd, *args):
    offset = count = 0

    def expect(error=None, *, quiet=False, repair=None):
        nonlocal offset, count
        deadline = time.monotonic() + (0.40 if quiet else 10)
        settling = None
        while True:
            lines = out.read_bytes().splitlines()[count:]
            if proc.poll() is not None:
                raise AssertionError((args, proc.returncode, lines, err.read_bytes()[-1500:]))
            if quiet:
                assert not lines, (args, lines)
                if time.monotonic() >= deadline:
                    break
            elif repair:
                # Save again after "checking". Either snapshot may have
                # been checked, but the last result must be successful.
                if lines and settling is None:
                    repair()
                    settling = time.monotonic() + 0.40
                if settling and time.monotonic() >= settling and lines[-1] == b"bit dev: ok":
                    assert lines[::2] == [b"bit dev: checking"] * (len(lines) // 2), lines
                    assert all(s in (b"bit dev: failed", b"bit dev: ok") for s in lines[1::2]), lines
                    break
            elif len(lines) >= 2:
                expected = b"bit dev: failed" if error else b"bit dev: ok"
                assert lines == [b"bit dev: checking", expected], (args, lines, err.read_bytes()[-1500:])
                break
            if not quiet and time.monotonic() >= deadline:
                raise AssertionError(("missing check", args, lines, err.read_bytes()[-1500:]))
            time.sleep(0.01)
        count += len(lines)
        diagnostics = err.read_bytes()
        if error:
            assert error in diagnostics[offset:], (error, diagnostics[offset:])
        offset = len(diagnostics)

    with session(bit, env, cwd, "--check", *args) as (proc, out, err):
        yield expect


@contextmanager
def execute(bit, env, cwd, *args, timeout=15):
    # Controller events go to stderr. Only the child's output goes to stdout.
    out_offset = err_offset = 0

    def expect(code=0, output=(), diagnostic=b"", *, quiet=False):
        nonlocal out_offset, err_offset
        deadline = time.monotonic() + (0.4 if quiet else timeout)
        done = b"bit dev: failed" if code is None else f"bit dev: exited {code}".encode()
        while True:
            new_err = err.read_bytes()[err_offset:]
            new_out = out.read_bytes()[out_offset:]
            if proc.poll() is not None:
                raise AssertionError((args, proc.returncode, new_out, new_err))
            if quiet:
                assert not new_err and not new_out, (new_out, new_err)
                if time.monotonic() >= deadline:
                    return
            elif done in new_err.splitlines():
                stage = b"bit dev: testing" if "--test" in args else b"bit dev: running"
                events = [line for line in new_err.splitlines() if line.startswith(b"bit dev: ")]
                expected = [b"bit dev: checking", done] if code is None else [b"bit dev: checking", stage, done]
                assert events == expected, new_err
                assert diagnostic in new_err and new_out.splitlines() == list(output), (new_out, new_err)
                out_offset += len(new_out)
                err_offset += len(new_err)
                return
            elif time.monotonic() >= deadline:
                raise AssertionError((args, done, new_out, new_err))
            time.sleep(0.01)

    with session(bit, env, cwd, *args) as (proc, out, err):
        yield expect


def interrupt_git(bit, app, env):
    # Stop during the supervisor's own offline verification, before it
    # starts the application. Killing only the Git wrapper leaves its child.
    wrapper = app / "git"
    wrapper.write_bytes(b'#!/bin/sh\n"$TEST_PYTHON" -I wait.py &\nwait\n')
    wrapper.chmod(0o755)
    (app / "wait.py").write_text("""from pathlib import Path
import time
Path("ready").touch()
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    if Path("release").exists():
        Path("survived").touch()
        break
    time.sleep(.01)
""", encoding="utf-8")
    blocked = dict(env, TEST_PYTHON=sys.executable, PATH=str(app) + os.pathsep + env["PATH"])
    try:
        with session(bit, blocked, app) as (proc, _, err):
            deadline = time.monotonic() + 10
            while not (app / "ready").exists():
                assert proc.poll() is None and time.monotonic() < deadline, err.read_bytes()
                time.sleep(.01)
    finally:
        (app / "release").touch()
        time.sleep(.3)
    assert not (app / "survived").exists()


def check_git(bit, work):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(SUNBIT_HOME=str(work / "git home"), GIT_ALLOW_PROTOCOL="file",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    env.pop("SUNBIT_CACHE_DIR", None)
    repo, app = work / "dep", work / "git project"
    repo.mkdir()
    app.mkdir()

    def run(*args):
        subprocess.run(args, cwd=app, env=env, stdout=subprocess.DEVNULL, check=True, timeout=30)

    (repo / "dep.goose").write_bytes(b"namespace dep; fn answer() -> i32 { return 42; }\n")
    run("git", "-C", repo, "init", "-q")
    run("git", "-C", repo, "add", "dep.goose")
    run("git", "-C", repo, "-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "dep")
    (app / "bit.project").write_text('format = 1; name = "app"; entry = "main.goose";\n'
                                     f'git = [["dep", "{repo.as_uri()}", "HEAD"]];\n', encoding="utf-8")
    entry = app / "main.goose"
    entry.write_bytes(b"import dep; fn main() { print(dep::answer()); }\n")
    run(bit, "lock")
    # Cache settings alone do not trigger a check. The next save must
    # resolve the same checkout in the supervisor and the run worker.
    run(bit, "cache", "dir", "--set", work / "empty")
    with execute(bit, env, app) as expect:
        expect(None, [], b"bit fetch")
        run(bit, "cache", "dir", "--reset")
        replace(entry, entry.read_bytes() + b"// saved\n")
        expect(0, [b"42"])
    if os.name == "posix":
        # The same ".." after a symlink names different directories with
        # and without lexical normalization. Execute outside the project.
        (work / "git home" / "child").mkdir()
        runner = work / "git runner"
        runner.mkdir()
        (runner / "alias").symlink_to(work / "git home" / "child")
        linked = dict(env, SUNBIT_HOME="alias/..")
        for mode, output in [((), b"42"), (("--test",), b"0 passed, 0 failed")]:
            with execute(bit, linked, runner, *mode, "--project", app / "bit.project") as expect:
                expect(0, [output])
        interrupt_git(bit, app, env)


def check(bit, work):
    app = work / "示例 app"
    env = dict(os.environ, SUNBIT_HOME=str(work / "home"), SUNBIT_CACHE_DIR=str(app / "cache"),
               GIT_ALLOW_PROTOCOL="")

    def run(*args, cwd=app, code=0):
        p = subprocess.run([bit, *args], cwd=cwd, env=env, capture_output=True, timeout=15)
        assert p.returncode == code, (args, p)
        return p.stdout

    run("init", "--with-tests", app, cwd=work)
    help_text = run("dev", "--help")
    assert run("help", "dev") == help_text
    for flag in ("--check", "--test", "--project", "--locked", "--offline", "--vendored"):
        assert flag.encode() in help_text, flag
    for options in (("--check", "--test"), ("--test", "--check"), ("--test", "--test"),
                    ("--test", "main.goose"), ("--test", "tests/../other_test.goose"),
                    ("--test", "tests/sub/nested_test.goose"), ("tests/x_test.goose",),
                    ("--test", "tests/x_test.goose", "--"), ("--check", "tests/x_test.goose"),
                    ("--test", "--"), ("--test", "--timeout-ms", "50"), ("--run",),
                    ("--check", "--project"), ("--check", "--vendored="),
                    ("--check", "main.goose"), ("--check", "--unknown"), ("--check", "--check"),
                    ("--check", "--offline", "--offline"), ("--check", "--"), ("--check", "--locked", "--locked")):
        run("dev", *options, code=1)

    for shell in ("bash", "zsh", "fish", "powershell"):
        completion = run("completion", shell)
        assert b"dev" in completion and b"--vendored[=DIR]" not in completion

    module = app / "logic.goose"
    source = module.read_bytes()
    broken = source.replace(b"a + b", b"a + z")
    assert source != broken and len(source) == len(broken)
    lock = app / "bit.lock"
    original = lock.read_bytes()
    stamp = lock.stat().st_mtime_ns
    manifest = app / "bit.project"
    with watch(bit, env, app) as expect:
        expect()
        # A save may keep the old size and timestamp.
        old = module.stat()
        module.write_bytes(broken)
        os.utime(module, ns=(old.st_atime_ns, old.st_mtime_ns))
        expect(b"logic.goose")
        replace(module, source)
        expect()
        module.unlink()
        expect(b"logic")
        module.write_bytes(source)
        expect()
        replace(module, broken)
        expect(repair=lambda: replace(module, source))
        expect(quiet=True)
        for i in range(10):
            module.write_bytes(source + f"// save {i}\n".encode())
        expect()
        for name in ("build/generated.goose", "cache/old.goose", ".logic.goose.swp",
                     "logic.goose~", "other/bit.project", "other/main.goose"):
            path = app / name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(b"unrelated")
        expect(quiet=True)
        assert lock.read_bytes() == original and lock.stat().st_mtime_ns == stamp
        for name, diagnostic in (("main.build", b"main.build"), (".bit.edit.pending", b"unfinished")):
            extra = app / name
            replace(extra, b"invalid")
            expect(diagnostic)
            extra.unlink()
            expect()
        if hasattr(os, "mkfifo"):
            # Opening a pipe without a writer can block both rechecks and SIGINT.
            pipe = app / ".pipe"
            os.mkfifo(pipe)
            pipe.replace(module)
            expect(b"regular file")
            replace(module, source)
            expect()
        replace(lock, b"invalid")
        expect(b"bit.lock")
        assert lock.read_bytes() == b"invalid"
        replace(lock, original)
        expect()

    # Start outside the project, without its manifest or lock. An explicit repair
    # should make this a valid project again.
    lock.unlink()
    runner = work / "runner"
    runner.mkdir()
    config = manifest.read_bytes()
    manifest.unlink()
    with watch(bit, env, runner, "--project", manifest, "--offline", "--locked") as expect:
        expect(b"bit.project")
        replace(manifest, config)
        expect(b"bit.lock")
        assert not lock.exists()
        lock.write_bytes(original)
        expect()

    # Switch between two independent path packages with the same import name.
    for name in ("first", "second"):
        run("init", "--lib", "--name", "calc", name, cwd=work)
    first, second = (work / name / "calc.goose" for name in ("first", "second"))
    library = first.read_bytes()
    (app / "main.goose").write_bytes(b"import calc;\nfn main() { print(calc::answer()); }\n")
    run("add", "calc", "--path", "../first", "--offline")
    current = manifest.read_bytes(), lock.read_bytes()
    switched = tuple(data.replace(b"../first", b"../second") for data in current)
    assert all(a != b for a, b in zip(current, switched))
    with watch(bit, env, runner, "--project", manifest, "--offline") as expect:
        expect()
        local = app / "calc.goose"
        replace(local, library)
        expect(b"both a file")
        local.unlink()
        expect()
        first.write_bytes(b"broken")
        expect(b"calc.goose")
        replace(first, library)
        expect()
        replace(manifest, switched[0])
        expect(b"lock")
        assert lock.read_bytes() == current[1]
        replace(lock, switched[1])
        expect()
        first.write_bytes(b"detached")
        module.write_bytes(b"detached")
        expect(quiet=True)
        second.unlink()
        expect(b"calc")
        replace(second, library)
        expect()
        assert lock.read_bytes() == switched[1]

    for directory, flag in (("vendor", "--vendored"), ("local export", "--vendored=local export")):
        run("vendor", "--locked", "--offline", "--output", directory)
        marker = app / directory / "FORMAT"
        data = marker.read_bytes()
        with watch(bit, env, runner, "--project", manifest, flag) as expect:
            expect()
            replace(marker, b"invalid")
            expect(b"vendor")
            replace(marker, data)
            expect()
            for name in ("src", "objects"):
                subtree = marker.parent / name
                subtree.rmdir()
                expect(b"vendor")
                subtree.mkdir()
                expect()
            if os.name == "posix":
                # A verified export rejects links, including links to the
                # original bytes. Recovery must not require a source edit.
                for target in (marker, marker.parent / "src", marker.parent / "objects", marker.parent):
                    saved = work / "original"
                    target.rename(saved)
                    target.symlink_to(saved)
                    expect(b"vendor")
                    target.unlink()
                    saved.rename(target)
                    expect()

    # A short-lived application must run only once per save, even on a
    # runtime failure. The ordinary command remains a one-shot invocation.
    client = work / "运行 app"
    run("init", client, cwd=work)
    (client / "marker").touch()
    entry = client / "main.goose"
    source = b'''import os;
fn main() {
    assert(file_exists("marker"));
    for arg in args()[1..] { print(arg); }
    write_stderr("from app\\n");
    print("version 1");
}
'''
    entry.write_bytes(source)
    lock = client / "bit.lock"
    original, stamp = lock.read_bytes(), lock.stat().st_mtime_ns
    with execute(bit, env, client) as expect:
        expect(0, [b"version 1"], b"from app")
        replace(entry, b"fn main() { assert(false); }\n")
        expect(1, [], b"assert failed")
        expect(quiet=True)
        replace(entry, b"fn main() { missing_function(); }\n")
        expect(None, [], b"missing_function")
        expect(quiet=True)
        replace(entry, source.replace(b"version 1", b"version 2"))
        expect(0, [b"version 2"], b"from app")

    params = ("中文 参数", "--offline", "x y")
    output = [arg.encode() for arg in params] + [b"version 1"]
    replace(entry, source.replace(b"\n}", b"\n    exit(9);\n}"))
    assert run("run", "--locked", "--offline", "--", *params, cwd=client, code=9).splitlines() == output
    run("vendor", "--locked", "--offline", "--output", "local export", cwd=client)
    selected = ("--project", client / "bit.project", "--offline", "--locked")
    marker = client / "local export" / "FORMAT"
    saved = marker.read_bytes()
    with execute(bit, env, runner, *selected, "--vendored=local export", "--", *params) as expect:
        expect(9, output, b"from app")
        replace(marker, b"broken")
        expect(None, [], b"vendor")
        replace(marker, saved)
        expect(9, output)
        expect(quiet=True)
    assert lock.read_bytes() == original and lock.stat().st_mtime_ns == stamp

    # Tests can be added to an empty project while watching. Their local
    # modules and path dependencies are not reachable from main.goose.
    run("init", "--lib", "oracle", cwd=work)
    external = work / "oracle" / "oracle.goose"
    run("add", "oracle", "--test", "--path", "../oracle", "--offline", cwd=client)
    original, stamp = lock.read_bytes(), lock.stat().st_mtime_ns
    tests = client / "tests"
    test, helper = tests / "sample_test.goose", tests / "helper.goose"
    passed = [b"ok tests/sample_test.goose", b"1 passed, 0 failed"]
    failed = [b"FAIL tests/sample_test.goose (exit 1)", b"0 passed, 1 failed"]
    empty = [b"0 passed, 0 failed"]
    with execute(bit, env, runner, "--test", *selected) as expect:
        expect(0, empty)
        tests.mkdir()
        local = b"namespace helper;\nfn answer() -> i64 { return 42; }\n"
        replace(helper, local)
        replace(test, b"import oracle;\nimport .helper;\n"
                      b"fn main() { assert(oracle::answer() == helper::answer()); }\n")
        expect(0, passed)
        replace(helper, local.replace(b"42", b"43"))
        expect(1, failed, b"assert failed")
        expect(quiet=True)
        replace(external, external.read_bytes().replace(b"42", b"43"))
        expect(0, passed)
        assert run("test", *selected).splitlines() == passed
        test.unlink()
        expect(0, empty)
        replace(helper, b"detached")
        expect(quiet=True)

    # The filter is relative to the selected manifest even from outside
    # the project. Missing roots stay selected, including at startup.
    first = tests / "a space_test.goose"
    other = tests / "unselected_test.goose"
    chosen = (r".\tests\sample_test.goose", "./tests/a space_test.goose",
              "tests/sample_test.goose", "tests/a space_test.goose")
    pair = [b"ok tests/a space_test.goose", passed[0], b"2 passed, 0 failed"]
    other.write_bytes(b"invalid")
    replace(helper, local.replace(b"42", b"43"))
    with execute(bit, env, runner, "--test", *selected, *chosen) as expect:
        expect(None, diagnostic=b"test entry not found: tests/a space_test.goose")
        replace(first, b"fn main() {}\n")
        expect(None, diagnostic=b"test entry not found: tests/sample_test.goose")
        replace(test, b"import oracle;\nimport .helper;\n"
                      b"fn main() { assert(oracle::answer() == helper::answer()); }\n")
        expect(0, pair)
        assert run("test", *selected, *chosen).splitlines() == pair
        replace(other, b"still invalid")
        expect(quiet=True)
        other.unlink()
        expect(quiet=True)
        replace(other, b"invalid")
        expect(quiet=True)
        replace(helper, local)
        expect(1, [pair[0], failed[0], b"1 passed, 1 failed"], b"assert failed")
        replace(external, external.read_bytes().replace(b"43", b"42"))
        expect(0, pair)
        moved = test.with_name("moved_test.goose")
        test.rename(moved)
        expect(None, diagnostic=b"test entry not found: tests/sample_test.goose")
        expect(quiet=True)
        moved.rename(test)
        expect(0, pair)
        # An unselected entry can still be a dependency of a selected one.
        replace(first, b"import .unselected_test;\nfn main() { assert(unselected_test::ok()); }\n")
        expect(None, diagnostic=b"unselected_test.goose")
        replace(other, b"namespace unselected_test;\nfn ok() -> bool { return true; }\n")
        expect(0, pair)
        replace(first, b"fn main() {}\n")
        expect(0, pair)
        replace(other, b"detached")
        expect(quiet=True)

        if os.name != "nt":
            # Directory discovery can fail twice in a row for different
            # reasons. Keep the first invalid name stable until it changes.
            bad = tests / r"z\bad_test.goose"
            invalid = tests / r"a\bad_test.goose"
            bad.touch()
            expect(None, diagnostic=bad.name.encode())
            invalid.touch()
            expect(None, diagnostic=invalid.name.encode())
            expect(quiet=True)
            invalid.unlink()
            expect(None, diagnostic=bad.name.encode())
        parked = client / "parked-tests"
        tests.rename(parked)
        tests.touch()
        expect(None, diagnostic=b"expected a tests directory")
        expect(quiet=True)
        if os.name != "nt":
            (parked / bad.name).unlink()
        tests.unlink()
        parked.rename(tests)
        expect(0, pair)
    assert lock.read_bytes() == original and lock.stat().st_mtime_ns == stamp

    # A restart must use the new native library even for a header-only
    # change or a C source replaced with identical size and timestamps.
    native = work / "native app"
    run("init", native, cwd=work)
    (native / "main.goose").write_bytes(b"extern fn value() -> i32; fn main() { print(value()); }\n")
    (native / "main.build").write_bytes(b'c_sources = ["part.c"];\nc_headers = ["part.h"];\n')
    header, impl = native / "part.h", native / "part.c"
    header.write_bytes(b"#define BASE 1\n")
    body = b'#include "part.h"\nint value(void) { return BASE + 0; }\n'
    impl.write_bytes(body)
    native_env = dict(env, SUNBIT_CACHE_DIR=str(work / "native cache"))
    with execute(bit, native_env, native, timeout=60) as expect:
        expect(0, [b"1"])
        replace(header, b"#define BASE 2\n")
        expect(0, [b"2"])
        replace(impl, body.replace(b"+ 0", b"+ 1"), keep_time=True)
        expect(0, [b"3"])
        replace(header, b"#error broken_header\n")
        expect(1, [], b"broken_header")
        expect(quiet=True)
        replace(header, b"#define BASE 3\n")
        expect(0, [b"4"])
    check_git(bit, work)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--console", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name == "nt" and not args.console:
        # The test runner may have no console (CI). Deliver CTRL_BREAK only
        # to the watcher group in this controller's disposable console.
        result = subprocess.run([sys.executable, "-I", __file__, "--exe", args.exe, "--console"],
                                creationflags=subprocess.CREATE_NEW_CONSOLE, capture_output=True, timeout=450)
        assert result.returncode == 0, (result.stdout, result.stderr)
    else:
        with TemporaryDirectory(prefix="Sunbit dev ") as tmp:
            check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit dev checks passed")

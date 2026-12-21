"""Exercise bit dev --check against real project edits and redirected output."""
import argparse
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
import time


def replace(path, data):
    tmp = path.with_name("." + path.name + ".tmp")
    tmp.write_bytes(data)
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
def watch(bit, env, cwd, *args):
    # Keep logs outside the project. Regular files cannot block the child
    # when stderr is busy, and expose a forgotten flush under redirection.
    out, err = cwd.parent / "out.log", cwd.parent / "err.log"
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with out.open("wb") as stdout, err.open("wb") as stderr:
        proc = subprocess.Popen([bit, "dev", "--check", *args], cwd=cwd, env=env,
                                stdout=stdout, stderr=stderr, creationflags=flags)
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

    try:
        yield expect
        proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        assert proc.wait(timeout=5) == 0, (args, proc.returncode, err.read_bytes()[-1500:])
        assert b"bit dev: scans=" in err.read_bytes()[offset:]
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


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
    for flag in ("--check", "--project", "--locked", "--offline", "--vendored"):
        assert flag.encode() in help_text, flag
    for options in ((), ("--run",), ("--check", "--project"), ("--check", "--vendored="),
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--console", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.name == "nt" and not args.console:
        # The test runner may have no console (CI). Deliver CTRL_BREAK only
        # to the watcher group in this controller's disposable console.
        result = subprocess.run([sys.executable, "-I", __file__, "--exe", args.exe, "--console"],
                                creationflags=subprocess.CREATE_NEW_CONSOLE, capture_output=True, timeout=150)
        assert result.returncode == 0, (result.stdout, result.stderr)
    else:
        with TemporaryDirectory(prefix="Sunbit dev ") as tmp:
            check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit dev checks passed")

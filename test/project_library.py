"""Create a standalone Sunbit library, test it, and consume it by path and commit."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from packidx_cli import run
from project_edit import definition


def check_init(bit, work, env):
    def init(*args, code=1):
        return run([bit, "init", *args], cwd=work, env=env, code=code)

    help_text = init("--help", code=0).stdout
    assert b"bit init --lib" in help_text and b"--name NAME" in help_text
    for shell in ("bash", "zsh", "fish", "powershell"):
        script = run([bit, "completion", shell], cwd=work, env=env).stdout
        for opt in (b"lib", b"name"):
            assert any(b"init" in line and opt in line for line in script.splitlines()), shell
    for bad in ("fn", "i64", "two words", "1st", "a/b", "lib-name", "main", "Main", "aux", "COM1", "中文"):
        result = init("--lib", "--name", bad, "bad")
        assert b"invalid library name" in result.stderr and not (work / "bad").exists(), result
    for args in (["--lib", "--lib"], ["--lib", "--name"], ["--name", "pkg"],
                 ["--lib", "--name", ""], ["--lib", "--name", "a", "--name", "b"],
                 ["--lib", "first", "second"], ["--lib", "--offline"]):
        assert b"usage:" in init(*args).stderr
    assert not (work / "first").exists()
    assert b"--name" in init("--lib", "中文 目录").stderr
    assert not (work / "中文 目录").exists()

    root = work / "blocked"
    root.mkdir()
    (root / "README.md").write_bytes(b"keep")
    tests = root / "tests"
    tests.mkdir()
    for name in ("blocked.goose", "bit.lock", "bit.project", "tests/blocked_test.goose",
                 ".bit.edit.pending", "blocked.build"):
        path = root / name
        path.write_bytes(b"existing")
        assert b"already exists" in init("--lib", root).stderr
        assert path.read_bytes() == b"existing"
        path.unlink()
        assert not list(tests.iterdir()) and set(root.iterdir()) == {tests, root / "README.md"}
    # The sidecar follows the import name, even with an explicit --name.
    sidecar = root / "custom.build"
    sidecar.write_bytes(b"unrelated")
    assert b"custom.build" in init("--lib", "--name", "custom", root).stderr
    assert sidecar.read_bytes() == b"unrelated" and not (root / "bit.project").exists()
    sidecar.unlink()
    tests.rmdir()
    tests.write_bytes(b"unrelated")
    assert b"tests directory" in init("--lib", root).stderr and tests.read_bytes() == b"unrelated"
    tests.unlink()
    if os.name == "posix":
        import resource
        import signal

        other = work / "untouched"
        other.mkdir()
        tests.symlink_to(other, target_is_directory=True)
        assert b"tests directory" in init("--lib", root).stderr and not list(other.iterdir())
        tests.unlink()
        tests.mkdir()
        dangling = tests / "blocked_test.goose"
        dangling.symlink_to(other / "missing")
        init("--lib", root)
        assert dangling.is_symlink() and not dangling.exists()
        dangling.unlink()

        def short_write():
            resource.setrlimit(resource.RLIMIT_FSIZE, (80, 80))
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)

        # The documented library entry exceeds the limit. The shorter app
        # entry fits, so also exercise rollback after a truncated lock.
        for flags, failed in ((["--lib"], b".goose"), ([], b"bit.lock")):
            for target in ("partial", "blocked"):
                result = subprocess.run([bit, "init", *flags, target], cwd=work, env=env, capture_output=True,
                                        preexec_fn=short_write, timeout=30)
                assert result.returncode == 1 and b"could not write" in result.stderr and failed in result.stderr, result
                assert not (work / "partial").exists()
                assert set(root.iterdir()) == {tests, root / "README.md"} and not list(tests.iterdir())
        if os.geteuid() != 0:
            tests.chmod(0o555)
            try:
                assert b"cannot create tests/" in init("--lib", root).stderr
            finally:
                tests.chmod(0o755)
            assert set(root.iterdir()) == {tests, root / "README.md"}
    tests.mkdir(exist_ok=True)
    (tests / "notes.txt").write_bytes(b"notes")
    # Different import names must still contend for one project.
    procs = [subprocess.Popen([bit, "init", "--lib", "--name", name], cwd=root, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) for name in ("first", "second")]
    for proc in procs:
        proc.communicate(timeout=30)
    assert sorted(p.returncode for p in procs) == [0, 1]
    name = json.loads((root / "bit.lock").read_bytes())["project"]["name"]
    assert {p.name for p in root.iterdir()} == {"tests", "bit.lock", "bit.project", "README.md", name + ".goose"}
    assert {p.name for p in tests.iterdir()} == {"notes.txt", name + "_test.goose"}
    assert (root / "README.md").read_bytes() == b"keep" and (tests / "notes.txt").read_bytes() == b"notes"
    run([bit, "test", "--locked", "--offline"], cwd=root, env=env)
    print("Library initialization: names, collisions, concurrent writers and preserved files passed")


def check_consumers(bit, work, env):
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    flags = ["--locked", "--offline"]

    def command(folder, *args, code=0, settings=offline):
        return run([bit, *args], cwd=folder, env=settings, code=code)

    lib = work / "计算 库"
    command(work, "init", "--lib", "--name", "calc", lib)
    entry, test = lib / "calc.goose", lib / "tests/calc_test.goose"
    files = {p: p.read_bytes() for p in lib.rglob("*") if p.is_file()}
    assert set(files) == {entry, test, lib / "bit.project", lib / "bit.lock"}
    command(lib, "init", "--lib", "--name", "calc", code=1)
    assert all(p.read_bytes() == data for p, data in files.items())
    command(lib, "check", *flags)
    command(lib, "lock", "--offline")
    assert (lib / "bit.lock").read_bytes() == files[lib / "bit.lock"]
    assert command(lib, "test", *flags, "--list").stdout.splitlines() == [b"tests/calc_test.goose"]
    assert b"1 passed, 0 failed" in command(lib, "test", *flags).stdout
    definition(bit, lib, offline, test, entry, entry=entry.name)

    # Only the library's test project has the fixture in scope.
    command(work, "init", "--lib", "oracle")
    command(lib, "add", "oracle", "--test", "--path", "../oracle", "--offline")
    (lib / "tests/reference_test.goose").write_text(
        "import calc;\nimport oracle;\nfn main() { assert(calc::answer() == oracle::answer()); }\n")
    lock = (lib / "bit.lock").read_bytes()
    graph = json.loads(lock)
    assert graph["format"] == 3 and not graph["application"]["packages"]
    assert [p["name"] for p in graph["tests"]["packages"]] == ["oracle"]
    entry.write_bytes(b"import oracle;\n" + files[entry])
    assert b"test-only package oracle" in command(lib, "check", *flags, code=1).stderr
    entry.write_bytes(files[entry])
    for backend in ("--jit", "--native"):
        assert b"2 passed, 0 failed" in command(lib, "test", backend, *flags).stdout
    assert (lib / "bit.lock").read_bytes() == lock

    def git(*args):
        return run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                   cwd=lib, env=env).stdout.decode().strip()

    git("init", "-q", "--object-format=sha1")
    git("add", "-f", "calc.goose", "tests", "bit.project", "bit.lock")
    git("commit", "-qm", "First library")
    commit = git("rev-parse", "HEAD")
    (work / "oracle").rename(work / "unavailable")
    apps = []
    for name in ("alpha", "beta", "pinned"):
        app = work / name
        command(work, "init", app)
        source = app / "main.goose"
        source.write_text("import calc;\nfn main() { print(calc::answer()); }\n")
        if name == "pinned":
            command(app, "add", "calc", "--git", lib.as_uri(), "--rev", commit, settings=env)
            checkout, = Path(env["SUNBIT_CACHE_DIR"]).glob(f"pkg/locked/*/*/sha1/{commit}")
            expected = checkout / "calc.goose"
        else:
            command(app, "add", "calc", "--path", "../" + lib.name, "--offline")
            expected = entry
        original = (app / "bit.lock").read_bytes()
        deps = json.loads(original)
        assert deps["roots"] == ["calc"] and [p["name"] for p in deps["packages"]] == ["calc"]
        if name == "pinned":
            assert deps["packages"][0]["commit"] == commit
        definition(bit, app, offline, source, expected)
        assert command(app, "run", *flags).stdout.splitlines() == [b"42"]
        apps.append((app, original))
    entry.write_text(entry.read_text().replace("42", "43"))
    git("commit", "-qam", "New working version")
    for app, original in apps:
        want = b"42" if app.name == "pinned" else b"43"
        assert command(app, "run", *flags).stdout.splitlines() == [want]
        native = app / ("client" + bit.suffix)
        command(app, "build", *flags, "-o", native)
        assert run([native], cwd=work, env=offline).stdout.splitlines() == [want]
        assert (app / "bit.lock").read_bytes() == original
    print("Library tests, CLI/LSP, two live path consumers and one pinned offline Git consumer passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    bit = parser.parse_args().exe.resolve()
    if not __debug__:
        raise RuntimeError("library checks require Python assertions")
    with TemporaryDirectory(prefix="Sunbit library ") as tmp:
        work = Path(tmp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SUNBIT_", "GOOSE_HOME"))}
        env.update(SUNBIT_HOME=str(work / "home"), SUNBIT_CACHE_DIR=str(work / "cache"),
                   GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file")
        check_init(bit, work, env)
        check_consumers(bit, work, env)

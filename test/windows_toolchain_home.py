"""Real MSVC discovery, cold and warm builds, and a native dependency on Windows."""
import json
import os
from pathlib import Path
import stat
import subprocess


def check_msvc_home(bit, goose, root):
    # Force discovery even in a developer prompt, where cl is already on PATH.
    env = dict(os.environ, GOOSE_CC="msvc", SUNBIT_TEST_MARKER="not-a-tool-setting")
    env.pop("SUNBIT_CACHE_DIR", None)
    env.pop("GOOSE_STDLIB", None)
    env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep)
                                  if p and not (Path(p.strip('"')) / "cl.exe").is_file())

    def run(*args, status=0):
        r = subprocess.run(args, cwd=project, env=env, capture_output=True, timeout=120)
        assert r.returncode == status, (args, r.returncode, r.stdout, r.stderr)
        return r

    def report(driver, home):
        info = json.loads(run(driver, "toolchain", "--json").stdout)
        assert Path(info["home"]) == home and info["cc"]["name"] == "msvc", info

    flags = ("--locked", "--offline")
    for folder, cache, binary, native in (
            ("app", "批次", "app.exe", False),
            ("工程 one", "ascii", "输出 one.exe", True),
            ("工程 two", "批次 cache", "输出 two.exe", True)):
        project = root / folder
        project.mkdir()
        home = root / cache
        env["SUNBIT_HOME"] = str(home)
        manifest = 'format = 1;\nname = "trial";\nentry = "main.goose";\n'
        source = "fn main() { print(42); }\n"
        if native:
            dep = project / "dep"
            dep.mkdir()
            (dep / "dep.goose").write_text("namespace dep;\nextern fn answer() -> i32;\n")
            (dep / "answer.c").write_text("int answer(void) { return 42; }\n")
            (dep / "dep.build").write_text('c_sources = ["answer.c"];\n')
            manifest += 'paths = [["dep", "dep"]];\n'
            source = "import dep;\nfn main() { print(dep::answer()); }\n"
            tests = project / "tests"
            tests.mkdir()
            (tests / "value_test.goose").write_text("import dep;\nfn main() { assert(dep::answer() == 42); }\n")
        (project / "bit.project").write_text(manifest)
        (project / "main.goose").write_text(source)
        run(bit, "lock", "--offline")
        lock = project / "bit.lock"
        original = lock.read_bytes()
        assert not (home / "toolchain").exists()
        exe = root / binary
        build = (bit, "build", *flags, "-o", exe)
        run(*build)
        assert run(exe).stdout.splitlines() == [b"42"]
        snapshot, = (home / "toolchain").glob("vcvars64-*.env")
        settings = snapshot.read_text(encoding="utf-8").upper()
        assert "SUNBIT_TEST_MARKER" not in settings and "SUNBIT_HOME=" not in settings
        obj, = (home / "build/runtime").rglob("goose_runtime.obj")
        cached = [snapshot, obj]
        if native:
            rsp, = (home / "build/pkg").rglob("link-msvc.rsp")
            cached.append(rsp)
        times = [p.stat().st_mtime_ns for p in cached]
        exe.unlink()
        run(*build)
        assert run(exe).stdout.splitlines() == [b"42"]
        report(bit, home)
        if native:
            result = run(bit, "test", *flags, "--native")
            assert b"1 passed, 0 failed" in result.stdout, result
            assert list((home / "build").rglob("test-program.exe"))
        assert times == [p.stat().st_mtime_ns for p in cached]
        assert lock.read_bytes() == original

    # Old snapshots contained the whole caller environment in its OEM code page.
    saved = snapshot.read_bytes()
    snapshot.write_bytes(b"# legacy\nSUNBIT_HOME=" + "批次".encode("gbk") + b"\n")
    run(*build)
    assert snapshot.read_bytes() == saved and lock.read_bytes() == original
    # A malformed current-generation value must not reach the UTF-8 CRT either.
    snapshot.write_bytes(saved + b"PATH=\xff\n")
    report(bit, home)
    assert snapshot.read_bytes() == saved
    # A failed refresh must leave the last valid generation usable.
    snapshot.chmod(stat.S_IREAD)
    try:
        error = run(bit, "toolchain", "--refresh", "--json", status=1).stderr.decode("utf-8")
        assert "cannot publish" in error and snapshot.as_posix() in error and "(error " in error, error
        assert snapshot.read_bytes() == saved and not snapshot.with_suffix(".env.tmp").exists()
        report(bit, home)
    finally:
        snapshot.chmod(stat.S_IWRITE)
    # A different inherited search path must invalidate a valid snapshot.
    env["PATH"] = str(root / "工具 bin") + os.pathsep + env["PATH"]
    report(bit, home)
    assert "工具 bin" in snapshot.read_text(encoding="utf-8")

    other = root / "旧版 cache"
    env["GOOSE_HOME"] = str(other)
    exe = root / "旧版.exe"
    run(goose, "build", "-o", exe, root / "app/main.goose")
    report(goose, other)
    assert run(exe).stdout.splitlines() == [b"42"]
    assert list((other / "build/runtime").rglob("goose_runtime.obj"))

    # A file occupying the directory works even when tests run as Administrator.
    for name in ("toolchain", "build"):
        blocked = root / ("不可写 " + name)
        blocked.mkdir()
        target = blocked / name
        target.write_bytes(b"keep")
        env["SUNBIT_HOME"] = str(blocked)
        error = run(*build, status=1).stderr.decode("utf-8")
        assert "cannot create" in error and target.as_posix() in error and "(error " in error, error
        assert target.read_bytes() == b"keep" and lock.read_bytes() == original

"""Select a shared cache independently of the user's toolchain configuration."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory


def check(bit, work, disk, previous=None):
    home = work / "home"
    home.mkdir()
    chosen = disk / "共享 cache"
    override = disk / "临时 override"
    goose = bit.with_name("goose" + bit.suffix)
    compiler = os.environ.get("GOOSE_CC") or ("msvc" if os.name == "nt" else "cc")
    config = home / "config"
    config.write_text(f'cc = "{compiler}";\n', encoding="utf-8")
    original_config = config.read_bytes()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "SUNBIT_", "GOOSE_"))}
    env.update(SUNBIT_HOME=str(home), GOOSE_HOME=str(work / "goose"), GIT_ALLOW_PROTOCOL="file",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def run(*args, cwd=work, settings=env, status=0, **kwargs):
        r = subprocess.run(args, cwd=cwd, env=settings, capture_output=True, timeout=120, **kwargs)
        assert r.returncode == status, (args, r.returncode, r.stdout, r.stderr)
        return r

    def cache(*args, **kwargs):
        return run(bit, "cache", "dir", *args, **kwargs)

    def report(directory, source, settings=env):
        r = cache(settings=settings).stdout.decode()
        assert f"source: {source}" in r and directory.as_posix() in r, r
        info = json.loads(run(bit, "toolchain", "--json", settings=settings).stdout)
        assert Path(info["home"]) == home and Path(info["cache_dir"]) == directory, info
        assert info["cache_source"] == source and info["cc"], info

    assert b"SUNBIT_CACHE_DIR" in run(bit, "help", "cache").stdout
    assert b"SUNBIT_CACHE_DIR" not in run(goose, "help").stdout
    for args in ([], ["dir", "--set"], ["dir", "--reset", "x"], ["dir", "--unknown"]):
        assert b"usage" in run(bit, "cache", *args, status=1).stderr
    assert b"absolute" in cache("--set", "relative", status=1).stderr
    assert b"conflicts" in cache("--set", home / "cache-dir", status=1).stderr
    assert not (home / "cache-dir").exists()
    report(home, "SUNBIT_HOME")

    # Start with a real home cache and lock. Rebuild without network access
    # after copying just the source tree to a different volume.
    repo = work / "dep"
    repo.mkdir()
    (repo / "dep.goose").write_text("namespace dep;\nextern fn answer() -> i32;\n")
    (repo / "dep.build").write_text('c_sources = ["answer.c"];\n')
    (repo / "answer.c").write_text("int answer(void) { return 42; }\n")
    run("git", "init", "-q", cwd=repo)
    run("git", "add", ".", cwd=repo)
    run("git", "-c", "user.name=Tests", "-c", "user.email=test@example.org", "commit", "-qm", "dep", cwd=repo)
    app = work / "app"
    app.mkdir()
    (app / "bit.project").write_text('format = 1;\nname = "first";\nentry = "main.goose";\n'
                                      f'git = [["dep", "{repo.as_uri()}", "HEAD"]];\n', encoding="utf-8")
    (app / "main.goose").write_text("import dep;\nfn main() { print(dep::answer()); }\n")
    (app / "tests").mkdir()
    (app / "tests/answer_test.goose").write_text("import dep;\nfn main() { assert(dep::answer() == 42); }\n")
    run(previous or bit, "lock", cwd=app)
    lock = app / "bit.lock"
    original = lock.read_bytes()
    flags = ("--locked", "--offline")
    binary = work / ("program" + bit.suffix)

    def build(driver=bit, project=app, settings=env):
        run(driver, "build", *flags, "-o", binary, cwd=project, settings=settings)
        assert run(binary).stdout.splitlines() == [b"42"]

    build(previous or bit)
    repo.rename(work / "offline")
    cache("--set", chosen)
    report(chosen, "setting")
    assert b"bit fetch" in run(bit, "check", *flags, cwd=app, status=1).stderr
    assert not (chosen / "config").exists()
    (chosen / "config").write_text('cc = "invalid-compiler";\n')
    shutil.copytree(home / "pkg", chosen / "pkg", symlinks=True)
    # An NTFS volume mounted by WSL may present every file as executable.
    # Verify rejection, then let Git re-probe the destination filesystem on
    # this copy only. A real content change must still fail offline.
    module, = (chosen / "pkg/locked").glob("*/*/*/*/dep.goose")
    if os.name != "nt" and module.stat().st_mode & 0o100:
        assert b"modified checkout" in run(bit, "check", *flags, cwd=app, status=1).stderr
        run("git", "init", "-q", cwd=module.parent)
    data = module.read_bytes()
    module.write_bytes(data + b"// changed\n")
    assert b"modified checkout" in run(bit, "check", *flags, cwd=app, status=1).stderr
    module.write_bytes(data)
    build()
    assert list((chosen / "build/runtime").rglob("goose_runtime.*"))
    assert list((chosen / "build/pkg").rglob("link-*.rsp"))
    assert lock.read_bytes() == original
    test = run(bit, "test", "--native", *flags, "--project", app / "bit.project",
               settings=dict(env, SUNBIT_HOME="home"))
    assert b"1 passed, 0 failed" in test.stdout
    assert list((chosen / "build").rglob("test-program" + bit.suffix))
    assert not list((home / "build").rglob("test-program" + bit.suffix))

    other = work / "other"
    shutil.copytree(app, other)
    manifest = other / "bit.project"
    manifest.write_text(manifest.read_text(encoding="utf-8").replace('"first"', '"second"'), encoding="utf-8")
    shared = dict(env, SUNBIT_HOME=str(work / "second home"), SUNBIT_CACHE_DIR=str(chosen), GOOSE_CC=compiler)
    run(bit, "lock", "--offline", cwd=other, settings=shared)
    build(project=other, settings=shared)
    assert not Path(shared["SUNBIT_HOME"]).exists()
    assert len(list((chosen / "pkg/locked").glob("*/*/*/*/dep.goose"))) == 1

    # --set and --reset change only the saved choice under an override.
    overridden = dict(env, SUNBIT_CACHE_DIR=str(override))
    cache("--reset", settings=overridden)
    report(override, "SUNBIT_CACHE_DIR", overridden)
    assert b"overrides" in cache("--set", chosen, settings=overridden).stdout
    assert b"bit fetch" in run(bit, "check", *flags, cwd=app, settings=overridden, status=1).stderr
    report(chosen, "setting")
    legacy = json.loads(run(goose, "toolchain", "--json", settings=overridden).stdout)
    assert Path(legacy["home"]) == Path(env["GOOSE_HOME"]) and "cache_dir" not in legacy
    if previous:
        build(previous)
    for bad in ("relative", str(config)):
        failure = run(bit, "build", *flags, cwd=app, settings=dict(env, SUNBIT_CACHE_DIR=bad), status=1)
        assert bad.replace("\\", "/") in failure.stderr.decode().replace("\\", "/"), failure

    setting = home / "cache-dir"
    saved = setting.read_bytes()
    marker = chosen / ".sunbit-cache-id"
    os.utime(marker, (1000000000, 1000000000))
    stamp = marker.stat().st_mtime_ns
    cache("--set", chosen)
    assert marker.stat().st_mtime_ns == stamp and setting.read_bytes() == saved
    broken = disk / "broken"
    broken.mkdir()
    bad_marker = broken / ".sunbit-cache-id"
    for record in (b"sunbit-cache-v1 \n", b"sunbit-cache-v1 invalid\n", b"sunbit-cache-v1 1\n2\n"):
        bad_marker.write_bytes(record)
        assert b"invalid cache marker" in cache("--set", broken, status=1).stderr
        assert bad_marker.read_bytes() == record and setting.read_bytes() == saved
        setting.write_bytes(record + broken.as_posix().encode() + b"\n")
        assert b"cache-dir" in cache(status=1).stderr
        setting.write_bytes(saved)
    bad_marker.unlink()
    if os.name != "nt":
        dangling = broken / "pkg"
        dangling.symlink_to(broken / "unmounted", target_is_directory=True)
        assert b"pkg" in cache("--set", broken, status=1).stderr
        assert b"pkg" in cache(settings=dict(env, SUNBIT_CACHE_DIR=str(dangling)), status=1).stderr
        assert setting.read_bytes() == saved and not bad_marker.exists()
        setting.unlink()
        setting.symlink_to(work / "missing-setting")
        assert b"cache-dir" in cache(status=1).stderr
        assert b"cache-dir" in run(bit, "check", *flags, cwd=app, status=1).stderr
        report(override, "SUNBIT_CACHE_DIR", overridden)
        cache("--reset")
        assert not setting.is_symlink()
        setting.write_bytes(saved)
    assert cache("--set", config, status=1).stderr
    cache("--set", override, settings=dict(env, SUNBIT_CACHE_DIR="relative"), status=1)
    assert setting.read_bytes() == saved
    # Fail publication after validating a writable target. Neither a short
    # write nor a failed rename may damage the previous saved selection.
    if os.name == "nt":
        import stat
        setting.chmod(stat.S_IREAD)
        try:
            failure = cache("--set", override, status=1)
        finally:
            setting.chmod(stat.S_IWRITE)
    else:
        import resource
        import signal

        def limit_settings():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            # The disk marker fits, the longer record containing the path does not.
            resource.setrlimit(resource.RLIMIT_FSIZE, (48, 48))

        failure = cache("--set", override, status=1, preexec_fn=limit_settings)
    assert setting.as_posix() in failure.stderr.decode() and not list(home.glob("cache-dir.*.tmp")), failure
    assert setting.read_bytes() == saved
    # The same path can be absent, an empty underlying mount point or a
    # different initialized cache. Never re-create data or use the home cache.
    displaced = disk / "displaced"
    chosen.rename(displaced)
    for replacement in ("absent", "empty", "different"):
        if replacement == "empty":
            chosen.mkdir()
        if replacement == "different":
            cache("--set", chosen, settings=dict(env, SUNBIT_HOME=str(work / "different")))
        error = run(bit, "build", *flags, cwd=app, status=1).stderr.decode()
        assert chosen.as_posix() in error and not (chosen / "build").exists(), error
        diagnostic, = json.loads(run(bit, "build", "--diagnostics", "json", *flags, cwd=app, status=1).stdout)
        assert chosen.as_posix() in diagnostic["message"], diagnostic
    cache("--reset")
    cache("--reset")
    report(home, "SUNBIT_HOME")
    build()
    assert lock.read_bytes() == original and config.read_bytes() == original_config
    assert (displaced / "build").is_dir() and (displaced / "pkg").is_dir()

    # Readers must only see complete settings during concurrent replacements.
    destinations = [disk / "one", disk / "two"]
    def select(i):
        cache("--set", destinations[i % 2])
        output = cache().stdout.decode()
        assert any(p.as_posix() in output for p in destinations), output
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(select, range(8)))
    assert not list(home.glob("cache-dir.*.tmp"))
    setting.write_bytes(b"broken\n")
    assert b"cache-dir" in cache(status=1).stderr
    report(override, "SUNBIT_CACHE_DIR", overridden)
    cache("--reset")
    assert not setting.exists()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--disk", type=Path, help="directory on a second volume for the new cache")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="bit-home-") as tmp, TemporaryDirectory(prefix="bit-disk-", dir=args.disk) as disk:
        check(args.exe.resolve(), Path(tmp).resolve(), Path(disk).resolve(),
              args.previous.resolve() if args.previous else None)
    print("Sunbit cache directory checks passed")

"""Exercise isolated, reviewed upgrades using only local repositories."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import time

from packidx_cli import run


def check(bit, work):
    app, index, lib = work / "示例 app", work / "index", work / "library"
    bridge, tests = work / "bridge", app / "tests"
    for directory in (app, index, lib, bridge, tests, app / "helpers"):
        directory.mkdir()
    cache = app / "local cache"
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
               SUNBIT_CACHE_DIR=str(cache), SUNBIT_HOME=str(work / "home"))

    def git(repo, *args):
        return run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                   cwd=repo, env=env).stdout.decode().strip()

    def commit(repo, message):
        git(repo, "add", "--force", ".")
        git(repo, "commit", "-qm", message)
        return git(repo, "rev-parse", "HEAD")

    for repo in (lib, index):
        git(repo, "init", "-q", "--object-format=sha1")
    (index / "registry.json").write_text('{"format": 1}')
    records = index / "packages/demojson"
    records.mkdir(parents=True)

    def publish(version, limit):
        (lib / "demojson.goose").write_text(
            f"namespace demojson;\nfn accepts_depth(depth: i64) -> bool {{ return depth <= {limit}; }}\n")
        oid = commit(lib, version)
        body = dict(name="demojson", version=version, url=lib.as_uri(), objectFormat="sha1", commit=oid)
        (records / (version + ".json")).write_text(json.dumps(body))
        commit(index, version)
        return oid

    first = publish("1.4.0", 64)
    (bridge / "bridge.goose").write_text("import demojson;\nnamespace bridge;\n"
                                         "fn ok() -> bool { return demojson::accepts_depth(32); }\n")
    (app / "helpers/helpers.goose").write_text("import demojson;\nnamespace helpers;\n"
                                               "fn low() -> bool { return demojson::accepts_depth(8); }\n")
    (app / "main.goose").write_text("import bridge;\nfn main() { print(bridge::ok()); }\n")
    test = tests / "depth_test.goose"
    test_body = ('import bridge;\nimport helpers;\nimport os;\nfn main() {\n'
                 '    assert(!file_exists("scratch.txt")); assert(append_file("scratch.txt", "ran"));\n'
                 '    assert(helpers::low());\n    assert(bridge::ok());\n}\n')
    test.write_text(test_body)
    manifest, lock = app / "custom.project", app / "bit.lock"
    config = ('format = 3; name = "sample"; entry = "main.goose";\n'
              'paths = [["bridge", "../bridge"], ["helpers", "helpers"]];\n'
              f'registries = [["team", "{index.as_uri()}"]];\n'
              'releases = [["demojson", "team", "1.4.0"]];\ntest_packages = ["helpers"];\n')
    manifest.write_text(config)
    project = ["--project", manifest.relative_to(work)]

    def command(verb, *args, code=0, settings=env):
        return run([bit, verb, *project, *args], cwd=work, env=settings, code=code)

    command("lock")
    original = lock.read_bytes()
    bad = publish("1.6.0", 16)

    def preview(*args, code=0, settings=env):
        before = lock.read_bytes(), lock.stat().st_mtime_ns, manifest.read_bytes()
        result = command("upgrade", "demojson", *args, code=code, settings=settings)
        assert (lock.read_bytes(), lock.stat().st_mtime_ns, manifest.read_bytes()) == before, result
        assert not (app / "scratch.txt").exists()
        assert not list((cache / "upgrade").iterdir()), result
        assert not list((cache / "build/prog").glob("*")), "preview left per-program builds in the shared cache"
        return result

    def verified(result):
        assert all(stage + b": passed" in result.stdout for stage in
                   (b"resolve", b"check", b"build", b"test jit", b"test native")), result
        match = re.search(rb"^preview ([a-f0-9]+)\r?$", result.stdout, re.M)
        assert match, result
        return match[1].decode()

    exact = preview()
    assert exact.stdout.count(b'release "1.4.0"') == 2 and bad.encode() not in exact.stdout, exact
    assert b"test native: passed" in exact.stdout
    manifest.write_text(config.replace("1.4.0", "^1.4.0"))
    command("lock", "--offline")
    assert lock.read_bytes() == original
    broken = preview(code=1)
    for data in (first, bad, 'release "1.4.0"', 'release "1.6.0"', 'project -> "bridge"',
                 'tests -> "helpers"', '"bridge" -> "demojson"', '"helpers" -> "demojson"',
                 "resolve: passed", "check: passed", "build: passed", "test jit: failed", "test native: failed"):
        assert data.encode() in broken.stdout, broken
    assert broken.stderr.count(b"FAIL tests/depth_test.goose") == 2 and b"depth_test.goose:7" in broken.stderr, broken
    assert b"\r\r\n" not in broken.stderr, broken
    assert b"--apply" not in broken.stdout
    assert b"offline" in preview("--offline", code=1, settings=dict(env, GIT_ALLOW_PROTOCOL="")).stderr
    assert b"path package" in command("upgrade", "bridge", code=1).stderr
    assert b"no package" in command("upgrade", "missing", code=1).stderr
    for flags in ([], ["demojson", "--apply"], ["demojson", "--apply", "abc"], ["demojson", "other"]):
        command("upgrade", *flags, code=1)
    print("Exact and range selections, isolated failures and both backends passed", flush=True)

    # A withdrawn release must never become the next selection.
    yanked = index / "yanked/demojson/1.6.0.json"
    yanked.parent.mkdir(parents=True)
    yanked.write_text('{"name":"demojson","version":"1.6.0"}')
    commit(index, "withdraw broken version")
    test.unlink()
    empty = preview()
    assert b"unverified" in empty.stdout and b"--apply" not in empty.stdout, empty
    assert empty.stdout.count(b'release "1.4.0"') == 2, empty
    test.write_text(test_body)
    good = publish("1.5.0", 40)
    passed = preview()
    review_id = verified(passed)
    assert good.encode() in passed.stdout and bad.encode() not in passed.stdout
    assert b"candidate or inputs changed" in preview("--apply", "f" * 40, code=1).stderr
    test.unlink()
    assert b"unverified" in preview("--apply", review_id, code=1).stdout
    test.write_text(test_body)
    # Failure in the verification run itself must also block adoption.
    test.write_text(test_body.replace("assert(bridge::ok())", "assert(false)"))
    failed = preview("--apply", review_id, code=1)
    assert b"test jit: failed" in failed.stdout and b"test native: failed" in failed.stdout
    test.write_text(test_body)
    assert lock.read_bytes() == original

    # The original files can change while a real test runs. Exercise the
    # writer's comparison after the command has already checked the ID.
    ready, resume, done = work / "ready", work / "resume", work / "done"
    pause = tests / "pause_test.goose"
    pause.write_text('import os;\nfn main() {\n'
                     f'    assert(append_file("{ready.as_posix()}", "ready"));\n'
                     '    var i: i64 = 0;\n'
                     f'    while !file_exists("{resume.as_posix()}") && i < 3000 {{ sleep_ms(10); i += 1; }}\n'
                     f'    assert(append_file("{done.as_posix()}", "done"));\n}}\n', encoding="utf-8")
    for changed in (manifest, lock, None):
        saved = changed.read_bytes() if changed else None
        proc = subprocess.Popen([bit, "upgrade", "demojson", *project, "--apply", review_id],
                                cwd=work, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 90
            while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert ready.exists(), proc.communicate(timeout=2)
            if changed is None:
                proc.kill()
                resume.touch()
                proc.communicate(timeout=60)
                # A killed Windows parent can close its pipes while its
                # worker is still waiting. Leave the signal until acknowledged.
                deadline = time.monotonic() + 15
                while not done.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert done.exists()
                assert proc.returncode != 0 and lock.read_bytes() == original
                continue
            changed.write_bytes(saved + b"\n")
            resume.touch()
            out, err = proc.communicate(timeout=90)
            assert proc.returncode == 1 and b"changed during upgrade" in err, (out, err)
            assert changed.read_bytes() == saved + b"\n"
        finally:
            resume.touch()
            if proc.poll() is None:
                proc.kill()
                proc.communicate(timeout=20)
            if changed:
                changed.write_bytes(saved)
            ready.unlink(missing_ok=True)
            if changed:
                resume.unlink(missing_ok=True)
            done.unlink(missing_ok=True)
    pause.unlink()
    assert lock.read_bytes() == original
    applied = command("upgrade", "demojson", "--apply", review_id)
    assert ("applied " + review_id).encode() in applied.stdout, applied
    assert lock.read_bytes() != original and good.encode() in lock.read_bytes() and bad.encode() not in lock.read_bytes()
    assert not (app / "scratch.txt").exists()
    command("test", "--locked", "--offline")
    assert (app / "scratch.txt").is_file()
    print("Withdrawal, no tests, stale preview, concurrent edits, interruption and recovery passed", flush=True)

    # Moving a tag after review invalidates the ID, even on an otherwise
    # identical project. A newly required Git package appears in the diff.
    direct = work / "direct"
    direct.mkdir()
    (direct / "tests").mkdir()
    (direct / "main.goose").write_text("import demojson;\nfn main() { print(demojson::accepts_depth(8)); }\n")
    (direct / "tests/smoke_test.goose").write_text(
        "import demojson;\nfn main() { assert(demojson::accepts_depth(8)); }\n")
    direct_manifest = direct / "bit.project"
    direct_lock = direct / "bit.lock"
    config = ('format = 1; name = "direct"; entry = "main.goose";\n'
              f'git = [["demojson", "{lib.as_uri()}", "stable"]];\n')
    direct_manifest.write_text(config)
    git(lib, "tag", "stable", first)
    run([bit, "lock"], cwd=direct, env=env)
    pinned = direct_lock.read_bytes()
    git(lib, "tag", "-f", "stable", good)
    cmd = [bit, "upgrade", "demojson"]
    ticket = verified(run(cmd, cwd=direct, env=env))
    git(lib, "tag", "-f", "stable", bad)
    stale = run([*cmd, "--apply", ticket], cwd=direct, env=env, code=1)
    assert b"candidate or inputs changed" in stale.stderr and b"test jit:" not in stale.stdout, stale
    assert direct_lock.read_bytes() == pinned
    direct_manifest.write_text(config.replace('"stable"', f'"{good}"'))
    cold = dict(env, SUNBIT_CACHE_DIR=str(work / "cold"), GIT_ALLOW_PROTOCOL="")
    missing = run([*cmd, "--offline"], cwd=direct, env=cold, code=1)
    assert b"missing demojson" in missing.stderr and direct_lock.read_bytes() == pinned, missing
    direct_manifest.write_text(config)
    child = work / "child"
    child.mkdir()
    git(child, "init", "-q")
    (child / "child.goose").write_text("namespace child;\nfn limit() -> i64 { return 64; }\n")
    child_id = commit(child, "child")
    (lib / "demojson.goose").write_text(f'import child from "{child.as_uri()}@{child_id}";\n'
                                        'namespace demojson;\nfn accepts_depth(d: i64) -> bool { return d <= child::limit(); }\n')
    git(lib, "tag", "-f", "stable", commit(lib, "new dependency"))
    undeclared = run(cmd, cwd=direct, env=env, code=1)
    assert b"needs the package child" in undeclared.stderr and direct_lock.read_bytes() == pinned, undeclared
    assert b"\r\r\n" not in undeclared.stderr, undeclared
    # Only the root may grant a new package. Its declaration does not
    # make that package a direct import of the application.
    direct_manifest.write_text(config.replace(']];', f'], ["child", "{child.as_uri()}", "{child_id}"]];'))
    delta = run(cmd, cwd=direct, env=env)
    verified(delta)
    assert child_id.encode() in delta.stdout and b'+ application "demojson" -> "child"' in delta.stdout, delta
    assert direct_lock.read_bytes() == pinned
    print("Git ref movement, missing offline checkout and transitive changes passed", flush=True)

    # A newly reached path may live outside the application tree. Only
    # the current manifest knows where to find it, even after a move.
    (lib / "demojson.goose").write_text('import child;\nnamespace demojson;\n'
                                       'fn accepts_depth(d: i64) -> bool { return d <= child::limit(); }\n')
    git(lib, "tag", "-f", "stable", commit(lib, "path dependency"))
    paths = 'paths = [["child", "../child"], ["unused", "../not-created"]];\n'
    direct_manifest.write_text(config + paths)
    delta = run(cmd, cwd=direct, env=env)
    ticket = verified(delta)
    assert b'path "../child"' in delta.stdout and direct_lock.read_bytes() == pinned, delta

    # Hold the same writer lock as bit lock until the last verification
    # pass has finished, then change a real input while --apply waits.
    with (direct / ".bit.lock.guard").open("a+b") as guard:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(guard, fcntl.LOCK_EX)
        proc = subprocess.Popen([*cmd, "--apply", ticket], cwd=direct, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        for line in proc.stdout:
            if b"test native: passed" in line:
                break
        else:
            raise AssertionError(proc.communicate(timeout=10))
        time.sleep(0.2)
        source = child / "child.goose"
        saved = source.read_bytes()
        source.write_bytes(saved + b"\n")
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 1 and b"source changed" in err and direct_lock.read_bytes() == pinned, (out, err)
    source.write_bytes(saved)
    run([*cmd, "--apply", ticket], cwd=direct, env=env)
    run([bit, "check", "--locked", "--offline"], cwd=direct, env=env)
    child.rename(work / "moved-child")
    direct_manifest.write_text(config + paths.replace("../child", "../moved-child"))
    moved = run(cmd, cwd=direct, env=env)
    verified(moved)
    assert b'path "../moved-child"' in moved.stdout, moved
    print("New and moved path dependencies and edits while waiting to adopt passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit isolated upgrade previews passed")

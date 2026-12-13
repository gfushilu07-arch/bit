"""Exercise isolated, reviewed upgrades using only local repositories."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
import time

from packidx_cli import run


def project_state(manifest, lock):
    # A read-only operation must not replace a file even with identical bytes.
    return manifest.read_bytes(), lock.read_bytes(), manifest.stat().st_mtime_ns, lock.stat().st_mtime_ns


def check_constraints(bit, manifest, env, published, index_commit):
    """SUNB-15: compare synthetic edge requirements against real, single-version locks."""
    app, work = manifest.parent, manifest.parent.parent
    lock = app / "bit.lock"
    original = project_state(manifest, lock)
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    why = ["--json", "--why", "demojson"]

    def inspect(*flags):
        result = run([bit, "deps", "--project", manifest, *why, *flags], cwd=work, env=offline)
        report = json.loads(result.stdout)
        assert report["why"] == "demojson" and report["include_tests"] == bool(flags)
        return report

    # Derive each path from its own scope. Combining scopes first can
    # invent paths when a shared package imports different modules.
    prod, both = inspect(), inspect("--tests")
    paths = {}
    for scope, parent, graph in (("application", "bridge", prod), ("tests", "helpers", both)):
        edges = [(e["from"], e["to"]) for e in graph["edges"] if scope in e["scopes"]]
        assert edges == [(None, parent), (parent, "demojson")], edges
        paths[scope] = " -> ".join([scope, *(target for _, target in edges)])
    assert all(e["scopes"] == ["application"] for e in prod["edges"])
    assert [e for e in both["edges"] if "application" in e["scopes"]] == prod["edges"]
    release, = [p for p in both["packages"] if p["name"] == "demojson"]
    assert release["scopes"] == {"application": "transitive", "tests": "transitive"}
    assert release["kind"] == "release" and release["version"] == "1.4.0"
    assert release["commit"] == published["1.4.0"]

    # These pairs are test inputs only. No package can introduce a second
    # release requirement in the format-3 manifest or in an import today.
    inputs = Path(__file__).with_name("project_constraints.tsv")
    header, *lines = inputs.read_text(encoding="utf-8").splitlines()
    assert header == "application\ttests\tcandidates" and lines
    cases = [line.split("\t") for line in lines]
    requirements = sorted({req for a, b, _ in cases for req in (a, b)})
    accepted = {req: set() for req in requirements}
    probe = work / "probe"
    probe.mkdir()
    shutil.copyfile(app / "main.goose", probe / "main.goose")
    shutil.copytree(app / "helpers", probe / "helpers")
    config, pinned = probe / "bit.project", probe / "bit.lock"
    template = manifest.read_text()
    assert template.count('"^1.4.0"') == 1

    def declare(requirement):
        config.write_text(template.replace('"^1.4.0"', f'"{requirement}"'))

    # Ask bit itself to check each declaration against each exact candidate
    # at the same index commit. Do not reimplement MatchesRelease in Python.
    for version, commit in published.items():
        declare(version)
        run([bit, "lock"], cwd=probe, env=env)
        doc = json.loads(pinned.read_bytes())
        for scope in paths:
            node, = [p for p in doc[scope]["packages"] if p["name"] == "demojson"]
            assert (node["version"], node["registry"], node["commit"]) == (version, release["registry"], commit)
            assert node["indexCommit"] == index_commit, node
        for req in requirements:
            declare(req)
            before = project_state(config, pinned)
            result = subprocess.run([bit, "check", "--locked", "--offline"], cwd=probe,
                                    env=offline, capture_output=True, timeout=120)
            assert project_state(config, pinned) == before, (version, req)
            if result.returncode == 0:
                accepted[req].add(version)
            else:
                assert result.returncode == 1 and b"is stale (demojson)" in result.stderr, result

    print("Synthetic edge requirements (test only), locked", release["version"])
    for line, (left, right, expected) in enumerate(cases, 2):
        common = accepted[left] & accepted[right]
        outcome = ",".join(v for v in published if v in common) or "none"
        diagnostic = (f"{inputs.name}:{line}  {paths['application']} {left} | "
                      f"{paths['tests']} {right} | candidates: {outcome}")
        assert outcome == expected, (diagnostic, expected)
        print(" ", diagnostic)

    # A shared version number cannot reconcile different registry identities.
    declare(release["version"])
    mixed = json.loads(original[1])
    test_release, = [p for p in mixed["tests"]["packages"] if p["name"] == "demojson"]
    test_release["registry"] = (work / "other-index").as_uri()
    pinned.write_text(json.dumps(mixed))
    before = project_state(config, pinned)
    rejected = run([bit, "deps", *why, "--tests"], cwd=probe, env=offline, code=1)
    assert b"conflicting application and test sources for demojson" in rejected.stderr, rejected
    assert project_state(config, pinned) == before

    # Also exercise a real failure in the lock writer, independently of the
    # intersection experiment. Leave a usable copy of the old project.
    pinned.write_bytes(original[1])
    declare("^2.0.0")
    before = project_state(config, pinned)
    failed = run([bit, "lock", "--update", "demojson"], cwd=probe, env=env, code=1)
    assert b"no active release of demojson satisfies ^2.0.0" in failed.stderr, failed
    assert project_state(config, pinned) == before
    config.write_text(template)
    before = project_state(config, pinned)
    run([bit, "check", "--locked", "--offline"], cwd=probe, env=offline)
    assert project_state(config, pinned) == before
    assert project_state(manifest, lock) == original
    print("Different registries and missing release rejected. Original lock unchanged.", flush=True)


def check(bit, work, *, constraints_only=False):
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
        return oid, commit(index, version)

    first, _ = publish("1.4.0", 64)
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
    bad, index_commit = publish("1.6.0", 16)

    def preview(*args, code=0, settings=env):
        before = project_state(manifest, lock)
        result = command("upgrade", "demojson", *args, code=code, settings=settings)
        assert project_state(manifest, lock) == before, result
        if code or re.search(rb"^unverified:", result.stdout, re.M):
            assert not re.search(rb"^preview |^verified:|(?<!\S)--apply(?!\S)", result.stdout, re.M), result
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
    # The two test runs share stderr. Check the failing assertion separately
    # in each copy so an unrelated failure or replayed JIT log cannot pass.
    diagnostics = broken.stderr.replace(b"\\", b"/")
    failures = re.findall(rb"assert failed \([^\r\n]*/tree/(jit|native)/[^\r\n]*/tests/depth_test\.goose:7\)\r?$",
                          diagnostics, re.M)
    assert failures == [b"jit", b"native"], broken
    assert diagnostics.splitlines().count(b"FAIL tests/depth_test.goose (exit 1)") == 2, broken
    assert b"\r\r\n" not in broken.stderr, broken
    check_constraints(bit, manifest, env, {"1.4.0": first, "1.6.0": bad}, index_commit)
    if constraints_only:
        print("1.6.0: check and build passed, JIT and native tests both rejected depth 32")
        return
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
    assert re.search(rb"^unverified:", empty.stdout, re.M), empty
    assert empty.stdout.count(b'release "1.4.0"') == 2, empty
    test.write_text(test_body)
    good, _ = publish("1.5.0", 40)
    for values in ([], ["0"], ["+1"], ["2147483648"], ["1", "--timeout-ms", "2"]):
        assert b"--timeout-ms" in preview("--timeout-ms", *values, code=1).stderr
    passed = preview("--timeout-ms", "60000")
    review_id = verified(passed)
    assert good.encode() in passed.stdout and bad.encode() not in passed.stdout
    assert b"candidate or inputs changed" in preview("--apply", "f" * 40, code=1).stderr
    test.unlink()
    assert b"unverified" in preview("--apply", review_id, code=1).stdout
    test.write_text(test_body)
    # Failure in the verification run itself must also block adoption.
    test.write_text(test_body.replace("assert(bridge::ok())", "sleep_ms(10000)"))
    for action in ([], ["--apply", review_id]):
        expired = preview(*action, "--timeout-ms", "1000", code=1)
        assert b"test jit: failed" in expired.stdout and b"test native: failed" in expired.stdout, expired
        assert expired.stderr.count(b"timeout after 1000 ms") == 2, expired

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
    if not __debug__:
        raise SystemExit("upgrade verification requires Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--keep-constraints", type=Path, metavar="DIR",
                        help="run only the synthetic constraint and upgrade cases, retaining a new fixture directory")
    args = parser.parse_args()
    if args.keep_constraints:
        args.keep_constraints.mkdir()
        check(args.exe.resolve(), args.keep_constraints.resolve(), constraints_only=True)
    else:
        with TemporaryDirectory() as tmp:
            check(args.exe.resolve(), Path(tmp).resolve())
        print("Sunbit isolated upgrade previews passed")

"""Confirm one canonical index commit per resolution on real loopback Git HTTPS."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import groupby
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from registry_fetch import definition
from registry_https import fixture


def checkpoint_trial(work, replica, url, root, git, server):
    """An isolated experiment, not a trust store or a supported tag format."""
    old, new = work / "old", work / "new"
    allowed = work / "operator.allowed"
    for key in (old, new):
        server.run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key)
    head = git(replica, "rev-parse", "refs/heads/main")
    now = int(time.time())

    def sign(number, key=old, origin=url, issued=now):
        tag = "sunbit/checkpoints/" + str(number)
        record = dict(index=origin, root=root, sequence=number, issued=issued, expires=issued + 86400)
        git(replica, "-c", "gpg.format=ssh", "-c", f"user.signingKey={key}", "tag", "-s",
            "-m", json.dumps(record), tag, head)
        return "refs/tags/" + tag

    def trust(*keys):
        allowed.write_text("".join('operator namespaces="git" ' + k.with_suffix(".pub").read_text() for k in keys))

    def verify(tag, authorized=True):
        result = subprocess.run(["git", "-c", "gpg.format=ssh", "-c", "gpg.minTrustLevel=fully",
                                 "-c", f"gpg.ssh.allowedSignersFile={allowed}",
                                 "verify-tag", tag], cwd=replica, env=server.env, capture_output=True, timeout=15)
        assert (result.returncode == 0) == authorized, result
        raw = git(replica, "cat-file", "tag", tag)
        assert raw.startswith("object " + head + "\ntype commit\n")
        return json.loads(raw.split("\n\n", 1)[1].split("\n", 1)[0])

    # The signature and mirror's main agree even when the primary has
    # withdrawn this version. A first installation has no higher counter.
    trust(old)
    expired, future = sign(1, issued=now - 86400), sign(2, issued=now + 3600)
    wrong = sign(3, origin=server.base + "other.git")
    fresh, renewed = sign(4), sign(5, new)
    assert verify(expired)["expires"] <= now < verify(future)["issued"]
    assert verify(wrong)["index"] != url
    trusted = verify(fresh)
    assert trusted["issued"] <= now < trusted["expires"] and trusted["index"] == url
    verify(renewed, authorized=False)
    trust(old, new)
    assert verify(renewed)["sequence"] > verify(fresh)["sequence"]
    trust(new)
    verify(fresh, authorized=False)

    def verify_after_withdrawal():
        signed = verify(renewed)
        assert signed["issued"] <= time.time() < signed["expires"] and signed["index"] == url
        assert git(replica, "rev-parse", "refs/heads/main") == head
        assert not git(replica, "ls-tree", head, "--", "yanked/dep/1.4.2.json")
        print("Signed replica tags: rotation passed, a valid unexpired tag can still omit a withdrawal")

    return verify_after_withdrawal


def check(bit, work, server, fmt):
    run, env, base = server.run, server.env, server.base
    url = base + "index.git"
    index, app = work / "index.git", work / "project"
    index.mkdir()
    app.mkdir()
    manifest, lock = app / "bit.project", app / "bit.lock"
    cache = work / "cache"
    online = dict(env, SUNBIT_CACHE_DIR=str(cache))

    def git(repo, *args):
        return run("git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                   *args, cwd=repo, scope=dict(env, GIT_ALLOW_PROTOCOL="file"))

    def commit(repo):
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "fixture")
        return git(repo, "rev-parse", "HEAD")

    def replica(name):
        dest = work / name
        git(work, "clone", "-q", "--no-local", str(index), str(dest))
        return dest

    def release(repo, name, version):
        path = repo / "packages" / name / (version + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        source, oid = (server.origin, server.oid) if name == "dep" else (base + "helper.git", helper)
        path.write_text(json.dumps(dict(name=name, version=version, url=source, objectFormat="sha1", commit=oid)))

    def cli(*args, scope=online, cwd=app, error=None):
        def inputs():
            return tuple(p.read_bytes() if p.exists() else None for p in (cwd / "bit.project", cwd / "bit.lock"))
        if error:
            before = inputs()
        out = run(bit, *args, cwd=cwd, scope=scope, error=error)
        if error:
            assert before == inputs()
        return out

    def route(*targets, allow=True):
        paths = [arg for target in targets for arg in ("--to", base + target)]
        cli("registry", "mirror", "set", "--kind", "index", "--from", url,
            *paths, *(["--allow-origin"] if allow else []))
        server.visits.clear()

    def order():
        return [name for name, _ in groupby(server.visits)]

    def selected(oid, version, original=None):
        doc = json.loads(lock.read_bytes())
        dep, = doc["application"]["packages"]
        test, = doc["tests"]["packages"]
        assert (dep["registry"], dep["indexCommit"], dep["version"]) == (url, oid, version), dep
        assert (test["indexCommit"], test["version"]) == (original or oid, "1.4.0"), test
        assert dep["commit"] == server.oid and test["commit"] == helper

    lib = work / "helper.git"
    lib.mkdir()
    git(lib, "init", "-q", "--template=", "--object-format=sha1")
    (lib / "helper.goose").write_text("namespace helper;\nfn ok() -> bool { return true; }\n")
    helper = commit(lib)
    git(index, "init", "-q", "--template=", "-b", "main", "--object-format=" + fmt)
    (index / "registry.json").write_text('{"format":1}\n')
    for package in ("dep", "helper"):
        release(index, package, "1.4.0")
    previous = commit(index)
    replica("lag.git")
    release(index, "dep", "1.4.1")
    current = commit(index)
    ahead = replica("ahead.git")
    release(ahead, "dep", "1.9.0")
    commit(ahead)
    # Neither a default branch nor a tag named main can choose the snapshot.
    git(index, "branch", "old", previous)
    git(index, "branch", "archive/refs/heads/main", previous)
    git(index, "tag", "main", previous)
    git(index, "symbolic-ref", "HEAD", "refs/heads/old")
    (app / "main.goose").write_text("import dep;\nfn main() { assert(dep::answer() == 42); }\n")
    (app / "tests").mkdir()
    (app / "tests/dep_test.goose").write_text(
        "import dep;\nimport helper;\nfn main() { assert(helper::ok() && dep::answer() == 42); }\n")
    config = ('format = 3; name = "app"; entry = "main.goose";\n'
              f'registries = [["team", "{url}"]];\n'
              'releases = [["dep", "team", "^1.4.0"], ["helper", "team", "^1.4.0"]];\n'
              'test_packages = ["helper"];\n')
    manifest.write_text(config)
    route("lag.git", "ahead.git", allow=False)
    cli("lock", error=b"confirmed snapshot")
    assert not server.visits
    route("lag.git", "ahead.git")
    cli("lock", "--offline", error=b"offline")
    assert not server.visits
    # A suffix match, tag and unrelated default branch cannot stand in for main.
    git(index, "update-ref", "-d", "refs/heads/main", current)
    cli("lock", error=b"cannot confirm registry main")
    assert order() == ["index.git"]
    git(index, "update-ref", "refs/heads/main", current)
    server.visits.clear()
    cli("registry", "mirror", "set", "--kind", "source", "--from", url, "--to", base + "denied.git")
    trace = work / "git.jsonl"
    cli("lock", scope=dict(online, GIT_TRACE2_EVENT=trace.as_posix()))
    selected(current, "1.4.1")
    assert order() == ["index.git", "lag.git", "ahead.git", "origin.git", "helper.git"], server.visits
    events = map(json.loads, trace.read_bytes().splitlines())
    commands = [e["argv"] for e in events if e["event"] == "start" and "/" not in e["sid"]]
    queries = [c for c in commands if "ls-remote" in c and "--get-url" not in c]
    assert len(queries) == 1 and queries[0][-2:] == [url, "refs/heads/main"], queries
    # One tree read per release covers both published and withdrawn versions.
    reads = [c for c in commands if "ls-tree" in c and current in c and "registry.json" not in c]
    assert [c[-2:] for c in reads] == [["packages/dep/", "yanked/dep/"], ["packages/helper/", "yanked/helper/"]]
    dest, = cache.glob("pkg/locked/*/*/index/" + current)
    assert git(dest, "rev-parse", "--is-bare-repository") == "true"
    assert git(dest, "rev-parse", "refs/bit/index") == current
    assert not list(cache.rglob("*.tmp"))
    saved = lock.read_bytes()
    server.visits.clear()
    # The resolver can prime discovery. Only the original index is queried
    # online, even though the replica advertises a newer version.
    def discover(*args):
        return json.loads(cli("search", "dep", "--registry", "team", "--json", *args))
    cached = discover("--offline")
    assert not server.visits and cached["indexCommit"] == current
    found = discover()
    assert found["results"][0]["version"] == "1.4.1"
    assert found == dict(cached, freshness="online") and order() == ["index.git"]
    assert lock.read_bytes() == saved
    server.visits.clear()
    cli("lock", "--update", "dep")
    assert order() == ["index.git"] and lock.read_bytes() == saved
    server.offline.add("index.git")
    server.visits.clear()
    cli("lock", "--update", "dep", error=b"cannot confirm registry main")
    assert order() == ["index.git"]
    server.offline.clear()
    print(fmt, "one main lookup for both scopes, stale and ahead copies, warm confirmation and outage passed")
    if fmt == "sha256":
        return
    git(index, "symbolic-ref", "HEAD", "refs/heads/main")
    git(index, "tag", "-d", "main")

    # Access errors and rewrites stop the operation. The original is only
    # eligible as a transport after a confirmed miss at every prior copy.
    fresh = dict(online, SUNBIT_CACHE_DIR=str(work / "fresh"))
    for failed in ("denied.git", "redirect.git"):
        route(failed, "ahead.git")
        cli("lock", "--update", "dep", scope=fresh, error=b"cannot fetch confirmed index")
        assert order() == ["index.git", failed] and not list((work / "fresh").rglob("*.tmp"))
    route("lag.git")
    rewritten = dict(fresh, GIT_CONFIG_COUNT="4", GIT_CONFIG_KEY_3=f"url.{base}ahead.git.insteadOf",
                     GIT_CONFIG_VALUE_3=url)
    cli("lock", "--update", "dep", scope=rewritten, error=b"insteadOf")
    assert not server.visits
    cli("lock", "--update", "dep", scope=fresh)
    assert order()[:3] == ["index.git", "lag.git", "index.git"] and lock.read_bytes() == saved

    # Concurrent independent projects share the same freshly fetched bare index.
    route("ahead.git")
    shared = dict(env, SUNBIT_CACHE_DIR=str(work / "moved cache"))
    projects = [work / n for n in ("one", "two")]
    for project in projects:
        project.mkdir()
        (project / "bit.project").write_text(config)
        (project / "main.goose").write_bytes((app / "main.goose").read_bytes())
    server.transfers.clear()
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda p: cli("lock", cwd=p, scope=shared), projects))
    assert all((p / "bit.lock").read_bytes() == saved for p in projects)
    ads = [name for name, service, _ in server.transfers if service == "service=git-upload-pack"]
    assert ads.count("index.git") == 2 and ads.count("ahead.git") == 1, ads
    print("Access failure stopped, explicit fallback passed, two concurrent resolutions used one index transfer")

    def preview():
        report = cli("upgrade", "dep")
        assert "test jit: passed" in report and "test native: passed" in report, report
        assert lock.read_bytes() == saved
        return re.search(r"^preview ([a-f0-9]+)", report, re.M)[1]

    release(index, "dep", "1.4.2")
    release(index, "helper", "1.4.1")
    commit(index)
    first = preview()
    # Only another package changed. Even with the same candidate version,
    # applying the earlier approval must detect the new index commit.
    release(index, "helper", "1.4.2")
    updated = commit(index)
    cli("upgrade", "dep", "--apply", first, error=b"candidate or inputs changed")
    second = preview()
    assert second != first
    assert "applied " + second in cli("upgrade", "dep", "--apply", second)
    selected(updated, "1.4.2", original=current)
    saved = lock.read_bytes()
    print("Changed snapshot invalidated approval, re-preview and apply left the other dependency pinned")

    stale = replica("stale.git")
    verify_after_withdrawal = checkpoint_trial(work, stale, url, previous, git, server)
    withdrawal = index / "yanked/dep/1.4.2.json"
    withdrawal.parent.mkdir(parents=True)
    withdrawal.write_text('{"name":"dep","version":"1.4.2"}\n')
    withdrawn = commit(index)
    manifest.write_text(config.replace("^1.4.0", "1.4.2", 1))
    route("stale.git")
    cli("lock", "--update", "dep", error=("was withdrawn at " + withdrawn).encode())
    assert order() == ["index.git", "stale.git", "index.git"], server.visits
    assert git(stale, "rev-parse", "HEAD") == updated
    verify_after_withdrawal()
    route("stale.git", allow=False)
    cli("lock", "--update", "dep", error=b"confirmed snapshot")
    cli("info", "dep", "--registry", "team", error=b"confirmed snapshot")
    assert discover("--offline")["indexCommit"] == withdrawn
    assert not server.visits
    assert "no new selections" in cli("registry", "mirror", "list")
    server.offline.update(("index.git", "stale.git"))
    cold = dict(env, SUNBIT_CACHE_DIR=str(work / "cold"))
    cli("fetch", "--locked", scope=cold)
    assert set(server.visits) == {"origin.git", "helper.git"}
    server.visits.clear()
    offline = dict(cold, GIT_ALLOW_PROTOCOL="")
    cli("lock", "--offline", scope=offline)
    assert "1 passed" in cli("test", "--locked", "--offline", scope=offline)
    path, = (work / "cold").rglob("dep.goose")
    definition(bit, app, offline, path)
    assert not server.visits and lock.read_bytes() == saved
    print("No revival after withdrawal. Old lock fetched only sources, then tested and resolved LSP offline")
    server.offline.clear()
    # Even a new installation with no previously seen sequence must stop
    # without contacting the origin or assuming a tag is current.
    machine = dict(env, SUNBIT_HOME=str(work / "new home"), SUNBIT_CACHE_DIR=str(work / "new disk"))
    cli("registry", "mirror", "set", "--kind", "index", "--from", url, "--to", base + "stale.git",
        scope=machine)
    first_use = work / "first use"
    first_use.mkdir()
    for path in (manifest, app / "main.goose"):
        (first_use / path.name).write_bytes(path.read_bytes())
    cli("lock", cwd=first_use, scope=machine, error=b"confirmed snapshot")
    assert not server.visits and not (first_use / "bit.lock").exists()

    # Invalid metadata is never published under a confirmed cache key.
    (index / "registry.json").write_text('{"format":2}\n')
    bad = commit(index)
    replica("invalid.git")
    route("invalid.git")
    cli("lock", "--update", "dep", error=b"unsupported registry index format")
    assert order() == ["index.git", "invalid.git"]
    assert not list(cache.rglob(bad)) and not list(cache.rglob("*.tmp"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    for fmt in ("sha1", "sha256"):
        with TemporaryDirectory(prefix="sunbit index ") as tmp:
            work = Path(tmp).resolve()
            with fixture(work) as server:
                check(args.exe.resolve(strict=True), work, server, fmt)

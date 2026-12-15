"""Black-box metadata discovery, cache isolation and exact-version handoff."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
from tempfile import TemporaryDirectory

if not __debug__:
    raise RuntimeError("registry discovery checks require assertions")


def exercise(bit, root):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_", "GIT_"))}
    cache = root / "cache"
    env.update(SUNBIT_HOME=str(root / "home"), SUNBIT_CACHE_DIR=str(cache), GIT_ALLOW_PROTOCOL="file",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    index, private, lib = root / "index", root / "private", root / "dep"
    for repo in (index, private, lib):
        repo.mkdir()

    def git(repo, *args):
        return subprocess.check_output(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                                        *args], cwd=repo, env=env, timeout=30).decode().strip()

    def commit(repo):
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "fixture")
        return git(repo, "rev-parse", "HEAD")

    def inputs(cwd):
        return [(cwd / f).read_bytes() if (cwd / f).exists() else None for f in ("bit.project", "bit.lock")]

    def cli(*args, cwd=root, scope=env, error=None):
        before = inputs(cwd)
        result = subprocess.run([bit, *args], cwd=cwd, env=scope, timeout=60, capture_output=True)
        if error:
            assert result.returncode == 1 and error in result.stderr and not result.stdout, (args, result)
        else:
            assert result.returncode == 0, (args, result)
        if error or args[0] in ("info", "search"):
            assert inputs(cwd) == before
        return result.stdout.decode().replace("\r\n", "\n")

    for repo in (index, private, lib):
        git(repo, "init", "-q", "--template=", "-b", "main",
            "--object-format=" + ("sha256" if repo == private else "sha1"))
    for repo in (index, private):
        (repo / "registry.json").write_text('{"format":1}\n')
    (lib / "dep.goose").write_text("namespace dep;\nfn answer() -> i32 { return 42; }\n")
    oid = commit(lib)
    # The author's repository is unavailable while searching. Other records
    # name a nonexistent source, so any attempted fetch also fails.
    source = lib.as_uri()
    lib.rename(root / "disconnected")
    url = index.as_uri()
    explicit = ("--index", url)

    def release(name, version, repo=index, withdrawn=False):
        record = dict(name=name, version=version, url=source if name == "dep" else (root / "absent").as_uri(),
                      objectFormat="sha1", commit=oid)
        path = repo / "packages" / name / (version + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2) + "\n")
        if withdrawn:
            yank(name, version)
        return path

    def yank(name, version):
        path = index / "yanked" / name / (version + ".json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(dict(name=name, version=version)))

    for name in ("depz", "xdep", "adep", "depa", "dep"):
        release(name, "1.0.2")
    release("dep", "1.0.10")
    release("dep", "2.0.0", withdrawn=True)
    release("dep", "9.0.0", repo=private)
    release("gone", "1.0.0", withdrawn=True)
    release("gone", "2.0.0", withdrawn=True)
    release("number", "1.0.99999999999999999999999")
    release("number", "1.0.100000000000000000000000")
    for i in range(125):
        release(f"many{i:03}", "1.0.0")
    tip, other_tip = commit(index), commit(private)
    project = root / "client"
    project.mkdir()
    (project / "bit.project").write_text('format=2; name="example"; entry="absent.goose";\n'
                                         f'registries=[["team","{url}"],["other","{private.as_uri()}"]];\n')
    (project / "bit.lock").write_bytes(b"unreadable by design")
    by_alias = ("--registry", "team")
    trace = root / "trace.json"
    traced = dict(env, GIT_TRACE2_EVENT=trace.as_posix())

    def calls():
        events = map(json.loads, trace.read_bytes().splitlines()) if trace.exists() else []
        return [e["argv"] for e in events if e["event"] == "start" and "/" not in e["sid"]]

    for args, error in [
        (["search", "secret"], b"choose exactly one"),
        (["info", "dep", *explicit, *by_alias], b"choose exactly one"),
        (["info", "dep", "--registry", "unknown"], b"unknown registry"),
        (["search", "dep", "--index", "https://x:y@invalid.example/index"], b"credentials"),
        (["search", "dep", *explicit, *explicit], b"duplicate"),
        (["search", "dep", *explicit, "--limit", "101"], b"1..100"),
        (["info", "dep", *explicit, "--limit", "0"], b"1..100"),
        (["info", "fn", *explicit], b"package name"),
        (["info", "dep", "--version", "^1.0.0", *explicit], b"MAJOR"),
        (["search", "*", *explicit], b"search term"),
        (["search", "dep", "--offline", *explicit], b"without --offline"),
    ]:
        cli(*args, cwd=project, error=error, scope=traced)
    assert not calls()
    for cmd in ("info", "search"):
        help_text = cli(cmd, "--help")
        assert "--index" in help_text and "--registry" in help_text and "--offline" in help_text
        assert ("--version" in help_text) == (cmd == "info")
    for shell in ("bash", "zsh", "fish", "powershell"):
        script = cli("completion", shell)
        assert all(word in script for word in ("search", "info", "limit")), shell

    def query(*args, **kw):
        doc = json.loads(cli(*args, "--json", **kw))
        assert set(doc) == {"format", "registry", "indexCommit", "freshness", "results", "truncated", "add"}
        assert doc["format"] == 1
        for row in doc["results"]:
            assert set(row) == {"name", "version", "withdrawn", "url", "objectFormat", "commit"}
        return doc

    found = query("search", "dep", *by_alias, cwd=project, scope=traced)
    assert found["registry"] == url and found["indexCommit"] == tip and found["freshness"] == "online"
    assert [r["name"] for r in found["results"]] == ["dep", "depa", "depz", "adep", "xdep"]
    assert found["results"][0]["version"] == "1.0.10" and not found["truncated"]
    assert [c[c.index("--") + 1] for c in calls() if "ls-remote" in c] == [url]
    assert not any(private.as_uri() in c or source in c or "checkout" in c for c in calls())
    assert query("search", "nothing", *explicit)["results"] == []
    assert query("search", "number", *explicit)["results"][0]["version"].endswith("100000000000000000000000")
    limited = query("info", "dep", *explicit, "--limit", "1")
    assert limited["truncated"] and limited["results"] == found["results"][:1], limited
    assert limited["add"][-1] == "1.0.10"
    gone = query("info", "gone", *explicit, "--limit", "1")
    assert gone["truncated"] and gone["results"][0]["version"] == "2.0.0"
    assert gone["results"][0]["withdrawn"] and gone["add"] is None
    assert "bit add" not in cli("info", "gone", *explicit)
    retired = query("info", "dep", *explicit, "--version", "2.0.0")
    assert retired["add"] is None and len(retired["results"]) == 1
    cli("info", "dep", "--version", "7.0.0", *explicit, error=b"no such release")
    # A SHA-256 snapshot and its pack each contribute 64 hex digits. Even
    # a short Windows TEMP must exercise a pack path beyond MAX_PATH.
    other_cache = root / ("sha256-" + "x" * max(0, 80 - len(str(root))))
    other_env = dict(traced, SUNBIT_CACHE_DIR=str(other_cache))
    lookup = ("info", "dep", "--registry", "other", "--project", project / "bit.project")
    trace.write_bytes(b"")
    other = query(*lookup, scope=other_env)
    assert other["indexCommit"] == other_tip and other["results"][0]["version"] == "9.0.0"
    assert other["add"][-2:] == ["--project", str(project / "bit.project")]
    batch, = [c for c in calls() if "--batch" in c]
    assert "core.longpaths=true" in batch and "--no-replace-objects" in batch, batch
    assert not list(other_cache.rglob("*.tmp"))
    cached = query(*lookup, "--offline", scope=dict(other_env, GIT_ALLOW_PROTOCOL=""))
    assert cached == dict(other, freshness="offline-possibly-stale"), cached
    text = cli(*lookup, scope=other_env)
    def lock_command(report):
        return shlex.split(report.split("then run ")[1].removesuffix(".\n"))

    assert lock_command(text) == ["bit", "lock", *other["add"][-2:]], text
    assert query("search", "dep", *explicit, "--offline", scope=offline) == dict(found, freshness="offline-possibly-stale")

    counts = []
    for limit in (1, 100):
        trace.write_bytes(b"")
        doc = query("search", "many", "--limit", str(limit), *explicit, scope=traced)
        assert len(doc["results"]) == limit and doc["truncated"]
        commands = calls()
        assert sum("--batch" in c for c in commands) == 1
        assert sum("ls-tree" in c and "-r" in c for c in commands) == 1
        assert not any("fetch" in c or "checkout" in c or source in c for c in commands)
        counts.append(len(commands))
    assert counts[0] == counts[1]
    print(f"Warm index: 1 and 100 results each used {counts[0]} Git calls, one listing and one batch, no sources")
    assert not list(cache.rglob("*.goose"))
    info = query("info", "dep", *explicit)
    assert [r["version"] for r in info["results"]] == ["2.0.0", "1.0.10", "1.0.2"]
    assert [r["withdrawn"] for r in info["results"]] == [True, False, False]
    assert info["add"] == ["bit", "add", "dep", "--registry", "index", "--index", url, "--version", "1.0.10"]
    assert info["results"][1]["commit"] == oid and info["results"][1]["url"] == source
    line, = (s for s in cli("info", "dep", *explicit).splitlines() if s.startswith("bit add "))
    assert shlex.split(line) == info["add"]
    index.rename(root / "offline index")
    assert "possibly stale" in cli("info", "dep", *explicit, "--offline", scope=offline)
    cli("info", "dep", *explicit, "--offline", scope=dict(offline, SUNBIT_CACHE_DIR=str(root / "empty")),
        error=b"no confirmed index")
    (root / "offline index").rename(index)
    (root / "disconnected").rename(lib)

    program = "import dep;\nfn main() { assert(dep::answer() == 42); }\n"

    def consumer(name, alias=False):
        app = root / name
        app.mkdir()
        config = 'format=1; name="client"; entry="main.goose";\n'
        if alias:
            config = config.replace("format=1", "format=2") + f'registries=[["team","{url}"]];\n'
        (app / "bit.project").write_text(config)
        (app / "main.goose").write_text("fn main() {}\n")
        return app

    for i in range(2):
        app = consumer(f"client{i}", alias=bool(i))
        if i:
            lookup = ("info", "dep", *by_alias, "--project", app / "bit.project", "--limit", "1")
            args = query(*lookup)["add"]
            lock = lock_command(cli(*lookup))
        else:
            args, lock = shlex.split(line), ["bit", "lock"]
        cwd = root if i else app
        assert "not reachable" in cli(*args[1:], cwd=cwd)
        (app / "main.goose").write_text(program)
        (app / "tests").mkdir()
        (app / "tests/dep_test.goose").write_text(program)
        cli(*lock[1:], cwd=cwd)
        node, = json.loads((app / "bit.lock").read_bytes())["packages"]
        assert (node["version"], node["indexCommit"], node["commit"]) == ("1.0.10", tip, oid)
        assert "1 passed" in cli("test", "--locked", "--offline", "--native" if i else "--jit",
                                 cwd=app, scope=offline)
    print("Two independent consumers used the displayed command and the JSON arguments, offline JIT/native passed")
    checkout, = cache.rglob("dep.goose")
    (checkout.parent / "dep.build").write_text("invalid sidecar should not be opened")
    def checkout_state():
        return {p: (p.stat().st_mtime_ns, p.read_bytes()) for p in checkout.parent.rglob("*") if p.is_file()}
    before = checkout_state()
    assert query("info", "dep", *explicit, cwd=root / "client0") == info
    assert query("search", "dep", *explicit, cwd=root / "client0") == found
    assert checkout_state() == before
    (checkout.parent / "dep.build").unlink()

    # An offline query is allowed to show the old version. Both immediate
    # and deferred installation have to check the current withdrawal.
    pending = consumer("deferred")
    cli(*info["add"][1:], cwd=pending)
    (pending / "main.goose").write_text(program)
    immediate = consumer("immediate")
    (immediate / "main.goose").write_text(program)
    yank("dep", "1.0.10")
    withdrawn = commit(index)
    assert query("info", "dep", *explicit, "--offline", scope=offline)["indexCommit"] == tip
    cli(*info["add"][1:], cwd=immediate, error=b"was withdrawn")
    cli("lock", cwd=pending, error=b"was withdrawn")
    retired = query("info", "dep", "--version", "1.0.10", *explicit, "--offline", scope=offline)
    assert retired["indexCommit"] == withdrawn and retired["add"] is None
    assert query("info", "dep", *explicit)["add"][-1] == "1.0.2"
    limited = query("info", "dep", *explicit, "--limit", "2", "--offline", scope=offline)
    assert [r["version"] for r in limited["results"]] == ["2.0.0", "1.0.2"]
    assert limited["truncated"] and limited["add"][-1] == "1.0.2"
    cli("test", "--locked", "--offline", cwd=root / "client0", scope=offline)
    print("The old query did not revive a withdrawn release or silently install an alternative")

    # Bad records do not produce partial JSON or an install command.
    record = release("broken", "1.0.0")
    record.write_text('{"name":"broken","name":"broken"}')
    commit(index)
    cli("search", "broken", "--json", *explicit, error=b"duplicate")
    record.write_text(" " * (1024 * 1024 + 1))
    commit(index)
    cli("info", "broken", "--json", *explicit, error=b"maximum 1 MiB")
    assert query("info", "dep", *explicit)["indexCommit"] != withdrawn
    (index / "yanked/dep/1.0.10.json").write_text('{"name":"other","version":"1.0.10"}')
    commit(index)
    cli("info", "dep", "--json", *explicit, error=b"invalid withdrawal")
    yank("orphan", "1.0.0")
    commit(index)
    cli("info", "orphan", *explicit, error=b"withdrawal has no release")
    hint, = [p for p in cache.rglob("last-confirmed") if p.read_text() == git(index, "rev-parse", "HEAD")]
    hint.write_text("../unknown")
    cli("info", "dep", *explicit, "--offline", scope=offline, error=b"no confirmed index")
    print("Bad records, mismatched withdrawals, missing and invalid offline snapshot hints rejected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sunbit package discovery ") as tmp:
        exercise(args.exe.resolve(strict=True), Path(tmp).resolve())

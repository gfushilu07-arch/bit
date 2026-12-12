"""Inspect real and archived lock graphs without sources, Git, or a package cache."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from packidx_cli import run

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
from setup_pack_projects import VERSION, setup


def check(bit, work):
    team = work / "team"
    commit = setup(bit, team, registry=True)
    library, index = team / "packindex", team / "index"
    git_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    git_env.pop("SUNBIT_CACHE_DIR", None)
    git_env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
                   SUNBIT_HOME=str(work / "writer cache"))

    def git(cwd, *args):
        return subprocess.check_output(["git", "-c", "user.name=Sunbit", "-c", "user.email=test@example.org",
                                        *args], cwd=cwd, env=git_env).decode().strip()

    index_commit = git(index, "rev-parse", "HEAD")
    right = work / "right source"
    right.mkdir()
    git(right, "init", "--template=", "-q")
    (right / "right.goose").write_text(f'namespace right;\nimport packindex from "{library.as_uri()}@{VERSION}";\n')
    git(right, "add", "--force", "--", "right.goose")
    git(right, "commit", "-qm", "Require packindex")
    git(right, "tag", "stable")
    right_commit = git(right, "rev-parse", "HEAD")
    app = work / "示例 app"
    app.mkdir()
    manifest, lock = app / "custom.project", app / "bit.lock"
    local = app / "local package"
    local.mkdir()
    (local / "left.goose").write_text("namespace left;\nimport packindex;\n")
    spare = app / "spare"
    spare.mkdir()
    (spare / "spare.goose").write_text("namespace spare;\n")
    (app / "main.goose").write_text("import left;\nimport right;\nimport spare;\nfn main() {}\n")
    config = ('format = 2; name = "diamond"; entry = "main.goose";\n'
              'paths = [["left", "local package"], ["spare", "spare"]];\n'
              f'git = [["right", "{right.as_uri()}", "stable"]];\n'
              f'registries = [["team", "{index.as_uri()}"]];\n'
              f'releases = [["packindex", "team", "{VERSION}"]];\n')
    manifest.write_text(config, encoding="utf-8")
    run([bit, "lock", "--project", manifest], cwd=work, env=git_env)
    original = lock.read_bytes()
    assert json.loads(original)["roots"] == ["left", "right", "spare"]

    # Archive just the two metadata files. Neither the working sources, cache
    # nor any Git executable or network protocol is available to the query.
    archive = work / "仅元数据"
    archive.mkdir()
    selected = archive / manifest.name
    shutil.copyfile(manifest, selected)
    archived_lock = archive / lock.name
    archived_lock.write_bytes(original)
    for repo in (index, library, right):
        repo.rename(repo.with_name(repo.name + " unavailable"))
    cache = work / "absent cache"
    env = dict(git_env, SUNBIT_HOME=str(cache), GIT_ALLOW_PROTOCOL="", PATH=str(work / "empty PATH"))

    def query(*args, cwd=work, code=0):
        result = run([bit, "deps", *args], cwd=cwd, env=env, code=code)
        if code:
            assert not result.stdout, result
            return result.stderr.decode()
        assert not result.stderr, result
        return result.stdout.decode().splitlines()

    def report(*args, cwd=work):
        before = archived_lock.read_bytes(), archived_lock.stat().st_mtime_ns
        line, = query("--json", *args, cwd=cwd)
        assert query(*args, "--json", cwd=cwd) == [line]
        assert (archived_lock.read_bytes(), archived_lock.stat().st_mtime_ns) == before
        return json.loads(line)

    args = ("--project", selected.relative_to(work))
    release = (f'transitive "packindex" release "{VERSION}" source "{library.as_uri()}" commit {commit} '
               f'index "{index.as_uri()}" index-commit {index_commit}')
    head = 'project "diamond"'
    original_time = archived_lock.stat().st_mtime_ns
    assert query(*args) == [head, 'direct "left" path "local package"', release,
                            f'direct "right" git "{right.as_uri()}" ref "stable" commit {right_commit}',
                            'direct "spare" path "spare"']
    assert query("--offline", "--why", "packindex", "--locked", *args) == [
        head, release, 'project -> "left"', 'project -> "right"', '"left" -> "packindex"',
        f'"right" -> "packindex" git "{library.as_uri()}" ref "{VERSION}"']
    assert query(*args, "--why", "left") == [head, 'direct "left" path "local package"', 'project -> "left"']
    assert '"absent"' in query(*args, "--why", "absent", code=1)
    assert '"absent"' in query(*args, "--json", "--why", "absent", code=1)
    # Only the source fields already in the lock may appear. This includes
    # file: URLs recorded there, even after the actual repos have moved.
    graph = json.loads(original)
    packages = []
    for node in graph["packages"]:
        relation = "direct" if node["name"] in graph["roots"] else "transitive"
        source = {k: v for k, v in node.items() if k != "requires"}
        packages.append(dict(source, scopes={"application": relation}))
    roots = [{"from": None, "to": name, "scopes": ["application"]} for name in graph["roots"]]
    branches = [{"from": "left", "to": "packindex", "scopes": ["application"]},
                {"from": "right", "to": "packindex", "scopes": ["application"],
                 "url": library.as_uri(), "ref": VERSION}]
    expected = dict(format=1, project=graph["project"], include_tests=False, why=None,
                    packages=packages, edges=roots + branches)
    assert report(*args) == expected
    assert report("--tests", *args) == dict(expected, include_tests=True)
    assert report("--offline", "--why", "packindex", "--locked", *args) == dict(
        expected, why="packindex", packages=packages[:-1], edges=roots[:2] + branches)
    assert archived_lock.read_bytes() == original and archived_lock.stat().st_mtime_ns == original_time
    assert sorted(p.name for p in archive.iterdir()) == ["bit.lock", manifest.name]
    graph["packages"].reverse()
    graph["roots"].reverse()
    archived_lock.write_text(json.dumps(graph))
    assert report(*args) == expected
    graph["packages"].append(graph["packages"][0])
    archived_lock.write_text(json.dumps(graph))
    assert "duplicate package" in query("--json", *args, code=1)

    # Even a qualified edge to an already visited node must agree with its
    # selected commit if the requirement itself names a full Git object ID.
    graph = json.loads(original)
    requirements = next(n for n in graph["packages"] if n["name"] == "right")["requires"]
    edge = requirements[0]
    for oid in (commit.upper(), "b" * 40, "C" * 64):
        edge["ref"] = oid
        archived_lock.write_text(json.dumps(graph))
        if oid == commit.upper():
            assert query(*args, "--why", "packindex")[-1].endswith(f'ref "{oid}"')
        else:
            assert "requested object ID" in query(*args, code=1)
            assert "requested object ID" in query("--json", *args, code=1)
    graph["roots"].append(edge)
    requirements.clear()
    archived_lock.write_text(json.dumps(graph))
    assert "requested object ID" in query(*args, code=1)
    archived_lock.write_bytes(original)

    # A buffered write can succeed initially and fail only when flushed.
    for flags in ([], ["--json"]):
        with archived_lock.open("rb") as readonly:
            lost = subprocess.run([bit, "deps", *args, *flags], cwd=work, env=env, stdout=readonly, stderr=subprocess.PIPE)
        assert lost.returncode == 1 and b"cannot write dependency report" in lost.stderr, lost
    assert archived_lock.read_bytes() == original

    for argv in [("--why",), ("--why", "left", "--why", "right"), ("--project",),
                 ("--project", selected, "--project", selected), ("--unknown",),
                 ("--json", "--json"), ("--why", "--json")]:
        assert "invalid" in query(*argv, code=1)
    selected.write_text(config.replace('"stable"', '"new-branch"'), encoding="utf-8")
    assert query(*args, "--why", "right")[1] == f'direct "right" git "{right.as_uri()}" ref "stable" commit {right_commit}'
    assert report(*args) == expected
    selected.write_text(config.replace('name = "diamond"', 'name = "other"'), encoding="utf-8")
    assert "stale" in query(*args, code=1)
    assert "stale" in query("--json", *args, code=1)
    selected.write_text(config, encoding="utf-8")
    malformed = [original.replace(b"local package", invalid) for invalid in (b"\xff", br"\ud800", b"a\nb", b"a\tb")]
    malformed.extend(original.replace(b'"format": 2', b'"format": ' + token)
                     for token in (b"+2", b"02", b"0x2", b"2.", b"2e+", b"2.00000000000000001",
                                   b"1.99999999999999999999", b"200000000000000001e-17"))
    for bad in malformed:
        archived_lock.write_bytes(bad)
        assert "bit.lock" in query("--json", *args, code=1)
        assert archived_lock.read_bytes() == bad
    # Decimal and exponent notation are valid JSON. A quoted control
    # character and a surrogate pair must round-trip as the original text.
    archived_lock.write_bytes(original.replace(b'"format": 2', b'"format": 0.2e+1')
                              .replace(b'"stable"', br'"line\n\ud83d\ude80"'))
    assert next(p for p in report(*args)["packages"] if p["name"] == "right")["ref"] == "line\n🚀"
    archived_lock.write_text('{"format": 1}', encoding="utf-8")
    assert "bit.lock" in query(*args, code=1)
    assert "bit.lock" in query("--json", *args, code=1)
    archived_lock.unlink()
    assert "missing" in query(*args, code=1)
    assert "missing" in query("--json", *args, code=1)

    # Actual format-1 files shipped before the deps command existed.
    legacy = REPO / "examples" / "packidx"
    for name in ("bit.project", "bit.lock"):
        shutil.copyfile(legacy / name, archive / name)
    assert query(cwd=archive) == ['project "packidx"', 'direct "packindex" path "packindex"']
    old = json.loads(archived_lock.read_bytes())
    node, = old["packages"]
    legacy_report = dict(format=1, project=old["project"], include_tests=False, why=None,
                         packages=[dict(name="packindex", kind="path", path="packindex", scopes={"application": "direct"})],
                         edges=[{"from": None, "to": "packindex", "scopes": ["application"]}])
    assert report(cwd=archive) == legacy_report
    node["requires"] = [node["name"]]
    archived_lock.write_text(json.dumps(old))
    assert query("--why", "packindex", cwd=archive)[-2:] == ['project -> "packindex"', '"packindex" -> "packindex"']
    legacy_report["edges"].append({"from": "packindex", "to": "packindex", "scopes": ["application"]})
    assert report("--why", "packindex", cwd=archive) == dict(legacy_report, why="packindex")
    check_scopes(archived_lock, old["project"], archive, query, report)
    old.update(roots=[], packages=[])
    archived_lock.write_text(json.dumps(old))
    assert query(cwd=archive) == ['project "packidx"', "no locked dependencies"]
    assert report(cwd=archive) == dict(legacy_report, packages=[], edges=[])
    assert not cache.exists()
    cache.mkdir()
    marker = cache / "keep"
    marker.write_bytes(b"original")
    timestamp = marker.stat().st_mtime_ns
    assert query(cwd=archive)[-1] == "no locked dependencies"
    assert list(cache.iterdir()) == [marker] and marker.read_bytes() == b"original"
    assert marker.stat().st_mtime_ns == timestamp


def check_scopes(lock, project, archive, query, report):
    # A shared package uses different modules per scope. Include package
    # names that also appear as root labels in the text report.
    def package(name, *children):
        return dict(name=name, kind="path", path=name, requires=list(children))

    app = dict(format=1, project=project, roots=[{"name": "project", "path": "project"}],
               packages=[package("project", "leaf", "shared"), package("shared"), package("leaf")])
    tests = dict(format=1, project=project, roots=["tests"],
                 packages=[package("tests", "project"), package("project", "oracle", "shared"),
                           package("shared"), package("oracle")])
    scoped = dict(format=3, application=app, tests=tests, testPackages=["tests"])
    lock.write_text(json.dumps(scoped).replace('"format": 3', '"format": 3.0000000000000001'))
    assert "bit.lock" in query("--json", "--tests", cwd=archive, code=1)
    lock.write_text(json.dumps(scoped))
    assert "oracle" in query("--json", "--why", "oracle", cwd=archive, code=1)
    assert [p["name"] for p in report(cwd=archive)["packages"]] == ["leaf", "project", "shared"]
    both = report("--tests", "--why", "shared", cwd=archive)
    assert both["include_tests"] and both["why"] == "shared"
    assert {p["name"]: p["scopes"] for p in both["packages"]} == {
        "project": {"application": "direct", "tests": "transitive"},
        "shared": {"application": "transitive", "tests": "transitive"},
        "tests": {"tests": "direct"}}
    assert both["edges"] == [
        {"from": None, "to": "project", "path": "project", "scopes": ["application"]},
        {"from": None, "to": "tests", "scopes": ["tests"]},
        {"from": "project", "to": "shared", "scopes": ["application", "tests"]},
        {"from": "tests", "to": "project", "scopes": ["tests"]}]
    assert query("--tests", "--why", "shared", cwd=archive)[2:] == [
        'project -> "project" path "project"', 'tests -> "tests"',
        '"project" -> "shared"', '"tests" -> "project"']
    for target, scope, names in (("leaf", "application", ["leaf", "project"]),
                                 ("oracle", "tests", ["oracle", "project", "tests"])):
        why = report("--tests", "--why", target, cwd=archive)
        assert [p["name"] for p in why["packages"]] == names
        assert all(list(p["scopes"]) == [scope] for p in why["packages"])
        assert len(why["edges"]) == len(names) and all(e["scopes"] == [scope] for e in why["edges"])
    # A path-qualified request and an unqualified one are different edges.
    tests["packages"][1]["requires"][1] = dict(name="shared", path="shared")
    lock.write_text(json.dumps(scoped))
    edges = report("--tests", cwd=archive)["edges"]
    assert [e for e in edges if e["to"] == "shared"] == [
        {"from": "project", "to": "shared", "scopes": ["application"]},
        {"from": "project", "to": "shared", "path": "shared", "scopes": ["tests"]}]
    tests["packages"][1]["path"] = "other"
    lock.write_text(json.dumps(scoped))
    assert "conflicting" in query("--json", "--tests", cwd=archive, code=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit read-only dependency queries passed")

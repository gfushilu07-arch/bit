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
    assert archived_lock.read_bytes() == original and archived_lock.stat().st_mtime_ns == original_time
    assert sorted(p.name for p in archive.iterdir()) == ["bit.lock", manifest.name]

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
    graph["roots"].append(edge)
    requirements.clear()
    archived_lock.write_text(json.dumps(graph))
    assert "requested object ID" in query(*args, code=1)
    archived_lock.write_bytes(original)

    # A buffered write can succeed initially and fail only when flushed.
    with archived_lock.open("rb") as readonly:
        lost = subprocess.run([bit, "deps", *args], cwd=work, env=env, stdout=readonly, stderr=subprocess.PIPE)
    assert lost.returncode == 1 and b"cannot write dependency report" in lost.stderr, lost
    assert archived_lock.read_bytes() == original

    for argv in [("--why",), ("--why", "left", "--why", "right"), ("--project",),
                 ("--project", selected, "--project", selected), ("--unknown",)]:
        assert "invalid" in query(*argv, code=1)
    selected.write_text(config.replace('"stable"', '"new-branch"'), encoding="utf-8")
    assert query(*args, "--why", "right")[1] == f'direct "right" git "{right.as_uri()}" ref "stable" commit {right_commit}'
    selected.write_text(config.replace('name = "diamond"', 'name = "other"'), encoding="utf-8")
    assert "stale" in query(*args, code=1)
    selected.write_text(config, encoding="utf-8")
    archived_lock.write_text('{"format": 1}', encoding="utf-8")
    assert "bit.lock" in query(*args, code=1)
    archived_lock.unlink()
    assert "missing" in query(*args, code=1)

    # Actual format-1 files shipped before the deps command existed.
    legacy = REPO / "examples" / "packidx"
    for name in ("bit.project", "bit.lock"):
        shutil.copyfile(legacy / name, archive / name)
    assert query(cwd=archive) == ['project "packidx"', 'direct "packindex" path "packindex"']
    old = json.loads(archived_lock.read_bytes())
    node, = old["packages"]
    node["requires"] = [node["name"]]
    archived_lock.write_text(json.dumps(old))
    assert query("--why", "packindex", cwd=archive)[-2:] == ['project -> "packindex"', '"packindex" -> "packindex"']
    old.update(roots=[], packages=[])
    archived_lock.write_text(json.dumps(old))
    assert query(cwd=archive) == ['project "packidx"', "no locked dependencies"]
    assert not cache.exists()
    cache.mkdir()
    marker = cache / "keep"
    marker.write_bytes(b"original")
    timestamp = marker.stat().st_mtime_ns
    assert query(cwd=archive)[-1] == "no locked dependencies"
    assert list(cache.iterdir()) == [marker] and marker.read_bytes() == b"original"
    assert marker.stat().st_mtime_ns == timestamp


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit read-only dependency queries passed")

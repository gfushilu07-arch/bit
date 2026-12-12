"""Exercise the independent pack index applications against Git's own index records."""
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from packidx_cli import EXAMPLES, EXE_SUFFIX, make_index, run
from release_target import RELEASE_TARGETS, check_release_target


def commands(bit, project, root, env, target):
    options = ["--project", project / "bit.project", "--locked", "--offline"]
    native = root / (project.name + EXE_SUFFIX)
    run([bit, "build", *options, "-o", native], cwd=root, env=env)
    if target:
        check_release_target(native, target)
    return [[bit, "run", *options, "--"], [native]]


def check_stat(programs, root, env, indexes):
    usage = b"usage: packstat sha1|sha256 INDEX\n"
    for command in programs:
        for algorithm, (idx, entries) in indexes.items():
            # make_index forces every offset through the wide table for SHA-256.
            wide = len(entries) if algorithm == "sha256" else 0
            expected = (f"format {algorithm}\nobjects {len(entries)}\nwide_offsets {wide}\n"
                        f"index_bytes {idx.stat().st_size}\n").encode()
            p = run([*command, algorithm, idx], cwd=root, env=env)
            assert (p.stdout, p.stderr) == (expected, b""), p
        assert run([*command, "--help"], cwd=root, env=env).stdout == usage
        p = run([*command, "sha1", "empty.idx"], cwd=root, env=env)
        assert (p.stdout, p.stderr) == (b"format sha1\nobjects 0\nwide_offsets 0\nindex_bytes 1072\n", b""), p
        for args, error in [([], usage), (["sha512", "x"], usage),
                            (["sha1", "absent.idx"], b"packstat: cannot read absent.idx\n"),
                            (["sha1", "broken.idx"], b"packstat: invalid sha1 v2 pack index: broken.idx\n")]:
            p = run([*command, *args], cwd=root, env=env, code=2)
            assert (p.stdout, p.stderr) == (b"", error), p


def check_where(programs, root, env, indexes):
    for command in programs:
        for algorithm, (idx, entries) in indexes.items():
            oid, offset = next(iter(entries.items()))
            other = root / f"second {algorithm}.idx"
            shutil.copyfile(idx, other)
            hit = os.fsencode(idx.name) + b"\t" + offset + b"\n"
            cwd = idx.parent
            p = run([*command, oid.upper(), idx.name, other], cwd=cwd, env=env)
            assert (p.stdout, p.stderr) == (hit + os.fsencode(other) + b"\t" + offset + b"\n", b""), p
            p = run([*command, "0" * len(oid), idx], cwd=cwd, env=env, code=1)
            assert (p.stdout, p.stderr) == (b"", b""), p
            p = run([*command, oid, idx.name, "missing.idx"], cwd=cwd, env=env, code=2)
            assert (p.stdout, p.stderr) == (hit, b"packwhere: cannot read missing.idx\n"), p
            p = run([*command, oid, "broken.idx"], cwd=root, env=env, code=2)
            assert p.stdout == b"" and b"invalid v2 pack index" in p.stderr, p
        for value in ("abc", "z" * 40):
            p = run([*command, value, "empty.idx"], cwd=root, env=env, code=2)
            assert p.stdout == b"" and b"object ID" in p.stderr, p


def check_withdrawal(bit, projects, index, base, env):
    marker = index / "yanked/packindex/1.0.0.json"
    marker.parent.mkdir(parents=True)
    marker.write_text('{"name":"packindex","version":"1.0.0"}\n', encoding="utf-8")
    run(["git", "add", "--force", "--", marker.relative_to(index)], cwd=index, env=env)
    run(["git", "-c", "user.name=Sunbit", "-c", "user.email=examples@sunbit.invalid",
         "commit", "-qm", "Withdraw packindex 1.0.0"], cwd=index, env=env)
    review = run([sys.executable, "tools/check_registry.py", "--base", base], cwd=index, env=env)
    assert b"1 withdrawn" in review.stdout, review

    fresh = projects / "fresh consumer"
    fresh.mkdir()
    for name in ("bit.project", "main.goose"):
        shutil.copyfile(projects / "packstat" / name, fresh / name)
    settings = {**env, "SUNBIT_HOME": str(projects / "fresh cache"), "GIT_ALLOW_PROTOCOL": "file"}
    rejected = run([bit, "lock"], cwd=fresh, env=settings, code=1)
    withdrawn_at = run(["git", "rev-parse", "HEAD"], cwd=index, env=env).stdout.strip()
    assert b"registry release packindex@1.0.0 was withdrawn at " + withdrawn_at in rejected.stderr, rejected
    assert not (fresh / "bit.lock").exists()
    print(f"Fresh lock after withdrawal: exit {rejected.returncode}; {review.stdout.decode().strip()}")


def check_independent_projects(bit, scripts, root, env, indexes, *, registry):
    projects = root / "separate repositories"
    args = [sys.executable, scripts / "setup_pack_projects.py", "--exe", bit, "--out", projects]
    if registry:
        args.append("--registry")
    # A developer may ignore lock files globally in other projects.
    config = root / "user config"
    (config / "git").mkdir(parents=True)
    (config / "git/ignore").write_text("bit.lock\n", encoding="utf-8")
    run(args, cwd=root, env={**env, "XDG_CONFIG_HOME": str(config)})
    source = projects / "packindex"
    commit = run(["git", "rev-parse", "HEAD"], cwd=source, env=env).stdout.decode().strip()
    assert commit == "a859ed6355ece0bf415e1871bf9e03243f64fb83", commit
    package = dict(name="packindex", url=source.as_uri(), commit=commit, objectFormat="sha1", requires=[])
    if registry:
        index = projects / "index"
        index_commit = run(["git", "rev-parse", "HEAD"], cwd=index, env=env).stdout.decode().strip()
        assert (index / ".github/workflows/registry.yml").read_bytes() == (scripts / "registry-review.yml").read_bytes()
        package.update(kind="release", version="1.0.0", registry=index.as_uri(), indexCommit=index_commit)
        check_withdrawal(bit, projects, index, index_commit, env)
        index.rename(projects / "unavailable index")
    else:
        package.update(kind="git", ref="1.0.0")
    source.rename(projects / "unavailable source")
    idx, entries = indexes["sha1"]
    oid, offset = next(iter(entries.items()))
    for name in ("packstat", "packwhere"):
        project = projects / name
        cache = projects / "caches" / name
        offline = {**env, "SUNBIT_HOME": str(cache), "GIT_ALLOW_PROTOCOL": ""}
        assert (project / ".git").is_dir()
        assert (project / "README.md").is_file()
        snapshot = (project / "bit.lock").read_bytes()
        assert run(["git", "show", "HEAD:bit.lock"], cwd=project, env=env).stdout == snapshot
        lock = json.loads(snapshot)
        assert lock["format"] == (2 if registry else 1)
        assert lock["roots"] == ["packindex"] and lock["packages"] == [package], lock
        cached, = cache.glob(f"pkg/locked/*/*/sha1/{commit}")
        assert (cached / "packindex.goose").is_file()
        native = root / (name + "-detached" + EXE_SUFFIX)
        run([bit, "build", "--offline", "--locked", "-o", native], cwd=project, env=offline)
        if name == "packstat":
            result = run([native, "sha1", idx], cwd=root, env=offline)
            assert f"objects {len(entries)}\n".encode() in result.stdout, result
        else:
            result = run([native, oid, idx.name], cwd=idx.parent, env=offline)
            assert result.stdout == os.fsencode(idx.name) + b"\t" + offset + b"\n", result
        assert not result.stderr and (project / "bit.lock").read_bytes() == snapshot
        if registry:
            print(f"{name} rebuilt offline at {commit}:\n{result.stdout.decode().strip()}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--exe", type=Path, help="test the source checkout")
    mode.add_argument("--release", type=Path, help="test projects and registry tools from an unpacked release")
    parser.add_argument("--release-platform", choices=RELEASE_TARGETS, help="verify the compiler and rebuilt target architecture")
    args = parser.parse_args()
    if args.release_platform and not args.release:
        parser.error("--release-platform requires --release")
    layout = args.release.resolve() if args.release else EXAMPLES.parent
    bit = layout / ("bit" + EXE_SUFFIX) if args.release else args.exe.resolve()
    examples = layout / "examples"
    with TemporaryDirectory(prefix="sunbit consumers ") as tmp:
        root = Path(tmp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.pop("SUNBIT_CACHE_DIR", None)
        env.pop("GOOSE_STDLIB", None)
        env.pop("GOOSE_TCCLIB", None)
        env.update(SUNBIT_HOME=str(root / "cache"), GIT_ALLOW_PROTOCOL="",
                   GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        indexes = {a: make_index(root, a, env) for a in ("sha1", "sha256")}
        (root / "broken.idx").write_bytes(b"not a Git index")
        (root / "empty.idx").write_bytes(bytes.fromhex("ff744f6300000002") + bytes(1024 + 40))
        if args.release_platform:
            check_release_target(bit, args.release_platform)
            version = run([bit, "version"], cwd=root, env=env).stdout.decode().strip()
            print(f"{args.release_platform}: {version}")
        check_stat(commands(bit, examples / "packstat", root, env, args.release_platform), root, env, indexes)
        check_where(commands(bit, examples / "packwhere", root, env, args.release_platform), root, env, indexes)
        if args.release:
            source = root / "input.bin"
            source.write_bytes(bytes(range(256)) * 33)
            for command in commands(bit, examples / "filecopy", root, env, args.release_platform):
                target = root / "new copy"
                run([*command, source, target], cwd=root, env=env)
                assert target.read_bytes() == source.read_bytes()
                target.write_bytes(b"keep original")
                rejected = run([*command, source, target], cwd=root, env=env, code=1)
                assert b"cannot create" in rejected.stderr and b"confirmed 0 bytes" in rejected.stderr, rejected
                assert target.read_bytes() == b"keep original"
                target.unlink()
            print(f"filecopy: {source.stat().st_size} bytes matched; existing target preserved (exit {rejected.returncode})")
        check_independent_projects(bit, layout / "scripts", root, env, indexes, registry=bool(args.release))
    if args.release:
        print("Unpacked filecopy, packstat, packwhere and both registry-locked builds passed")
    else:
        print("Independent pack index application checks passed")

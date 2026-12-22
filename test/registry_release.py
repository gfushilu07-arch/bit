"""Run the Git registry and optional rollback drill from an unpacked bit lang distribution."""
import argparse
import filecmp
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "test"))
from registry_https import fixture
from registry_lab import Registry

LOCKED = ("--locked", "--offline")
EXPECTED = ["format sha256", "objects 0", "wide_offsets 0", "index_bytes 1096"]


def tools(work):
    # Hosted runners may put node beside Git and Python. Expose only the
    # Unix tools needed by Git, its hooks and the native compiler in that case.
    if os.name == "nt":
        paths = [p for p in os.get_exec_path() if p and not any(
            shutil.which(name, path=p) for name in ("node", "nodejs"))]
        git = shutil.which("git", path=os.pathsep.join(paths))
        if git and not shutil.which("openssl", path=os.pathsep.join(paths)):
            paths.append(str(Path(git).parent.parent / "mingw64/bin"))
        return os.pathsep.join(paths)
    folder = work / "tools"
    folder.mkdir()
    (folder / "python3").symlink_to(sys.executable)
    for name in ("git openssl ssh ssh-keygen sh bash env cat tr sed mkdir expr dirname basename rm "
                 "cc c++ gcc g++ clang clang++ ld as ar xcrun xcode-select dsymutil nm strip uname "
                 "lipo codesign").split():
        path = shutil.which(name, path=None if name in ("git", "openssl", "ssh", "ssh-keygen") else os.defpath)
        if path:
            (folder / name).symlink_to(Path(path).absolute())
    return str(folder)


def route(lab, bit, env, site):
    lab.run(bit, "registry", "mirror", "set", "--kind", "index", "--from", lab.url, "--to",
            lab.server.base + lab.copies[site].name, "--allow-origin", scope=env)
    return (Path(env["SUNBIT_HOME"]) / "registry-mirrors.json").read_bytes()


def lookup(lab, bit, env, head, site):
    lab.server.visits.clear()
    args = ("packindex", "--index", lab.url, "--json")
    found = json.loads(lab.run(bit, "search", *args, scope=env))
    info = json.loads(lab.run(bit, "info", *args, scope=env))
    assert found["results"] == info["results"] and info["indexCommit"] == head
    assert info["add"][-2:] == ["--version", "1.4.0"]
    assert set(lab.server.visits) == {lab.index.name, lab.copies[site].name}, lab.server.visits
    return info["add"][1:]


def projects(lab, bit, env, add, oid):
    work = lab.root
    examples = bit.parent / "examples"
    library = Path("packidx/packindex/packindex.goose")
    (work / library.parent).mkdir(parents=True)
    shutil.copyfile(examples / library, work / library)
    apps = {kind: work / kind for kind in ("path", "direct", "private", "public")}
    private = work / "team.git"
    lab.init(private)
    (private / "registry.json").write_text('{"format":1}\n')
    record = private / "packages/packindex/1.4.0.json"
    record.parent.mkdir(parents=True)
    record.write_text(json.dumps(dict(name="packindex", version="1.4.0", objectFormat="sha1",
                                      url=(work / "packindex.git").as_uri(), commit=oid)))
    lab.commit(private, "Team release")
    for kind, app in apps.items():
        app.mkdir()
        if kind == "path":
            for name in ("bit.project", "bit.lock"):
                shutil.copyfile(examples / "packstat" / name, app / name)
        elif kind == "public":
            lab.run(bit, "init", cwd=app, scope=env)
            lab.run(bit, *add, cwd=app, scope=env)
        else:
            common = 'name = "packstat";\nentry = "main.goose";\n'
            if kind == "direct":
                text = 'format = 1;\n' + common + f'git = [["packindex", "{lab.server.base}packindex.git", "{oid}"]];\n'
            else:
                text = ('format = 2;\n' + common + f'registries = [["team", "{private.as_uri()}"]];\n'
                        'releases = [["packindex", "team", "1.4.0"]];\n')
            (app / "bit.project").write_text(text)
        shutil.copyfile(examples / "packstat/main.goose", app / "main.goose")
        if kind != "path":
            scope = dict(env, GIT_ALLOW_PROTOCOL="file") if kind == "private" else env
            lab.run(bit, "lock", cwd=app, scope=scope)
            item, = json.loads((app / "bit.lock").read_bytes())["packages"]
            assert item["commit"] == oid
            if kind == "public":
                assert item["registry"] == lab.url and item["url"] == lab.server.base + "packindex.git"
    lab.run(bit, "vendor", *LOCKED, cwd=apps["public"], scope=dict(env, GIT_ALLOW_PROTOCOL=""))
    assert (apps["public"] / "vendor/FORMAT").is_file()
    return apps


def inputs(apps):
    files = [app / name for app in apps.values() for name in ("bit.project", "bit.lock", "main.goose")]
    files.append(apps["path"].parent / "packidx/packindex/packindex.goose")
    files.extend(p for p in (apps["public"] / "vendor").rglob("*") if p.is_file())
    return {p: p.read_bytes() for p in files}


def rebuild(lab, bit, env, apps, saved, stage):
    for kind, app in [*apps.items(), ("vendored", apps["public"])]:
        scope = env
        if stage == "candidate" or kind == "vendored":
            cache = lab.root / (stage + "-" + kind)
            assert not cache.exists()
            scope = dict(env, SUNBIT_CACHE_DIR=str(cache))
        lab.server.visits.clear()
        if stage == "candidate" and kind in ("direct", "public", "private"):
            protocol = "file" if kind == "private" else "https"
            lab.run(bit, "fetch", "--locked", cwd=app, scope=dict(scope, GIT_ALLOW_PROTOCOL=protocol))
            expected = set() if kind == "private" else {"packindex.git"}
            assert set(lab.server.visits) == expected, lab.server.visits
            lab.server.visits.clear()
        local = dict(scope, GIT_ALLOW_PROTOCOL="")
        flags = ("--vendored",) if kind == "vendored" else LOCKED
        args = ("sha256", lab.root / "empty.idx")
        result = lab.run(bit, "run", *flags, "--", *args, cwd=app, scope=local)
        assert result.splitlines() == EXPECTED, (stage, kind, result)
        if kind == "public":
            exe = lab.root / ("packstat-" + stage + (".exe" if os.name == "nt" else ""))
            lab.run(bit, "build", *flags, "-o", exe, cwd=app, scope=local)
            assert lab.run(exe, *args, scope=local).splitlines() == EXPECTED
        if kind == "vendored":
            assert not (cache / "pkg").exists()
        assert not lab.server.visits and inputs(apps) == saved, (stage, kind)
        print(stage, kind, "lock", hashlib.sha256(saved[app / "bit.lock"]).hexdigest(), "offline OK")


def exercise(lab, previous):
    bit, work = lab.bit, lab.root
    original = previous or bit
    identity = lab.run(bit, "version")
    print("candidate", identity)
    if previous:
        old = lab.run(previous, "version")

        def version(banner):
            # A display name change alone cannot establish an upgrade.
            match = re.match(r"(?:bit lang|Sunbit) (\S+) \(", banner)
            if not match:
                raise ValueError(f"expected a bit executable, got {banner}")
            return match[1]

        if version(old) == version(identity):
            raise ValueError("--previous requires a different toolchain version")
        print("previous", old)
    oid = lab.author("packindex", "1.4.0")
    head = lab.submit("packindex", "1.4.0", oid)
    lab.sync(head)
    lab.check_inventory(oid)
    env = dict(lab.server.env, SUNBIT_HOME=str(work / "profile"), SUNBIT_CACHE_DIR=str(work / "original"))
    settings = route(lab, original, env, 0)
    routes = lab.run(original, "registry", "mirror", "list", "--json", scope=env)
    add = lookup(lab, original, env, head, 0)
    apps = projects(lab, original, env, add, oid)
    # Empty v2 SHA-256 index with a 256-entry fanout table and two 32-byte hashes.
    (work / "empty.idx").write_bytes(b"\xfftOc" + (2).to_bytes(4, "big") + bytes(1088))
    saved = inputs(apps)
    if previous:
        rebuild(lab, previous, env, apps, saved, "baseline")
    fresh = dict(env, SUNBIT_CACHE_DIR=str(work / "lookup"))
    assert route(lab, bit, fresh, 1) != settings
    assert lookup(lab, bit, fresh, head, 1) == add
    lab.sync(lab.submit("packindex", "1.4.0"))
    lab.check_inventory(oid)
    print("signed publish and yank, both index replicas, metadata-only inventories OK")
    rebuild(lab, bit, fresh, apps, saved, "candidate")
    lab.server.offline.update(["packindex.git", lab.index.name, *(r.name for r in lab.copies)])
    assert route(lab, bit, fresh, 0) == settings
    assert lab.run(original, "registry", "mirror", "list", "--json", scope=env) == routes
    assert not lab.server.visits
    if previous:
        rebuild(lab, previous, env, apps, saved, "rollback")
    print("registry drill passed, original mirror settings restored")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", type=Path, help="bit from an earlier unpacked registry-capable distribution")
    args = parser.parse_args()
    bit = ROOT / ("bit.exe" if os.name == "nt" else "bit")
    previous = args.previous.resolve(strict=True) if args.previous else None
    if previous and filecmp.cmp(previous, bit, shallow=False):
        parser.error("supply a different compiler for --previous")
    for rel in ("docs/packages.md", "docs/design/sunbit-registry-delivery.md", "scripts/registry-review.yml",
                "scripts/verify_registry_restore.py", "scripts/registry_proposal.py"):
        if not (ROOT / rel).is_file():
            parser.error(f"missing packaged file: {rel}")
    with TemporaryDirectory(prefix="sb-reg-") as tmp:
        root = Path(tmp).resolve()
        with patch.dict(os.environ, PATH=tools(root)):
            assert not shutil.which("node") and not shutil.which("nodejs")
            print("Node off PATH, Python", sys.version.split()[0])
            for command in (["git", "version"], ["ssh", "-V"], ["openssl", "version"]):
                print(subprocess.check_output(command, stderr=subprocess.STDOUT, timeout=10).decode().strip())
            with fixture(root) as service:
                exercise(Registry(bit, root, service), previous)

"""SUNB-45 producer for isolated experiments. Never edit the source bit.lock."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile


class Unsupported(Exception):
    """The package must keep its Git checkout."""


def sha(data):
    return hashlib.sha256(data).hexdigest().encode()


def field(data):
    return str(len(data)).encode() + b":" + data


def digest(node, links, records):
    header = b"sunbit-snapshot-v1\n" + field(node["url"].encode()) + node["commit"].encode() + b"\n"
    h = hashlib.sha256(header + sha(links))
    for name in sorted(records):
        h.update(field(name) + records[name])
    return h.hexdigest()


def file_record(mode, data):
    return b"f%d:" % (mode & 0o111) + sha(data)


def checkout(cache, node):
    # Match Hex8 and ProjectRepoKey. The bucket only narrows the search,
    # and the first matching full URL determines the checkout.
    url = node["url"].encode()
    h = 14695981039346656037
    for byte in url:
        h = ((h ^ byte) * 1099511628211) & 0xffffffffffffffff
    bucket = cache / "pkg/locked" / f"{h >> 32:08x}"
    slot = 0
    while (bucket / str(slot) / "url").read_bytes() != url:
        slot += 1
    base = bucket / str(slot) / node["objectFormat"] / node["commit"]
    generation = 0
    while Path(f"{base}.repair{generation + 1}").exists():
        generation += 1
    return Path(f"{base}.repair{generation}") if generation else base


def portable_text(raw):
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise Unsupported("non-UTF-8 path or link target") from e


def materialize(repo, commit, dest, env, records, links, native, prefix=b"", *, metadata=None):
    """Walk the actual object graph, even if a working tree or index lies."""
    algorithm = {40: "sha1", 64: "sha256"}[len(commit)]
    cmd = ["git", "--no-replace-objects", "cat-file", "--batch"]
    with subprocess.Popen(cmd, cwd=repo, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as git:
        def read(oid, kind):
            if not re.fullmatch(b"[a-f0-9]{%d}" % len(commit), oid):
                raise ValueError("invalid object name")
            git.stdin.write(oid + b"\n")
            git.stdin.flush()
            header = git.stdout.readline().split()
            if len(header) != 3 or header[:2] != [oid, kind]:
                raise ValueError(f"missing {kind!r} {oid!r}")
            data = git.stdout.read(int(header[2]))
            check = hashlib.new(algorithm, kind + b" %d\0" % len(data) + data)
            if git.stdout.read(1) != b"\n" or check.hexdigest().encode() != oid:
                raise ValueError(f"object mismatch {oid!r}")
            if metadata is not None and kind != b"blob":
                metadata(oid.decode(), kind, data)
            return data

        def tree(oid, parent, directory):
            raw = read(oid, b"tree")
            i = 0
            while i < len(raw):
                end = raw.index(b"\0", i)
                mode, leaf = raw[i:end].split(b" ", 1)
                i = end + 1 + len(commit) // 2
                child = raw[end + 1:i].hex().encode()
                if (leaf.lower() in (b"", b".", b"..", b".git", b".gitattributes")
                        or any(c in leaf for c in (b"/", b"\\", b":")) or leaf.endswith((b" ", b"."))):
                    raise Unsupported("nonportable name or checkout attributes")
                key = directory + leaf
                path = parent / portable_text(leaf)
                if mode in (b"40000", b"160000"):
                    path.mkdir()
                    records[key] = b"d"
                    if mode == b"160000":
                        links[key.decode()] = child.decode()
                        materialize(repo / key[len(prefix):].decode(), child.decode(), path, env,
                                    records, links, native, key + b"/", metadata=metadata)
                    else:
                        tree(child, path, key + b"/")
                    continue
                if leaf.lower().endswith(b".build") and not native:
                    raise Unsupported("native builds require an explicitly reviewed fixture")
                data = read(child, b"blob")
                if mode == b"120000":
                    if os.name == "nt" or b"/" in data or b"\\" in data or data in (b"", b".", b".."):
                        raise Unsupported("only sibling links on POSIX")
                    path.symlink_to(portable_text(data))
                    records[key] = b"l" + sha(data)
                elif mode in (b"100644", b"100755"):
                    if os.name == "nt" and mode == b"100755":
                        raise Unsupported("cannot verify POSIX execute bits")
                    with path.open("xb") as out:
                        out.write(data)
                    path.chmod(0o555 if mode == b"100755" else 0o444)
                    records[key] = file_record(int(mode, 8), data)
                else:
                    raise Unsupported("unknown tree mode")

        first = read(commit.encode(), b"commit").split(b"\n", 1)[0]
        if not first.startswith(b"tree "):
            raise ValueError("missing tree")
        tree(first[5:], dest, prefix)
        git.stdin.close()
        if git.wait():
            raise ValueError("git cat-file failed")


def on_disk(node, slot):
    def mode_of(path):
        info = path.lstat()
        if os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("unsupported Windows reparse point")
        return info.st_mode

    if not stat.S_ISDIR(mode_of(slot)) or {p.name for p in slot.iterdir()} != {"src", "gitlinks"}:
        raise ValueError("unexpected snapshot entry")
    root, links = slot / "src", slot / "gitlinks"
    if not stat.S_ISDIR(mode_of(root)) or not stat.S_ISREG(mode_of(links)):
        raise ValueError("unexpected snapshot type")
    records = {}

    def visit(directory):
        for path in directory.iterdir():
            name = path.relative_to(root).as_posix().encode()
            mode = mode_of(path)
            if stat.S_ISDIR(mode):
                records[name] = b"d"
                visit(path)
            elif stat.S_ISLNK(mode):
                records[name] = b"l" + sha(os.readlink(path).encode())
            elif stat.S_ISREG(mode):
                records[name] = file_record(mode, path.read_bytes())
            else:
                raise ValueError("unexpected file type")
    visit(root)
    return digest(node, links.read_bytes(), records)


def discard(stage):
    # Only for private, unpublished temporary trees and benchmark fixtures.
    for directory, _, files in os.walk(stage):
        Path(directory).chmod(0o755)
        if os.name == "nt":
            for name in files:
                (Path(directory) / name).chmod(0o644)
    shutil.rmtree(stage)


def publish(node, repo, store, env, native):
    stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=store))
    try:
        records, modules = {}, {}
        (stage / "src").mkdir()
        materialize(repo, node["commit"], stage / "src", env, records, modules, native)
        links = json.dumps(modules, sort_keys=True, separators=(",", ":")).encode()
        expected = digest(node, links, records)
        (stage / "gitlinks").write_bytes(links)
        (stage / "gitlinks").chmod(0o444)
        if on_disk(node, stage) != expected:
            raise Unsupported("filesystem changed the source representation")
        if os.name != "nt":
            for path, _, _ in os.walk(stage, topdown=False):
                Path(path).chmod(0o555)

        # Match VerifiedSnapshot even if the original slot disappeared.
        # Do not repair an older directory while a later one is selected.
        generation = 0
        while True:
            slot = store / (expected + (f".repair{generation}" if generation else ""))
            following = store / f"{expected}.repair{generation + 1}"
            if os.path.lexists(following):
                generation += 1
                continue
            if os.path.lexists(slot):
                try:
                    if on_disk(node, slot) == expected:
                        return expected
                except (ValueError, OSError):
                    pass
                generation += 1
                slot = following
            try:
                stage.rename(slot)
            except OSError:
                if not os.path.lexists(slot):
                    raise
                continue  # Another writer won. Check its generation.
            # Filling a hole can make an orphaned newer generation visible.
            # Start again with fresh staging if readers will select that one.
            if os.path.lexists(store / f"{expected}.repair{generation + 1}"):
                return None
            return expected
    finally:
        if stage.exists():
            discard(stage)


def export(node, repo, store, env, native=False):
    store.mkdir(parents=True, exist_ok=True)
    while True:
        result = publish(node, repo, store, env, native)
        if result is not None:
            return result


def prepare(bit, project, cache, output, env, native=()):
    source = project / "bit.lock"
    original = source.read_bytes()
    graph = json.loads(original)
    settings = dict(env, SUNBIT_CACHE_DIR=str(cache), GIT_NO_LAZY_FETCH="1")
    subprocess.run([bit, "fetch", "--locked", "--offline"], cwd=project, env=settings,
                   check=True, stdout=subprocess.DEVNULL, timeout=600)
    digests = {}
    scopes = [graph["application"], graph["tests"]] if graph["format"] == 3 else [graph]
    for scope in scopes:
        for node in scope["packages"]:
            name = node["name"]
            if node["kind"] == "path" or name in digests:
                continue
            repo = checkout(cache, node)
            try:
                digests[name] = export(node, repo, cache / "pkg/snap-v1", settings, name in native)
            except Unsupported:
                continue  # No digest for this node. Its original Git checks remain mandatory.
    if not digests:
        raise Unsupported("no eligible packages")
    record = dict(format="sunbit-snapshot-v1", graph=graph, sha256=digests)
    encoded = (json.dumps(record, indent=2) + "\n").encode()
    if source.read_bytes() != original:
        raise ValueError("source lock changed during export")
    if output.exists():
        if output.read_bytes() != encoded:
            raise ValueError("refusing to change an existing lock")
    else:
        # Publish with create-if-absent semantics, including concurrent exports.
        with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as f:
            temp = Path(f.name)
            try:
                f.write(encoded)
                f.close()
                try:
                    os.link(temp, output)
                except FileExistsError:
                    if output.read_bytes() != encoded:
                        raise ValueError("concurrent lock change")
            finally:
                f.close()
                temp.unlink()
    return digests


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("exe", "project", "cache", "output"):
        parser.add_argument("--" + flag, type=Path, required=True)
    parser.add_argument("--reviewed-native", action="append", default=[])
    args = parser.parse_args()
    print(prepare(args.exe.resolve(), args.project.resolve(), args.cache.resolve(), args.output.absolute(),
                  os.environ, args.reviewed_native))

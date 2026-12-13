"""SUNB-51 reference reader for sunbit-vendor-v1. No Git or package cache required."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import unicodedata


FORMAT = b"sunbit-vendor-v1\n"


def locked_sources(bit, manifest, env):
    # Use the ordinary reader for lock versions, graph validation and overlaps.
    # Neither the export directory nor its metadata can grant an import.
    lock = manifest.with_name("bit.lock")
    before = lock.read_bytes()
    result = subprocess.run([bit, "deps", "--project", manifest, "--locked", "--offline", "--tests", "--json"],
                            env=env, capture_output=True, timeout=60)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip())
    report = json.loads(result.stdout)
    if report["format"] != 1 or not report["include_tests"] or lock.read_bytes() != before:
        raise ValueError("unexpected graph or lock changed during inspection")
    return before, report["packages"]


def marker(lock):
    return FORMAT + b"lock-sha256 " + hashlib.sha256(lock).hexdigest().encode() + b"\n"


def object_hash(kind, size, width):
    # Git hashes the uncompressed bytes, including the kind, length and NUL.
    digest = hashlib.new({40: "sha1", 64: "sha256"}[width])
    digest.update(kind + b" %d\0" % size)
    return digest


def object_id(kind, data, width):
    digest = object_hash(kind, len(data), width)
    digest.update(data)
    return digest.hexdigest()


def blob_id(path, width):
    with path.open("rb") as f:
        size = os.fstat(f.fileno()).st_size
        digest = object_hash(b"blob", size, width)
        while chunk := f.read(128 * 1024):
            digest.update(chunk)
            size -= len(chunk)
    if size:
        raise ValueError(f"size changed during verification: {path}")
    return digest.hexdigest()


def info(path, directory=False):
    meta = path.lstat()
    if getattr(meta, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"unsupported reparse point: {path}")
    if not (stat.S_ISDIR if directory else stat.S_ISREG)(meta.st_mode):
        raise ValueError(f"unexpected file type: {path}")
    return meta


def exact_children(path, expected):
    info(path, directory=True)
    names = {item.name for item in path.iterdir()}
    if names != expected:
        raise ValueError(f"wrong entries under {path}: missing {sorted(expected - names)}, extra {sorted(names - expected)}")


def portable_key(name):
    """Compare one portable Git or transfer path component before writing it."""
    key = unicodedata.normalize("NFC", name.casefold())
    if (not name or name.endswith((" ", ".")) or key in (".git", ".gitattributes")
            or re.search(r'[\x00-\x1f<>:"/\\|?*]', name)
            or re.fullmatch(r"con|prn|aux|nul|(?:com|lpt)[1-9¹²³]", key.split(".")[0].rstrip(" "))):
        raise ValueError(f"nonportable name: {name!r}")
    return key


def tree_entries(raw, width):
    """Decode one verified Git tree before using any of its names on disk."""
    entries, seen = {}, set()
    pos = 0
    while pos < len(raw):
        end = raw.index(b"\0", pos)
        mode, leaf = raw[pos:end].split(b" ", 1)
        pos = end + 1 + width // 2
        if pos > len(raw):
            raise ValueError("truncated tree entry")
        name = leaf.decode("utf-8")
        key = portable_key(name)
        if key in seen:
            raise ValueError(f"duplicate or case-colliding name: {name!r}")
        seen.add(key)
        if mode not in (b"40000", b"160000", b"100644", b"100755"):
            raise ValueError(f"unsupported mode {mode!r}: {name}")
        if key.endswith(".build"):
            raise ValueError(f"native package needs review: {name}")
        if os.name == "nt" and mode == b"100755":
            raise ValueError(f"cannot preserve execute bits: {name}")
        entries[name] = mode, raw[end + 1:pos].hex()
    return entries


def source_directories(packages):
    """Keep the checkout identity (URL, commit) even for repository mirrors."""
    urls = {}
    for node in packages:
        if node["kind"] != "path":
            urls.setdefault(node["commit"], set()).add(node["url"])
    return {(oid, url): oid if i == 1 else f"{oid}-{i}"
            for oid, sources in urls.items() for i, url in enumerate(sorted(sources), 1)}


def verify(directory, lock, packages):
    """The only roots of trust are the supplied original lock and its decoded nodes."""
    sources, objects = directory / "src", directory / "objects"
    exact_children(directory, {"FORMAT", "objects", "src"})
    header = directory / "FORMAT"
    info(header)
    expected = marker(lock)
    with header.open("rb") as f:
        data = f.read(len(expected) + 1)
    if not data.startswith(FORMAT):
        raise ValueError(f"{header}: unsupported vendor format")
    if data != expected:
        raise ValueError(f"{header}: bit.lock mismatch")
    info(objects, directory=True)
    needed = set()

    def proof(kind, oid):
        if not re.fullmatch("[0-9a-f]{40}|[0-9a-f]{64}", oid):
            raise ValueError("invalid object ID")
        path = objects / oid
        info(path)
        data = path.read_bytes()
        if object_id(kind, data, len(oid)) != oid:
            raise ValueError(f"{kind.decode()} does not match {oid} at {path}")
        needed.add(oid)
        return data

    def commit(root, oid):
        header, sep, _ = proof(b"commit", oid).partition(b"\n")
        if not sep or not header.startswith(b"tree ") or len(header) != 5 + len(oid):
            raise ValueError(f"bad tree header for {oid}")
        tree(root, header[5:].decode("ascii"))

    def tree(root, oid):
        entries = tree_entries(proof(b"tree", oid), len(oid))
        exact_children(root, set(entries))
        for name, (mode, child) in entries.items():
            path = root / name
            if mode == b"40000":
                tree(path, child)
            elif mode == b"160000":
                commit(path, child)
            else:
                meta = info(path)
                if os.name != "nt" and meta.st_mode & 0o111 != int(mode, 8) & 0o111:
                    raise ValueError(f"execute bits differ: {path}")
                if blob_id(path, len(oid)) != child:
                    raise ValueError(f"blob differs: {path}")

    roots = source_directories(packages)
    names = {}
    for node in packages:
        if node["kind"] != "path":
            names.setdefault((node["commit"], node["url"]), []).append(node["name"])
    exact_children(sources, set(roots.values()))
    for (oid, url), slot in roots.items():
        try:
            commit(sources / slot, oid)
        except (OSError, ValueError) as e:
            raise ValueError(f"{', '.join(names[oid, url])} at {oid}: {e}") from e
    exact_children(objects, needed)
    return len(roots), len(needed)


def inspect(bit, manifest, directory, env):
    lock, packages = locked_sources(bit, manifest, env)
    result = verify(directory, lock, packages)
    if manifest.with_name("bit.lock").read_bytes() != lock:
        raise ValueError("bit.lock changed during verification")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path, help="ordinary bit executable for bit deps --json")
    parser.add_argument("--project", type=Path, default=Path("bit.project"))
    parser.add_argument("--vendored", type=Path, default=Path("vendor"), help="relative to the manifest directory")
    args = parser.parse_args()
    try:
        count, proofs = inspect(args.exe.absolute(), args.project, args.project.parent / args.vendored, os.environ)
        print(f"verified {count} source roots and {proofs} commit/tree objects")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"vendor verification failed: {error}", file=sys.stderr)
        sys.exit(1)

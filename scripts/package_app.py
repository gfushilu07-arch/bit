#!/usr/bin/env python3
"""Pack one native application and explicitly selected public files, or verify and unpack it."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "test"))
from release_target import RELEASE_TARGETS, check_executable


LIMIT = 256 * 1024 * 1024
MAX_FILES = 128
MANIFEST = "manifest.json"
PREFIX = {"program": "", "library": "lib/", "resource": "resources/", "config": "config/"}
RESERVED = {"con", "nul", "prn", "aux", *(f"{p}{n}" for n in range(1, 10) for p in ("com", "lpt"))}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encode(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
            + "\n").encode("ascii")


def basename(name):
    require(isinstance(name, str) and re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.+-]{0,119}", name)
            and not name.endswith(".") and name.split(".")[0].lower() not in RESERVED,
            "expected a portable filename without a path")
    return name


def check_config(value):
    if isinstance(value, dict):
        for key, item in value.items():
            require(not re.search("password|passwd|token|secret|credential|key|auth|cookie", key, re.I),
                    "exclude credentials from example configuration")
            check_config(item)
    elif isinstance(value, list):
        for item in value:
            check_config(item)
    elif isinstance(value, str):
        require(not re.search(r"(^[/\\]|[a-zA-Z]:[/\\]|(^|[/\\])\.\.([/\\]|$))", value),
                "use relative configuration values")


def check_library(data, target):
    if target == "linux-x64":
        ok = data.startswith(b"\x7fELF\x02\x01\x01") and data[16:20] == b"\x03\0\x3e\0"
    elif target == "windows-x64":
        pos = int.from_bytes(data[60:64], "little")
        ok = (data.startswith(b"MZ") and data[pos:pos+6] == b"PE\0\0\x64\x86"
              and int.from_bytes(data[pos+22:pos+24], "little") & 0x2000
              and data[pos+24:pos+26] == b"\x0b\x02")
    else:
        cpu = 0x01000007 if target == "macos-x64" else 0x0100000C
        ok = (data.startswith(b"\xcf\xfa\xed\xfe") and int.from_bytes(data[4:8], "little") == cpu
              and int.from_bytes(data[12:16], "little") == 6)
    require(ok, f"expected a {target} shared library")


def check_file(kind, name, data, target):
    from io import BytesIO
    lower = basename(name).lower()
    require(lower not in ("manifest.json", "config", "resources", "lib"), "reserved archive name")
    # TLS parsers contain PEM marker literals. In binaries require the
    # first byte of a PEM body, not just the marker.
    marker = rb"-----BEGIN [^-]{0,48}PRIVATE KEY-----"
    if kind in ("program", "library"):
        marker += rb"\r?\n[A-Za-z0-9+/]"
    require(not re.search(marker, data), "private key in input")
    if kind == "program":
        require(lower.endswith(".exe") == (target == "windows-x64"), "wrong executable extension")
        check_executable(BytesIO(data), target, name)
    elif kind == "library":
        ext = {"linux-x64": r"\.so(\.[0-9]+)*", "windows-x64": r"\.dll"}.get(target, r"\.dylib")
        require(re.search(ext + "$", lower), "wrong library extension")
        check_library(data, target)
    elif kind == "config":
        require(lower.endswith(".example.json"), "configuration must end in .example.json")
        obj = json.loads(data.decode("utf-8"))
        require(isinstance(obj, dict), "expected a JSON configuration object")
        check_config(obj)
        require(encode(obj) == data, "expected canonical JSON configuration")
    else:
        require(lower.endswith((".txt", ".sql", ".csv", ".png", ".jpg", ".webp", ".json"))
                and not re.search(r"(^|[_.-])(config|secret|credentials?|password|token|private)([_.-]|$)", lower),
                "expected a public resource")
        if lower.endswith(".json"):
            check_config(json.loads(data.decode("utf-8")))
        elif lower.endswith((".txt", ".sql", ".csv")):
            require(not re.search(r"(?i)\b(password|passwd|token|secret|credential|api_key)\s*[:=]",
                                  data.decode("utf-8")), "exclude credentials from resources")
    # Diagnostic paths can also occur inside native code and shared libraries.
    require(not re.search(rb"(?i)/(?:Users|Volumes|home|private/var/folders|var/folders|tmp|__w)/"
                          rb"|[a-z]:[/\\](?:Users|a|work|agent|temp)[/\\]", data),
            f"local build path in {name}")


def layout(target, files, system):
    require(target in RELEASE_TARGETS, "unsupported target")
    require(1 <= len(files) <= MAX_FILES and len(files) == len({k.lower() for k in files}),
            "invalid file count or duplicate names")
    require(sum(len(item[1]) for item in files.values()) <= LIMIT, "package contents too large")
    require(isinstance(system, list) and len(system) <= MAX_FILES and all(isinstance(s, str) for s in system)
            and sorted(set(system)) == system, "expected sorted system dependencies")
    for item in system:
        basename(item)
    programs, rows = [], []
    for path, (kind, data) in sorted(files.items()):
        require(kind in PREFIX and path.startswith(PREFIX[kind]), "unexpected package layout")
        name = path[len(PREFIX[kind]):]
        check_file(kind, name, data, target)
        if kind == "program":
            programs.append(name)
        rows.append(dict(path=path, kind=kind, size=len(data), sha256=digest(data)))
    require(len(programs) == 1, "expected exactly one program")
    return dict(format=1, target=target, program=programs[0], system=system, files=rows)


def pack(exe, target, output, *, library=(), config=(), resource=(), system=()):
    files = {}
    total = 0
    for kind, paths in (("program", [exe]), ("library", library), ("resource", resource), ("config", config)):
        for path in paths:
            require(not path.is_symlink() and path.is_file(), "select regular files only")
            dest = PREFIX[kind] + basename(path.name)
            require(dest not in files and len(files) < MAX_FILES, "duplicate or excessive inputs")
            total += path.stat().st_size
            require(total <= LIMIT, "package contents too large")
            data = path.read_bytes()
            if kind == "config":
                data = encode(json.loads(data.decode("utf-8")))
            files[dest] = (kind, data)
    manifest = layout(target, files, sorted(set(system)))
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        path = Path(temp) / "bundle.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for name, (kind, data) in sorted({**files, MANIFEST: ("metadata", encode(manifest))}.items()):
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | (0o755 if kind == "program" else 0o644)) << 16
                archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        result = dict(sha256=digest(path.read_bytes()), size=path.stat().st_size, manifest=manifest)
        os.link(path, output)
    return result


def unpack(archive, sha256, out):
    require(not out.exists() and not out.is_symlink(), "destination must not exist")
    with archive.open("rb") as stream:
        require(os.fstat(stream.fileno()).st_size <= LIMIT + 1024 * 1024, "archive too large")
        require(digest(stream.read()) == sha256, "archive SHA-256 mismatch")
        with zipfile.ZipFile(stream) as z:
            members = z.infolist()
            require(2 <= len(members) <= MAX_FILES + 1
                    and len({i.filename for i in members}) == len(members)
                    and all(i.orig_filename == i.filename and stat.S_ISREG(i.external_attr >> 16) for i in members)
                    and sum(i.file_size for i in members) <= LIMIT + 65536, "invalid package members")
            require(MANIFEST in z.namelist() and z.getinfo(MANIFEST).file_size <= 65536, "missing or large manifest")
            raw = z.read(MANIFEST)
            doc = json.loads(raw)
            require(isinstance(doc, dict) and isinstance(doc.get("files"), list), "invalid manifest")
            require([row["path"] for row in doc["files"]] == sorted(set(z.namelist()) - {MANIFEST}),
                    "manifest membership mismatch")
            files = {row["path"]: (row["kind"], z.read(row["path"])) for row in doc["files"]}
            require(raw == encode(layout(doc["target"], files, doc["system"])), "manifest mismatch")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "app"
        stage.mkdir()
        (stage / MANIFEST).write_bytes(raw)
        for path, (kind, data) in files.items():
            dest = stage / path
            dest.parent.mkdir(exist_ok=True)
            dest.write_bytes(data)
            dest.chmod(0o755 if kind == "program" else 0o644)
        stage.rename(out)
    return doc


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(required=True, dest="mode")
    build = modes.add_parser("pack")
    build.add_argument("--exe", type=Path, required=True)
    build.add_argument("--target", choices=RELEASE_TARGETS, required=True)
    build.add_argument("--output", type=Path, required=True)
    for flag in ("config", "resource", "library"):
        build.add_argument("--" + flag, action="append", type=Path, default=[])
    build.add_argument("--system", action="append", default=[])
    verify = modes.add_parser("unpack")
    verify.add_argument("archive", type=Path)
    verify.add_argument("--sha256", required=True)
    verify.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.mode == "pack":
            result = pack(args.exe, args.target, args.output, library=args.library, resource=args.resource,
                          config=args.config, system=args.system)
        else:
            result = unpack(args.archive, args.sha256, args.out)
    except (OSError, KeyError, IndexError, TypeError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        parser.error(str(error))
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()

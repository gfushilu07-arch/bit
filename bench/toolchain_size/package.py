"""Build a reproducible minimal installation from each accepted full download."""
import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "test"))
from minimal_inventory import check_minimal, digest, minimal_name
from release_preview import ACCEPTED, rollback_asset
from release_target import RELEASE_TARGETS

VERSION = "snapshot-949caaa"


def unpack(archive, work):
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as src:
            src.extractall(work)
    else:
        with tarfile.open(archive, "r:gz") as src:
            src.extractall(work, filter="data")


def inventory(folder):
    groups = defaultdict(lambda: dict(files=0, installed=0, deflate=0))
    for p in sorted(folder.rglob("*")):
        if not p.is_file():
            continue
        category = p.relative_to(folder).parts[0]
        row = groups[category]
        data = p.read_bytes()
        row["files"] += 1
        row["installed"] += len(data)
        row["deflate"] += len(zlib.compress(data, 1))
    return dict(sorted(groups.items(), key=lambda pair: -pair[1]["deflate"]))


def pack(folder, archive):
    """Use identical order, compression, permissions and timestamps in the comparison."""
    paths = sorted((p for p in folder.rglob("*") if p.is_file()),
                   key=lambda p: p.relative_to(folder).as_posix())
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive, "x") as dest:
            for p in paths:
                info = zipfile.ZipInfo(p.relative_to(folder.parent).as_posix())
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o644) << 16
                dest.writestr(info, p.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
    else:
        with archive.open("xb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw,
                                                       compresslevel=6, mtime=0) as stream, \
                tarfile.open(mode="w|", fileobj=stream, format=tarfile.PAX_FORMAT) as dest:
            for p in paths:
                info = tarfile.TarInfo(p.relative_to(folder.parent).as_posix())
                info.mode = 0o755 if p.name in ("bit", "goose", "packidx", "logq") else 0o644
                info.size = p.stat().st_size
                with p.open("rb") as src:
                    dest.addfile(info, src)


def stats(folder, archive, normalized):
    groups = inventory(folder)
    with archive.open("rb") as stream:
        sha = digest(stream).hex()
    return dict(groups=groups, installed=sum(g["installed"] for g in groups.values()),
                download=archive.stat().st_size, normalized=normalized.stat().st_size, sha256=sha)


def build(assets, output, target, work, version=VERSION):
    dirname, filename = rollback_asset(version, target)
    source = assets / filename
    with source.open("rb") as stream:
        if digest(stream).hex() != ACCEPTED[version][1][target]:
            raise ValueError(f"{source}: expected the accepted full download")
    unpack(source, work)
    full = work / dirname
    small = work / dirname.replace("sunbit-", "sunbit-minimal-", 1)
    archive = work / minimal_name(version, target)
    normal = work / filename
    pack(full, normal)
    original = stats(full, source, normal)
    for index in range(2):
        parent = work / str(index)
        parent.mkdir()
        dest = parent / small.name
        subprocess.run([sys.executable, "-B", ROOT / "scripts/package_release.py", "--minimal-from", full,
                        "--out", dest], check=True, timeout=90, stdout=subprocess.DEVNULL)
        current = parent / archive.name
        pack(dest, current)
        check_minimal(current, source, version, target)
        info = stats(dest, current, current)
        if index == 0:
            current.rename(archive)
            result = info
        elif info != result:
            raise ValueError(f"{target}: repeated packaging changed the result")
    if any(result[k] >= original[k] for k in ("download", "normalized", "installed")):
        raise ValueError(f"{target}: no net savings")
    archive.rename(output / archive.name)
    return dict(full=original, minimal=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True, help="new directory, separate from --assets")
    parser.add_argument("--version", default=VERSION, choices=ACCEPTED)
    args = parser.parse_args()
    version = args.version
    output = args.out.resolve()
    if output.is_relative_to(args.assets.resolve()):
        parser.error("keep the original assets separate")
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        parser.error("expected a new output directory")
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp) / "dist"
        stage.mkdir()
        data = {}
        for target in RELEASE_TARGETS:
            with TemporaryDirectory(dir=temp) as work:
                data[target] = build(args.assets, stage, target, Path(work), version)
                print(target, data[target]["minimal"]["download"], flush=True)
        (stage / "sizes.json").write_text(json.dumps(dict(version=version, zlib=zlib.ZLIB_RUNTIME_VERSION,
                                                         targets=data), indent=2) + "\n", encoding="utf-8")
        (stage / "SHA256SUMS").write_text("".join(
            f"{row['minimal']['sha256']}  {minimal_name(version, target)}\n" for target, row in data.items()),
            encoding="ascii", newline="\n")
        stage.rename(output)


if __name__ == "__main__":
    main()

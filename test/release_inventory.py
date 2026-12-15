"""Verify the whole download set on one host without extracting or running its programs."""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import stat
import tarfile
import zipfile

from release_project import archive_name, check_assets, standalone_name
from release_target import RELEASE_TARGETS, check_executable


def check_package(archive, version, target, logq_digest):
    suffix = ".exe" if target == "windows-x64" else ""
    folder = PurePosixPath(f"sunbit-{version}-{target}")
    required = {folder / (name + suffix): name for name in ("bit", "goose", "logq", "packidx")}
    found = {}

    def inspect(path, regular, open_member, entry, *, executable=True):
        name = required.get(PurePosixPath(path))
        if name is None:
            return
        if name in found or not regular:
            raise ValueError(f"{path}: duplicate or non-regular program")
        if not executable:
            raise ValueError(f"{path}: missing owner execute permission")
        with open_member(entry) as stream:
            check_executable(stream, target, path)
            stream.seek(0)
            found[name] = hashlib.file_digest(stream, "sha256").hexdigest()

    if suffix:
        with zipfile.ZipFile(archive) as src:
            for item in src.infolist():
                kind = stat.S_IFMT(item.external_attr >> 16)
                inspect(item.filename, not item.is_dir() and kind in (0, stat.S_IFREG), src.open, item)
    else:
        with tarfile.open(archive, "r:gz") as src:
            for item in src:
                inspect(item.name, item.isfile(), src.extractfile, item, executable=item.mode & stat.S_IXUSR)
    missing = set(required.values()) - found.keys()
    if missing:
        raise ValueError(f"{archive.name}: missing programs: {sorted(missing)}")
    if found["bit"] != found["goose"]:
        raise ValueError(f"{archive.name}: bit and goose differ")
    if found["logq"] != logq_digest:
        raise ValueError(f"{archive.name}: logq differs from the standalone download")


def inventory(assets, version):
    digests = check_assets(assets, version)
    rows = []
    for target in RELEASE_TARGETS:
        archive = archive_name(version, target)
        logq = standalone_name(version, target)
        check_package(assets / archive, version, target, digests[logq])
        rows.append(f"| {target} | `{digests[archive]}` | `{digests[logq]}` |")
    return "\n".join(["| Verified target | Toolchain SHA-256 | Standalone logq SHA-256 |",
                      "| --- | --- | --- |", *rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--version", required=True)
    args = parser.parse_args()
    try:
        print(inventory(args.assets, args.version))
    except (OSError, EOFError, ValueError, tarfile.TarError, zipfile.BadZipFile) as error:
        parser.exit(1, f"release inventory: {error}\n")


if __name__ == "__main__":
    main()

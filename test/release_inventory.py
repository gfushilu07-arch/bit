"""Verify the whole download set on one host without extracting or running its programs."""
import argparse
import hashlib
from pathlib import Path, PurePosixPath
import stat
import tarfile
import zipfile

from release_project import archive_name, check_assets, standalone_name
from release_target import RELEASE_TARGETS, check_executable

REGISTRY_FILES = (
    "docs/packages.md", "docs/design/sunbit-registry-delivery.md",
    "scripts/setup_sqlite_projects.py", "scripts/check_registry.py", "scripts/registry_proposal.py",
    "scripts/registry-review.yml", "scripts/accept_registry.py", "scripts/public_registry_pre_receive.py",
    "scripts/verify_registry_restore.py", "scripts/registry_replicas.py",
    "test/registry_release.py", "test/registry_lab.py", "test/registry_https.py", "test/public_registry.py",
)


def check_package(archive, version, target, logq_digest, *, require_registry=False):
    suffix = ".exe" if target == "windows-x64" else ""
    folder = PurePosixPath(f"sunbit-{version}-{target}")
    required = {folder / (name + suffix): name for name in ("bit", "goose", "logq", "packidx")}
    registry = {folder / name for name in REGISTRY_FILES} if require_registry else set()
    seen = set()
    found = {}

    def inspect(path, regular, open_member, entry, *, executable=True):
        member = PurePosixPath(path)
        if member in registry:
            if member in seen or not regular or not (entry.file_size if suffix else entry.size):
                raise ValueError(f"{path}: duplicate, non-regular or empty registry file")
            seen.add(member)
            return
        name = required.get(member)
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
    if registry - seen:
        raise ValueError(f"{archive.name}: missing registry files: {sorted(map(str, registry - seen))}")
    missing = set(required.values()) - found.keys()
    if missing:
        raise ValueError(f"{archive.name}: missing programs: {sorted(missing)}")
    if found["bit"] != found["goose"]:
        raise ValueError(f"{archive.name}: bit and goose differ")
    if found["logq"] != logq_digest:
        raise ValueError(f"{archive.name}: logq differs from the standalone download")


def inventory(assets, version, *, require_registry=False):
    digests = check_assets(assets, version)
    rows = []
    for target in RELEASE_TARGETS:
        archive = archive_name(version, target)
        logq = standalone_name(version, target)
        check_package(assets / archive, version, target, digests[logq], require_registry=require_registry)
        rows.append(f"| {target} | `{digests[archive]}` | `{digests[logq]}` |")
    return "\n".join(["| Verified target | Toolchain SHA-256 | Standalone logq SHA-256 |",
                      "| --- | --- | --- |", *rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--require-registry", action="store_true", help="require Git registry tools, guides and drill")
    args = parser.parse_args()
    try:
        print(inventory(args.assets, args.version, require_registry=args.require_registry))
    except (OSError, EOFError, ValueError, tarfile.TarError, zipfile.BadZipFile) as error:
        parser.exit(1, f"release inventory: {error}\n")


if __name__ == "__main__":
    main()

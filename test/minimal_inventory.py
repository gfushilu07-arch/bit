"""Check a minimal archive against the accepted full install, without extracting either."""
import hashlib
from pathlib import Path, PurePosixPath
import stat
import tarfile
import zipfile

from release_preview import ACCEPTED, rollback_asset
from release_target import check_executable


def minimal_name(version, target):
    return "sunbit-minimal-" + rollback_asset(version, target)[1].removeprefix("sunbit-")


def digest(stream):
    sha = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        sha.update(chunk)
    return sha.digest()


def check_manifest(directory, version, targets):
    expected = set()
    for target in targets:
        name = minimal_name(version, target)
        with (directory / name).open("rb") as stream:
            expected.add(f"{digest(stream).hex()}  {name}")
    rows = (directory / "SHA256SUMS").read_text(encoding="ascii").splitlines()
    if len(rows) != len(expected) or set(rows) != expected:
        raise ValueError("minimal SHA256SUMS does not match the selected archives")


def members(stream, target):
    if target == "windows-x64":
        with zipfile.ZipFile(stream) as src:
            for item in src.infolist():
                directory = item.is_dir()
                kind = stat.S_IFMT(item.external_attr >> 16)
                if kind not in (0, stat.S_IFDIR if directory else stat.S_IFREG):
                    raise ValueError(f"{item.filename}: unexpected ZIP member type")
                with src.open(item) as data:
                    yield item.orig_filename.removesuffix("/"), directory, item.file_size, True, data
    else:
        with tarfile.open(fileobj=stream, mode="r:gz") as src:
            for item in src:
                if item.isdir():
                    yield item.name, True, item.size, False, None
                elif item.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not item.issparse():
                    with src.extractfile(item) as data:
                        yield item.name, False, item.size, bool(item.mode & stat.S_IXUSR), data
                else:
                    raise ValueError(f"{item.name}: unexpected tar member type")


def expected_files(full_archive: Path, version: str, target: str) -> dict[str, bytes]:
    """Derive the required paths independently of the packager and any supplied manifest."""
    root, filename = rollback_asset(version, target)
    if version not in ACCEPTED or target not in ACCEPTED[version][1] or full_archive.name != filename:
        raise ValueError("expected an accepted archive for the selected target")
    bit = "bit.exe" if target == "windows-x64" else "bit"
    files = {}
    with full_archive.open("rb") as stream:
        if digest(stream).hex() != ACCEPTED[version][1][target]:
            raise ValueError(f"{filename}: unrecognized full archive digest")
        stream.seek(0)
        for path, directory, size, _, data in members(stream, target):
            if directory:
                continue
            name = PurePosixPath(path).relative_to(root).as_posix()
            if name == "docs/minimal.md" and version != "snapshot-949caaa":
                name = "README.md"
            elif name in ("pkg/gfx/LICENSE", "pkg/physics/LICENSE"):
                name = "licenses/" + name.removeprefix("pkg/")
            elif name not in (bit, "LICENSE") and not name.startswith(("stdlib/", "tcclib/", "licenses/")):
                continue
            if not size or name in files:
                raise ValueError(f"{path}: empty or duplicate source")
            files[name] = digest(data)
    if version != "snapshot-949caaa":
        if "README.md" not in files:
            raise ValueError("missing minimal guide in the accepted full archive")
        return files
    # The first snapshot predates the guide.
    files["README.md"] = bytes.fromhex("3aee1d1cd1efa74f9043243d1f27781937642644f16affa6327161e3d7535b29")
    return files


def verify_files(expected: dict[str, bytes], actual: dict[str, bytes]):
    if expected.keys() != actual.keys():
        raise ValueError(f"missing {sorted(expected.keys() - actual.keys())}, "
                         f"unexpected {sorted(actual.keys() - expected.keys())}")
    for name, value in expected.items():
        if actual[name] != value:
            raise ValueError(f"{name}: content differs from the expected minimal installation")


def check_minimal(archive: Path, full_archive: Path, version: str, target: str) -> int:
    expected = expected_files(full_archive, version, target)
    root = f"sunbit-minimal-{version}-{target}"
    if archive.name != minimal_name(version, target):
        raise ValueError(f"{archive}: unexpected minimal archive name")
    bit = "bit.exe" if target == "windows-x64" else "bit"
    directories = {str(p) for name in expected for p in PurePosixPath(root, name).parents if p.parts}
    seen = set()
    actual = {}
    with archive.open("rb") as stream:
        for path, directory, size, executable, data in members(stream, target):
            if path in seen:
                raise ValueError(f"{path}: duplicate member")
            seen.add(path)
            if directory:
                if path not in directories or size:
                    raise ValueError(f"{path}: unexpected directory")
                continue
            name = path.removeprefix(root + "/")
            if path != root + "/" + name or name not in expected or not size:
                raise ValueError(f"{path}: unexpected or empty member")
            if name == bit:
                if not executable:
                    raise ValueError(f"{path}: missing owner execute permission")
                check_executable(data, target, path)
                data.seek(0)
            actual[name] = digest(data)
    verify_files(expected, actual)
    return len(actual)

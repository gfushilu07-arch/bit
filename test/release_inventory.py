"""Verify the whole download set on one host without extracting or running its programs."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import stat
import tarfile
import zipfile

from release_project import archive_name, check_assets, manifest_targets, standalone_name
from release_target import RELEASE_TARGETS, check_executable

REGISTRY_FILES = (
    "docs/packages.md", "docs/design/sunbit-registry-delivery.md",
    "scripts/setup_sqlite_projects.py", "scripts/check_registry.py", "scripts/registry_proposal.py",
    "scripts/registry-review.yml", "scripts/accept_registry.py", "scripts/public_registry_pre_receive.py",
    "scripts/verify_registry_restore.py", "scripts/registry_replicas.py",
    "test/registry_release.py", "test/registry_lab.py", "test/registry_https.py", "test/public_registry.py",
)

# Anchor platform-independent sources to the checkout that built the
# candidate. A recomputed archive checksum alone cannot detect a stale lock.
LOGSTORE_TREES = (
    "stdlib", "bench/logstore_wait", "examples/blobput/sqlite", "examples/url",
    "examples/http1", "examples/http1server", "examples/logq", "examples/logstore",
    "examples/logstored", "examples/projtest",
)

REST_TREES = (
    "examples/httpclient", "examples/httpsclient", "examples/httproute", "examples/workpool",
    "examples/userapi", "examples/userstore", "examples/userd", "examples/userctl",
    "examples/tlsecho/tls", "examples/getjson",
)
REST_FILES = (
    "examples/tlsecho/backend/CMakeLists.txt", "examples/tlsecho/tls/backend/CMakeLists.txt",
    "examples/tlsecho/tls/backend/client.c", "scripts/setup_sqlite_projects.py", "scripts/toolchain.py",
    "test/lsp_protocol.py", "test/countd_stop.py", "test/logstored_service.py", "test/user_contract.py",
    "test/user_store.py", "test/user_sessions.py", "test/user_ops.py", "test/user_stop.py",
    "test/user_service.py", "test/user_client.py", "test/user_packages.py",
    "bench/userd/README.md", "bench/userd/compare.py", "bench/userd/requests.py",
)


def build_input(path):
    return path.suffix in (".goose", ".build") or path.name in ("bit.project", "bit.lock")


def unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate field in backend.json")
    return fields


# The link order comes from the vendored libuv's uv_a target. See
# cmake/libuv.cmake, which writes both response files on every host.
IO_LIBRARIES = {
    "linux-x64": b"pthread dl rt m",
    "windows-x64": b"psapi user32 advapi32 iphlpapi userenv ws2_32 dbghelp ole32 shell32 synchronization",
    "macos-arm64": b"pthread m",
    "macos-x64": b"pthread m",
}


def io_objects(target):
    """One object per uv_a source in libuv 1.53.0 and cmake/libuv.cmake."""
    common = (b"fs-poll idna inet random strscpy strtok thread-common threadpool timer uv-common "
              b"uv-data-getter-setters version async_io_uv process_uv async core dl fs getaddrinfo "
              b"getnameinfo loop-watcher pipe poll process signal stream tcp thread tty udp").split()
    if target == "windows-x64":
        windows = b"detect-wakeup error fs-event handle process-stdio snprintf util winapi winsock".split()
        return {name + b".obj" for name in common + windows}
    unix = b"loop random-devurandom proctitle".split()
    if target == "linux-x64":
        unix += b"linux procfs-exepath random-getrandom random-sysctl-linux".split()
    else:
        unix += b"bsd-ifaddrs kqueue random-getentropy darwin-proctitle darwin fsevents".split()
    return {name + b".c.o" for name in common + unix}


def io_object_matches(header, target):
    if target == "linux-x64":  # ELF64 little-endian, ET_REL, EM_X86_64
        return (len(header) >= 64 and header.startswith(b"\x7fELF\x02\x01\x01")
                and int.from_bytes(header[16:18], "little") == 1
                and int.from_bytes(header[18:20], "little") == 62)
    if target == "windows-x64":  # AMD64 COFF object, sections, no optional header
        return (len(header) >= 20 and int.from_bytes(header[:2], "little") == 0x8664
                and header[2:4] != b"\0\0" and header[16:18] == b"\0\0")
    cpu = 0x0100000C if target == "macos-arm64" else 0x01000007
    return (len(header) >= 32 and header.startswith(b"\xcf\xfa\xed\xfe")
            and int.from_bytes(header[4:8], "little") == cpu
            and int.from_bytes(header[12:16], "little") == 1)  # MH_OBJECT


def check_io_library(stream, size, target, path):
    """Inspect every ar member without extracting it or invoking a target linker."""
    if stream.read(8) != b"!<arch>\n":
        raise ValueError(f"{path}: expected a static archive")
    expected = io_objects(target)
    objects = set()
    long_names = None
    while stream.tell() < size:
        offset = stream.tell()
        header = stream.read(60)
        length_field = header[48:58].strip()
        if header[58:] != b"`\n" or not length_field.isdigit():
            raise ValueError(f"{path}: invalid archive member at {offset}")
        length = int(length_field)
        start = stream.tell()
        end = start + length
        after = end + length % 2  # ar pads odd-length members to the next even offset.
        if after > size:
            raise ValueError(f"{path}: truncated archive member at {offset}")
        name = header[:16].rstrip()
        if name.startswith(b"#1/"):  # Darwin counts the inline name in the member size.
            if not name[3:].isdigit() or not 0 < int(name[3:]) <= min(length, 256):
                raise ValueError(f"{path}: invalid inline name at {offset}")
            name = stream.read(int(name[3:])).rstrip(b"\0")
        if not objects and name == b"//":
            # GNU and COFF /<decimal> references must start at a name boundary.
            if long_names is not None or length > 1024 * 1024:
                raise ValueError(f"{path}: invalid long name table at {offset}")
            separator = b"\0" if target == "windows-x64" else b"/\n"
            long_names = {}
            position = 0
            for entry in stream.read(length).split(separator, len(expected))[:-1]:
                long_names[b"/%d" % position] = entry
                position += len(entry) + len(separator)
        elif objects or name not in (b"/", b"/SYM64/", b"__.SYMDEF", b"__.SYMDEF SORTED",
                                     b"__.SYMDEF_64", b"__.SYMDEF_64 SORTED"):
            if not io_object_matches(stream.read(min(64, end - stream.tell())), target):
                raise ValueError(f"{path}: expected a {target} object at {offset}, member {name!r}")
            if name.startswith(b"/"):
                if not long_names or name not in long_names:
                    raise ValueError(f"{path}: invalid long name offset {name!r} at {offset}")
                name = long_names[name]
            else:
                name = name.removesuffix(b"/")
            if target == "windows-x64":
                name = name.replace(b"\\", b"/").rsplit(b"/", 1)[-1]
            if name not in expected:
                raise ValueError(f"{path}: unexpected object {name!r} at {offset}")
            if name in objects:
                raise ValueError(f"{path}: duplicate object {name!r} at {offset}")
            objects.add(name)
        stream.seek(after)
    if missing := expected - objects:
        raise ValueError(f"{path}: missing object files {sorted(missing)}")


class LogstoreInputs:
    def __init__(self, root, *, rest=False):
        # Match the recursive copies in package_release.py, including dependency
        # tests and nested projects. Ignore local guard files and build outputs.
        names = {"test/logstore_wait.py", "test/release_target.py"}
        self.rest = rest
        self.trees = LOGSTORE_TREES + (REST_TREES if rest else ())
        if rest:
            names.update(REST_FILES)
        for tree in self.trees:
            files = {p.relative_to(root).as_posix() for p in (root / tree).rglob("*")
                     if build_input(p) and p.is_file()}
            if not any(path.endswith(".goose") for path in files):
                raise ValueError(f"{tree}: no sources in the candidate checkout")
            if tree != "stdlib":
                names.update((f"{tree}/bit.project", f"{tree}/bit.lock"))
            names.update(files)
        self.files = {name: hashlib.sha256((root / name).read_bytes()).digest() for name in names}

        vendor = root / "third_party/libuv"
        archives = list(vendor.glob("libuv-v*.tar.gz"))
        if len(archives) != 1:
            raise ValueError("expected one vendored libuv source archive")
        archive, = archives
        version = archive.name.removeprefix("libuv-v").removesuffix(".tar.gz")
        self.backend = dict(name="libuv", version=version,
                            source_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
        self.license = hashlib.sha256((vendor / "LICENSE").read_bytes()).digest()


def check_package(archive, version, target, logq_digest, *, require_registry=False, sources=None):
    suffix = ".exe" if target == "windows-x64" else ""
    folder = PurePosixPath(f"sunbit-{version}-{target}")
    required = {folder / (name + suffix): name for name in ("bit", "goose", "logq", "packidx")}
    registry = {folder / name for name in REGISTRY_FILES} if require_registry else set()
    inputs = {}
    backend = folder / "tcclib/async/backend.json"
    library = backend.parent / ("sunbit-io.lib" if suffix else "sunbit-io.a")
    responses = {}
    if sources:
        inputs.update((folder / name, digest) for name, digest in sources.files.items())
        inputs[folder / "tcclib/async/LICENSE-libuv"] = sources.license
        libs = IO_LIBRARIES[target].split()
        responses = {
            backend.parent / "link-cc.rsp": b"".join(b"-l" + lib + b"\n" for lib in libs),
            backend.parent / "link-msvc.rsp": b"".join(lib + b".lib\n" for lib in libs),
        }
        inputs.update(dict.fromkeys((library, backend, *responses)))
        trees = tuple(folder / name for name in sources.trees)
    seen = set()
    found = {}
    scope = "logstore and REST" if sources and sources.rest else "logstore"

    def inspect(path, regular, open_member, entry, *, executable=True):
        member = PurePosixPath(path)
        if member in inputs or member in registry:
            size = entry.file_size if suffix else entry.size
            if member in seen or not regular or not size:
                kind = "registry file" if member in registry else f"{scope} input"
                raise ValueError(f"{path}: duplicate, non-regular or empty {kind}")
            expected = inputs.get(member)
            if member == backend:
                with open_member(entry) as stream:
                    # CMake writes CRLF on Windows. Compare metadata, not line endings.
                    if json.load(stream, object_pairs_hook=unique_fields) != sources.backend:
                        raise ValueError(f"{path}: differs from the vendored libuv archive")
            elif member == library:
                with open_member(entry) as stream:
                    check_io_library(stream, size, target, path)
            elif member in responses:
                with open_member(entry) as stream:
                    flags = responses[member]
                    if size > len(flags) + flags.count(b"\n") or stream.read().replace(b"\r\n", b"\n") != flags:
                        raise ValueError(f"{path}: expected {target} libuv link flags")
            elif expected is not None:
                with open_member(entry) as stream:
                    if hashlib.file_digest(stream, "sha256").digest() != expected:
                        raise ValueError(f"{path}: differs from the candidate source")
            seen.add(member)
            return
        if sources and build_input(member) and any(member.is_relative_to(tree) for tree in trees):
            raise ValueError(f"{path}: unexpected build input")
        if (sources and sources.rest and member.suffix.lower() in
                (".dll", ".so", ".dylib", ".lib", ".a") and member.is_relative_to(folder / "examples")):
            raise ValueError(f"{path}: unexpected bundled library")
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
    missing_inputs = inputs.keys() - seen
    if missing_inputs:
        raise ValueError(f"{archive.name}: missing {scope} inputs: {sorted(map(str, missing_inputs))}")
    missing = set(required.values()) - found.keys()
    if missing:
        raise ValueError(f"{archive.name}: missing programs: {sorted(missing)}")
    if found["bit"] != found["goose"]:
        raise ValueError(f"{archive.name}: bit and goose differ")
    if found["logq"] != logq_digest:
        raise ValueError(f"{archive.name}: logq differs from the standalone download")


def inventory(assets, version, *, require_registry=False, logstore_source=None, require_rest=False, local_target=None):
    digests = check_assets(assets, version, local_target=local_target)
    if require_rest and logstore_source is None:
        raise ValueError("--require-rest needs --logstore-source")
    sources = LogstoreInputs(logstore_source, rest=require_rest) if logstore_source is not None else None
    rows = []
    for target in manifest_targets(local_target):
        archive = archive_name(version, target)
        logq = standalone_name(version, target)
        check_package(assets / archive, version, target, digests[logq],
                      require_registry=require_registry, sources=sources)
        rows.append(f"| {target} | `{digests[archive]}` | `{digests[logq]}` |")
    if sources:
        kind = "logstore and REST" if require_rest else "logstore"
        rows.extend(["", f"Each archive matches {len(sources.files)} {kind} inputs from the build checkout "
                     f"and the vendored libuv {sources.backend['version']} metadata and license."])
    prefix = [f"Local rehearsal for {local_target} only (two files)", ""] if local_target else []
    return "\n".join([*prefix, "| Verified target | Toolchain SHA-256 | Standalone logq SHA-256 |",
                      "| --- | --- | --- |", *rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--local-pair", choices=RELEASE_TARGETS, metavar="TARGET",
                        help="rehearse with only TARGET's archive and logq in SHA256SUMS")
    parser.add_argument("--require-registry", action="store_true", help="require Git registry tools, guides and drill")
    parser.add_argument("--logstore-source", type=Path, help="compare packaged logstore projects with this checkout")
    parser.add_argument("--require-rest", action="store_true", help="include REST projects, TLS sources and offline checks")
    args = parser.parse_args()
    try:
        print(inventory(args.assets, args.version, require_registry=args.require_registry,
                        logstore_source=args.logstore_source, require_rest=args.require_rest,
                        local_target=args.local_pair))
    except (OSError, EOFError, ValueError, tarfile.TarError, zipfile.BadZipFile) as error:
        parser.exit(1, f"release inventory: {error}\n")


if __name__ == "__main__":
    main()

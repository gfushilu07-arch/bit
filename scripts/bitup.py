"""Optional bit launcher and per-user toolchain manager. Requires Python 3.10+."""
import argparse
from contextlib import contextmanager
import hashlib
from http.client import HTTPException
import json
import os
from pathlib import Path, PureWindowsPath
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
import zipfile

EXE = ".exe" if os.name == "nt" else ""
HOME = Path(os.environ.get("BITUP_HOME", Path.home() / ".bitup"))
INSTALLS = HOME / "toolchains"
MARKER = ".bitup.json"
VERSION = r"(?:snapshot-[a-f0-9]{7,40}|[0-9]+\.[0-9]+\.[0-9]+)"
LIMIT = 1024 ** 3


def host():
    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64"}.get(platform.machine().lower())
    system = {"darwin": "macos", "linux": "linux", "win32": "windows"}.get(sys.platform)
    if not system or not (arch == "x64" or (system, arch) == ("macos", "arm64")):
        raise ValueError(f"unsupported host: {sys.platform} {platform.machine()}")
    return f"{system}-{arch}"


def identifier(name):
    if not isinstance(name, str) or not re.fullmatch(VERSION + r"(?:-minimal)?", name):
        raise ValueError(f"invalid toolchain identifier {name!r}")
    return name


def atomic(path, data, executable=False):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        other = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            if executable:
                other.chmod(0o755)
            other.replace(path)
        finally:
            tmp.close()
            other.unlink(missing_ok=True)


@contextmanager
def writer():
    HOME.mkdir(parents=True, exist_ok=True)
    with (HOME / "writer.lock").open("a+b") as fd:
        fd.seek(0)
        if EXE:
            import msvcrt
            msvcrt.locking(fd.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def setup():
    folder = HOME / "bin"
    folder.mkdir(exist_ok=True)
    launcher = folder / ("bit.cmd" if EXE else "bit")
    script = folder / "bitup.py"
    if EXE:
        python = sys.executable.replace("%", "%%")
        cmd = f'@echo off\r\n"{python}" -I "%~dp0bitup.py" %*\r\n'
    else:
        cmd = f'#!/bin/sh\nexec {shlex.quote(sys.executable)} -I {shlex.quote(str(script))} "$@"\n'
    for dest, content in ((script, Path(__file__).read_bytes()), (launcher, cmd.encode())):
        if dest.is_symlink() or (dest.exists() and dest.read_bytes() != content):
            raise ValueError(f"refusing to overwrite {dest}")
    atomic(script, Path(__file__).read_bytes())
    atomic(launcher, cmd.encode(), True)
    print(f"Add {folder} to PATH to use {launcher.name}")


def state():
    config = HOME / "default.json"
    if not config.exists():
        return None, None
    data = json.loads(config.read_text(encoding="utf-8"))
    if not isinstance(data, list) or len(data) != 2:
        raise ValueError(f"invalid toolchain state {config}")
    current, previous = data
    return identifier(current), identifier(previous) if previous is not None else None


def fingerprint(folder):
    result = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        if path == folder / MARKER:
            continue
        if path.is_symlink() or not (path.is_file() or path.is_dir()):
            raise ValueError(f"unexpected file {path}")
        result.update(path.relative_to(folder).as_posix().encode("utf-8") + b"\0")
        if path.is_file():
            result.update(hashlib.sha256(path.read_bytes()).digest())
        else:
            result.update(b"dir")
    return result.hexdigest()


def installed(name, *, verify=False, removing=False):
    folder = INSTALLS / identifier(name)
    marker = folder / MARKER
    if folder.is_symlink() or marker.is_symlink() or not marker.is_file() or not (folder / ("bit" + EXE)).is_file():
        raise ValueError(f"{name} is not installed or incomplete in {INSTALLS}")
    record = json.loads(marker.read_text(encoding="utf-8"))
    if record["id"] != name or record["target"] != host():
        raise ValueError(f"{name}: wrong installation identity or architecture")
    if verify and record["contents"] != fingerprint(folder):
        raise ValueError(f"{name}: modified installation, preserve your changes in {folder}")
    if not EXE and not removing and not os.access(folder / "bit", os.X_OK):
        raise ValueError(f"{name}: compiler is not executable: {folder / 'bit'}")
    return record


def read_pin(pin):
    if pin.is_symlink() or not pin.is_file() or pin.stat().st_size > 128:
        raise ValueError(f"invalid project pin: {pin}")
    return identifier(pin.read_text(encoding="ascii").strip())


def resolve():
    cwd = Path.cwd()
    for directory in (cwd, *cwd.parents):
        pin = directory / "bit-toolchain"
        if pin.exists() or pin.is_symlink():
            try:
                return installed(read_pin(pin)), str(pin)
            except ValueError as exc:
                raise ValueError(f"{pin}: {exc}") from None
    name, _ = state()
    if not name:
        raise ValueError("no default toolchain, run bit toolchain use <id>")
    return installed(name), "user default"


def select(name):
    installed(name, verify=True)
    current, _ = state()
    if name != current:
        atomic(HOME / "default.json", json.dumps([name, current]).encode())
    print(f"user default: {name}")


def online(url):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme == "https" or (parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "::1")):
        return url
    raise ValueError("use HTTPS or a loopback HTTP mirror")


class SecureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.type == "https" and not newurl.startswith("https://"):
            raise ValueError("refusing HTTPS downgrade")
        return super().redirect_request(req, fp, code, msg, headers, online(newurl))


def fetch(source, dest, sha):
    if not re.fullmatch("[0-9a-f]{64}", sha):
        raise ValueError("expected 64 hexadecimal SHA256 digits")
    if "://" in source:
        stream = urllib.request.build_opener(SecureRedirect).open(online(source), timeout=30)
    else:
        stream = Path(source).open("rb")
    digest = hashlib.sha256()
    with stream, dest.open("xb") as output:
        while chunk := stream.read(1024 * 1024):
            if output.tell() + len(chunk) > LIMIT:
                raise ValueError("archive too large")
            digest.update(chunk)
            output.write(chunk)
    if digest.hexdigest() != sha:
        raise ValueError(f"SHA256 mismatch, received {digest.hexdigest()}")


def members(path):
    if EXE:
        with zipfile.ZipFile(path) as archive:
            for item in archive.infolist():
                directory = item.is_dir()
                if stat.S_IFMT(item.external_attr >> 16) not in (0, stat.S_IFDIR if directory else stat.S_IFREG):
                    raise ValueError(f"unsupported ZIP member {item.filename}")
                with archive.open(item) as data:
                    yield item.orig_filename, directory, item.file_size, False, data
    else:
        with tarfile.open(path, mode="r:gz") as archive:
            for item in archive:
                if item.isdir():
                    yield item.name, True, 0, False, None
                elif item.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and not item.issparse():
                    with archive.extractfile(item) as data:
                        yield item.name, False, item.size, bool(item.mode & 0o100), data
                else:
                    raise ValueError(f"unsupported tar member {item.name}")


def reserved(part):
    if hasattr(os.path, "isreserved"):
        return os.path.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def unpack(path, folder):
    total = 0
    seen = set()
    for name, directory, size, executable, data in members(path):
        parts = name.removesuffix("/").split("/")
        if (parts[0] != folder.name or name in seen or "\\" in name or "\0" in name
                or any(not p or p.endswith((" ", ".")) or ":" in p or reserved(p)
                       for p in parts)):
            raise ValueError(f"unsafe or unexpected archive path {name!r}, expected {folder.name}")
        seen.add(name)
        total += size
        if size < 0 or total > LIMIT or len(seen) > 50000:
            raise ValueError("unpacked archive too large")
        dest = folder.parent.joinpath(*parts)
        if directory:
            dest.mkdir(parents=True, exist_ok=True)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as output:
                shutil.copyfileobj(data, output, length=1024 * 1024)
                if output.tell() != size:
                    raise ValueError(f"incomplete member {name}")
            if executable:
                dest.chmod(0o755)
    return total


def validate(folder, version, minimal):
    files = ["bit" + EXE, "LICENSE", "stdlib/std.goose", "tcclib/include/stddef.h",
             "tcclib/async/backend.json", "tcclib/async/sunbit-io." + ("lib" if EXE else "a"),
             "tcclib/lib/libtcc1.a" if EXE else "tcclib/libtcc1.a"]
    if not minimal:
        files.extend(["goose" + EXE, "examples/logq/bit.project"])
    for name in files:
        if not (folder / name).is_file() or not (folder / name).stat().st_size:
            raise ValueError(f"missing component {name}")
    bit = folder / ("bit" + EXE)
    # Reject translated binaries even on hosts with Rosetta or WOW64.
    if sys.platform == "darwin":
        with bit.open("rb") as stream:
            header = stream.read(16)
        cpu = 0x01000007 if host() == "macos-x64" else 0x0100000C
        if (header[:4] != b"\xcf\xfa\xed\xfe" or int.from_bytes(header[4:8], "little") != cpu
                or int.from_bytes(header[12:16], "little") != 2):
            raise ValueError(f"expected a {host()} compiler")
    elif EXE:
        with bit.open("rb") as stream:
            header = stream.read(64)
            stream.seek(int.from_bytes(header[60:64], "little"))
            if not header.startswith(b"MZ") or stream.read(6) != b"PE\0\0\x64\x86":
                raise ValueError("expected a Windows x64 compiler")
    else:
        with bit.open("rb") as stream:
            header = stream.read(20)
        if not header.startswith(b"\x7fELF\x02\x01\x01") or header[18:20] != b"\x3e\0":
            raise ValueError("expected a Linux x64 compiler")
    with tempfile.TemporaryDirectory() as work:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
        env.update(HOME=work, USERPROFILE=work, SUNBIT_HOME=work)
        def probe(*args):
            return subprocess.check_output([bit, *args], env=env, cwd=work, timeout=45, text=True)
        identity = probe("version").strip()
        if not re.match(r"(?:Sunbit|bit lang) " + re.escape(version) + r" ", identity):
            raise ValueError(f"compiler version mismatch: {identity}")
        probe("init", "probe")
        probe("run", "--project", "probe/bit.project", "--locked", "--offline")
        return identity


def install(args):
    source = args.source
    file = Path(urllib.parse.urlsplit(source).path if "://" in source else source).name
    ext = ".zip" if EXE else ".tar.gz"
    match = re.fullmatch(r"sunbit-(minimal-)?(" + VERSION + ")-" + host() + re.escape(ext), file)
    if not match:
        raise ValueError(f"expected a {host()} toolchain archive ending in {ext}")
    minimal, version = match.groups()
    name = version + ("-minimal" if minimal else "")
    dest = INSTALLS / name
    INSTALLS.mkdir(exist_ok=True)
    if dest.exists():
        if installed(name, verify=True)["sha256"] != args.sha256:
            raise ValueError(f"{name}: installed digest differs")
    else:
        with tempfile.TemporaryDirectory(dir=INSTALLS) as tmp:
            path = Path(tmp) / file
            folder = Path(tmp) / file.removesuffix(ext)
            fetch(source, path, args.sha256)
            size = unpack(path, folder)
            identity = validate(folder, version, minimal)
            record = dict(id=name, target=host(), identity=identity, sha256=args.sha256, contents=fingerprint(folder),
                          installed=size, download=path.stat().st_size)
            with (folder / MARKER).open("x", encoding="utf-8") as marker:
                json.dump(record, marker)
            folder.rename(dest)
    print(json.dumps(installed(name)))
    if args.action == "update" or state()[0] is None:
        select(name)


def manage(argv):
    parser = argparse.ArgumentParser(prog="bit toolchain")
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("install", "update"):
        cmd = actions.add_parser(action)
        cmd.add_argument("source", help="archive file or HTTPS URL")
        cmd.add_argument("--sha256", required=True, type=str.lower)
    for action in ("use", "pin", "uninstall", "forget-rollback"):
        actions.add_parser(action).add_argument("id", type=identifier)
    for action in ("list", "show", "rollback", "unpin"):
        actions.add_parser(action)
    args = parser.parse_args(argv)
    if args.action == "show":
        record, origin = resolve()
        print(json.dumps(dict(record, source=origin)))
        return
    if args.action == "list":
        for marker in sorted(INSTALLS.glob("*/" + MARKER)):
            print(json.dumps(installed(marker.parent.name)))
        return
    with writer():
        current, previous = state()
        if args.action in ("install", "update"):
            install(args)
        elif args.action == "use":
            select(args.id)
        elif args.action == "rollback":
            if not previous:
                raise ValueError("no previous default")
            select(previous)
        elif args.action == "forget-rollback":
            if args.id != previous:
                raise ValueError(f"{args.id} is not the rollback version")
            atomic(HOME / "default.json", json.dumps([current, None]).encode())
            print(f"forgot rollback version: {previous}")
        elif args.action == "uninstall":
            installed(args.id, verify=True, removing=True)
            if args.id in (current, previous):
                hint = f", run bit toolchain forget-rollback {previous} first" if args.id == previous else ""
                raise ValueError("cannot uninstall default or rollback version" + hint)
            with tempfile.TemporaryDirectory(dir=HOME) as trash:
                (INSTALLS / args.id).rename(Path(trash) / args.id)
        else:
            pin = Path.cwd() / "bit-toolchain"
            if pin.is_symlink():
                raise ValueError(f"refusing symbolic link {pin}")
            if pin.exists():
                read_pin(pin)
            if args.action == "pin":
                installed(args.id, verify=True)
                atomic(pin, (args.id + "\n").encode())
            else:
                pin.unlink()


def main(argv):
    if not HOME.is_absolute():
        raise ValueError("BITUP_HOME must be absolute")
    if argv == ["setup"]:
        with writer():
            return setup()
    if argv[:1] == ["toolchain"] and len(argv) > 1 and not argv[1].startswith("-"):
        return manage(argv[1:])
    record, _ = resolve()
    bit = str(INSTALLS / record["id"] / ("bit" + EXE))
    if EXE:
        return subprocess.call([bit, *argv])
    os.execv(bit, [bit, *argv])


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (ValueError, OSError, KeyError, TypeError, HTTPException, EOFError,
            zipfile.BadZipFile, tarfile.TarError, subprocess.SubprocessError) as error:
        sys.exit(f"bitup: {error}")
    except KeyboardInterrupt:
        sys.exit(130)

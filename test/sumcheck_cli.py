"""Exercise the release checksum verifier from outside the project and asset directories."""
import argparse
import errno
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from release_target import standalone_environment


PROJECT = Path(__file__).resolve().parents[1] / "examples/sumcheck"


def record(data, name, mode=b" "):
    return hashlib.sha256(data).hexdigest().encode() + b" " + mode + name


def check_blocked_window(command, env, root):
    # Keep the oldest file open. The second must run concurrently, but the
    # third cannot enter the two-record window until the oldest is reported.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        work = Path(tmp)
        pipes = [work / name for name in ("first", "second", "third")]
        for path in pipes:
            os.mkfifo(path)
        manifest = work / "SHA256SUMS"
        manifest.write_bytes(b"\n".join(record(b"x", p.name.encode()) for p in pipes))

        def try_writer(path):
            try:
                return os.open(path, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as error:
                if error.errno != errno.ENXIO:
                    raise
                return None

        with subprocess.Popen([*command, "--jobs", "2"], cwd=work, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
            def writer(path):
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and process.poll() is None:
                    fd = try_writer(path)
                    if fd is not None:
                        return os.fdopen(fd, "wb")
                    time.sleep(0.01)
                raise RuntimeError(f"sumcheck did not open {path.name} (exit {process.poll()})")

            try:
                with writer(pipes[0]) as first:
                    with writer(pipes[1]) as second:
                        second.write(b"x")
                    deadline = time.monotonic() + 0.3
                    while time.monotonic() < deadline:
                        fd = try_writer(pipes[2])
                        if fd is not None:
                            os.close(fd)
                            raise RuntimeError("sumcheck opened the third file while the first slot was blocked")
                        time.sleep(0.01)
                    first.write(b"x")
                with writer(pipes[2]) as third:
                    third.write(b"x")
                stdout, stderr = process.communicate(timeout=30)
                if (process.returncode, stdout, stderr) != (0, b"first: OK\nsecond: OK\nthird: OK\n", b""):
                    raise RuntimeError(f"sumcheck blocked window: {process.returncode}, {stdout!r}, {stderr!r}")
            finally:
                if process.poll() is None:
                    process.kill()
                    process.communicate()

        # These FIFOs have no writers. Opening any of them would stall.
        (work / "chosen").write_bytes(b"x")
        manifest.write_bytes(manifest.read_bytes() + b"\n" + record(b"x", b"chosen"))
        for name, invalid in (("chosen", False), ("first", True)):
            if invalid:
                manifest.write_bytes(manifest.read_bytes() + b"\n" + record(b"x", b"first"))
            result = subprocess.run([*command, "--jobs", "4", "--only", name], cwd=work,
                                    env=env, capture_output=True, timeout=30)
            expected = ((2, b"", b"sumcheck: SHA256SUMS:5: duplicate entry for first\n") if invalid
                        else (0, b"chosen: OK\n", b""))
            if (result.returncode, result.stdout, result.stderr) != expected:
                raise RuntimeError(f"sumcheck FIFO selection: {result!r}")


def check_sumcheck(exe, project=PROJECT, *, jit=True):
    exe = Path(exe).resolve()
    with tempfile.TemporaryDirectory(prefix="sunbit sumcheck ") as tmp:
        root = Path(tmp)
        src = root / "source"
        shutil.copytree(project, src)
        assets = root / "release files"
        assets.mkdir()
        cli = root / "bin"
        cli.mkdir()
        app = cli / ("sumcheck.exe" if os.name == "nt" else "sumcheck")
        project_args = ["--project", src / "bit.project", "--locked", "--offline"]
        env = dict(os.environ, GOOSE_HOME=str(root / "cache"), SUNBIT_HOME=str(root / "cache"))
        env.pop("GOOSE_STDLIB", None)
        env.pop("GOOSE_TCCLIB", None)
        subprocess.run([exe, "build", *project_args, "-O2", "-o", app], cwd=root, env=env, check=True,
                       stdout=subprocess.PIPE, timeout=120)
        with (src / "bit.lock").open("rb") as readonly:
            r = subprocess.run([app, "--help"], stdout=readonly, stderr=subprocess.PIPE,
                               env=standalone_environment(), cwd=root, timeout=60)
        if r.returncode != 2 or r.stderr != b"sumcheck: cannot write stdout\n":
            raise RuntimeError(f"sumcheck writing to a read-only handle: {r.returncode}, {r.stderr!r}")
        commands = [([app], standalone_environment())]
        if jit:
            commands.append(([exe, "run", *project_args, "-O2", "--"], env))

        name = "归档 one.bin"
        filename = name.encode()
        data = bytes(range(256)) * 513 + b"end"
        archive = assets / name
        (assets / "empty").write_bytes(b"")
        # The caller's directory contains a decoy with the expected name.
        (root / name).write_bytes(b"wrong directory")
        sums = assets / "SHA256SUMS"
        manifest = "release files/SHA256SUMS"
        valid = record(data, filename)
        empty = record(b"", b"empty", b"*")
        empty = empty[:64].upper() + empty[64:]
        for command, runtime_env in commands:
            def expect(args, code, stdout, stderr=b"", *, cwd=root, error_prefix=False):
                r = subprocess.run([*command, *args], capture_output=True, env=runtime_env, cwd=cwd, timeout=60)
                error_ok = r.stderr.startswith(stderr) if error_prefix else r.stderr == stderr
                if (r.returncode, r.stdout) != (code, stdout) or not error_ok:
                    raise RuntimeError(f"sumcheck {args}: exit {r.returncode}, stdout {r.stdout!r}, "
                                       f"stderr {r.stderr!r}")

            usage = b"usage: sumcheck [--jobs N] [--only NAME] [MANIFEST]\n"
            expect(["--help"], 0, usage)
            expect(["a", "b"], 2, b"", usage)
            for invalid in (["--only"], ["--only", ""], ["--only", "../empty"],
                            ["--only", "NUL"], ["--only", "x" * (8192 - 66 + 1)],
                            ["--only", "empty", manifest, "extra"], ["--jobs"], ["--jobs", "0"],
                            ["--jobs", "65"], ["--jobs", "-1"], ["--jobs", "1.0"],
                            ["--jobs", "18446744073709551616"], ["--jobs", "1", "--jobs", "2"],
                            ["--only", "empty", "--only", "empty"]):
                expect(invalid, 2, b"", usage)
            expect(["missing.sums"], 2, b"", b"sumcheck: missing.sums: cannot open (", error_prefix=True)
            expect(["C:manifest"], 2, b"", b"sumcheck: C:manifest: use an absolute drive path\n")
            archive.write_bytes(data)
            sums.write_bytes(valid + b"\r\n" + empty)
            ok_output = filename + b": OK\nempty: OK\n"
            expect([manifest], 0, ok_output)
            if os.name == "posix":
                # Opening a directory for binary reads succeeds here, then
                # fread fails. Both loops must report the original errno.
                directory = assets / "directory"
                directory.mkdir(exist_ok=True)
                failure = f": read failed ({errno.EISDIR})\n".encode()
                expect([manifest.replace("SHA256SUMS", "directory")], 2, b"",
                       b"sumcheck: release files/directory" + failure)
                sums.write_bytes(record(b"", b"directory") + b"\n" + empty)
                expect(["--jobs", "2", manifest], 1, b"directory: FAILED\nempty: OK\n",
                       b"sumcheck: directory" + failure)
                sums.write_bytes(valid + b"\r\n" + empty)
            expect([manifest.replace("/", "\\")], 0, ok_output)
            expect([], 0, ok_output, cwd=assets)
            expect(["--jobs", "2"], 0, ok_output, cwd=assets)
            (assets / " leading space").write_bytes(b"")
            sums.write_bytes(record(b"", b" leading space"))
            expect([manifest], 0, b" leading space: OK\n")
            for ordinary in (".archive", "com10.txt", "console.bin", "auxiliary", "com0"):
                (assets / ordinary).write_bytes(b"")
                sums.write_bytes(record(b"", ordinary.encode()))
                expect([manifest], 0, ordinary.encode() + b": OK\n")
            select = ["--only", name, manifest]
            missing = record(b"", b"absent.zip")
            sums.write_bytes(missing + b"\r\n" + empty + b"\r\n" + valid)
            expect(select, 0, filename + b": OK\n")
            expect(["--jobs", "4", *select], 0, filename + b": OK\n")
            expect(["--only", name, "--jobs", "64", manifest], 0, filename + b": OK\n")
            expect(["--only", name], 0, filename + b": OK\n", cwd=assets)
            expect(["--only", "Empty", manifest], 1, b"", f"sumcheck: {manifest}: no entry for Empty\n".encode())
            expect(["--only", "absent.zip", manifest], 1, b"absent.zip: FAILED\n",
                   b"sumcheck: absent.zip: cannot open (", error_prefix=True)
            # U+FFFD is a valid filename character; malformed encodings are not.
            replacement = "a�归档"
            (assets / replacement).write_bytes(b"")
            sums.write_bytes(record(b"", replacement.encode()) + b"\n")
            expect(["--only", replacement, manifest], 0, replacement.encode() + b": OK\n")
            for malformed in (b"\xff", b"\xc0\xaf", b"\xed\xa0\x80", b"\xf0\x9f\x92", b"\xf4\x90\x80\x80"):
                sums.write_bytes(valid + b"\n" + record(b"", b"name-" + malformed))
                error = f"sumcheck: {manifest}:2: invalid checksum record\n".encode()
                expect(select, 2, b"", error)
                expect([manifest], 2, filename + b": OK\n", error)
            for duplicate in (valid, record(b"other bytes", filename)):
                sums.write_bytes(valid + b"\n" + missing + b"\n" + duplicate)
                expect(select, 2, b"", f"sumcheck: {manifest}:3: duplicate entry for {name}\n".encode())
            for number, lines in ((1, [b"bad", valid]), (2, [valid, b"bad"])):
                sums.write_bytes(b"\n".join(lines))
                expect(select, 2, b"", f"sumcheck: {manifest}:{number}: invalid checksum record\n".encode())
            # A valid record spans the 8192-byte manifest read boundary.
            sums.write_bytes((empty + b"\n") * 120)
            expect([manifest], 0, b"empty: OK\n" * 120)
            expect(["--jobs", "64", manifest], 0, b"empty: OK\n" * 120)
            # Missing archive, one changed byte in a later block, then a good record.
            archive.write_bytes(data[:65536] + b"X" + data[65537:])
            sums.write_bytes(missing + b"\n" + valid + b"\n" + empty + b"\n")
            failed = b"absent.zip: FAILED\n" + filename + b": FAILED\nempty: OK\n"
            expect(select, 1, filename + b": FAILED\n")
            expect([manifest], 1, failed, b"sumcheck: absent.zip: cannot open (", error_prefix=True)

            # Capture the platform's actual file error code. Compare every
            # byte, including the order of malformed lines and missing files.
            sums.write_bytes(b"\n".join([missing, valid, b"bad", empty, valid, record(b"", b"lost")]))
            serial = subprocess.run([*command, manifest], capture_output=True, env=runtime_env, cwd=root, timeout=60)
            golden_output = failed + filename + b": FAILED\nlost: FAILED\n"
            errors = serial.stderr.splitlines()
            if (serial.returncode != 2 or serial.stdout != golden_output or len(errors) != 3
                    or not re.fullmatch(rb"sumcheck: absent\.zip: cannot open \(-?[0-9]+\)", errors[0])
                    or errors[1] != f"sumcheck: {manifest}:3: invalid checksum record".encode()
                    or not re.fullmatch(rb"sumcheck: lost: cannot open \(-?[0-9]+\)", errors[2])):
                raise RuntimeError(f"unexpected serial reference: {serial!r}")
            for jobs in ("1", "2", "4"):
                expect(["--jobs", jobs, manifest], 2, golden_output, serial.stderr)
            # Distinct names and outcomes over multiple ring revolutions.
            # Merging the streams also checks when a line error is reported
            # relative to the checksum before and after it.
            records = []
            ordered = bytearray()
            for i in range(37):
                entry = f"归档-{i}".encode()
                if i % 7 == 6:
                    records.append(b"bad")
                    ordered.extend(f"sumcheck: {manifest}:{i + 1}: invalid checksum record\n".encode())
                    continue
                payload = bytes([i]) * (1 if i % 2 else 65537)
                (assets / entry.decode()).write_bytes(payload)
                matches = i % 5 != 0
                records.append(record(payload if matches else b"", entry))
                ordered.extend(entry + (b": OK\n" if matches else b": FAILED\n"))
            sums.write_bytes(b"\n".join(records))
            for jobs in ("1", "3"):
                combined = subprocess.run([*command, "--jobs", jobs, manifest], stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, env=runtime_env, cwd=root, timeout=60)
                if combined.returncode != 2 or combined.stdout != ordered:
                    raise RuntimeError(f"sumcheck ordered stdout/stderr (--jobs {jobs}): {combined!r}")
            if hasattr(os, "mkfifo"):
                check_blocked_window(command, runtime_env, root)

            bad = [b"", b"0" * 63 + b"  empty", b"z" + empty[1:], empty[:64] + b" ?empty",
                   empty[:66], record(b"", b"empty\0tail"), record(b"", b"../empty"),
                   record(b"", b"C:\\empty"), record(b"", b"/empty"),
                   record(b"", b"a" * (8193 - 66)) + b"\r", record(b"", b"z" * 70000)]
            # These spellings could select a device or another file on Windows.
            bad.extend(record(b"", name) for name in (
                b"empty.", b"empty ", b"nUl", b"CON .txt", b"lpt9.tar", b"AUX", b"PrN",
                b"conin$", b"ConOut$", "COM¹.zip".encode(), "LPT²".encode(), "COM³".encode(),
                b"x?", b"x*", b"x<", b'x"', b"x>", b"x|"))
            sums.write_bytes(valid + b"\n" + b"\n".join(bad) + b"\n" + empty + b"\n")
            diagnostics = b"".join(f"sumcheck: {manifest}:{n}: invalid checksum record\n".encode()
                                   for n in range(2, len(bad) + 2))
            expect([manifest], 2, filename + b": FAILED\nempty: OK\n", diagnostics)
            sums.write_bytes(b"")
            expect([manifest], 2, b"", f"sumcheck: {manifest}: empty manifest\n".encode())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True)
    parser.add_argument("--project", default=PROJECT, type=Path)
    parser.add_argument("--no-jit", action="store_true")
    args = parser.parse_args()
    check_sumcheck(args.exe, args.project, jit=not args.no_jit)
    print("sumcheck: release checksums, ordered parallel results, selection and error statuses verified")

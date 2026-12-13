"""Verify exclusive file copying and drive the generated application through short writes."""
import argparse
import csv
import errno
import os
from pathlib import Path
import subprocess
import sys
import tempfile

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "test/runtime/fixtures"
SOURCE = REPO / "examples/filecopy/main.goose"


def run(argv, root, env=None):
    return subprocess.run(argv, cwd=root, env=env, capture_output=True, timeout=90)


def expect(r, code=0, stdout=b"", contains=b""):
    if (r.returncode != code or r.stdout != stdout or contains not in r.stderr
            or (code == 0 and r.stderr)):
        raise RuntimeError(f"{r.args}: exit {r.returncode}, stdout={r.stdout!r}, stderr={r.stderr!r}")


def windows_acl_probe(argv):
    # libuv opens with backup semantics. Give this test child ordinary ACL checks
    # even when the account running the suite has enabled backup privileges.
    import ctypes
    token = ctypes.c_void_p()
    security = ctypes.windll.advapi32
    if not security.OpenProcessToken(ctypes.c_void_p(-1), 0x20, ctypes.byref(token)):  # TOKEN_ADJUST_PRIVILEGES
        raise ctypes.WinError()
    try:
        if not security.AdjustTokenPrivileges(token, True, None, 0, None, None):
            raise ctypes.WinError()
    finally:
        ctypes.windll.kernel32.CloseHandle(token)
    return subprocess.call(argv)


def real_files(command, root):
    src, dest = root / "源 file", root / "目标 file"
    usage = b"usage: filecopy SOURCE NEW_TARGET\n"
    expect(run([*command, "--help"], root), stdout=usage)
    expect(run(command, root), 2, contains=usage)
    for size in (0, 1, 4096, 4097, 33029):
        data = (bytes(range(256)) * ((size + 255) // 256))[:size]
        src.write_bytes(data)
        expect(run([*command, src.name, dest.name], root))
        if dest.read_bytes() != data:
            raise RuntimeError(f"copy mismatch at length {size}")
        dest.unlink()
    if len(command) == 1:
        rival = root / "other source"
        rival.write_bytes(b"another complete file")
        writers = [subprocess.Popen([*command, path.name, dest.name], cwd=root, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE) for path in (src, rival)]
        outputs = [p.communicate(timeout=90) for p in writers]
        if sorted(p.returncode for p in writers) != [0, 1]:
            raise RuntimeError(f"competing creates: {outputs!r}")
        winner = next(i for i, p in enumerate(writers) if p.returncode == 0)
        if dest.read_bytes() != (src, rival)[winner].read_bytes() or b"cannot create" not in outputs[1-winner][1]:
            raise RuntimeError("overlapping creates did not preserve the winning file")
        dest.unlink()
    def refused(existing):
        r = run([*command, src.name, existing.name], root)
        expect(r, 1, contains=f"cannot create {existing.name}: already exists".encode())
        if b"confirmed 0 bytes" not in r.stderr or src.read_bytes() != data:
            raise RuntimeError(f"exclusive create changed source or progress: {r.stderr!r}")
    dest.write_bytes(b"keep original")
    refused(dest)
    if dest.read_bytes() != b"keep original":
        raise RuntimeError("existing destination replaced")
    dest.unlink()
    refused(src)
    os.link(src, dest)
    refused(dest)
    dest.unlink()
    try:
        dest.symlink_to(src)
    except OSError:
        if os.name != "nt":
            raise
    else:
        refused(dest)
        dest.unlink()
    expect(run([*command, "missing", dest.name], root), 1, contains=b"cannot open missing: not found")
    expect(run([*command, src.name, "absent/target"], root), 1, contains=b"cannot create absent/target: not found")
    if dest.exists():
        raise RuntimeError("a missing source created a destination")
    private = root / "private-source"
    private.write_bytes(b"private")
    sid = None
    probe = command
    try:
        if os.name == "nt":
            identity = subprocess.check_output(["whoami", "/user", "/fo", "csv", "/nh"])
            sid = "*" + next(csv.reader([identity.decode("ascii", errors="replace").strip()]))[1]
            subprocess.run(["icacls", private, "/deny", sid + ":(RD)"], check=True, stdout=subprocess.DEVNULL)
            probe = [sys.executable, Path(__file__).resolve(), "--windows-acl-probe", *command]
        elif os.geteuid() == 0:
            return  # The root account can read a mode-000 file.
        else:
            private.chmod(0)
        expect(run([*probe, private.name, dest.name], root), 1, contains=b"cannot open private-source: permission denied")
        if dest.exists():
            raise RuntimeError("a denied source created a destination")
    finally:
        if sid is not None:
            subprocess.run(["icacls", private, "/remove:d", sid], check=True, stdout=subprocess.DEVNULL)
        else:
            private.chmod(0o600)
        private.unlink()


def check_filecopy(exe, base, cc, *, jit=True, extra=()):
    import toolchain as tc
    exe = Path(exe).resolve()
    with tempfile.TemporaryDirectory(prefix="filecopy-", dir=base) as tmp:
        root = Path(tmp)
        app = root / ("filecopy" + tc.EXE_SUFFIX)
        libs = tc.async_driver_link(exe, cc)
        generated = root / "program.c"
        wrapper = root / "probe.c"
        wrapper.write_text(f'#include "{(FIXTURES / "file_handles.h").as_posix()}"\n'
                           '#define gs_uv_backend_token gs_test_file_backend\n#include "program.c"\n')
        trace = root / "handles.trace"

        def instrument(entry):
            expect(run([exe, level, "--standalone", "-o", generated, entry], root))
            ok, log = cc.compile([wrapper, FIXTURES.parent / "mock_file_driver.c"], app,
                                 opt=opt, libs=libs, extra=extra)
            if not ok:
                raise RuntimeError(log)

        def injected(mode, args, events, code=0, stdout=b"", contains=b"", *, close_error=False):
            trace.unlink(missing_ok=True)
            env = dict(os.environ, SUNBIT_FILE_WRITE_TEST=mode)
            if close_error:
                env["SUNBIT_TEST_WRITER_CLOSE_ERROR"] = "1"
            else:
                env.pop("SUNBIT_TEST_WRITER_CLOSE_ERROR", None)
            r = run([app, *args], root, env)
            expect(r, code, stdout, contains)
            if trace.read_text().splitlines() != events.split():
                raise RuntimeError(f"{mode}: wrong handle lifetime: {trace.read_text()}")
            return r

        for opt in (0, 2):
            level = f"-O{opt}"
            # This program only classifies errors. It must link without opening an event loop.
            kinds = FIXTURES / "file_error_kinds.goose"
            expected = (b"true ErrorKind.NotFound\nErrorKind.NotFound ErrorKind.NotFound\n"
                        b"ErrorKind.Other ErrorKind.Other\nErrorKind.Other ErrorKind.Other\n")
            run([exe, "build", level, "--offline", "-o", app, kinds], root).check_returncode()
            expect(run([app], root), stdout=expected)
            if jit:
                expect(run([exe, "run", level, "--offline", kinds], root), stdout=expected)
            r = run([exe, "build", level, "--offline", "-o", app, SOURCE], root)
            if r.returncode:
                raise RuntimeError(r.stderr.decode(errors="replace"))
            real_files([app], root)
            if jit:
                real_files([exe, "run", level, "--offline", SOURCE, "--"], root)
            instrument(SOURCE)
            data = bytes(range(256)) * 37
            (root / "input").write_bytes(data)
            out = root / "output"
            for mode, raw, detail in (("deny-create", errno.EACCES, ": permission denied"), ("other-create", 55, "")):
                r = injected(mode, ["input", "output"], "+r -r", 1)
                if (r.stderr.splitlines() != [f"filecopy: cannot create output{detail}".encode(),
                                              f"filecopy: error {raw}, confirmed 0 bytes".encode()] or out.exists()):
                    raise RuntimeError(f"{mode}: wrong path diagnostic or destination: {r.stderr!r}")
            for mode in ("short", "reject", "zero", "unknown"):
                r = injected(mode, ["input", "output"], "+r +w -w -r", 0 if mode == "short" else 1,
                             contains=b"" if mode == "short" else b"confirmed 733 bytes")
                if (out.read_bytes() != (data if mode == "short" else data[:733])
                        or (b"next 3363 bytes have unknown progress" in r.stderr) != (mode == "unknown")):
                    raise RuntimeError(f"{mode}: incorrect destination or uncertain range: {r.stderr!r}")
                out.unlink()
            (root / "empty").write_bytes(b"")
            for source, mode, prefix, error in (("empty", "short", b"", errno.EIO),
                                                ("input", "short", data, errno.EIO),
                                                ("input", "read-error", data[:4096], -54),
                                                ("input", "reject", data[:733], -55),
                                                ("input", "unknown", data[:733], -55)):
                r = injected(mode, [source, "output"], "+r +w -w -r", 1, close_error=True)
                lines = [b"filecopy: cannot close output"] if mode == "short" else []
                lines.append(f"filecopy: error {error}, confirmed {len(prefix)} bytes".encode())
                if mode == "unknown":
                    lines.append(b"filecopy: next 3363 bytes have unknown progress")
                if r.stderr.splitlines() != lines or out.read_bytes() != prefix:
                    raise RuntimeError(f"{source}/{mode}: incorrect close result: {r.stderr!r}")
                out.unlink()
            injected("short", ["input", "input"], "+r -r", 1, contains=b"cannot create", close_error=True)
            if (root / "input").read_bytes() != data:
                raise RuntimeError("refused target changed")
            # Cancel the real copy loop after write submission, before delivery.
            cancelled = root / "cancel_copy.goose"
            program = SOURCE.read_text(encoding="utf-8").replace("fn main()", "fn cli_main()", 1)
            cancelled.write_text(program + (FIXTURES / "filecopy_cancel.goose").read_text(encoding="utf-8"),
                                 encoding="utf-8")
            instrument(cancelled)
            (root / "input").write_bytes(b"abcd")
            for mode, prefix, unknown in (("cancel-short", b"ab", 0), ("cancel-unknown", b"", 4),
                                          ("cancel-zero", b"", 0)):
                progress = f"Cancelled {{ 1 }}\n{len(prefix)} {unknown}\n".encode()
                injected(mode, [], "+r +w -w -r", stdout=progress, close_error=True)
                if out.read_bytes() != prefix:
                    raise RuntimeError(f"{mode}: confirmed progress differs from destination")
                out.unlink()
            instrument(FIXTURES / "file_write_bounds.goose")
            injected("bounds", [], "+w -w", stdout=b"true Known { 0 }\n" * 4 + b"Completed { 0 }\n")
            instrument(REPO / "test/stdlib/host_handle_bundle.goose")
            expected = REPO / "test/expected/host_handle_bundle"
            injected("bundle", [], expected.with_suffix(".trace").read_text(),
                     stdout=expected.with_suffix(".out").read_text().encode())
            (root / "bounds").unlink()
            instrument(FIXTURES / "file_write_progress.goose")
            denied = f"failure {-errno.EACCES} ErrorKind.PermissionDenied"
            for mode, line in (("cancel-short", "written 2"), ("cancel-unknown", denied + " Progress.Unknown"),
                               ("cancel-zero", denied + " Known { 0 }")):
                output = f"{line}\nCancelled {{ 1 }}\n{errno.EIO}\n{line}\nCompleted {{ 7 }}\n{errno.EIO}\n".encode()
                injected(mode, [], "+w -w +w -w", stdout=output, close_error=True)
                for name in ("early", "cancel"):
                    path = root / name
                    expected = b"ab" if mode == "cancel-short" else b""
                    if path.read_bytes() != expected:
                        raise RuntimeError(f"{mode}: wrong bytes on disk")
                    path.unlink()


if __name__ == "__main__":
    if os.name == "nt" and sys.argv[1:2] == ["--windows-acl-probe"]:
        sys.exit(windows_acl_probe(sys.argv[2:]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True)
    parser.add_argument("--no-jit", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(REPO / "scripts"))
    import toolchain
    check_filecopy(args.exe, None, toolchain.test_cc(os.environ.get("GOOSE_CC")), jit=not args.no_jit)
    print("filecopy: portable error kinds, exclusive creation, binary copies, short writes, cancellation and close errors verified")

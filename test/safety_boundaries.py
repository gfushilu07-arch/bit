"""Check the diagnostics and executable examples linked by the Sunbit 0.1 safety notes."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import toolchain as tc
from extern_dylib import LIB_PREFIX, LIB_SUFFIX

# Diagnostic coordinates refer to the offending expression or declaration in
# the original fixture. Multiple independent errors may share one source file.
ERRORS = {
    "linear_consumed_twice": [(7, 54, "h was consumed at")],
    "file_reader_flow": [(6, 22, "resource r was already moved")],
    "async_bundle_obligations": [(9, 5, "unpack resource bundle pair"), (17, 5, "reader r has no registered close")],
    "async_bundle_scope": [(7, 15, "unpack resource fields before passing them to a cold coroutine"),
                           (18, 5, "unpack resource bundle pair"), (30, 5, "reader r has no registered close")],
    "linear_thread_parameter": [(4, 18, "thread_fn parameters must be flat")],
    "linear_queue": [(7, 30, "queue elements must be flat")],
}
RUN = ["typing/linear_values", "stdlib/host_handle_bundle", "codegen/async_bundle_cleanup",
       "codegen/async_bundle_handoff", "threads/queue_producers", "threads/async_observer_domain",
       "runtime/fixtures/ffi_message_lifetime", "runtime/fixtures/ffi_callback_lifetime"]


def callback_fixture(bit, src, work):
    # "./callback" resolves beside the input for JIT and beside the native
    # executable for a build. Keep all three files in the same directory.
    lib = work / (LIB_PREFIX + "callback" + LIB_SUFFIX)
    cc = tc.test_cc(os.environ.get("GOOSE_CC") or "native")
    extra = [] if tc.IS_WINDOWS else ["-pthread"]
    if tc.IS_MACOS:
        # Under Rosetta clang may default to the hardware's architecture.
        for arch in subprocess.check_output(["/usr/bin/lipo", "-archs", bit], text=True).split():
            extra.extend(["-arch", arch])
    ok, log = cc.compile_shared(src.with_suffix(".c"), lib, opt=1, extra=extra)
    if not ok:
        raise RuntimeError(log)
    program = work / src.name
    shutil.copyfile(src, program)
    return program


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", required=True, type=Path)
    bit = ap.parse_args().exe.resolve()
    with TemporaryDirectory(prefix="sunbit safety ") as tmp:
        work = Path(tmp)
        env = dict(os.environ, SUNBIT_HOME=str(work / "cache"))
        for name, expected in ERRORS.items():
            src = HERE / "errors_tc" / (name + ".goose")
            r = subprocess.run([bit, "check", "--diagnostics", "json", src], cwd=work, env=env,
                               capture_output=True, timeout=60)
            if r.returncode != 1:
                raise AssertionError((name, r.returncode, r.stdout, r.stderr))
            diagnostics = json.loads(r.stdout)
            for line, col, message in expected:
                if not any(d["severity"] == "error" and Path(d["file"]).resolve() == src
                           and (d["line"], d["col"]) == (line, col) and message in d["message"] for d in diagnostics):
                    raise AssertionError((name, line, col, message, diagnostics))
        for name in RUN:
            src = HERE / (name + ".goose")
            flags = []
            if src.stem == "ffi_message_lifetime":
                flags = ["--include", src.with_suffix(".h")]
                expected = b"first second 1 1 2\n"
            elif src.stem == "ffi_callback_lifetime":
                src = callback_fixture(bit, src, work)
                expected = b"41 42 2 2 3 3\n41 42 4 4 6 6\n"
            else:
                expected = (HERE / "expected" / (src.stem + ".out")).read_bytes()
            app = work / (src.stem + (".exe" if os.name == "nt" else ""))
            for level in ("-O0", "-O2"):
                subprocess.run([bit, "build", level, *flags, src, "-o", app], cwd=work, env=env, check=True,
                               timeout=120)
                for cmd in ([app], [bit, "run", level, *flags, src]):
                    r = subprocess.run(cmd, cwd=work, env=env, capture_output=True, timeout=60)
                    if r.returncode or r.stderr or r.stdout.replace(b"\r\n", b"\n") != expected.replace(b"\r\n", b"\n"):
                        raise AssertionError((name, level, cmd, r.returncode, r.stdout, r.stderr))
    print(f"{sum(map(len, ERRORS.values()))} diagnostic locations and {len(RUN)} programs passed "
          "on JIT and native at -O0/-O2")


if __name__ == "__main__":
    main()

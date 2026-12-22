"""Exercise shared exports and relocated native callbacks (spec §§7.10–7.11)."""
import argparse
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
EXPECTED = b"41 42 2 2 3 3\n41 42 4 4 6 6\n"


def host(path):
    # Keep the CDLL in a child process so Windows releases it before cleanup.
    lib = ctypes.CDLL(str(path))
    lib.goose_init.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)]
    lib.goose_init.restype = None
    lib.goose_add.argtypes = [ctypes.c_int32, ctypes.c_int32]
    lib.goose_add.restype = ctypes.c_int32
    lib.goose_exit.argtypes = []
    lib.goose_exit.restype = None
    for a, b in ((20, 22), (-9, 4)):
        lib.goose_init(0, None)
        try:
            if lib.goose_add(a, b) != a + b:
                raise AssertionError("wrong result from exported goose_add")
        finally:
            lib.goose_exit()
    print("exports OK")


def run(args, cwd, env, expected=None):
    p = subprocess.run(args, cwd=cwd, env=env, capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=120)
    if p.returncode or (expected is not None and
                        (p.stderr or p.stdout.replace(b"\r\n", b"\n") != expected)):
        raise AssertionError((args, p.returncode, p.stdout, p.stderr))
    return p


def reject_renamed_exports(bit, work, env):
    src = work / "conflict.goose"
    src.write_text('export "api_name" fn a() {}\nexport fn other() {}\nfn main() {}\n', encoding="utf-8")
    header = work / "rename.h"
    header.write_text("#define other(x) renamed(x)\n", encoding="ascii")
    for name, flags in (("api_name", ["-Dapi_name=renamed"]), ("other", ["--include", header])):
        for mode in (["run"], ["build"], ["build", "--profile", "small"], ["build", "--shared"]):
            args = [bit, *mode, *flags, src]
            p = subprocess.run(args, cwd=work, env=env, capture_output=True, timeout=120)
            if p.returncode != 1 or f"export {name} conflicts with a C macro".encode() not in p.stdout + p.stderr:
                raise AssertionError((args, p.returncode, p.stdout, p.stderr))


def check(bit, profile, root):
    from safety_boundaries import callback_fixture, LIB_PREFIX, LIB_SUFFIX, tc

    shared = root / ("verbs_shared" + LIB_SUFFIX)
    exported = root / ("exported" + tc.EXE_SUFFIX)
    callback_name = LIB_PREFIX + "callback" + LIB_SUFFIX
    programs = []
    with TemporaryDirectory(prefix="bit ABI build ") as tmp:
        work = Path(tmp)
        env = dict(os.environ, SUNBIT_HOME=str(work / "cache"))
        if tc.IS_WINDOWS:
            env["GOOSE_CC"] = "msvc"
        if profile:
            reject_renamed_exports(bit, work, env)
        src = work / "verbs_shared.goose"
        declaration = 'export "goose_add" fn add(a: i32, b: i32) -> i32 { a + b }\n'
        src.write_text(declaration, encoding="utf-8")
        run([bit, "build", "--shared", "-o", work / shared.name, src], work, env)
        shutil.copy2(work / shared.name, shared)

        if profile:
            # No internal call should be needed to keep the public C wrapper.
            src = work / "exported.goose"
            src.write_text(declaration + 'fn main() { print("entry OK"); }\n', encoding="utf-8")
            build = run([bit, "build", "--profile", profile, "-v", "-o", work / exported.name, src],
                        work, env)
            shutil.copy2(work / exported.name, exported)
            if tc.IS_WINDOWS:
                # MSVC PE executables normally have no COFF symbol table.
                args = (build.stdout + b"\n" + build.stderr).split()
                if b"/INCLUDE:goose_add" not in [arg.strip(b'"') for arg in args]:
                    raise AssertionError(("missing linker root", build.stdout, build.stderr))
            else:
                symbol = b"_goose_add" if tc.IS_MACOS else b"goose_add"
                table = run(["nm", "-g", exported], work, env).stdout
                if not any(line.split()[-2:] == [b"T", symbol] for line in table.splitlines()):
                    raise AssertionError(("missing executable export", symbol))

        fixture = HERE / "runtime/fixtures/ffi_callback_lifetime.goose"
        source = callback_fixture(bit, fixture, work)
        for name in (["default", profile] if profile else ["default"]):
            flags = [] if name == "default" else ["--profile", name]
            target = root / name
            target.mkdir()
            app = target / ("demo" + tc.EXE_SUFFIX)
            built = work / (name + tc.EXE_SUFFIX)
            run([bit, "build", *flags, "-o", built, source], work, env)
            shutil.copy2(built, app)
            shutil.copy2(work / callback_name, target / callback_name)
            programs.append(app)

    # The source tree, original sidecar and build cache are now gone. Launch
    # from a different empty directory to distinguish resource_dir() from cwd.
    cwd = root / "empty"
    cwd.mkdir()
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("SUNBIT_", "GOOSE_", "DYLD_", "LD_"))}
    env["PATH"] = str(cwd)
    run([sys.executable, "-I", "-B", Path(__file__).resolve(), "--host", shared],
        cwd, env, b"exports OK\n")
    print("shared exports OK", shared.name, shared.stat().st_size, "bytes")
    if profile:
        run([exported], cwd, env, b"entry OK\n")
        print(profile, "executable entry and goose_add retention check OK")
    for app in programs:
        sidecar = app.parent / callback_name
        run([app], cwd, env, EXPECTED)
        print(app.parent.name, "callback OK", app.stat().st_size, "+", sidecar.stat().st_size, "bytes")
        sidecar.unlink()
        p = subprocess.run([app], cwd=cwd, env=env, capture_output=True, timeout=30)
        if (p.returncode != 1 or p.stdout or b"cannot load ./callback" not in p.stderr
                or callback_name.encode() not in p.stderr):
            raise AssertionError(("missing callback library", p.returncode, p.stdout, p.stderr))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=Path("build/bit"))
    parser.add_argument("--profile", choices=["small"])
    parser.add_argument("--host", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.host:
        host(args.host)
        return
    with TemporaryDirectory(prefix="bit ABI delivery ") as directory:
        check(args.exe.resolve(), args.profile, Path(directory).resolve())


if __name__ == "__main__":
    main()

"""Exercise scoped locks, signed releases and handle transfers with an unpacked bit."""
import json
import os
from pathlib import Path
import shutil
import sys
from unittest.mock import patch

from release_target import check_release_target

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / "scripts"))
import toolchain


def check_test_scope(bit, root, env, run):
    project = root / "scoped"
    run([bit, "init", project], root, env)
    manifest = project / "bit.project"
    manifest.write_text('format = 3;\nname = "scoped";\nentry = "main.goose";\n'
                        'paths = [["oracle", "local-oracle"]];\ntest_packages = ["oracle"];\n')
    library = project / "local-oracle"
    library.mkdir()
    (library / "oracle.goose").write_text("namespace oracle;\nfn answer() -> i64 { return 42; }\n")
    tests = project / "tests"
    tests.mkdir()
    selected = "tests/oracle_test.goose"
    (project / selected).write_text("import oracle;\nfn main() { assert(oracle::answer() == 42); }\n")
    run([bit, "lock", "--offline"], project, env)
    lock = project / "bit.lock"
    original = lock.read_bytes()
    graphs = json.loads(original)
    if (graphs["format"] != 3 or graphs["application"]["packages"] or graphs["tests"]["roots"] != ["oracle"]
            or [p["name"] for p in graphs["tests"]["packages"]] != ["oracle"]):
        raise ValueError(f"unexpected scoped lock: {graphs}")
    flags = ["--locked", "--offline"]
    for backend in ("--jit", "--native"):
        report = run([bit, "test", backend, *flags, selected], project, env)
        if report.stdout.splitlines() != [f"ok {selected}".encode(), b"1 passed, 0 failed"]:
            raise ValueError(f"scoped {backend}: {report}")
    library.rename(project / "unavailable")
    run([bit, "build", *flags, "-o", root / ("scoped-app" + bit.suffix)], project, env)
    (project / "unavailable").rename(library)
    (project / "main.goose").write_text("import oracle;\nfn main() { print(oracle::answer()); }\n")
    for args in (["build", *flags], ["lock", "--offline"]):
        denied = run([bit, *args], project, env, expected_code=1)
        if b"test-only package oracle cannot be imported by the application" not in denied.stderr:
            raise ValueError(f"application import of test package: {denied}")
        if lock.read_bytes() != original:
            raise ValueError(f"bit {args[0]} changed the lock after a refused import")
    print("Format 3: test-only import passed on JIT and native; production refused it and preserved the lock.",
          flush=True)


def check_handles(bit, root, env, target, run):
    work = root / "handles"
    work.mkdir()
    entry = work / "bundle.goose"
    shutil.copyfile(TESTS / "stdlib/host_handle_bundle.goose", entry)
    expected = (TESTS / "expected/host_handle_bundle.out").read_bytes().splitlines()
    header = TESTS / "runtime/fixtures/file_handles.h"
    cc = toolchain.test_cc(env.get("GOOSE_CC"))
    if not cc:
        raise RuntimeError("handle trace requires a native C compiler")
    extra = ["-arch", "x86_64" if target == "macos-x64" else "arm64"] if target.startswith("macos-") else []
    lib = toolchain.async_driver_link(bit, cc)
    expected_events = (TESTS / "expected/host_handle_bundle.trace").read_text().split()
    for level in (0, 2):
        opt = f"-O{level}"
        output_dir = work / f"O{level}"
        output_dir.mkdir()
        binary = output_dir / ("bundle" + bit.suffix)
        probe = output_dir / ("traced" + bit.suffix)
        generated = output_dir / "program.c"
        wrapper = output_dir / "probe.c"
        wrapper.write_text(f'#include "{header.as_posix()}"\n#include "program.c"\n', encoding="utf-8")
        jit = run([bit, "run", opt, entry], output_dir, env)
        run([bit, "build", opt, "-o", binary, entry], output_dir, env)
        check_release_target(binary, target)
        native = run([binary], output_dir, env)
        run([bit, opt, "--standalone", "-o", generated, entry], output_dir, env)
        if not generated.is_file():
            raise ValueError(f"handle bundle {opt}: missing generated program.c")
        ok, output = cc.compile(wrapper, probe, opt=level, libs=lib, extra=extra)
        if not ok:
            raise RuntimeError(output)
        check_release_target(probe, target)
        traced = run([probe], output_dir, env)
        for result in (jit, native, traced):
            if result.stdout.splitlines() != expected or result.stderr:
                raise ValueError(f"handle bundle {opt}: {result}")
        events = (output_dir / "handles.trace").read_text(encoding="ascii").splitlines()
        if events != expected_events:
            raise ValueError(f"handle bundle {opt}: {events}")
    print("Two Readers: partial acquisition closed a; early and normal return closed b then a, at -O0 and -O2.",
          flush=True)


def check_package_scopes(bit, root, env, target, run, *, recovery=False):
    root.mkdir()
    env = dict(env, SUNBIT_HOME=str(root / "cache"), GOOSE_HOME=str(root / "cache"))
    check_test_scope(bit, root, env, run)
    # Toolchain discovery loads the MSVC environment for the trace build.
    with patch.dict(os.environ, env, clear=True):
        check_handles(bit, root, env, target, run)
    signed = run([sys.executable, "-I", TESTS / "public_registry.py", "--exe", bit,
                  "--scripts-dir", bit.parent / "scripts", *(["--recovery"] if recovery else [])],
                 root, env, timeout=300)
    print(signed.stdout.decode().strip(), flush=True)

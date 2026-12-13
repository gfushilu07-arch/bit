"""Compare native package hooks and included C in independent Sunbit processes."""
import argparse
import json
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from release_project import run

FIXTURES = Path(__file__).resolve().parent / "runtime" / "fixtures"
MARK = b"sunbit-package: "
CASES = ("normal", "exit", "joined", "joined-exit", "live")


def program(case, entry):
    # The queue handshake proves that the worker has entered the package.
    # In the live case no second message will ever arrive.
    worker = ""
    handshake = ""
    if case in ("joined", "joined-exit", "live"):
        wait = "    qget<i64>();\n" if case == "live" else ""
        worker = ("thread_fn worker() {\n    assert(qget<i64>() == 1);\n"
                  "    life::life_event(3);\n    assert(qput(true));\n" + wait + "}\n")
        handshake = "    let id = thread_spawn(worker);\n    assert(qput(1));\n    assert(qget<bool>());\n"
        if case != "live":
            handshake += "    assert(thread_wait(id));\n"
    end = "    life::life_event(2);\n    exit(7);" if case.endswith("exit") else "    life::life_event(1);"
    return ("import life;\n" + worker + f"fn main() {{\n    life::life_event({entry});\n" + handshake + end + "\n}\n")


def invoke(root, env, command, code=0):
    # A stalled bit test can leave a worker blocked in qget. The release
    # runner bounds the entire invocation, including the worker.
    result = run(command, root, env, expected_code=code, timeout=120)
    events = [line[len(MARK):].decode("ascii") for line in result.stderr.splitlines() if line.startswith(MARK)]
    return result, events


def prepare(bit, root, env):
    root.mkdir()
    lib = root / "life"
    lib.mkdir()
    (root / "tests").mkdir()
    for suffix in ("c", "h"):
        shutil.copyfile(FIXTURES / ("package_lifecycle." + suffix), lib / ("part." + suffix))
    (lib / "life.build").write_text('c_sources = ["part.c"];\nc_headers = ["part.h"];\n')
    (lib / "life.goose").write_text("namespace life;\nextern fn life_event(code: i32);\n")
    (root / "bit.project").write_text('format = 1; name = "app"; entry = "main.goose"; paths = [["life", "life"]];\n')
    write_case(root, "normal")
    result, events = invoke(root, env, [bit, "lock", "--offline"])
    if events:
        raise RuntimeError(f"locking ran native code: {result}")


def write_case(root, case):
    # A test worker accidentally running the application must be observable.
    (root / "main.goose").write_text(program(case, 0))
    (root / "tests/hook_test.goose").write_text(program(case, 6))


def check_events(case, backend, events):
    # Object files have no portable relative initialization order. Check both
    # before main and both after the LIFO callbacks, without sorting the body.
    native = backend == "native"
    start = ["source-init"]
    finish = ["source-end"]
    if native:
        start.append("header-init")
        finish.append("header-end")
    body = ["test-main" if backend == "test" else "main"]
    if case in ("joined", "joined-exit", "live"):
        body.append("worker")
    body.append("exit" if case.endswith("exit") else "return")
    # Non-threaded JIT exit returns to the driver. Even on immediate process
    # exit, the Windows loader detaches the native package DLL and its CRT.
    teardown = case in ("normal", "joined") or (not native and (case == "exit" or os.name == "nt"))
    if teardown:
        body.extend(["second", "first"])
    else:
        finish = []
    boundary = len(start) + len(body)
    if (sorted(events[:len(start)]) != sorted(start) or events[len(start):boundary] != body
            or sorted(events[boundary:]) != sorted(finish)):
        raise RuntimeError(f"{case} {backend}: expected {start} then {body} then {finish}, got {events}")


def compare(bit, work):
    root = work / "project"
    env = dict(os.environ, SUNBIT_HOME=str(work / "home"), SUNBIT_CACHE_DIR=str(work / "cache"))
    prepare(bit, root, env)
    lock = root / "bit.lock"
    original = lock.read_bytes()
    binary = work / ("app.exe" if os.name == "nt" else "app")
    for case in CASES:
        write_case(root, case)
        status = 7 if case.endswith("exit") else 0
        for level in ("-O0", "-O2"):
            flags = ["--locked", "--offline", level]
            binary.unlink(missing_ok=True)
            result, events = invoke(root, env, [bit, "build", *flags, "-o", binary])
            if events:
                raise RuntimeError(f"building ran native code: {result}")
            if lock.read_bytes() != original:
                raise RuntimeError(f"{case} build changed bit.lock")
            for backend, command in (("native", [binary]), ("run", [bit, "run", *flags]),
                                     ("test", [bit, "test", "--jit", "--json", *flags])):
                # Reuse the lock and native build cache, never a guest process.
                for attempt in range(2):
                    result, events = invoke(root, env, command, int(status != 0) if backend == "test" else status)
                    if backend == "test":
                        report = json.loads(result.stdout)
                        row = dict(path="tests/hook_test.goose", status="failed" if status else "passed",
                                   exit_code=status)
                        expected = dict(format=1, mode="run", tests=[row],
                                        failed=int(status != 0), passed=int(status == 0))
                        if report != expected:
                            raise RuntimeError(f"incorrect test status: {result}")
                    elif result.stdout:
                        raise RuntimeError(f"unexpected stdout: {result}")
                    check_events(case, backend, events)
                    if lock.read_bytes() != original:
                        raise RuntimeError(f"{case} {backend} changed bit.lock")
                    if attempt == 0:
                        previous = events
                    elif previous != events:
                        raise RuntimeError(f"unstable event order: {previous} vs {events}")
                print(case, level, backend, status, *events, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--example", type=Path, help="create a new locked example directory instead of running tests")
    args = parser.parse_args()
    bit = args.exe.resolve(strict=True)
    if args.example:
        prepare(bit, args.example.resolve(), os.environ)
    else:
        with TemporaryDirectory(prefix="sunbit package hooks ") as tmp:
            compare(bit, Path(tmp).resolve())
        print("Package lifecycle checks passed")

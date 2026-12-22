"""Replay the packaged README with fresh projects, an independent editor and a debugger."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Thread
from time import perf_counter_ns

sys.path.insert(0, str(Path(__file__).resolve().parent))
from first_project_debug import DEBUG_ARGS, ENTRY, exercise_debug
from first_project_lsp import exercise_lsp
from project_dev import execute, replace
from release_project import run
from release_target import standalone_environment

LOCKED = ("--locked", "--offline")
PASSED = [b"ok tests/logic_test.goose", b"1 passed, 0 failed"]


def invoke(cwd, env, *args):
    return run(args, cwd, env, timeout=90).stdout.splitlines()


def timed(cwd, env, expected, *args):
    # Timestamp the visible line before waiting for process teardown. Both
    # test summaries and the first application output end with a newline.
    lines = []
    complete = False

    def read():
        nonlocal complete
        # Bound both line length and count. Require EOF after the last
        # newline, even when the command exits successfully.
        with proc.stdout as stream:
            for wanted in expected:
                line = stream.readline(len(wanted) + 2)
                lines.append((perf_counter_ns() - start, line))
                if line not in (wanted + b"\n", wanted + b"\r\n"):
                    return
            complete = not stream.read(1)

    with TemporaryFile() as err:
        start = perf_counter_ns()
        # The daemon owns stdout. Popen.__exit__ would block trying to
        # close it if a stray descendant kept the write end open.
        proc = subprocess.Popen(args, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=err,
                                start_new_session=os.name != "nt")
        reader = Thread(target=read, daemon=True)
        try:
            reader.start()
            proc.wait(timeout=90)
            reader.join(timeout=5)
            if reader.is_alive():
                raise TimeoutError(f"stdout remained open after exit: {args}")
        except BaseException:
            try:
                if os.name != "nt":
                    os.killpg(proc.pid, signal.SIGKILL)
                elif proc.poll() is None:
                    kill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
                    subprocess.run([kill, "/F", "/T", "/PID", str(proc.pid)], timeout=10, check=True)
            except ProcessLookupError:
                pass
            finally:
                proc.kill()
                proc.wait()
            raise
        err.seek(0)
        diagnostic = err.read(4096)
        if proc.returncode or not complete or diagnostic:
            raise ValueError((args, lines, expected, proc.returncode, diagnostic))
    return lines[-1][0]


def trial(bit, source, work):
    settings = dict(SUNBIT_HOME=str(work / "home"), GOOSE_HOME=str(work / "goose"),
                    GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    native = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    native.update(settings)
    jit = dict(standalone_environment(), **settings, GOOSE_CC=str(work / "no-compiler"))
    app = work / "hello"
    library = work / "calc"
    invoke(work, jit, bit, "init", "--lib", "calc")
    times = {"library_test": timed(work, jit, [b"ok tests/calc_test.goose", b"1 passed, 0 failed"],
                                   bit, "test", "--project", "calc/bit.project", *LOCKED)}
    invoke(work, jit, bit, "init", "--with-tests", "hello")
    invoke(app, jit, bit, "format", "--check", ".")
    times["application_test"] = timed(app, jit, PASSED, bit, "test", *LOCKED)
    invoke(app, jit, bit, "add", "calc", "--path", "../calc", "--offline")
    logic = app / "logic.goose"
    logic.write_bytes(source)
    invoke(app, jit, bit, "lock", "--offline")
    lock = app / "bit.lock"
    original, stamp = lock.read_bytes(), lock.stat().st_mtime_ns
    assert json.loads(original)["roots"] == ["calc"]
    invoke(app, jit, bit, "check", *LOCKED)
    times["run"] = timed(app, jit, [b"42"], bit, "run", *LOCKED)

    with execute(bit, jit, app, "--test", ENTRY) as expect:
        expect(0, PASSED)
        logic.write_bytes(source.replace(b"a + b", b"a - b"))
        expect(1, [b"FAIL tests/logic_test.goose (exit 1)", b"0 passed, 1 failed"], b"assert failed")
        backend = exercise_debug(bit, app, native)
        replace(logic, source)
        expect(0, PASSED)
        replace(logic, source.replace(b"min(total,", b"min(missing_total,"))
        expect(None, diagnostic=b"unknown identifier: missing_total")
        replace(logic, source)
        expect(0, PASSED)

    times["lsp_diagnostic"] = round(exercise_lsp(bit, app, jit) * 1e9)
    with execute(bit, jit, app) as expect:
        expect(0, [b"42"])
        lib = library / "calc.goose"
        saved = lib.read_bytes()
        replace(lib, saved.replace(b"return 42;", b"return 41;"), keep_time=True)
        expect(0, [b"41"])
        replace(lib, saved)
        expect(0, [b"42"])
    for env, flags in ((jit, ()), (native, ("--native",))):
        assert invoke(app, env, bit, "test", *LOCKED, *flags) == PASSED
    program = "answer" + bit.suffix
    invoke(app, native, bit, "build", *LOCKED, "-o", program)
    standalone = work / "standalone"
    standalone.mkdir()
    binary = (app / program).rename(standalone / program)
    assert invoke(standalone, standalone_environment(), binary) == [b"42"]
    assert (lock.read_bytes(), lock.stat().st_mtime_ns) == (original, stamp)
    compiler = json.loads(b"\n".join(invoke(work, native, bit, "toolchain", "--json")))["cc"]["desc"]
    return times, backend, compiler


def check(package, repeat):
    bit = package / ("bit.exe" if os.name == "nt" else "bit")
    guide = (package / "README.md").read_text(encoding="utf-8")
    tutorial = guide.split("## First project\n", 1)[1].split("\n## ", 1)[0]
    # Check the copyable commands without passing Markdown to a shell.
    commands = [line for block in tutorial.split("```sh\n")[1:]
                for line in block.split("```", 1)[0].splitlines()]
    expected = [
        "bit init --lib calc", "bit test --project calc/bit.project --locked --offline",
        "bit init --with-tests hello", "cd hello", "bit format --check .", "bit test --locked --offline",
        "bit add calc --path ../calc --offline", "bit lock --offline", "bit check --locked --offline",
        "bit run --locked --offline", f"bit dev --test {ENTRY}",
        " ".join(("bit", *DEBUG_ARGS)),
        "bit test --locked --offline", "bit build --locked --offline -o answer", "./answer",
    ]
    if commands != expected:
        raise ValueError(f"review changed README commands before timing them: {commands!r}")
    source = tutorial.split("```goose\n", 1)[1].split("```", 1)[0].encode()
    runs = []
    for _ in range(repeat):
        with TemporaryDirectory(prefix="bit first ") as tmp:
            work = Path(tmp).resolve()
            if work.is_relative_to(Path(__file__).resolve().parents[1]) or work.is_relative_to(package):
                raise ValueError("Set the temporary directory outside the checkout and installation")
            times, backend, compiler = trial(bit, source, work)
            runs.append(times)
    return {"platform": platform.platform(), "python": platform.python_version(),
            "bit": invoke(package, standalone_environment(), bit, "version")[0].decode(),
            "bit_sha256": hashlib.sha256(bit.read_bytes()).hexdigest(),
            "compiler": compiler,
            "debug": backend, "runs_ns": runs}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", type=Path, required=True, help="unpacked full distribution")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--console", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not __debug__ or args.repeat < 1:
        parser.error("enable assertions and specify at least one run")
    if os.name == "nt" and not args.console:
        child = subprocess.run([sys.executable, "-IB", __file__, *sys.argv[1:], "--console"],
                               creationflags=subprocess.CREATE_NEW_CONSOLE, capture_output=True,
                               timeout=240 * args.repeat)
        sys.stdout.buffer.write(child.stdout)
        sys.stderr.buffer.write(child.stderr)
        raise SystemExit(child.returncode)
    result = check(args.package.resolve(), args.repeat)
    report = json.dumps(result, indent=2)
    if args.output:
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(report + "\n")
    print(report)

"""The build driver's shared runtime cache: concurrent writers and failures."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

import toolchain as tc

FAST = ("--profile", "dev-fast")
SMALL = ("--profile", "small")


def check_runtime_cache(exe, cc, base):
    base = Path(base).resolve()
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="runtime-cache-", dir=base) as tmp:
        root = Path(tmp)
        compiler = root / ("cache-cc" + tc.EXE_SUFFIX)
        ok, log = cc.compile(Path(__file__).with_name("runtime_cache_cc.c"), compiler)
        if not ok:
            raise RuntimeError(log)
        # A clang-cl basename selects MSVC flag spelling without importing
        # Visual Studio's environment. The probe understands both styles.
        msvc = root / ("clang-cl" + tc.EXE_SUFFIX)
        shutil.copy2(compiler, msvc)
        for driver in (compiler, msvc):
            for debug in (False, True):
                case = root / f"{driver.stem}-{'debug' if debug else 'release'}"
                case.mkdir()
                _check_case(exe, driver, case, debug)


def _check_case(exe, compiler, base, debug):
    home = base / "home"
    env = dict(os.environ, GOOSE_HOME=str(home), SUNBIT_HOME=str(home),
               SUNBIT_CACHE_DIR="", GOOSE_CACHE_TEST=str(base))
    flags = ["--debug"] if debug else []

    def command(name, extra=(), program=None):
        source = base / f"{program or name}.goose"
        if not source.exists():
            tc.write_text(source, 'fn main() { print("cache"); }\n')
        return [str(arg) for arg in (exe, "build", "--cc", compiler, *flags, *extra,
                                    "-o", base / (name + tc.EXE_SUFFIX), source)]

    def run(name, extra=()):
        return subprocess.run(command(name, extra), cwd=base, env=env,
                              capture_output=True, text=True, errors="replace", timeout=30)

    def require(good, message):
        if not good:
            raise RuntimeError(f"runtime cache ({base.name}): {message}")

    def cached_objects():
        return list(home.glob("build/runtime/*/*/goose_runtime.o")) + \
               list(home.glob("build/runtime/*/*/goose_runtime.obj"))

    def wait_for(predicate, message):
        deadline = time.monotonic() + 20
        while not predicate():
            require(time.monotonic() < deadline, message)
            time.sleep(0.01)

    # -O0 on the language driver alone never changes host optimization.
    msvc = compiler.stem == "clang-cl"
    small = not debug and (msvc or not tc.IS_WINDOWS)
    separate = small and (msvc or not tc.IS_MACOS)
    release, off, info = (("/O2", "/Od", "/Zi") if compiler.stem == "clang-cl"
                          else ("-O2", "-O0", "-g"))
    normal = [off, info] if debug else [release]
    cases = [((), normal), (("-O0",), normal)]
    if not debug:
        cases.append((FAST, [off]))
        if small:
            if msvc:
                size, link = ["/O1", "/Gy", "/Gw"], ["/link", "/OPT:REF"]
            elif tc.IS_MACOS:
                size, link = normal, ["-Wl,-dead_strip"]
            else:
                size = ["-Os", "-ffunction-sections", "-fdata-sections"]
                link = ["-Wl,--gc-sections"]
            cases.append((SMALL, size))
        else:
            require(run("dry", ["--dry-run", *SMALL]).returncode != 0,
                    "small accepted an unsupported Windows cc driver")
    observed = {release, off, info, "/O1", "/Gy", "/Gw", "/link", "/OPT:REF",
                "-Os", "-ffunction-sections", "-fdata-sections", "-Wl,--gc-sections", "-Wl,-dead_strip"}
    for extra, program_flags in cases:
        dry = run("dry", ["--dry-run", *extra])
        output = dry.stdout + dry.stderr
        require(dry.returncode == 0, output)
        commands = [line.split() for line in output.splitlines() if "goose_runtime." in line]
        got = [[w for w in words if w in observed] for words in commands]
        expected = [size, size + link] if extra == SMALL else [normal, program_flags]
        require(got == expected, f"unexpected host flags for {extra}: {output}")
    require(not (home / "build/runtime").exists(), "dry run changed the runtime cache")

    (base / "fail").touch()
    failed = run("failed")
    require(failed.returncode != 0 and
            "intentional runtime compile failure" in failed.stdout + failed.stderr,
            failed.stdout + failed.stderr)
    require(not cached_objects(), "a failed compile published an object")
    logs = list(home.glob("build/runtime/*/*/cc.log"))
    require(len(logs) == 1 and "intentional runtime compile failure" in logs[0].read_text(),
            "failed compile did not preserve its diagnostic log")
    (base / "fail").unlink()
    before = set(base.glob("started-*"))

    workers = []
    contenders = []
    profiles = [()] + ([] if debug else [FAST]) + ([SMALL] if small else [])
    writers = 2 if separate else 1
    try:
        # The first retry leaves a partial object on disk while the other
        # builders start. Neither a cache hit nor a second writer may use it.
        workers.append(subprocess.Popen(command("concurrent_0"), cwd=base, env=env,
                                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
        wait_for(lambda: set(base.glob("started-*")) != before,
                 "runtime compiler did not start")
        require(not cached_objects(), "an unfinished object became a cache hit")
        for i in range(1, 4):
            # Two invocations of the same source with distinct output names
            # must share only the runtime, not the generated program's C.
            fast = not debug and i % 2 == 1
            cmd = command(f"concurrent_{i}", FAST if fast else (),
                          "concurrent_0" if fast and i == 1 else None)
            workers.append(subprocess.Popen(cmd, cwd=base, env=env,
                                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
        if small:
            # One shared entry and one distinct entry compete for the same
            # small runtime, while the release runtime is still incomplete.
            for i, source in ((4, "concurrent_0"), (5, "concurrent_5")):
                workers.append(subprocess.Popen(command(f"concurrent_{i}", SMALL, source), cwd=base, env=env,
                                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
        wave = len(workers)
        wait_for(lambda: len(list(home.glob("build/prog/*/**/generated/concurrent_*.c"))) == wave,
                 "concurrent builders did not generate their programs")
        wait_for(lambda: len(set(base.glob("started-*")) - before) >= writers,
                 "different runtime configurations blocked each other")
        require(not cached_objects(), "an unfinished runtime escaped its configuration")

        # The first wave is stuck on the unfinished runtime. A second build
        # of the same entry and profile must wait *before* overwriting its C,
        # even when its executable has a different name.
        program, = home.glob("build/prog/concurrent_0-*")
        for extra in profiles:
            mode = extra[-1] if extra else "ordinary"
            directory = program / mode if extra else program
            generated = directory / "generated/concurrent_0.c"
            require((directory / "program.lock").is_file(), f"missing program lock in {directory}")
            trace = base / f"{mode}.log"
            cmd = command(mode, (*extra, "-DSECOND_BUILD"), "concurrent_0")
            with trace.open("wb") as stream:
                worker = subprocess.Popen(cmd, cwd=base, env=dict(env, GOOSE_PROGRESS="live", COLUMNS="200"),
                                          stdout=stream, stderr=subprocess.STDOUT)
            workers.append(worker)
            contenders.append((mode, worker, trace, generated))
        for mode, worker, trace, generated in contenders:
            waiting = b"waiting for another build of this program"
            wait_for(lambda: worker.poll() is not None or waiting in trace.read_bytes(),
                     f"{mode} did not wait for the program lock")
            require(worker.poll() is None and b"#define SECOND_BUILD 1" not in generated.read_bytes(),
                    f"{mode} overwrote the first build's C or exited early: {tc.decode(trace.read_bytes())}")
        (base / "release").touch()
        for worker in workers[:wave]:
            output, _ = worker.communicate(timeout=30)
            require(worker.returncode == 0, tc.decode(output))
        for mode, worker, trace, generated in contenders:
            require(worker.wait(timeout=30) == 0, tc.decode(trace.read_bytes()))
            require(b"#define SECOND_BUILD 1" in generated.read_bytes() and
                    (base / (mode + tc.EXE_SUFFIX)).read_text() == "linked",
                    f"{mode} did not complete its own build after the lock was released")
    finally:
        (base / "release").touch()
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
            worker.communicate()

    require(len(set(base.glob("started-*")) - before) == writers,
            "concurrent builders compiled the same runtime more than once")
    objects = cached_objects()
    require(len(objects) == writers and all(obj.read_text() == "complete" for obj in objects),
            "runtime object was not published after compilation")
    require(sum(obj.parent.name.endswith("-small") for obj in objects) == int(separate),
            "wrong runtime configuration")
    for i in range(wave):
        require((base / (f"concurrent_{i}" + tc.EXE_SUFFIX)).read_text() == "linked",
                "a concurrent program did not link")
    stamps = {obj: obj.stat().st_mtime_ns for obj in objects}
    for extra, _ in reversed(cases):
        warm = run("warm", extra)
        require(warm.returncode == 0, warm.stdout + warm.stderr)
    require({obj: obj.stat().st_mtime_ns for obj in cached_objects()} == stamps and
            len(set(base.glob("started-*")) - before) == writers,
            "a warm build recompiled the runtime")

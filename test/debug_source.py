"""Check native .goose debugging across a project, a path dependency and an edit."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import time

from debug_pdb import check_pdb
from line_directives import misplaced
from project_test_debug import OVERFLOW
from release_project import run

MODES = {"default": (), "dev-fast": ("--profile", "dev-fast"), "debug": ("--debug",), "source": ("-g",)}
SUFFIX = ".exe" if os.name == "nt" else ""
MAIN = """import calc;
fn main() {
    let answer = calc::area(6, 7);
    print(answer);
}
"""
LIB = """namespace calc;
fn area(w: i64, h: i64) -> i64 {
    let a = w * h;
    return a;
}
"""
EDIT = LIB.replace("let a = w * h;", "// New line\n    let a = w * (h + 1);")


def require(ok, detail):
    if not ok:
        raise AssertionError(detail)


def check_map(c_file, debug_map, main, calc, line):
    c = c_file.read_text(encoding="utf-8")
    data = json.loads(debug_map.read_bytes())
    require(data["version"] == 1 and not misplaced(c) and "#define GS_DEBUG 1" in c, debug_map)
    # The driver emits non-ASCII UTF-8 bytes as octal C escapes.
    locations = {(Path(ast.literal_eval("b" + path).decode()), int(n))
                 for n, path in re.findall(r'^#line (\d+) (".*")$', c, re.M)}
    require(((calc, 3) in locations) == (line == 3), locations)
    functions = {fn["name"]: fn for fn in data["functions"]}
    require(len(functions) == len(data["functions"]) == 2, data)
    for name, src, at, end, variables in (
        ("main", main, 3, 5, {"answer": (False, 3)}),
        ("calc::area", calc, line, line + 2, {"w": (True, 2), "h": (True, 2), "a": (False, line)}),
    ):
        fn = functions[name]
        require((Path(fn["file"]), fn["line"], fn["end"]) == (src, 2, end), fn)
        require((src, at) in locations and (src, at + 1) in locations, locations)
        require(fn["c"] + "(" in c, fn)
        actual = {v["name"]: (v["param"], v["line"]) for v in fn["locals"]}
        require(actual == variables and all(v["type"] == "i64" and v["end"] == end
                                            for v in fn["locals"]), fn)
    return functions


def debugger(env):
    if sys.platform == "darwin":
        if shutil.which("xcrun"):
            try:
                return run(["xcrun", "--find", "lldb"], None, env).stdout.decode().strip()
            except RuntimeError:
                pass
        return shutil.which("lldb")
    if sys.platform == "linux":
        return shutil.which("gdb")
    return None


def step(tool, env, exe, functions, name, line, expected):
    fn = functions[name]
    src = Path(fn["file"]).name
    names = {v["name"]: v["c"] for v in fn["locals"]}
    local = names["answer" if name == "main" else "a"]
    args = {} if name == "main" else {names["w"]: 6, names["h"]: 7}
    if sys.platform == "darwin":
        commands = [r'settings set frame-format "frame #${frame.index}: ${function.name} at ${line.file.fullpath}:${line.number}\n"',
                    f"breakpoint set -f {src} -l {line}", "run", "bt 2"]
        if args:
            commands.append("frame variable " + " ".join(args))
        commands.extend(["next", f"frame variable {local}", "continue"])
        cmd = [tool, "-x", "-b", "--no-use-colors", *[a for c in commands for a in ("-o", c)], "./" + exe.name]
        hit, exited = "stop reason = breakpoint", "exited with status = 0 "
    else:
        commands = ["set auto-load off", "set filename-display absolute", "file ./" + exe.name,
                    f"break {src}:{line}", "run", "bt 2", "info args", "next", "frame", "info locals", "continue"]
        cmd = [tool, "-nx", "-batch", *[a for c in commands for a in ("-ex", c)]]
        hit, exited = "Breakpoint 1,", "exited normally]"
    result = run(cmd, exe.parent, dict(env, LC_ALL="C", DEBUGINFOD_URLS=""), timeout=45)
    log = result.stdout.decode(errors="replace").replace("\r", "")

    def frame(index, function, n):
        return (rf"#{index}[: ] .*?\b{re.escape(function['c'])}\b.*? at "
                rf"{re.escape(function['file'])}:{n}$")

    def value(var, number):
        return rf"^(?:\(\w+\) )?{re.escape(var)} = {number}$"

    # Require actual frames, not the resolved breakpoint or source listings.
    # A local's stack slot may contain arbitrary data before its assignment.
    checks = [re.escape(hit), frame(0, fn, line)]
    if args:
        checks.append(frame(1, functions["main"], 3))
    checks.extend(value(var, number) for var, number in args.items())
    checks.extend([frame(0, fn, line + 1), value(local, expected), f"^{expected}$", re.escape(exited)])
    offset = 0
    for pattern in checks:
        found = re.compile(pattern, re.M).search(log, offset)
        require(found, f"missing {pattern}\n{log}\n{result.stderr!r}")
        offset = found.end()
    print(f"{src}:{line} -> {line + 1}, {local} = {expected}, exit 0")


def symbol_bytes(exe, env):
    if os.name == "nt":
        pdb = exe.with_suffix(".pdb")
        return pdb.stat().st_size if pdb.exists() else 0
    if sys.platform == "darwin":
        return sum(p.stat().st_size for p in exe.with_suffix(".dSYM").rglob("*") if p.is_file())
    sections = run(["size", "-A", exe], exe.parent, dict(env, LC_ALL="C")).stdout
    return sum(map(int, re.findall(rb"^\.z?debug_\S+\s+(\d+)", sections, re.M)))


def time_build(cmd, app, env):
    if os.name == "nt":
        # Windows waits on a process handle. POSIX wait(timeout) in Python
        # 3.10 polls with a backoff of up to 50 ms, too long for this fixture.
        start = time.perf_counter_ns()
        run(cmd, app, env)
        return time.perf_counter_ns() - start
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench" / "edit_build"))
    try:
        import runner
    finally:
        sys.path.pop(0)
    result = runner.run(cmd, app, env)
    require(result["code"] == 0, result)
    return result["wall_ns"]


def measure(bit, env, app, calc, output):
    """One warm-up per mode, then two rotations with the same edit in each mode."""
    modes = list(MODES)
    rows = []
    for i in range(-1, 8):
        calc.write_text(EDIT if i % 2 else LIB, encoding="utf-8")
        for mode in modes:
            exe = app / (f"sample{len(rows):02}" + SUFFIX)
            cmd = [bit, "build", "--offline", "--locked", *MODES[mode], "-o", exe]
            ns = time_build(cmd, app, env)
            require(run([exe], app, env).stdout.splitlines() == [b"48" if i % 2 else b"42"], exe)
            size = symbol_bytes(exe, env)
            require((size > 0) == (mode in ("source", "debug")), (exe, size))
            rows.append(dict(round=i, mode=mode, ns=ns, exe_bytes=exe.stat().st_size, symbol_bytes=size))
        if i >= 0:
            modes = modes[1:] + modes[:1]
    report = dict(platform=platform.system(), arch=platform.machine(), compiler=hashlib.sha256(bit.read_bytes()).hexdigest(),
                  cc=json.loads(run([bit, "toolchain", "--json"], app, env).stdout)["cc"]["desc"],
                  symbols={"darwin": "dSYM", "linux": "embedded .debug_*", "win32": "PDB"}[sys.platform],
                  samples=rows[len(modes):])
    with output.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")


def check(bit, work, strict, output):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
    cache = work / "cache"
    env.update(SUNBIT_HOME=str(cache), GIT_ALLOW_PROTOCOL="")
    if os.name == "nt":
        # The Windows check targets the MSVC linker, even when clang-cl is on PATH.
        env["GOOSE_CC"] = "msvc"
    app, lib = work / "调试 客户端", work / "计算 库"
    run([bit, "init", "--lib", "--name", "calc", lib.name], work, env)
    run([bit, "init", app.name], work, env)
    main, calc = app / "main.goose", lib / "calc.goose"
    main.write_text(MAIN, encoding="utf-8")
    calc.write_text(LIB, encoding="utf-8")
    run([bit, "add", "calc", "--path", "../" + lib.name, "--offline"], app, env)
    lock = app / "bit.lock"
    original = lock.read_bytes()
    exe = app / ("source" + SUFFIX)

    def build(target, flags, expected, level):
        result = run([bit, "build", "--locked", "--offline", "--stats", "-v", *flags, "-o", target], app, env)
        require(re.findall(rb"optimized -O(\d):", result.stdout) == [level], result)
        # Observe the generated program's host flags separately from inlining.
        link, = (line.split() for line in result.stdout.splitlines()
                 if b"main.c" in line and b"goose_runtime." in line)
        off, info, on = (b"/Od", b"/Zi", b"/O2") if os.name == "nt" else (b"-O0", b"-g", b"-O2")
        want = [off, info] if flags and flags != MODES["dev-fast"] else [off] if flags else [on]
        require([word for word in link if word in (off, info, on)] == want, link)
        require(run([target], app, env).stdout.splitlines() == [str(expected).encode()], target)

    tool = debugger(env)
    skipped = None if tool else ("Windows covers linked PDBs only" if os.name == "nt" else "debugger unavailable")
    for line, expected in [(3, 42), (4, 48)]:
        build(exe, ("-g",), expected, b"0")
        debug_map, = cache.glob("build/prog/*/main.debug.json")
        c_file = debug_map.with_name("main.c")
        functions = check_map(c_file, debug_map, main, calc, line)
        if os.name == "nt":
            print(f"Verified linked PDB ({check_pdb(exe, functions)} bytes)")
        if not skipped:
            try:
                step(tool, env, exe, functions, "main", 3, expected)
            except RuntimeError as exc:
                denied = re.search(r"ptrace: Operation not permitted|not allowed to attach|"
                                   r"launch failed: Operation not permitted", str(exc), re.I)
                if not denied or line != 3 or strict:
                    raise
                skipped = denied.group()
            else:
                step(tool, env, exe, functions, "calc::area", line, expected)
        if line == 3:
            saved = (c_file.read_bytes(), debug_map.read_bytes())
            calc.write_text(EDIT, encoding="utf-8")
            for mode in ("debug", "dev-fast", "default"):
                build(app / (mode + SUFFIX), MODES[mode], 48, b"2")
                require((c_file.read_bytes(), debug_map.read_bytes()) == saved, mode)
                base = c_file.parent / "dev-fast" if mode == "dev-fast" else c_file.parent
                generated = (base / "generated/main.c").read_bytes()
                require(b"#line " not in generated and (b"#define GS_DEBUG 1" in generated) == (mode == "debug"), mode)
                require(not list(base.glob("generated/*.debug.json")), mode)

    if skipped:
        print("SKIP native breakpoints:", skipped)
        require(not strict, skipped)
    for flags, level in [(("-O1", "--debug-info"), b"1"), (("-g", "-O2"), b"2")]:
        # An optimized call may lose its frame. It must still generate a new map.
        debug_map.unlink()
        c_file.unlink()
        build(exe, flags, 48, level)
        functions = json.loads(debug_map.read_bytes())["functions"]
        require(any(fn["name"] == "main" and Path(fn["file"]) == main for fn in functions), functions)
        require(b"#line " in c_file.read_bytes(), flags)

    # Reuse the exact checked arithmetic and line number from the JIT/native suite.
    overflow = work / ("overflow" + SUFFIX)
    for mode in ("default", "debug", "dev-fast", "source"):
        run([bit, "build", OVERFLOW, *MODES[mode], "-o", overflow], work, env)
        checked = mode in ("debug", "source")
        result = run([overflow], work, env, expected_code=int(checked))
        if checked:
            require(b"integer overflow (debug): 2000000000 + 1000000000 at i32" in result.stderr
                    and b"overflow_abort_location.goose:6)" in result.stderr, result)
        else:
            require(result.stdout.splitlines() == [b"1000000000", b"2000000000", b"-1294967296"], result)

    if output:
        measure(bit, env, app, calc, output)
    require(lock.read_bytes() == original, "bit.lock changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--require-debugger", action="store_true", help="fail on missing debugger or launch permission")
    parser.add_argument("--measure", type=Path, metavar="JSON", help="record warm edit build times and symbol bytes")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve(), args.require_debugger, args.measure)
    print("Sunbit native build and source map checks passed")

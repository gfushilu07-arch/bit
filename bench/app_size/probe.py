"""Screen host compiler/linker flag combinations before changing the bit driver."""
import argparse
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.append(str(Path(__file__).resolve().parents[1] / "edit_build"))
import workloads

WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"
EXE = ".exe" if WINDOWS else ""


def environment(home):
    overrides = {"CL", "_CL_", "LINK", "_LINK_", "CCC_OVERRIDE_OPTIONS"}
    env = {k: v for k, v in os.environ.items() if k.upper() not in overrides
           and not k.startswith(("GOOSE_", "SUNBIT_", "DYLD_", "LD_"))}
    env.update(SUNBIT_HOME=str(home), CCACHE_DISABLE="1", GIT_ALLOW_PROTOCOL="", LC_ALL="C")
    return env


def build_args():
    return ["build", "--cc", "msvc" if WINDOWS else "/usr/bin/cc", "--locked", "--offline", "-v"]


def build_trace(argv, cwd, env):
    result = subprocess.run(argv, cwd=cwd, env=env, timeout=120,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    if result.returncode:
        raise RuntimeError(result.stdout)
    return result.stdout


def bundled(trace):
    return any(line.startswith("using bundled runtime ") for line in trace.splitlines())


def command_lines(trace):
    # A miss may print the SDK preprocessor probe and the real compiler command.
    return [s for s in trace.splitlines() if "goose_runtime." in s and "-E" not in s.split()
            and any(opt in s.split() for opt in ("/O1", "/O2", "-Os", "-O2"))]


def replay_trace(trace, argv, cwd, env):
    if not bundled(trace):
        return trace
    # The real build has already emitted both C files. Ask for the equivalent
    # host compilation outside the timed interval, keeping the actual link.
    preview = build_trace([*argv, "--dry-run"], cwd, env)
    planned = command_lines(preview)
    if len(planned) != 2 or "-c" not in planned[0].split() or command_lines(trace) != planned[1:]:
        raise ValueError("bundled build differs from the host link plan")
    return planned[0] + "\n" + trace


def commands(trace):
    # Only parse a local compiler invocation in our temporary, pinned project.
    lines = command_lines(trace)
    if len(lines) != 2:
        raise ValueError(f"expected runtime and link commands, got {lines!r}")
    if not WINDOWS:
        return [shlex.split(line) for line in lines]
    import ctypes
    parse = ctypes.windll.shell32.CommandLineToArgvW
    parse.restype = ctypes.POINTER(ctypes.c_wchar_p)
    args = []
    for line in lines:
        n = ctypes.c_int()
        ptr = parse(line, ctypes.byref(n))
        try:
            args.append(ptr[:n.value])
        finally:
            ctypes.windll.kernel32.LocalFree(ptr)
    return args


def flags(size, gc, system=sys.platform):
    if system == "win32":
        return ["/O1" if size else "/O2"] + (["/Gy", "/Gw"] if gc else []), (["/link", "/OPT:REF"] if gc else [])
    opts = ["-Os" if size else "-O2"]
    if gc and system != "darwin":
        opts += ["-ffunction-sections", "-fdata-sections"]
    return opts, (["-Wl,-dead_strip" if system == "darwin" else "-Wl,--gc-sections"] if gc else [])


def screen(bit, examples):
    samples = {}
    for app, files in workloads.read_inputs(examples).items():
        with TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            env = environment(work / "home")
            for file, contents in files.items():
                (work / file).write_bytes(contents.encode())
            exe = work / ("program" + EXE)
            argv = [bit, *build_args(), "-o", exe]
            trace = build_trace(argv, work, env)
            compile_cmd, link_cmd = commands(replay_trace(trace, argv, work, env))
            if WINDOWS:
                obj = next(x[4:] for x in compile_cmd if x.startswith("/Fo:"))
            else:
                obj = compile_cmd[compile_cmd.index("-o") + 1]
            destination = Path(next(x for x in link_cmd if x.endswith(("goose_runtime.obj", "goose_runtime.o"))))
            offset = "/O2" if WINDOWS else "-O2"
            results = samples[app] = {}
            for name, size, gc in (("default", False, False), ("size", True, False),
                                   ("sections", False, True), ("combined", True, True)):
                cflags, ldflags = flags(size, gc)
                for cmd, extra in ((compile_cmd, []), (link_cmd, ldflags)):
                    i = cmd.index(offset)
                    if cmd is link_cmd:
                        exe.unlink()
                    subprocess.run(cmd[:i] + cflags + cmd[i+1:] + extra, cwd=work, env=env,
                                   check=True, timeout=120, stdout=subprocess.DEVNULL)
                    if cmd is compile_cmd and Path(obj) != destination:
                        Path(obj).replace(destination)
                results[name] = exe.stat().st_size
            print(app, results, file=sys.stderr, flush=True)
    return samples


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(screen(args.exe.resolve(), args.examples), indent=2))

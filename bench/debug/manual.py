"""Apple LLDB command-cost control for trusted, straight-line i64 fixtures only.

No user or model commands. Only observations survive the transcript, and
only after the compiler has rechecked the artifact and removed its outputs.
"""
import json
from pathlib import Path
import re
import subprocess
import time


def require(condition):
    if not condition:
        raise ValueError("inconsistent LLDB control evidence")


def checkpoint(proc, stage, token):
    proc.stdin.write((stage + "\n").encode())
    proc.stdin.flush()
    require(json.loads(proc.stdout.readline()) == {"stage": stage, "id": token})


def readable(fn, names, line, *, partial=False):
    result = {}
    for name in names:
        matches = [v for v in fn["locals"] if v["name"] == name]
        if partial and len(matches) != 1:
            continue
        local, = matches
        require(local["type"] == "i64" and re.fullmatch("[a-zA-Z_][a-zA-Z_0-9]*", local["c"]))
        if not local["straight"] or local["loop"] or local["folded"]:
            continue
        if local["param"] or local["line"] == local["init_line"] < line:
            result[local["c"]] = name
    require(result or partial)
    return result


def observe(log, source, fn, line, variables, reason):
    threads = set(re.findall(r"^\* thread #(\d+).*stop reason = (.*)$", log, re.M))
    (thread, actual), = threads
    require(re.fullmatch(reason, actual))
    frames = re.findall(r"frame #0: (.*)$", log, re.M)
    require(set(frames) == {f"{fn['c']} at {source}:{line}"})
    values = {}
    for symbol, name in variables.items():
        value, = re.findall(rf"^\(gs_i64\) {symbol} = (-?[0-9]+)$", log, re.M)
        require(str(int(value)) == value and -(2**63) <= int(value) < 2**63)
        values[name] = value
    return thread, dict(line=line, values=values)


def launch(entry, line):
    return [
        r'settings set frame-format "frame #${frame.index}: ${function.name} at ${line.file.fullpath}:${line.number}\n"',
        f"breakpoint set -f {Path(entry).name} -l {line}",
        "process launch -i /dev/null -o /dev/null -e /dev/null",
        "bt 2",
    ]


def inspect(app, env, directory, manifest, entry, line, names):
    fn, = [f for f in manifest["declarations"]
           if f["file"] == entry and f["line"] < line < f["end"]]
    before = readable(fn, names, line)
    after = readable(fn, names, line + 1)
    commands = launch(entry, line) + [
        "frame variable " + " ".join(before), "next",
        "frame variable " + " ".join(after), "continue",
    ]
    argv = ["/usr/bin/xcrun", "lldb", "-x", "-b", "--no-use-colors",
            *[arg for cmd in commands for arg in ("-o", cmd)], directory / "test-program"]
    p = subprocess.run(argv, cwd=app, env=dict(env, LC_ALL="C"), stdin=subprocess.DEVNULL,
                       capture_output=True, timeout=30)
    require(p.returncode == 0)
    log = p.stdout.decode().replace("\r", "")
    first, second = log.split("(lldb) next\n")
    second, end = second.split("(lldb) continue\n")
    t1, a = observe(first, app / entry, fn, line, before, r"breakpoint 1\.1")
    t2, b = observe(second, app / entry, fn, line + 1, after, r"step over")
    require(t1 == t2 and "stop reason" not in end)
    pid, = re.findall(r"^Process (\d+) launched:", first, re.M)
    code, = re.findall(rf"^Process {pid} exited with status = (\d+) ", end, re.M)
    size = sum(len(c.encode()) + 1 for c in commands) + len(p.stdout) + len(p.stderr)
    return dict(stops=[a, b], exit_code=int(code), commands=len(commands), bytes=size)


def run(bit: Path, app: Path, env: dict, entry: str, line: int, watch: str) -> dict:
    """Run a fixed probe once. Count explicit LLDB commands, not model turns."""
    try:
        return handoff(bit, app, env, entry, line, watch, inspect)
    except Exception:
        raise RuntimeError("LLDB control could not verify both stops and exit") from None


def handoff(bit, app, env, entry, line, watch, session):
    start = time.monotonic_ns()
    require(re.fullmatch(r"tests/[a-zA-Z_0-9]+_test\.goose", entry) and type(line) is int and line > 0)
    app = app.resolve()
    args = [bit.resolve(), "--sunbit-debug-artifacts", "--json=1", "--test", entry,
            "--break", f"{entry}:{line}", "--watch", watch, "--next", "1", "--timeout-ms", "30000"]
    with subprocess.Popen(args, cwd=app, env=env, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            ready = json.loads(proc.stdout.readline())
            require(ready.get("stage") == "ready" and Path(ready["source"]) == app / entry)
            directory = Path(ready["directory"])
            token = ready["id"]
            require(token and directory.name == "debug-" + token)
            data = json.loads((directory / "manifest.json").read_bytes())
            require(data["id"] == token and data["test"] == data["path"] == entry
                    and data["line"] == line and data["watch"] == watch.split(",")
                    and data["locked"] and data["offline"] and data["flags"] == ["-g", "-O0"]
                    and Path(data["project"]) == app / "bit.project"
                    and directory.parent.parent == Path(data["cache"]) / "build/prog")
            checkpoint(proc, "launch", token)
            result = session(app, env, directory, data, entry, line, data["watch"])
            checkpoint(proc, "stop", token)
            checkpoint(proc, "report", token)
            require(proc.wait(timeout=5) == 0 and not directory.exists())
        finally:
            # EOF requests artifact cleanup even when LLDB or the parser failed.
            if proc.poll() is None:
                try:
                    proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
    return dict(result, elapsed_ms=(time.monotonic_ns() - start) // 1_000_000)

"""One live LLDB process, one bounded decision between the breakpoint and next."""
import os
from pathlib import Path
import re
import select
import subprocess
import time

from manual import handoff, launch, observe, readable, require


class Channel:
    # LLDB echoes each command when stdin is a pipe. The response to the
    # fixed delimiter follows all earlier output in synchronous CLI mode.
    marker = b'prompt (string) = "(lldb) "\n'

    def __init__(self, proc):
        self.proc = proc
        self.count = 0
        self.size = 0

    def send(self, commands):
        msg = "".join(c + "\n" for c in commands).encode()
        self.proc.stdin.write(msg)
        self.proc.stdin.flush()
        self.count += len(commands)
        self.size += len(msg)

    def ask(self, commands):
        self.send([*commands, "settings show prompt"])
        deadline = time.monotonic() + 15
        data = bytearray()
        while not data.endswith(self.marker):
            wait = deadline - time.monotonic()
            if wait <= 0 or not select.select([self.proc.stdout], [], [], wait)[0]:
                raise TimeoutError("LLDB response deadline reached")
            chunk = os.read(self.proc.stdout.fileno(), 8192)
            require(chunk)
            data.extend(chunk)
            require(len(data) <= 128 * 1024)
        self.size += len(data)
        text = data.decode()
        require(not re.search(r"^error:", text, re.M))
        return text

    def stop(self, log, path, manifest, names, first):
        frames = set(re.findall(r"frame #0: (\w+) at " + re.escape(str(path)) + r":(\d+)$", log, re.M))
        (symbol, number), = frames
        line = int(number)
        if first:
            require(line == manifest["line"])
        else:
            require(line != manifest["line"])
        fn, = [f for f in manifest["declarations"] if f["file"] == manifest["test"]
               and f["c"] == symbol and f["line"] <= line <= f["end"]]
        variables = readable(fn, names, line, partial=True)
        if variables:
            log += self.ask(["frame variable " + " ".join(variables)])
        return observe(log, path, fn, line, variables, r"breakpoint 1\.1" if first else r"step over")

    def session(self, app, entry, manifest, names, decide):
        path = app / entry
        log = self.ask(["script lldb.debugger.SetAsync(False)"] + launch(manifest["test"], manifest["line"]))
        pid, = re.findall(r"^Process (\d+) launched:", log, re.M)
        thread, stop = self.stop(log, path, manifest, names, True)
        stops = [stop]
        step = decide(dict(line=stop["line"], values=stop["values"].copy()))
        require(type(step) is bool)
        end = self.ask(["next" if step else "continue"])
        if step and "stop reason" in end:
            other, after = self.stop(end, path, manifest, names, False)
            require(thread == other)
            stops.append(after)
            end = self.ask(["continue"])
        require("stop reason" not in end)
        code, = re.findall(rf"^Process {pid} exited with status = (\d+) ", end, re.M)
        self.send(["quit"])
        rest, _ = self.proc.communicate(timeout=5)
        require(self.proc.returncode == 0)
        return dict(stops=stops, exit_code=int(code), commands=self.count, bytes=self.size + len(rest))


def run(bit: Path, app: Path, env: dict, entry: str, line: int, watch: str, decide, *, channel=Channel) -> dict:
    """Only trusted invoice fixtures. No expression or variable name from a prompt is executed."""
    require(type(watch) is str and len(watch) <= 256 and
            re.fullmatch(r"[a-zA-Z_]\w*(?:,[a-zA-Z_]\w*){0,15}", watch, re.ASCII))

    def session(app, env, directory, manifest, entry, line, names):
        require(any(f["file"] == entry and f["line"] <= line <= f["end"] for f in manifest["declarations"]))
        args = ["/usr/bin/xcrun", "lldb", "-x", "--no-use-colors", directory / "test-program"]
        with subprocess.Popen(args, cwd=app, env=dict(env, LC_ALL="C"), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            try:
                return channel(proc).session(app, entry, manifest, names, decide)
            finally:
                if proc.poll() is None:
                    # The model may stop responding with the inferior still paused.
                    try:
                        proc.communicate(b"process kill\nquit\n", timeout=5)
                    except (subprocess.TimeoutExpired, ValueError, OSError):
                        proc.kill()
                        proc.wait()

    try:
        return handoff(bit, app, env, entry, line, watch, session)
    except (TimeoutError, subprocess.TimeoutExpired):
        raise
    except (KeyError, OSError, subprocess.SubprocessError):
        raise ValueError("LLDB session unavailable") from None

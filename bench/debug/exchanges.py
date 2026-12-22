"""Count actual request/reply pairs at the LLDB pipe on the fixed control.

The same transport and first-stop decision are used in the blind step arm.
Only fixed controls use this instrumented channel. Logs never leave memory.
"""
import subprocess
import os

from cases import ENTRY, SOURCES
from interactive import Channel
from manual import handoff, require
from oracle import PROBES
from trial import workspace


class Meter(Channel):
    def __init__(self, proc):
        super().__init__(proc)
        self.pairs = 0
        self.sent = 0

    def send(self, commands):
        start = self.size
        super().send(commands)
        self.sent += self.size - start
        self.pairs += 1


def collect(bit, key, cache):
    line, watch = PROBES[key]

    def session(app, env, directory, manifest, entry, line, names):
        args = ["/usr/bin/xcrun", "lldb", "-x", "--no-use-colors", directory / "test-program"]
        with subprocess.Popen(args, cwd=app, env=dict(env, LC_ALL="C"), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            meter = Meter(proc)
            try:
                result = meter.session(app, entry, manifest, names, lambda _: True)
                result.update(pairs=meter.pairs, received=result["bytes"] - meter.sent)
                return result
            finally:
                if proc.poll() is None:
                    try:
                        proc.communicate(b"process kill\nquit\n", timeout=5)
                    except (subprocess.TimeoutExpired, ValueError, OSError):
                        proc.kill()
                        proc.wait()

    with workspace(bit, cache) as (app, env):
        (app / ENTRY).write_text(SOURCES[key], encoding="utf-8")
        result = handoff(bit, app, env, ENTRY, line, watch, session)
        require(result["received"] > 0)
        return dict(case=key, cache=cache, arm="interactive", result=result)

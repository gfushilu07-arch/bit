"""Count actual request/reply pairs at the LLDB pipe on the fixed control.

The same transport and first-stop decision are used in the blind step arm.
Only fixed controls use this instrumented channel. Logs never leave memory.
"""
from cases import ENTRY, SOURCES
from interactive import Channel, run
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

    def session(self, *args):
        result = super().session(*args)
        result.update(pairs=self.pairs, received=result["bytes"] - self.sent)
        return result


def collect(bit, key, cache):
    with workspace(bit, cache) as (app, env):
        (app / ENTRY).write_text(SOURCES[key], encoding="utf-8")
        result = run(bit, app, env, ENTRY, *PROBES[key], lambda _: True, channel=Meter)
        return dict(case=key, cache=cache, arm="interactive", result=result)

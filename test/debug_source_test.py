"""A location alone cannot establish why or when a debugger stopped."""
from pathlib import Path
from subprocess import CompletedProcess
import unittest
from unittest.mock import patch

import debug_source as ds

FUNCTIONS = {"main": dict(file="/tmp/main.goose", c="main_g", locals=[{"name": "answer", "c": "answer_g"}])}
LLDB = """* thread #1, stop reason = breakpoint 1.1
   frame #0: main_g at /tmp/main.goose:3
(lldb) next
* thread #1, stop reason = step over
   frame #0: main_g at /tmp/main.goose:4
(gs_i64) answer_g = 42
(lldb) continue
42
Process 42 exited with status = 0 (0x00000000)
"""
GDB = """Breakpoint 1, main_g (gs_sp=0) at /tmp/main.goose:3
#0  main_g (gs_sp=0) at /tmp/main.goose:3
SUNBIT-NEXT
4       print(answer);
#0  main_g (gs_sp=0) at /tmp/main.goose:4
answer_g = 42
42
[Inferior 1 (process 42) exited normally]
"""


def probe(platform, log, code=0, err=""):
    result = CompletedProcess([], code, log.encode(), err.encode())
    with patch.object(ds.sys, "platform", platform), patch.object(ds, "run", return_value=result):
        ds.step("tool", {}, Path("/tmp/source"), FUNCTIONS, "main", 3, 42)


class Stops(unittest.TestCase):
    def test_stop_reason(self):
        for platform, log in (("darwin", LLDB), ("linux", GDB)):
            probe(platform, log)
        for platform, log in (
            ("darwin", LLDB.replace("step over", "signal SIGUSR1")),
            ("darwin", LLDB.replace("step over", "breakpoint 1.1")),
            ("linux", GDB.replace("4       ", "Program received signal SIGUSR1.\n4       ")),
            ("linux", GDB.replace("4       ", "Thread 1 hit Breakpoint 1, main_g\n4       ")),
            ("linux", GDB.replace("SUNBIT-NEXT\n", "").replace("answer_g", "SUNBIT-NEXT\nanswer_g")),
            ("linux", GDB.replace("#0  main_g", "#0  other_g (main_g=1)")),
        ):
            with self.subTest(log=log), self.assertRaises(AssertionError):
                probe(platform, log)

    def test_permission_before_first_hit_only(self):
        denied = "warning: ptrace: Operation not permitted"
        with self.assertRaises(PermissionError):
            probe("linux", "", 1, denied)
        for log, err in [(GDB, denied), (denied, ""), ("", "unexpected exit")]:
            with self.assertRaises(RuntimeError):
                probe("linux", log, 1, err)


if __name__ == "__main__":
    unittest.main()

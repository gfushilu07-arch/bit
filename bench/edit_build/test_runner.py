"""Local fixtures for the edit/build measurement driver. No bit required."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if __package__:
    from .runner import run
else:
    from runner import run


SERVICE = """
import socket, sys, time
with socket.socket() as server:
    server.bind(('127.0.0.1', 0))
    server.listen()
    print('marker', flush=True)
    time.sleep(0.04)
    print('READY', server.getsockname()[1], flush=True)
    with server.accept()[0] as conn:
        data = conn.makefile('rb').read(17)
        if data != bytes(range(16)):
            sys.exit(2)
        conn.sendall(b'\\x00\\x00')
        conn.sendall(b'\\x00\\x10')
print('STOP 1 0')
"""


class RunnerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.cwd = Path(directory.name)

    def child(self, source, **kwargs):
        return run([sys.executable, "-c", source], self.cwd, os.environ, **kwargs)

    def test_partial_and_nonzero(self):
        result = self.child("import sys; print('partial',end=''); print('error',file=sys.stderr); sys.exit(3)")
        self.assertEqual((result["code"], result["stdout"], result["stderr"]), (3, "partial", "error\n"))
        self.assertIsNone(result["first_ns"])
        self.assertGreater(result["wall_ns"], 0)
        self.assertGreater(result["peak_bytes"], 0)

    def test_first_complete_line(self):
        result = self.child("""
import sys, time
print('partial', end='', flush=True)
time.sleep(0.04)
print(' line', flush=True)
sys.stderr.write('x' * 200000)
time.sleep(0.04)
print('later')
""")
        self.assertEqual(result["code"], 0)
        self.assertEqual(result["stdout"], "partial line\nlater\n")
        self.assertEqual(result["stderr"], "x" * 200000)
        self.assertGreaterEqual(result["first_ns"], 40_000_000)
        self.assertGreaterEqual(result["wall_ns"] - result["first_ns"], 40_000_000)

    def test_service(self):
        result = self.child(SERVICE, service=True)
        self.assertEqual(result["code"], 0, result)
        self.assertGreaterEqual(result["first_ns"], 40_000_000)
        self.assertLessEqual(result["first_ns"], result["wall_ns"])
        self.assertRegex(result["stdout"], r"^marker\nREADY [1-9][0-9]*\nSTOP 1 0\n$")
        self.assertEqual(result["stderr"], "")

    def test_bad_reply(self):
        for value in ("", "0001", "001000"):
            with self.subTest(value=value), self.assertRaisesRegex(RuntimeError, "bad countd reply"):
                program = SERVICE.replace(r"b'\x00\x10'", f"bytes.fromhex('{value}')")
                self.child(program, service=True)

    def test_wait_for_reply_eof(self):
        program = SERVICE.replace("conn.sendall(b'\\x00\\x10')",
                                  "conn.sendall(b'\\x00\\x10'); time.sleep(30)")
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            self.child(program, service=True, timeout=1)
        self.assertIn(b"READY ", raised.exception.stdout)

    def test_invalid_readiness(self):
        for line in ("READY 0", "READY 99999", "READY 01", "READY 1 more", "wrong"):
            with self.subTest(line=line), self.assertRaisesRegex(RuntimeError, "countd"):
                self.child(f"print({line!r})", service=True)
        failure = self.child("import sys; sys.exit(7)", service=True)
        self.assertEqual(failure["code"], 7)
        self.assertIsNone(failure["first_ns"])

    def test_exiting_process_group(self):
        with patch("os.killpg", side_effect=PermissionError), self.assertRaisesRegex(RuntimeError, "countd"):
            self.child("print('READY 0')", service=True)

    def test_output_limit(self):
        with self.assertRaisesRegex(RuntimeError, "output exceeded"):
            self.child("while True: print('x' * 65536)")

    def test_timeout_with_closed_pipes(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            self.child("import os,time; os.close(1); os.close(2); time.sleep(30)", timeout=0.3)

    def test_descendant_keeps_pipes_open(self):
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            self.child("""
import fcntl, subprocess, sys
guard = open('guard', 'w')
fcntl.flock(guard, fcntl.LOCK_EX)
subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], pass_fds=(guard.fileno(),))
print('spawned',flush=True)
""", timeout=1)
        self.assertEqual(raised.exception.stdout, b"spawned\n")
        # Only the grandchild retained this lock after the parent exited.
        deadline = time.monotonic() + 2
        with (self.cwd / "guard").open("r+") as guard:
            while True:
                try:
                    fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() > deadline:
                        self.fail("descendant still holds the file lock")
                    time.sleep(0.01)


if __name__ == "__main__":
    unittest.main()

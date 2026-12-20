"""Fast POSIX regressions for the workpool benchmark driver."""
import io
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import messages


class DriverTests(unittest.TestCase):
    def test_interrupted_wait_reaps_child(self):
        child = subprocess.Popen([sys.executable, "-I", "-c", "import time; time.sleep(30)"])
        try:
            with patch.object(messages.time, "sleep", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    messages.wait_for_stats(child)
            self.assertIsNotNone(child.returncode)
            with self.assertRaises(ChildProcessError):
                os.waitpid(child.pid, os.WNOHANG)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()

    def test_bad_samples(self):
        for samples in ("[0]*4000", "[1.0]*4000", "[True]*4000", "[-1]+[1]*3999"):
            code = f"import json; print('4 66 180 5000'); print(json.dumps({samples}))"
            with self.subTest(samples=samples), self.assertRaises(AssertionError):
                messages.measure([sys.executable, "-I", "-c", code], os.environ, "owned", "A李")

    def test_layouts(self):
        sizes = {(mode, name): (40 + (len(name.encode()) if mode == "owned" else 0), 20)
                 for mode in messages.MODES for name in messages.NAMES}
        messages.check_layouts(sizes)
        for mode in messages.MODES:
            key = mode, messages.NAMES[-1]
            request, reply = sizes[key]
            for bad in ((request + 1, reply), (request, reply + 1)):
                with self.subTest(mode=mode, size=bad), self.assertRaises(AssertionError):
                    messages.check_layouts({**sizes, key: bad})

    def test_no_results_before_lock_checks(self):
        def measure(cmd, env, mode, name):
            root = Path(cmd[0]).parent
            if name == messages.NAMES[-1]:
                lock = root / "url/bit.lock"
                if change == "delete":
                    lock.unlink(missing_ok=True)
                elif change == "edit":
                    lock.write_bytes(b"changed")
                elif change == "add":
                    (root / "userd/tests/bit.lock").touch()
                else:
                    home = Path(env["SUNBIT_HOME"])
                    home.mkdir(exist_ok=True)
                    (home / "bit.lock").touch()
            return dict(request=40 + (len(name.encode()) if mode == "owned" else 0), reply=20)

        for change in ("add", "delete", "edit", "cache"):
            with self.subTest(change=change), patch.object(subprocess, "run"), \
                    patch.object(messages, "measure", measure), \
                    patch.object(sys, "argv", ["messages.py", "--exe", sys.executable]), \
                    patch.object(sys, "stdout", io.StringIO()) as output:
                if change == "cache":
                    messages.main()
                    self.assertEqual(len(output.getvalue().splitlines()), 6)
                else:
                    with self.assertRaisesRegex(AssertionError, "dependency lock"):
                        messages.main()
                    self.assertEqual(output.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

"""Check that first-project measurements require complete lines on stdout."""
import os
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from first_project import timed


class FirstOutput(unittest.TestCase):
    def measure(self, code):
        return timed(Path.cwd(), os.environ, [b"42"], sys.executable, "-I", "-c", "import sys; " + code)

    def test_lines(self):
        for ending in (b"\n", b"\r\n"):
            self.assertGreater(self.measure(f"sys.stdout.buffer.write(b'42' + {ending!r})"), 0)

    def test_invalid_output(self):
        for code in ("print(42, file=sys.stderr)", "print(42); print('warning', file=sys.stderr)",
                     "print(42, end='')", "print(42); print()",
                     "print(42); sys.exit(1)", "sys.stdout.buffer.write(b'42\\r\\r\\n')"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                self.measure(code)


if __name__ == "__main__":
    unittest.main()

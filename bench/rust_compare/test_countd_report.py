"""Exercise the replay checks against archived runs, without starting a compiler."""
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countd_report import render, validate


class Replay(unittest.TestCase):
    samples = Path(__file__).resolve().parent / "countd-179"

    def test_reports(self):
        for stem in ("linux-64", "linux-512", "mac-256", "wsl-256"):
            with self.subTest(stem=stem):
                data = json.loads((self.samples / (stem + ".json")).read_text())
                self.assertIn("| after |", render(data))

    def test_inconsistent_samples(self):
        original = (self.samples / "linux-64.json").read_text()
        for index, group, field, value in [
            (1, "cold", "runtime_bundled", False),
            (1, "cold", "pair", 1),
            (0, "delivery", "binary_sha256", "0" * 64),
            (2, "tcp", "code", 2),
            (0, "tcp", "request_ns", [0] * 64),
            (0, "tcp", "p95_ns", 1),
        ]:
            with self.subTest(group=group, field=field):
                data = json.loads(original)
                data["rows"][index][group][field] = value
                with self.assertRaises(ValueError):
                    validate(data)
        data = json.loads(original)
        data["summary"]["after"]["cold_ms"] = 0
        with self.assertRaisesRegex(ValueError, "summary"):
            validate(data)


if __name__ == "__main__":
    unittest.main()

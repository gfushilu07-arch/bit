"""Offline replay checks for the published measurements."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import unittest

from report import render

RESULTS = Path(__file__).with_name("results")


class ReportTests(unittest.TestCase):
    def test_summary(self):
        self.assertEqual(render(RESULTS), (RESULTS / "summary.md").read_text(encoding="utf-8"))

    def test_reject_inconsistent_results(self):
        for name, keys, bad in [
            ("sizes", ("targets", "linux-x64", "full", "sha256"), "0" * 64),
            ("sizes", ("targets", "macos-x64", "minimal", "installed"), 1),
            ("windows-x64", ("target",), "macos-arm64"),
            ("macos-arm64", ("sha256",), "1" * 64),
            ("linux-x64", ("trials",), []),
            ("macos-x64", ("trials", 1, "full", "cache_bytes"), -1),
            ("macos-x64", ("trials", 0, "minimal", "project_bytes"), False),
        ]:
            with self.subTest(name=name, keys=keys), TemporaryDirectory() as work:
                directory = shutil.copytree(RESULTS, Path(work) / "results")
                path = directory / f"{name}.json"
                root = node = json.loads(path.read_text(encoding="utf-8"))
                for key in keys[:-1]:
                    node = node[key]
                node[keys[-1]] = bad
                path.write_text(json.dumps(root), encoding="utf-8")
                with self.assertRaises(ValueError):
                    render(directory)


if __name__ == "__main__":
    unittest.main()

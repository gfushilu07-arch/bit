"""Check the comparison driver without a compiler or network."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from report import expected, quantile, validate
import measure
from runner import timed


class Comparison(unittest.TestCase):
    def test_percentile_has_nearest_rank(self):
        self.assertEqual(quantile(list(range(20, 0, -1))), 19)
        self.assertEqual(quantile([9, 3, 1]), 9)

    def test_first_result_on_short_lived_process(self):
        command = [sys.executable, "-c", "import sys;sys.stdout.buffer.write(b'2\\n')"]
        for _ in range(4):
            row, out, err, first = timed(command, Path.cwd(), os.environ)
            self.assertEqual((out, err), (b"2\n", b""))
            self.assertGreater(first, 0)
            self.assertGreater(row["wall_ns"], 0)

    def test_unique_samples(self):
        keys = list(expected(3))
        self.assertEqual(len(set(keys)), len(keys))
        self.assertEqual(len(keys), 6 + 29 * 3)

    def test_diagnostic_requires_failed_command_and_matching_error(self):
        for code, text in [(0, "error missing"), (1, "missing"), (1, "error other")]:
            with self.subTest(code=code, text=text), self.assertRaises(ValueError):
                timed([sys.executable, "-c", f"import sys;print({text!r},file=sys.stderr);sys.exit({code})"],
                      Path.cwd(), os.environ, diagnostic=b"missing")
        row, _, _, first = timed([sys.executable, "-c", "import sys;sys.exit('error: missing')"],
                                  Path.cwd(), os.environ, diagnostic=b"missing")
        self.assertEqual(row["code"], 1)
        self.assertGreater(first, 0)

    def test_edit_rewrites_only_one_file_and_restores_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            measure.prepare(root)
            for tool in measure.TOOLS:
                project = measure.Project(tool, "logq", root, Path("bit"), "dev")
                for case in ("leaf", "dependency"):
                    with self.subTest(tool=tool, case=case):
                        original = {p: measure.digest(p) for p in project.cwd.rglob("*") if p.is_file()}
                        path = project.edit(case, 0, 30009)
                        self.assertIn("30009", path.read_text(encoding="utf-8"))
                        self.assertEqual([p for p in original if original[p] != measure.digest(p)], [path])
                        project.edit(case, 0, None)
                        self.assertEqual(measure.digest(path), original[path])

    def test_reject_changed_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            measure.prepare(root)
            for tool in measure.TOOLS:
                project = measure.Project(tool, "logq", root, Path("bit"), "dev")
                project.lock.write_text("changed")
                with self.assertRaisesRegex(ValueError, "lock changed"):
                    project.record({}, "cold", 0, "build")

    def test_no_data_no_report(self):
        with self.assertRaises(ValueError):
            validate({"format": 1, "rounds": 1, "inputs": {}})


if __name__ == "__main__":
    unittest.main()

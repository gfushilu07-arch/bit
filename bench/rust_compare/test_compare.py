"""Check the comparison driver without a compiler or network."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from report import expected, quantile, render, validate
import measure
from runner import timed


class Comparison(unittest.TestCase):
    reports = Path(__file__).resolve().parent / "49df6ca"

    def test_replay_historical_reports(self):
        for target in ("linux-x64", "windows-x64", "macos-arm64", "macos-x64"):
            with self.subTest(target=target):
                raw = json.loads((self.reports / (target + ".json")).read_bytes())
                self.assertEqual(render(raw) + "\n", (self.reports / (target + ".md")).read_text(encoding="utf-8"))

    def test_reject_inconsistent_replay(self):
        for case, changes, error in [
            ("unchanged", {"fresh_artifacts": 0}, "cache counts"),
            ("unchanged", {"binary_sha256": "f" * 64}, "cached binary changed"),
            ("diagnostic", {"line": 80000}, "diagnostic line"),
        ]:
            with self.subTest(changes=changes):
                data = json.loads((self.reports / "linux-x64.json").read_bytes())
                row = next(r for r in data["rows"] if r["tool"] == "rust" and r["case"] == case and r["pair"] == 1)
                row.update(changes)
                with self.assertRaisesRegex(ValueError, error):
                    validate(data)

    def test_bundled_runtime_is_distinct_from_a_warm_object(self):
        data = json.loads((self.reports / "linux-x64.json").read_bytes())
        cold, warm = (next(r for r in data["rows"] if r["tool"] == "bit" and r["case"] == case)
                      for case in ("cold", "unchanged"))
        cold["runtime_bundled"] = True
        self.assertIn("cold (bit SDK 预编运行时)", render(data))
        cold["runtime_fresh"] = True
        with self.assertRaisesRegex(ValueError, "runtime rebuild"):
            validate(data)
        cold["runtime_fresh"] = False
        warm["runtime_bundled"] = True
        with self.assertRaisesRegex(ValueError, "bundled runtime"):
            validate(data)

    def test_each_delivered_binary_starts_once_before_sampling(self):
        events = []
        class FakeProject:
            def __init__(self, name, app, work, bit, profile):
                self.cache = work
                self.key = (name, app, profile)

            def build(self, case, pair):
                events.append((self.key, case))
                return case

            def deploy(self):
                return Path("binary"), {"tool": self.key[0]}

            def run(self, native, case, pair):
                events.append((self.key, case))
                return case

        data = dict(rows=[], artifacts=[], checks={}, files=measure.sources())
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
            measure, Project=FakeProject, metadata=lambda *_: data, prepare=lambda *_: None,
            logq_contract=lambda *_: 22, countd_contract=lambda *_: None, measure_edits=lambda *_: None
        ):
            measure.compare(Path("bit"), Path(tmp), 1)
        for key in ((t, a, p) for t in measure.TOOLS for a in measure.APPS for p in measure.PROFILES):
            self.assertEqual([case for k, case in events if k == key],
                             ["cold", "startup", "unchanged", "startup", "throughput"])
        self.assertEqual(data["rows"].count("startup"), len(data["artifacts"]))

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

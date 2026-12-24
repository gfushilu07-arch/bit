"""Check the countd A/B harness without networking or native toolchains."""
from collections import Counter
from itertools import permutations
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from countd_ab import VARIANTS, cold_project, order, runtime_source, summary


class CountdAB(unittest.TestCase):
    def test_balanced_order(self):
        self.assertEqual(set(order(i) for i in range(6)), set(permutations(VARIANTS)))
        for column in zip(*(order(i) for i in range(3))):
            self.assertEqual(Counter(column), Counter(VARIANTS))
        self.assertEqual(order(6), order(0))

    def test_isolated_cache_and_no_warm_restart_as_cold(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            bits = dict(before=Path("old"), after=Path("new"))
            with patch("countd_ab.Project.build", return_value={"binary_sha256": "one"}), \
                 patch("countd_ab.Project.deploy", return_value=(Path("countd"), {"binary_sha256": "one"})):
                projects = [cold_project(name, bits, root, 0)[0] for name in VARIANTS]
                self.assertEqual(len({p.cache for p in projects}), len(VARIANTS))
                self.assertEqual(projects[0].original, projects[1].original)
                for p in projects:
                    self.assertEqual(p.env["SUNBIT_HOME"], str(p.cache))
                    self.assertEqual(p.env["CARGO_TARGET_DIR"], str(p.cache))
                with self.assertRaises(FileExistsError):
                    cold_project("before", bits, root, 1)

    def test_distinguish_bundled_from_warm_runtime(self):
        cold = dict(tool="bit", executable_fresh=False, runtime_fresh=False)
        warm = dict(tool="bit", executable_fresh=False, runtime_fresh=True)
        self.assertEqual(runtime_source(cold, warm), "compiled")
        self.assertEqual(runtime_source(dict(cold, runtime_bundled=True), warm), "bundled")
        for wrong in (dict(cold, runtime_fresh=True), dict(cold, executable_fresh=True)):
            with self.assertRaises(ValueError):
                runtime_source(wrong, warm)
        with self.assertRaises(ValueError):
            runtime_source(cold, dict(warm, runtime_bundled=True))

    def test_rust_rebuild_cannot_count_as_cache_hit(self):
        cold = dict(tool="rust", executable_fresh=False, fresh_artifacts=0, binary_sha256="a")
        warm = dict(tool="rust", executable_fresh=True, fresh_artifacts=1, artifacts=1, binary_sha256="a")
        self.assertEqual(runtime_source(cold, warm), "rust")
        with self.assertRaises(ValueError):
            runtime_source(cold, dict(warm, binary_sha256="b"))

    def test_median_round_rate_and_pooled_nearest_rank(self):
        rows = [dict(variant=name, runtime="compiled", cold=dict(wall_ns=2_000_000),
                     unchanged=dict(wall_ns=1_000_000), delivery=dict(delivery_bytes=80),
                     tcp=dict(request_ns=delays))
                for i, delays in enumerate(([1_000_000] * 10, [2_000_000] * 9 + [12_000_000]))
                for name in order(i)]
        item = summary(rows, 2, 10)["before"]
        self.assertAlmostEqual(item["requests_per_second"], (1000 + 1000 / 3) / 2)
        self.assertEqual((item["p95_ms"], item["cold_ms"], item["unchanged_ms"]), (2, 2, 1))
        with self.assertRaisesRegex(ValueError, "missing"):
            summary(rows[:-1], 2, 10)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            summary(rows, 2, 11)
        rows[0]["runtime"] = "bundled"
        with self.assertRaisesRegex(ValueError, "mixed"):
            summary(rows, 2, 10)


if __name__ == "__main__":
    unittest.main()

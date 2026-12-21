"""Recompute the watch report and exercise the diagnostic boundaries."""
import json
from pathlib import Path
import statistics
import unittest
from unittest.mock import Mock

if __package__:
    from . import watch
else:
    import watch


class WatchTest(unittest.TestCase):
    def test_saved_pairs(self):
        directory = Path(__file__).with_name("watch")
        report = (directory / "README.md").read_text(encoding="utf-8")
        inputs = None
        for target in ("macos-arm64", "linux-x64", "windows-x64"):
            with self.subTest(target=target):
                result = json.loads((directory / (target + ".json")).read_text(encoding="utf-8"))
                self.assertEqual(result["commands"], watch.COMMANDS)
                self.assertEqual(result["columns"], ["first_error", "failed_check", "repaired_check"])
                inputs = inputs or result["input_sha256"]
                self.assertEqual(inputs, result["input_sha256"])
                self.assertEqual(set(inputs), {"main.goose", "input.goose", "query.goose", "bit.lock", "bit.project"})
                rows = result["samples_ns"]
                self.assertEqual(len(rows), 20)
                for row in [result["warmup_ns"], *rows]:
                    self.assertEqual(row.keys(), watch.COMMANDS.keys())
                    for first, failed, repaired in row.values():
                        self.assertTrue(0 < first <= failed and repaired > 0)
                self.assertEqual(watch.summary(rows), result["summary"])
                for mode in watch.COMMANDS:
                    cells = []
                    for column in zip(*(row[mode] for row in rows)):
                        median = statistics.median(column) / 1e6
                        p95 = sorted(column)[18] / 1e6
                        cells.append(f"{median:.2f} / {p95:.2f}")
                    self.assertIn(f"| {target} | {mode} | " + " | ".join(cells) + " |", report)
                stats = result["watch_stats"]
                mean = stats["scan_us"] / stats["scans"]
                cpu = 100 * stats["idle_cpu_us"] / stats["idle_us"]
                self.assertEqual(round(mean, 3), stats["mean_scan_us"])
                self.assertEqual(round(cpu, 4), stats["idle_cpu_pct"])
                self.assertIn(f"| {target} | {stats['scans']} | {mean:.3f} | {cpu:.4f}% |", report)

    def test_diagnostic_identity_and_completion(self):
        checking, failed, ok = b"bit dev: checking", b"bit dev: failed", b"bit dev: ok"
        error = b"main.goose:8:10: error: unknown function: edit_1"
        proc = Mock()
        proc.next_line.side_effect = enumerate((checking, error, failed), 1)
        self.assertEqual(watch.observe(proc, True, 0, b"edit_1"), (2, 3))
        for lines in ((checking, error, ok), (checking, failed), (checking, error, error, failed),
                      (checking, error + b"0", failed), (checking, None), (failed,)):
            with self.subTest(lines=lines), self.assertRaises(RuntimeError):
                proc.next_line.side_effect = enumerate(lines, 1)
                watch.observe(proc, True, 0, b"edit_1")

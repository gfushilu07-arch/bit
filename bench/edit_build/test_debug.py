"""Recompute the native debug table from all four modes of each edit."""
import json
from pathlib import Path
from statistics import median
import unittest

ROOT = Path(__file__).parent / "debug"
MODES = ["default", "dev-fast", "debug", "source"]
TARGETS = {"macos-arm64": ("Darwin", "arm64", "dSYM"), "linux-x64": ("Linux", "x86_64", "embedded .debug_*"),
           "windows-x64": ("Windows", "AMD64", "PDB")}


def span(values):
    lo, hi = min(values), max(values)
    return f"{lo:,}–{hi:,}" if hi != lo else f"{lo:,}"


class DebugBuildTest(unittest.TestCase):
    def test_recorded_samples(self):
        table = []
        for target, identity in TARGETS.items():
            data = json.loads((ROOT / (target + ".json")).read_bytes())
            self.assertEqual((data["platform"], data["arch"], data["symbols"]), identity)
            self.assertRegex(data["compiler"], r"^[0-9a-f]{64}$")
            rows = data["samples"]
            self.assertEqual([(r["round"], r["mode"]) for r in rows],
                             [(i, MODES[(i + n) % 4]) for i in range(8) for n in range(4)])
            for r in rows:
                for key in ("ns", "exe_bytes", "symbol_bytes"):
                    self.assertIs(type(r[key]), int)
                    self.assertGreaterEqual(r[key], 0 if key == "symbol_bytes" else 1)
                self.assertEqual(r["symbol_bytes"] > 0, r["mode"] in ("source", "debug"))
                if target == "linux-x64":
                    self.assertLess(r["symbol_bytes"], r["exe_bytes"])
            for mode in MODES:
                sample = [r for r in rows if r["mode"] == mode]
                ms = [r["ns"] / 1e6 for r in sample]
                sizes = [span([r[key] for r in sample]) for key in ("exe_bytes", "symbol_bytes")]
                table.append(f"| {target} | {mode} | {median(ms):.2f} | {min(ms):.2f}–{max(ms):.2f} | "
                             f"{sizes[0]} | {sizes[1]} |")
        self.assertIn("\n".join(table), (ROOT / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

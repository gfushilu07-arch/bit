"""Recompute the native debug table from all four modes of each edit."""
from pathlib import Path
import re
from statistics import median
import unittest

if __package__:
    from . import measure
else:
    import measure

ROOT = Path(__file__).parent / "debug"
MODES = ["default", "dev-fast", "debug", "source"]
TARGETS = {"macos-arm64": ("Darwin", "arm64", "dSYM"), "linux-x64": ("Linux", "x86_64", "embedded .debug_*"),
           "windows-x64": ("Windows", "AMD64", "PDB")}


def span(values):
    lo, hi = min(values), max(values)
    return f"{lo:,}–{hi:,}" if hi != lo else f"{lo:,}"


class DebugBuildTest(unittest.TestCase):
    def test_recorded_samples(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        table = []
        for target, identity in TARGETS.items():
            data = measure.load(ROOT / (target + ".json"))
            self.assertEqual((data["platform"], data["arch"], data["symbols"]), identity)
            self.assertTrue(measure.digest(data["compiler"]))
            # The Windows link label omits the MSVC toolset suffix.
            cc = data["cc"].split(" (toolset ", 1)[0]
            self.assertRegex(cc, r"\A\S+ [0-9.]+\Z")
            self.assertIn(f" {cc}]({target}.json)".lower(), readme.lower())
            rows = data["samples"]
            self.assertEqual([(r["round"], r["mode"]) for r in rows],
                             [(i, MODES[(i + n) % 4]) for i in range(8) for n in range(4)])
            for r in rows:
                self.assertIs(type(r["round"]), int)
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
        recorded = [line for line in readme.splitlines() if re.match(r"^\| (macos|linux|windows)-", line)]
        self.assertEqual(recorded, table)


if __name__ == "__main__":
    unittest.main()

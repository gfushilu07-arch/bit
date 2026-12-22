"""The LLDB comparison runs a trusted fixture once, independently of a model."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from manual import run
import interactive
from cases import ENTRY, SOURCES
from oracle import EXPECTED, PROBES
from scoring import control
from trial import collect_snapshot

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(sys.platform == "darwin", "requires Apple LLDB")
class ManualTest(unittest.TestCase):
    def test_snapshot_identity(self):
        row = collect_snapshot(ROOT / "build/bit", "a", "cold")
        self.assertTrue(control(row)["correct"])
        result = row["result"]
        for field, bad in (("adapter", "gdb-mi2"), ("function", "other"), ("type", "u64")):
            report = json.loads(result["stdout"])
            if field == "adapter":
                report[field] = bad
            else:
                for stop in report["stops"]:
                    if field == "function":
                        stop["frames"][0][field] = bad
                    else:
                        for item in stop["variables"]:
                            if field in item:
                                item[field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError):
                control(dict(row, result=dict(result, stdout=json.dumps(report) + "\n")))

    def test_interactive(self):
        bit = ROOT / "build/bit"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
            env["SUNBIT_HOME"] = str(root / "home")
            subprocess.run([bit, "init", "demo"], env=env, cwd=root, check=True)
            app = root / "demo"
            (app / "tests").mkdir()
            (app / ENTRY).write_text(SOURCES["a"].replace("assert(amount", 'assert(append_file("runs", "x")); assert(amount'))
            calls = []

            def step(stop):
                self.assertEqual((app / "runs").exists(), False)
                calls.append(stop)
                return True

            probe = (bit, app, env, ENTRY)
            result = interactive.run(*probe, *PROBES["a"], step)
            self.assertEqual(calls, [result["stops"][0]])
            self.assertEqual(result["stops"], [dict(line=i, values=v) for i, v in enumerate(EXPECTED["a"], 5)])
            self.assertEqual(result["exit_code"], 1)
            self.assertEqual((app / "runs").read_text(), "x")
            def timeout(_):
                raise subprocess.TimeoutExpired("model", 1)

            with self.assertRaises(subprocess.TimeoutExpired):
                interactive.run(*probe, *PROBES["a"], timeout)
            self.assertEqual((app / "runs").read_text(), "x")
            (app / ENTRY).write_text(SOURCES["b"])
            # The compiler marks a call initializer as non-straight, so
            # amount has no portable read proof even after its call returns.
            for line, watch, values in ((4, "units,missing", {}), (6, "total", {"total": "48"}),
                                        (9, "amount", {}), (10, "amount", {})):
                with self.subTest(line=line):
                    result = interactive.run(*probe, line, watch, lambda _: False)
                    self.assertEqual(result["stops"], [dict(line=line, values=values)])
                    self.assertEqual(result["exit_code"], 1)
            for line, watch in ((1, "units"), (1000, "total"), (4, "qty;quit")):
                with self.assertRaises(ValueError):
                    interactive.run(*probe, line, watch, step)
            (app / ENTRY).write_text(SOURCES["d"])
            result = interactive.run(*probe, 10, "amount", lambda _: True)
            self.assertEqual(result["stops"], [dict(line=n, values={}) for n in (10, 11)])
            self.assertEqual(result["exit_code"], 0)
            (app / ENTRY).write_text(SOURCES["c"])
            with self.assertRaises(ValueError):
                interactive.run(*probe, *PROBES["c"], step)
            self.assertFalse(list((root / "home").glob("build/prog/*/debug-*")))

    def test_step(self):
        bit = ROOT / "build/bit"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
            env["SUNBIT_HOME"] = str(root / "home")
            subprocess.run([bit, "init", "demo"], env=env, cwd=root, check=True)
            app = root / "demo"
            entry = "tests/area_test.goose"
            (app / "tests").mkdir()
            (app / entry).write_text("""import os;
fn area(w: i64, h: i64) -> i64 {
    let a = w * (h + 1);
    return a;
}
fn main() {
    assert(append_file("runs", "x"));
    let answer = area(6, 7);
    assert(answer == 42);
}
""")
            result = run(bit, app, env, entry, 3, "w,h,a")
            self.assertEqual(result["stops"], [
                dict(line=3, values=dict(w="6", h="7")),
                dict(line=4, values=dict(w="6", h="7", a="48"))])
            self.assertEqual(result["exit_code"], 1)
            self.assertGreaterEqual(result["commands"], 7)
            self.assertGreater(result["bytes"], 0)
            self.assertGreater(result["elapsed_ms"], 0)
            self.assertEqual((app / "runs").read_text(), "x")
            # An error after handoff must release the private build without a second run.
            with patch("manual.inspect", side_effect=ValueError("private")), self.assertRaises(RuntimeError):
                run(bit, app, env, entry, 3, "w,h,a")
            self.assertEqual((app / "runs").read_text(), "x")
            for key in ("a", "b", "d", "e"):
                with self.subTest(key=key):
                    (app / ENTRY).write_text(SOURCES[key])
                    control = run(bit, app, env, ENTRY, *PROBES[key])
                    self.assertEqual(control["exit_code"], int(key in ("a", "b")))
                    self.assertEqual(control["stops"], [
                        dict(line=PROBES[key][0] + i, values=v) for i, v in enumerate(EXPECTED[key])])
            self.assertFalse(list((root / "home").glob("build/prog/*/debug-*")))


if __name__ == "__main__":
    unittest.main()

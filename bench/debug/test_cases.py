"""Exercise the fixed tool probes separately from model-selected requests."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from cases import ENTRY, SOURCES
from oracle import EXPECTED, FIXES, LINES, PROBES, held_out

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "test"))
from debug_validate import validate_report

BIT = ROOT / "build/bit"


class InvoiceCases(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(set(SOURCES), set("abcde"))
        with TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
            env.update(SUNBIT_HOME=str(Path(tmp) / "cache"), GIT_ALLOW_PROTOCOL="", DEBUGINFOD_URLS="")
            app = Path(tmp) / "demo"
            subprocess.run([BIT, "init", "demo"], cwd=tmp, env=env, timeout=20, check=True)
            file = app / ENTRY
            file.parent.mkdir()
            lock = app / "bit.lock"
            original = lock.read_bytes()

            def command(*args):
                p = subprocess.run([BIT, *args], cwd=app, env=env, stdin=subprocess.DEVNULL,
                                   capture_output=True, timeout=45)
                self.assertEqual(lock.read_bytes(), original)
                return p

            def ordinary(source, code, *, native=False):
                file.write_text(source, encoding="utf-8")
                mode = ["--native", "-g", "-O0"] if native else ["--jit"]
                p = command("test", *mode, "--locked", "--offline", "--json=2", ENTRY)
                self.assertEqual(p.returncode, code, p.stderr)
                item = dict(path=ENTRY, status="failed" if code else "passed", exit_code=code)
                self.assertEqual(json.loads(p.stdout), dict(format=2, mode="run", failed=code,
                                                           passed=1 - code, tests=[item]))
                return p.stderr

            for key, source in SOURCES.items():
                with self.subTest(key=key):
                    diagnostic = ordinary(source, int(key != "e"))
                    if key == "c":
                        self.assertIn(f"invoice_test.goose:{LINES[key]}: error:".encode(), diagnostic)
                    elif key != "e":
                        self.assertIn(b"runtime error: assert failed", diagnostic)
                        self.assertIn(b"invoice_test.goose:10)", diagnostic)
                    else:
                        self.assertFalse(diagnostic)

                    line, names = PROBES[key]
                    p = command("debug", "--json=1", "--test", ENTRY, "--break", f"{ENTRY}:{line}",
                                "--watch", names, "--next", "1", "--timeout-ms", "30000")
                    self.assertFalse(p.stderr)
                    report = validate_report(p.stdout, p.returncode)
                    if key == "c":
                        self.assertEqual(report["outcome"], "build_failed", report)
                        self.assertEqual(report["program"], {"state": "not_started"})
                    else:
                        self.assertEqual(report["outcome"], "observed", report)
                        self.assertEqual(report["program"], dict(state="exited", exit_code=int(key in "ab")))
                        self.assertEqual(len(report["stops"]), 2)
                        for index, (stop, expected) in enumerate(zip(report["stops"], EXPECTED[key], strict=True)):
                            self.assertEqual(stop["frames"][0]["line"], line + index)
                            actual = {v["name"]: v["value"] for v in stop["variables"] if v["state"] == "known"}
                            self.assertLessEqual(expected.items(), actual.items(), report)

                    lines = source.splitlines(keepends=True)
                    if LINES[key]:
                        i = LINES[key] - 1
                        prefix = lines[i].split(" = ")[0]
                        lines[i] = f"{prefix} = {FIXES[key]};\n"
                    fixed = "".join(lines)
                    ordinary(fixed, 0)
                    ordinary(held_out(fixed), 0)
                    if key == "d":
                        # Compensating after the conditional breaks the native branch.
                        wrong = source.replace("units * price", "(units - 1) * price")
                        ordinary(held_out(wrong), 0)
                        ordinary(wrong, 1, native=True)
                        ordinary(held_out(fixed), 0, native=True)
                    if key == "a":
                        wrong = fixed.replace("units * price", "units*price+(qty-6)*(qty-1)*(qty-3)*(qty-8)")
                        ordinary(held_out(wrong), 0)
                        ordinary(wrong.replace("invoice(6, 8)", "invoice(2, 8)").replace("== 40", "== 8"), 1)
                        lines[i] = "    let total = 40;\n"
                        constant = "".join(lines)
                        ordinary(constant, 0)
                        self.assertIn(b"runtime error: assert failed", ordinary(held_out(constant), 1))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, default=BIT)
    BIT = parser.parse_args().exe.resolve()
    unittest.main(argv=[__file__])

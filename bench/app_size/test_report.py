"""Replay all published targets and exercise measurement failure paths."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import measure
import probe
import report

RESULTS = Path(__file__).resolve().parent / "results"
TARGETS = ("macos-arm64", "macos-x64", "linux-x64", "windows-x64")


def load(target):
    return json.loads((RESULTS / (target + ".json")).read_bytes())


class Delivery(unittest.TestCase):
    def test_published_pairs(self):
        parts = []
        for target in TARGETS:
            data = load(target)
            self.assertEqual((data["target"], data["rounds"]), (target, 4))
            parts.append(report.render(data))
            rows = data["samples"]
            sizes = {}
            for row in rows:
                for variant, info in row["variants"].items():
                    key = (row["app"], row["mode"], variant)
                    self.assertEqual(sizes.setdefault(key, info["total"]), info["total"])
            for i in range(0, len(rows), 2):
                normal, small = sorted(rows[i:i+2], key=lambda r: r["mode"])
                self.assertEqual(normal["generated_c"], small["generated_c"])
                for name, old in normal["variants"].items():
                    new = small["variants"][name]
                    self.assertEqual(old["imports"], new["imports"])
                    self.assertGreater(old["total"], new["total"])
        self.assertEqual("\n\n".join(parts) + "\n", (RESULTS / "summary.md").read_text(encoding="utf-8"))

    def test_schedule_and_sources(self):
        for mutate in (lambda d: d["samples"].pop(),
                       lambda d: d["samples"].reverse(),
                       lambda d: d["samples"][2].update(pair=1),
                       lambda d: d["host"].update(version=""),
                       lambda d: d["fixtures"].update(countd="current"),
                       lambda d: d["samples"][1]["flags"][1].pop(),
                       lambda d: d["samples"][1].update(separate_symbols=4),
                       lambda d: d["samples"][0].update(build_ns=False)):
            data = load("linux-x64")
            mutate(data)
            with self.assertRaises(ValueError):
                report.render(data)

    def test_executable_measurements(self):
        for name, changes in (("original", dict(entry=0)), ("original", dict(total=1)),
                              ("original", dict(external={"libapp.so": 2500})),
                              ("original", dict(exports=-1)), ("stripped", dict(symbols=10000)),
                              ("stripped", dict(imports=["other.dylib"])),
                              ("stripped", dict(entry=1)), ("stripped", dict(exports=0))):
            data = load("macos-arm64")
            data["samples"][0]["variants"][name].update(changes)
            with self.assertRaises(ValueError):
                report.render(data)

    def test_inconsistent_artifacts(self):
        for mutate in (lambda v: v["stripped"].update(sha256=v["original"]["sha256"]),
                       lambda v: v["original"].update(bytes=1, total=1),
                       lambda v: v["original"].update(entry=v["original"]["bytes"]),
                       lambda v: [b.update(imports=["other.dylib"]) for b in v.values()],
                       lambda v: v["original"]["first"].update(run_ns=1)):
            data = load("macos-arm64")
            mutate(data["samples"][0]["variants"])
            with self.assertRaises(ValueError):
                report.render(data)
        for field in ("runtime_object", "generated_c"):
            data = load("linux-x64")
            data["samples"][1][field] *= 2
            with self.assertRaises(ValueError):
                report.render(data)

    def test_no_phantom_strip_or_debug_info(self):
        for change in (dict(debug=True), dict(symbols=1), dict(symbols=False)):
            data = load("windows-x64")
            data["samples"][0]["variants"]["original"].update(change)
            with self.assertRaises(ValueError):
                report.render(data)
        data = load("windows-x64")
        variants = data["samples"][0]["variants"]
        variants["stripped"] = variants["original"]
        with self.assertRaises(ValueError):
            report.render(data)

    def test_both_runs_checked(self):
        for key, value in (("start_ns", 0), ("run_ns", -1), ("output", ""), ("failure", "")):
            for phase in ("first", "repeat"):
                data = load("linux-x64")
                data["samples"][2]["variants"]["stripped"][phase][key] = value
                with self.assertRaises(ValueError):
                    report.render(data)

    def test_runtime_trace_with_preprocessor_probe(self):
        check = "cc -O2 -E -P -dD goose_runtime.c"
        marker = "using bundled runtime goose_runtime.o"
        compiler = "cc -O2 -c goose_runtime.c -o goose_runtime.o"
        link = "cc -O2 main.c goose_runtime.o -o app"
        plan = f"{compiler}\n{link}"
        fallback = f"{check}\n{plan}"
        bundled = f"{check}\n{marker}\n{link}"
        with patch.object(probe, "WINDOWS", False), patch.object(probe, "build_trace", return_value=plan) as run:
            for trace in (plan, fallback):
                self.assertEqual(probe.commands(probe.replay_trace(trace, [], ".", {})),
                                 [compiler.split(), link.split()])
            run.assert_not_called()
            with self.assertRaises(ValueError):
                probe.commands(bundled)
            replay = probe.replay_trace(bundled, ["bit", "build"], ".", {})
            self.assertEqual(probe.commands(replay), [compiler.split(), link.split()])
            run.assert_called_once_with(["bit", "build", "--dry-run"], ".", {})
            with self.assertRaisesRegex(ValueError, "link plan"):
                probe.replay_trace(bundled + " -s", [], ".", {})

    def test_runtime_origin_in_report(self):
        data = load("linux-x64")
        for row in data["samples"]:
            row["runtime_bundled"] = row["mode"] == "default"
        self.assertIn("default (SDK 预编运行时)", report.render(data))
        data["samples"][0]["runtime_bundled"] = False
        with self.assertRaisesRegex(ValueError, "runtime origin"):
            report.validate(data)

    def test_compiler_fallback_or_override(self):
        cf, ld = measure.flags(not measure.MAC, True)
        normal, _ = measure.flags(False, False)
        runtime = ["cc", *cf]
        link = ["cc", *cf, *ld]
        with patch.object(measure, "commands", return_value=(runtime, link)):
            self.assertEqual(measure.verify_flags("", "small"), [cf, cf + ld])
        for broken in (link[:-1], link + normal, ["cc", *normal], link + ["-Wl,-x"],
                       link + ["-s"], link + ["-Xlinker", "--strip-all"]):
            with patch.object(measure, "commands", return_value=(runtime, broken)):
                with self.assertRaises(ValueError):
                    measure.verify_flags("", "small")


if __name__ == "__main__":
    unittest.main()

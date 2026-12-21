"""Replay the three-mode edit sequence and check the predeclared adoption rule."""
import copy
from pathlib import Path
import unittest
from unittest.mock import patch

if __package__:
    from . import profiles, measure
else:
    import profiles
    import measure


class ProfilesTest(unittest.TestCase):
    folder = Path(__file__).parent / "dev-fast"

    def test_saved_reports(self):
        for target in measure.PREVIOUS:
            data = measure.load(self.folder / (target + ".json"))
            self.assertEqual(data["target"], target)
            self.assertEqual(data["rounds"], 24)
            self.assertIn("logq_runtime", data)
            text = profiles.render(data)
            self.assertEqual(text, (self.folder / (target + ".md")).read_text())
            self.assertEqual(sum(line.endswith("| pass |") and line.startswith(("| logq ", "| countd "))
                                 for line in text.splitlines()), 4)

    def test_order(self):
        for app in ("hello", "logq", "countd"):
            builds = [spec[4] for spec, launch in profiles.schedule(24)
                      if spec[:2] == (app, "leaf") and not launch]
            for i in range(3):
                for mode in profiles.MODES:
                    self.assertEqual(builds[i::3].count("build-" + mode), 8)

    def test_thresholds_and_tail(self):
        base = [{"wall_ns": 100}] * 20
        fast = [{"wall_ns": 85}] * 20
        self.assertEqual(profiles.verdict(base, fast), "pass")
        self.assertEqual(profiles.verdict(base, [{"wall_ns": 86}] * 20), "below 15%")
        self.assertEqual(profiles.verdict(base[:19], fast[:19]), "smoke")
        self.assertEqual(profiles.verdict(base, fast[:18] + [{"wall_ns": 101}] * 2), "review P95")
        self.assertEqual(profiles.times(fast[:19] + [{"wall_ns": 101}]), (85, 85))

    def test_profile_artifacts(self):
        for app, pair, mode in (("logq", 0, "default"), ("countd", 5, "O0"), ("hello", 1, "default")):
            with self.subTest(app=app, pair=pair):
                data = measure.load(self.folder / "linux-x64.json")
                rows = [r for r in data["rows"] if (r["app"], r["case"], r["pair"]) == (app, "leaf", pair)]
                ordinary = next(r["artifact"] for r in rows if r["op"] == "build-" + mode)
                # Replace the complete triple, so both launches match their build.
                for row in rows:
                    if row["op"].endswith("-dev-fast"):
                        row["artifact"] = ordinary
                if app == "hello":
                    profiles.validate(data)
                else:
                    with self.assertRaisesRegex(ValueError, "optimized executable"):
                        profiles.validate(data)

    def test_runtime_environment(self):
        data = measure.load(self.folder / "linux-x64.json")
        host = {k: data[k] for k in ("target", "os", "cpu_count", "python")}
        for key, value in (("os", "Linux-other-x86_64"), ("cpu_count", 2), ("python", "3.12.0")):
            with self.subTest(key=key), patch.object(profiles, "environment_info", return_value={**host, key: value}):
                with self.assertRaisesRegex(ValueError, "host environment"):
                    profiles.runtime(data, self.folder / "unused", self.folder)

    def test_reject_corruption(self):
        original = measure.load(self.folder / "linux-x64.json")

        def fast(data, case="leaf", launch=0):
            return next(r for r in data["rows"] if r["op"].endswith("-dev-fast") and
                        r["case"] == case and r["launch"] == launch)

        bad = {
            "wrong platform": lambda d: d.update(target="macos-arm64"),
            "wrong cpu": lambda d: d.update(os="Linux-6.1.0-aarch64-with-glibc2.35"),
            "lost mode": lambda d: d["rows"].pop(),
            "order": lambda d: d["rows"].reverse(),
            "wrong flags": lambda d: fast(d)["argv"].remove("--profile"),
            "optimized final C": lambda d: fast(d)["cc"][-1].update(opt="-O2"),
            "unoptimized runtime": lambda d: fast(d, "cold")["cc"][-2].update(opt="-O0"),
            "missing flags": lambda d: fast(d)["cc"][-1].pop("opt"),
            "same launch": lambda d: fast(d, launch=2).update(launch=1),
            "stale repeat": lambda d: fast(d, launch=2)["artifact"].update(sha256="a" * 64),
            "diagnostic drift": lambda d: fast(d, "error").update(stderr=fast(d, "error")["stderr"] + "more"),
            "lock drift": lambda d: fast(d, "repair").update(lock="b" * 64),
            "wrong log count": lambda d: d["logq_runtime"]["samples"][-1].update(stdout="2\n"),
            "missing run": lambda d: d["logq_runtime"]["samples"].pop(),
            "wrong runtime build": lambda d: d["logq_runtime"]["builds"]["dev-fast"]["cc"][-1].update(opt="-O2"),
            "runtime flags": lambda d: d["logq_runtime"]["builds"]["default"]["cc"][-2].update(opt="-O0"),
            "lost probe": lambda d: d["logq_runtime"]["builds"]["dev-fast"]["cc"].pop(0),
            "time": lambda d: d["logq_runtime"].update(started="0"),
            "same logq": lambda d: d["logq_runtime"]["builds"]["dev-fast"].update(
                artifact=d["logq_runtime"]["builds"]["default"]["artifact"]),
        }
        for name, change in bad.items():
            with self.subTest(name=name):
                data = copy.deepcopy(original)
                change(data)
                with self.assertRaises(ValueError):
                    profiles.render(data)


if __name__ == "__main__":
    unittest.main()

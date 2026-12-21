"""Replay real samples and prove invalid evidence never reaches the summary."""
import copy
from pathlib import Path
import tempfile
import unittest

if __package__:
    from . import measure, workloads
else:
    import measure, workloads


class EvidenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.directory = Path(__file__).parent
        cls.raw = measure.load(cls.directory / "linux-x64.json")

    def test_complete_baselines(self):
        for target in measure.PREVIOUS:
            raw = measure.load(self.directory / (target + ".json"))
            self.assertEqual(raw["target"], target)
            self.assertGreaterEqual(raw["rounds"], 20)
            measure.validate(raw)
            self.assertEqual(measure.report.render(raw), (self.directory / (target + ".md")).read_text())

    def test_planned_edits(self):
        for app, base in self.raw["inputs"].items():
            original, _ = workloads.edit(base, app, "cold", 0)
            self.assertEqual(workloads.edit(base, app, "unchanged", 1)[0], original)
            for case, filename in (("leaf", "main.goose"),
                                   ("dependency", "query.goose" if app == "logq" else "stamp.goose")):
                first, out = workloads.edit(base, app, case, 0)
                second, new = workloads.edit(base, app, case, 1)
                self.assertNotEqual(out, new)
                self.assertEqual([f for f in first if first[f] != second[f]], [filename])
                self.assertEqual(first["bit.lock"], original["bit.lock"])

    def test_bad_evidence(self):
        def sample(d, op, case="leaf", app="hello", pair=0):
            return next(r for r in d["rows"] if r["op"] == op and r["case"] == case and
                        r["pair"] == pair and r["tool"] == "candidate" and r["app"] == app)

        def stale(d):
            # Repeat an unchanged build's bytes but claim to have edited the program.
            old = sample(d, "build-O0", "unchanged", pair=2)["artifact"]
            for op in ("build-O0", "start-O0"):
                sample(d, op)["artifact"] = old

        mutations = {
            "wrong output": lambda d: sample(d, "run").update(stdout="other\n"),
            "stale build": stale,
            "wrong binary": lambda d: sample(d, "start-O2")["artifact"].update(sha256="0"*64),
            "missing sample": lambda d: d["rows"].pop(),
            "duplicate": lambda d: d["rows"].insert(5, d["rows"][4]),
            "lock drift": lambda d: sample(d, "check").update(lock="0"*64),
            "failed build": lambda d: sample(d, "build-O0").update(code=1),
            "failed compiler": lambda d: sample(d, "build-O2")["cc"][-1].update(code=2),
            "lost host phase": lambda d: sample(d, "build-O0")["cc"].pop(0),
            "wrong timing": lambda d: sample(d, "run").update(first_ns=True),
            "negative overhead": lambda d: sample(d, "build-O2").update(wall_ns=1, first_ns=1),
            "wrong operation": lambda d: sample(d, "build-O0")["argv"].remove("-O0"),
            "dependency edit": lambda d: sample(d, "run", "dependency").update(source="a"*64),
            "failed recovery": lambda d: sample(d, "check", "repair").update(code=1),
            "unrelated failure": lambda d: sample(d, "run", "error").update(stderr="out of memory"),
            "bad reply": lambda d: sample(d, "run", app="countd").update(reply=0),
            "wrong STOP": lambda d: sample(d, "start-O0", app="countd").update(stdout="READY 1\nSTOP 1 0\n"),
            "same compiler": lambda d: d["tools"]["candidate"].update(bit_sha256=d["tools"]["previous"]["bit_sha256"]),
            "empty compiler": lambda d: d["cc"].update(version=""),
            "missing load": lambda d: d["load"].pop(),
            "clock": lambda d: d.update(clock="wall"),
        }
        for reason, mutate in mutations.items():
            with self.subTest(reason=reason):
                data = copy.deepcopy(self.raw)
                mutate(data)
                with self.assertRaises(ValueError):
                    measure.validate(data)

    def test_strict_json(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.json"
            for text in ('{"a":1,"a":2}', '{"t":NaN}', '{"t":Infinity}', '{"a":{"b":1,"b":2}}'):
                path.write_text(text)
                with self.assertRaises(ValueError):
                    measure.load(path)

    def test_dependency_touches_only_module(self):
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            files = self.raw["inputs"]["logq"]
            for case in ("prepare", "dependency"):
                before, _ = workloads.edit(files, "logq", case, 0)
                measure.set_sources(project, before)
                if case == "prepare":
                    mtime = (project / "main.goose").stat().st_mtime_ns
            self.assertEqual(mtime, (project / "main.goose").stat().st_mtime_ns)
            self.assertEqual(measure.snapshot(project), before)


if __name__ == "__main__":
    unittest.main()

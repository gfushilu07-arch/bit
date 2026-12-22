"""Deterministic request budgets, including a lost interactive session."""
from contextlib import nullcontext
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import trial
from test_measure import sample
from scoring import score


class Deadline(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        app = Path(tmp.name)
        (app / "bit.lock").write_text("lock")
        self.now = 0
        self.model = Mock()
        self.model.ask.side_effect = ['{"line":5,"watch":"units"}', '{"step":true}']
        self.execute = Mock(return_value=sample()["before"])
        for name, value in (("workspace", lambda *_: nullcontext((app, {}))),
                            ("execute", self.execute), ("monotonic", lambda: self.now)):
            mocked = patch.object(trial, name, value)
            self.addCleanup(mocked.stop)
            mocked.start()

    def test_step(self):
        def run(*args):
            self.now = 2
            args[-1](dict(line=5, values={"units": "5"}))
            self.now = 31
            raise ValueError("lost handoff")

        with patch("interactive.run", run):
            row = trial.collect(None, "a", "cold", "step", self.model)
        self.assertEqual(self.model.ask.call_args.kwargs["timeout"], 28)
        self.assertEqual(row["debug_ms"], 31000)
        self.assertEqual(row["status"], "timeout")
        self.assertEqual(self.model.ask.call_count, 2)
        self.assertEqual(self.execute.call_count, 1)
        self.assertEqual(score(row)["status"], "timeout")
        with self.assertRaises(ValueError):
            score(dict(row, status="invalid"))

    def test_snapshot(self):
        for error in (None, subprocess.TimeoutExpired("bit", 30)):
            self.now = 0
            self.model.ask.side_effect = ['{"line":5,"watch":"units"}']

            def execute(*args):
                if args[-1] == trial.TEST:
                    return sample()["before"]
                self.now = 31
                if error:
                    raise error
                return {}

            self.execute.side_effect = execute
            with patch.object(trial, "snapshot", return_value=dict(outcome="observed")):
                row = trial.collect(None, "a", "cold", "snapshot", self.model)
            self.assertEqual(row["debug_ms"], 31000)
            self.assertEqual(row["status"], "timeout")
            self.assertEqual(len(row["turns"]), 1)
            self.assertNotIn("after", row)


if __name__ == "__main__":
    unittest.main()

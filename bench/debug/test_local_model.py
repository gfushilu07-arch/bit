"""Check the offline adapter without installing llama.cpp or downloading a model."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

if __package__:
    from . import local_model
else:
    import local_model


SCHEMA = {"type": "object", "properties": {"line": {"type": "integer"}},
          "required": ["line"], "additionalProperties": False}


class ModelTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.model = Path(directory.name) / "private.gguf"
        self.model.write_bytes(b"example")
        lookup = patch.object(local_model.shutil, "which", return_value="/bin/llama-completion")
        self.addCleanup(lookup.stop)
        lookup.start()
        run = patch.object(local_model.subprocess, "run")
        self.addCleanup(run.stop)
        self.run = run.start()
        self.run.return_value = subprocess.CompletedProcess([], 0, b"", b"version: 0.4.1 (build 10964, commit b29c606e2)\n")
        self.engine = local_model.Model(self.model)

    def test_identity_and_isolation(self):
        identity = json.dumps(self.engine.identity)
        self.assertIn(hashlib.sha256(b"example").hexdigest(), identity)
        self.assertIn("b29c606e2", identity)
        self.assertNotIn("private", identity)
        files = []

        def respond(args, **kwargs):
            self.assertEqual(kwargs["timeout"], 9)
            self.assertNotIn("SECRET", str(args))
            self.assertFalse(any(key.startswith("LLAMA_") for key in kwargs["env"]))
            for flag in ("--offline", "--no-display-prompt", "--no-escape", "-no-cnv"):
                self.assertIn(flag, args)
            for flag, value in (("-n", "192"), ("-c", "4096"), ("--seed", "42"), ("--temp", "0")):
                self.assertEqual(args[args.index(flag) + 1], value)
            self.assertEqual(json.loads(args[args.index("-j") + 1]), SCHEMA)
            prompt = Path(args[args.index("-f") + 1])
            self.assertIn(f"SECRET{len(files)}", prompt.read_text())
            if files:
                self.assertNotIn("SECRET0", prompt.read_text())
            files.append(prompt)
            return subprocess.CompletedProcess(args, 0, b'{"line": 3} [end of text]\n\n', b"")

        self.run.side_effect = respond
        with patch.dict(os.environ, LLAMA_LOG_FILE="unsafe.log"):
            for index in range(2):
                self.assertEqual(self.engine.ask(f"SECRET{index}", SCHEMA, 9), '{"line": 3}')
                self.assertFalse(files[-1].exists())

    def test_partial_output_is_not_repaired(self):
        self.run.return_value = subprocess.CompletedProcess([], 0, b'{"line": ', b"")
        self.assertEqual(self.engine.ask("prompt", SCHEMA, 1), '{"line":')
        self.run.return_value = subprocess.CompletedProcess([], 0, b"\xff", b"")
        with self.assertRaises(RuntimeError):
            self.engine.ask("prompt", SCHEMA, 1)

    def test_errors_and_timeouts(self):
        self.run.return_value = subprocess.CompletedProcess([], 1, b"", b"SECRET")
        with self.assertRaises(RuntimeError) as failed:
            self.engine.ask("SECRET", SCHEMA, 1)
        self.assertNotIn("SECRET", str(failed.exception))
        self.run.side_effect = subprocess.TimeoutExpired([], 2)
        with self.assertRaises((subprocess.TimeoutExpired, TimeoutError)):
            self.engine.ask("SECRET", SCHEMA, 2)


if __name__ == "__main__":
    unittest.main()

"""One independent, offline Qwen3 completion per request. No agent or tool access."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


def _digest(path):
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


class Model:
    def __init__(self, path: Path):
        self.path = path.resolve()
        self.exe = shutil.which("llama-completion")
        if not self.exe or not self.path.is_file():
            raise RuntimeError("llama-completion and a local Qwen3 GGUF file are required")
        # Avoid inherited logging, network, model and prompt-cache overrides.
        self.env = {k: os.environ[k] for k in ("PATH", "HOME", "TMPDIR", "SYSTEMROOT") if k in os.environ}
        version = subprocess.run([self.exe, "--version"], env=self.env, capture_output=True, timeout=15)
        match = re.search(rb"(?m)^version: ([\w.\-]+ \(build \d+, commit [\da-f]+\))",
                          version.stdout + version.stderr)
        if version.returncode or not match:
            raise RuntimeError("cannot identify llama-completion build")
        self.identity = dict(engine="llama-completion", version=match[1].decode(),
                             sha256=_digest(self.path), template="qwen3-no-think",
                             context=4096, tokens=192, seed=42, temperature=0, gpu_layers=99, threads=4)

    def ask(self, prompt: str, schema: dict, timeout: float) -> str:
        config = self.identity
        message = ("<|im_start|>user\n" + prompt + "\n/no_think<|im_end|>\n"
                   "<|im_start|>assistant\n<think>\n\n</think>\n\n")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "prompt"
            source.write_text(message, encoding="utf-8")
            args = [self.exe, "--offline", "-m", self.path, "--no-display-prompt", "-no-cnv",
                    "--no-escape", "--no-warmup", "--no-context-shift", "-f", source,
                    "-j", json.dumps(schema), "-c", str(config["context"]), "-n", str(config["tokens"]),
                    "--seed", str(config["seed"]), "--temp", str(config["temperature"]),
                    "-ngl", str(config["gpu_layers"]), "-t", str(config["threads"]), "-tb", str(config["threads"])]
            try:
                result = subprocess.run(args, cwd=directory, env=self.env, timeout=timeout,
                                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            except OSError as exc:
                raise RuntimeError("cannot launch llama-completion") from exc
        if result.returncode or not result.stdout.strip():
            raise RuntimeError("llama-completion failed or produced no output")
        # Remove the CLI's terminal marker only. The grader must see malformed
        # and truncated responses exactly as generated.
        try:
            return result.stdout.decode("utf-8").rstrip().removesuffix("[end of text]").rstrip()
        except UnicodeDecodeError:
            raise RuntimeError("non-UTF-8 model output") from None

"""Verify the consumer-owned export from registry_delivery.py in a fresh, file-only environment."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

if not __debug__:
    raise RuntimeError("handoff checks require assertions")


def verify(bit, export, work):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_", "GIT_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
               GIT_TERMINAL_PROMPT="0")
    for name in ("packindex", "sqlite"):
        repo = work / (name + ".git")
        subprocess.run(["git", "clone", "-q", "--bare", "-b", "main", export / (name + ".bundle"), repo],
                       cwd=work, env=env, timeout=30, check=True)
        for app in (("packstat", "packwhere") if name == "packindex" else ("blobput", "blobget")):
            root = export / app
            before = (root / "bit.lock").read_bytes()
            record, = json.loads(before)["packages"]
            url = "https://mirror.example.invalid/" + name + ".git"
            assert record["url"] == url
            # Only this process maps the original URL to the author's test bundle.
            cold = dict(env, SUNBIT_HOME=str(work / (app + "-home")), SUNBIT_CACHE_DIR=str(work / (app + "-cache")),
                        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{repo.as_uri()}.insteadOf", GIT_CONFIG_VALUE_0=url)
            subprocess.run([bit, "fetch", "--locked"], cwd=root, env=cold, check=True, timeout=90)
            for mode in ("--native", "--jit"):
                result = subprocess.run([bit, "test", "--locked", "--offline", mode], cwd=root,
                                        env=dict(cold, GIT_ALLOW_PROTOCOL=""), check=True, stdout=subprocess.PIPE,
                                        timeout=120)
                assert b"1 passed" in result.stdout
            assert (root / "bit.lock").read_bytes() == before
            print(app, hashlib.sha256(before).hexdigest(), "native + JIT passed", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--handoff", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sunbit handoff ") as tmp:
        verify(args.exe.resolve(strict=True), args.handoff.resolve(strict=True), Path(tmp).resolve())

"""Verify the consumer-owned export from registry_delivery.py in a fresh, file-only environment."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

if not __debug__:
    raise RuntimeError("handoff checks require assertions")


PAIRS = {"packindex": ("packstat", "packwhere"), "sqlite": ("blobput", "blobget")}


def inputs():
    for package, apps in PAIRS.items():
        yield package + ".bundle"
        contract = "width" if package == "packindex" else "empty_blob"
        for app in apps:
            for rel in ("bit.project", "bit.lock", "main.goose", f"tests/{contract}_test.goose"):
                yield f"{app}/{rel}"


def checksums(folder):
    return "".join(f"{hashlib.sha256((folder / rel).read_bytes()).hexdigest()}  {rel}\n"
                   for rel in sorted(inputs())).encode("ascii")


def verify(bit, export, work, expected):
    receipt = (export / "SHA256SUMS").read_bytes()
    digest = hashlib.sha256(receipt).hexdigest()
    if expected is not None and expected != digest:
        raise ValueError("handoff receipt differs from sender")
    # Only use the fixed fixture paths, never paths supplied by the receipt.
    # Check the actual working copies before invoking Git or the compiler.
    for rel in inputs():
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(export / rel, work / rel)
    if checksums(work) != receipt:
        raise ValueError("handoff inputs differ from SHA256SUMS")
    print("Verified SHA256SUMS", digest, flush=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_", "GIT_"))}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ALLOW_PROTOCOL="file",
               GIT_TERMINAL_PROMPT="0")
    for name, apps in PAIRS.items():
        repo = work / (name + ".git")
        subprocess.run(["git", "clone", "-q", "--bare", "-b", "main", work / (name + ".bundle"), repo],
                       cwd=work, env=env, timeout=30, check=True)
        for app in apps:
            root = work / app
            before = (root / "bit.lock").read_bytes()
            record, = json.loads(before)["packages"]
            url = "https://mirror.example.invalid/" + name + ".git"
            assert record["url"] == url
            # Only this process maps the original URL to the author's test bundle.
            cold = dict(env, SUNBIT_HOME=str(work / (app + "-home")), SUNBIT_CACHE_DIR=str(work / (app + "-cache")),
                        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{repo.as_uri()}.insteadOf", GIT_CONFIG_VALUE_0=url)
            subprocess.run([bit, "fetch", "--locked"], cwd=root, env=cold, check=True, timeout=90)
            local = dict(cold, GIT_ALLOW_PROTOCOL="")
            binary = work / (app + (".exe" if os.name == "nt" else ".bin"))
            subprocess.run([bit, "build", "--locked", "--offline", "-o", binary], cwd=root, env=local,
                           check=True, timeout=120)
            help_text = subprocess.check_output([binary, "--help"], cwd=root, env=local, timeout=10)
            assert help_text.startswith(f"usage: {app} ".encode()), help_text
            for mode in ("--native", "--jit"):
                result = subprocess.run([bit, "test", "--locked", "--offline", mode], cwd=root,
                                        env=local, check=True, stdout=subprocess.PIPE,
                                        timeout=120)
                assert result.stdout.splitlines()[-1:] == [b"1 passed, 0 failed"], result.stdout
            assert (root / "bit.lock").read_bytes() == before
            print(app, hashlib.sha256(before).hexdigest(), "native + JIT passed", flush=True)
    assert checksums(work) == receipt, "rebuild changed handoff inputs"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--handoff", type=Path, required=True)
    parser.add_argument("--expected-sha256", help="SHA-256 of SHA256SUMS from the sender")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sunbit handoff ") as tmp:
        verify(args.exe.resolve(strict=True), args.handoff.resolve(strict=True), Path(tmp).resolve(), args.expected_sha256)

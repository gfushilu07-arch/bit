"""Run a bounded logq consumer from its original lock with whole and single-byte feeds."""
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
LOCKED = ["--locked", "--offline"]


def exercise(command, cwd, env):
    checks = 0
    path = cwd / "input.jsonl"
    prefix = b'{"level":"warn","msg":"'
    full = prefix + b"x" * (65535 - len(prefix) - 2) + b'"}'
    for data, code, out, err in (
        (None, 1, b"", b"input.jsonl: cannot read file\n"),
        (b"", 0, b"0\n", b""),
        (full + b'\r\n{}\n{"level":"warn"}', 0, b"2\n", b""),
        (b'{}\n' + full + b" \n{}", 1, b"", b"input.jsonl:2: record too long\n"),
        (full + b"\r", 1, b"", b"input.jsonl:1: record too long\n"),
        (b'{"level":"warn"}\n42', 1, b"", b"input.jsonl:2: expected a JSON object\n"),
    ):
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(data)
        for mode in ("block", "byte"):
            p = subprocess.run([*command, path.name, mode], cwd=cwd, env=env, capture_output=True, timeout=60)
            if (p.returncode, p.stdout, p.stderr) != (code, out, err):
                raise RuntimeError((command, mode, code, p.returncode, p.stdout[:200], p.stderr[:500]))
            checks += 1
    return checks


def measure(binary, root, env):
    sys.path.insert(0, str(ROOT / "scripts"))
    from toolchain import run_measured

    # 64 bytes per line, one match every 16 records. Include file I/O and JSON processing.
    line = b'{"level":"info","msg":"' + b"x" * 38 + b'"}\n'
    assert len(line) == 64
    batch = (line * 15 + line.replace(b"info", b"warn")) * 64
    path = root / "data.jsonl"
    report = []
    for blocks in (1, 128):
        with path.open("wb") as out:
            for _ in range(blocks):
                out.write(batch)
        for mode in ("block", "byte"):
            samples = [run_measured(binary, [path, mode], env=env) for _ in range(3)]
            for r in samples:
                if r.code or r.err or r.out != str(blocks * 64) or r.peak <= 0:
                    raise RuntimeError(r)
            elapsed = statistics.median(r.ms for r in samples)
            report.append(dict(bytes=path.stat().st_size, mode=mode, matches=blocks * 64,
                               peakBytes=max(r.peak for r in samples),
                               medianMiBs=round(path.stat().st_size * 1000 / (1024**2 * elapsed), 2),
                               ms=[round(r.ms, 3) for r in samples]))
    print(json.dumps(dict(host=platform.platform(), native="-O2", samples=report), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--measure", action="store_true")
    args = parser.parse_args()
    bit = args.exe.resolve(strict=True)
    # The driver searches multiple library directories, including its build
    # tree. Check the selected tree itself before it can fall back to another.
    library = bit.parent / "stdlib"
    if not library.is_dir() and any((p / "CMakeCache.txt").is_file() for p in (bit.parent, bit.parent.parent)):
        library = ROOT / "stdlib"
    for name in ("records", "json", "os", "std"):
        module = library / (name + ".goose")
        if not module.is_file():
            parser.error(f"missing standard module: {module}")
    with TemporaryDirectory(prefix="sunbit bounded ") as tmp:
        root = Path(tmp).resolve()
        source = ROOT / "examples/logq"
        for name in ("bit.project", "bit.lock", "input.goose", "query.goose"):
            shutil.copyfile(source / name, root / name)
        shutil.copyfile(ROOT / "test/records/fixtures/logq_bounded.goose", root / "main.goose")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
        env.update(SUNBIT_HOME=str(root / "home"), GOOSE_HOME=str(root / "home"),
                   SUNBIT_CACHE_DIR=str(root / "cache"), GIT_ALLOW_PROTOCOL="", GOOSE_STDLIB=str(library))
        if os.name == "nt":
            env["GOOSE_CC"] = "msvc"
        binary = root / ("bounded" + bit.suffix)
        subprocess.run([bit, "check", *LOCKED], cwd=root, env=env, check=True, timeout=90)
        checks = 0
        for opt in ("-O0", "-O2"):
            jit = dict(env, PATH="", GOOSE_CC=str(root / "no-compiler"))
            checks += exercise([bit, "run", *LOCKED, opt, "--"], root, jit)
            subprocess.run([bit, "build", *LOCKED, opt, "-o", binary], cwd=root, env=env, check=True, timeout=120)
            checks += exercise([binary], root, env)
        if args.measure:
            measure(binary, root, env)
        if (source / "bit.lock").read_bytes() != (root / "bit.lock").read_bytes():
            raise RuntimeError("the application lock changed")
        print(f"bounded logq: {checks} checks passed, original lock preserved")


if __name__ == "__main__":
    main()

"""Build and exercise the bytecount trial outside the checkout with one bit lang toolchain."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

PROJECT = Path(__file__).resolve().parents[1] / "docs/trials/bytecount"


def exercise(bit, version=None):
    with tempfile.TemporaryDirectory(prefix="Sunbit bytecount ") as tmp:
        work = Path(tmp).resolve()
        project = work / "bytecount"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_", "GIT_"))}
        env.update(SUNBIT_HOME=str(work / "cache"), GOOSE_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="")
        if "GOOSE_CC" in os.environ or os.name == "nt":
            env["GOOSE_CC"] = os.environ.get("GOOSE_CC", "msvc")

        def run(argv, *, cwd=project, code=0, out=None, err=None, diagnostics=(), environment=env):
            p = subprocess.run(argv, cwd=cwd, env=environment, capture_output=True, timeout=120)
            if (p.returncode != code or (out is not None and p.stdout.splitlines() != out)
                    or (err is not None and p.stderr.splitlines() != err)
                    or any(message not in p.stderr for message in diagnostics)):
                raise RuntimeError(f"{argv}: expected status {code}, stdout lines {out}, diagnostics {diagnostics}; got {p}")
            return p

        identity = run([bit, "version"], cwd=work).stdout.decode().strip()
        if version and not identity.startswith((f"bit lang {version} (", f"Sunbit {version} (")):
            raise ValueError(f"expected {version}, got {identity}")
        print(identity, flush=True)
        run([bit, "init", project], cwd=work)
        for item in ("bit.project", "main.goose", "counter", "oracle", "tests", "fixtures"):
            src = PROJECT / item
            if src.is_dir():
                shutil.copytree(src, project / item)
            else:
                shutil.copyfile(src, project / item)
        run([bit, "lock", "--offline"])
        lock = project / "bit.lock"
        original = (PROJECT / "bit.lock").read_bytes()

        def unchanged():
            if lock.read_bytes() != original:
                raise ValueError("bytecount lock differs from the reference lock")

        unchanged()
        flags = ["--locked", "--offline"]
        entry = b"ok tests/count_test.goose"
        for backend in ("--jit", "--native"):
            runtime = dict(env, GOOSE_CC=str(work / "absent-cc")) if backend == "--jit" else env
            run([bit, "test", backend, *flags], environment=runtime, out=[entry, b"1 passed, 0 failed"])
        binary = work / ("bytecount-native" + bit.suffix)
        run([bit, "build", *flags, "-O2", "-o", binary])
        # Execute away from both the example and toolchain, with only data files.
        data = work / "data"
        data.mkdir()
        standalone = dict(env, PATH="")
        for size in (0, 1, 4096, 4097, 8195):
            path = data / "样本 bytes"
            path.write_bytes((b"\x00\r\n\xff" * (size // 4 + 1))[:size])
            run([binary, path.name], cwd=data, environment=standalone, out=[str(size).encode()], err=[])
        run([binary, project / "fixtures/sample.txt"], cwd=data, environment=standalone, out=[b"11"], err=[])
        run([binary, "missing"], cwd=data, environment=standalone, code=1, out=[], err=[b"bytecount: cannot read file"])
        run([binary], cwd=data, environment=standalone, code=2, out=[], err=[b"usage: bytecount FILE"])
        unchanged()
        print("JIT and native tests each passed. Offline binary counted 11 sample bytes and five binary inputs.",
              flush=True)

        def reject(path, old, new, diagnostics):
            text = path.read_bytes()
            if text.count(old) != 1:
                raise ValueError(f"expected one occurrence of {old!r} in {path}")
            path.write_bytes(text.replace(old, new))
            try:
                result = run([bit, "check", *flags], code=1, out=[], diagnostics=diagnostics)
                unchanged()
                return result.stderr.replace(b"\\", b"/")
            finally:
                path.write_bytes(text)

        transfer = b"let n = finish(take reader);"
        source = project / "counter/counter.goose"
        lines = source.read_bytes().splitlines()
        move = next(i for i, line in enumerate(lines, 1) if transfer in line)
        acquired = next(i for i, line in enumerate(lines, 1) if b"Opened reader =>" in line)
        diagnostic = reject(source, transfer, transfer + b"\n            file::close(take reader);",
                            (b"resource reader was already moved",))
        locations = diagnostic.splitlines()
        for prefix, end in ((b"previous move at ", f"/counter/counter.goose:{move}"),
                            (b"resource acquired at ", f"/counter/counter.goose:{acquired}")):
            if not any(line.lstrip().startswith(prefix) and line.endswith(end.encode()) for line in locations):
                raise ValueError(f"missing {prefix!r} location {end}: {diagnostic!r}")
        if f"/counter/counter.goose:{move + 1}: error: resource reader was already moved".encode() not in diagnostic:
            raise ValueError(f"incorrect resource reuse location: {diagnostic!r}")
        reject(project / "main.goose", b"import counter;", b"import counter;\nimport oracle;",
               (b"test-only package oracle cannot be imported by the application",))
        run([bit, "check", *flags])
        unchanged()
        print("Double move and production import of oracle both exited 1. Restored project checked with original lock.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--expect-version", help="require this candidate version from bit version")
    args = parser.parse_args()
    exercise(args.exe.resolve(strict=True), args.expect_version)

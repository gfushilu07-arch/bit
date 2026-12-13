"""Compare the locked, offline multi-project runner with individual bit test invocations."""
import argparse
import base64
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

PROJECT = Path(__file__).resolve().parents[1] / "examples/projtest"


def run(cmd, cwd, env, code=0):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=90)
    if r.returncode != code:
        raise AssertionError((cmd, r.returncode, r.stdout, r.stderr))
    return r


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--project", type=Path, default=PROJECT)
    args = ap.parse_args()
    bit = args.exe.resolve()
    with TemporaryDirectory(prefix="sunbit projtest ") as tmp:
        work = Path(tmp)
        tool = work / "runner source"
        shutil.copytree(args.project, tool)
        lock_before = (tool / "bit.lock").read_bytes()
        env = dict(os.environ, SUNBIT_HOME=str(work / "empty-cache"), GIT_ALLOW_PROTOCOL="")
        native = work / ("projtest.exe" if os.name == "nt" else "projtest")
        flags = ["--project", tool / "bit.project", "--locked", "--offline"]
        run([bit, "build", *flags, "-O2", "-o", native], work, env)
        root = work / "projects"
        root.mkdir()
        first = 'A 空间 & name' if os.name == "nt" else 'A 空间 & "name"\n'
        locations = [first, "b-fail", "nested/empty", "nested/invalid"]
        (root / "nested").mkdir()
        locks = {}
        direct = []
        for i, name in enumerate(locations):
            project = root / name
            # Give each independent application a conventional package name,
            # then exercise it at its final (possibly non-identifier) path.
            pristine = work / f"app{i}"
            run([bit, "init", pristine], work, env)
            pristine.rename(project)
            if i < 2:
                (project / "tests").mkdir()
                (project / "tests/验收_test.goose").write_text(
                    "fn main() { exit(7); }\n" if i == 1 else "fn main() {}\n", encoding="utf-8")
            if i == 3:
                (project / "bit.lock").write_bytes(b"{}\n")
            lock = project / "bit.lock"
            locks[lock] = lock.read_bytes()
            check = run([bit, "test", "--locked", "--offline", "--json", "--project", project/"bit.project"],
                        work, env, 1 if i in (1, 3) else 0)
            direct.append(dict(project=name+"/bit.project", status="exited", code=check.returncode,
                               report=json.loads(check.stdout) if check.stdout else None))
        link = root / "nested/back"
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", link, root], check=True, capture_output=True)
        else:
            link.symlink_to(root, target_is_directory=True)
        bogus = work / ("bogus.exe" if os.name == "nt" else "bogus")
        program = work / "bogus.goose"
        malformed = json.dumps({"format": 1, "mode": "run", "tests": [42], "passed": 1, "failed": 0})
        program.write_text("fn main() { print(" + json.dumps(malformed) + "); }\n")
        run([bit, "build", program, "-o", bogus], work, env)
        try:
            for cmd in ([native], [bit, "run", *flags, "-O0", "--"]):
                r = run([*cmd, root.name, bit], work, env, 1)
                if json.loads(r.stdout) != direct or b"b-fail" not in r.stderr or b"nested/invalid" not in r.stderr:
                    raise AssertionError((r.stdout, r.stderr, direct))
                only = run([*cmd, root / first, bit], work, env)
                if json.loads(only.stdout) != [dict(direct[0], project="bit.project")]:
                    raise AssertionError(only)
                absent = run([*cmd, root / first, work / "absent"], work, env, 1)
                item, = json.loads(absent.stdout)
                if item["status"] != "start_error" or item["report"] is not None or item["code"] >= 0:
                    raise AssertionError(item)
                malformed_run = run([*cmd, root / first, bogus], work, env, 1)
                if json.loads(malformed_run.stdout) != [dict(project="bit.project", status="exited", code=0, report=None)]:
                    raise AssertionError(malformed_run)
                missing = run([*cmd, work / "missing", bit], work, env, 1)
                if json.loads(missing.stdout) != [] or b"enumerate" not in missing.stderr:
                    raise AssertionError(missing)
        finally:
            if os.name == "nt":
                link.rmdir()
            else:
                link.unlink()
        if os.name != "nt":
            raw_root = work / "raw"
            raw_root.mkdir()
            raw = b"project-\xff"
            path = raw_root / os.fsdecode(raw)
            try:
                path.mkdir()
            except OSError as exc:
                if exc.errno not in (errno.EINVAL, errno.EILSEQ):  # e.g. APFS requires UTF-8
                    raise
            else:
                for name in ("bit.project", "bit.lock", "main.goose"):
                    shutil.copyfile(root / "nested/empty" / name, path / name)
                result = run([native, raw_root, bit], work, env)
                item, = json.loads(result.stdout)
                if item["project"] is not None or base64.b64decode(item["project_base64"]) != raw + b"/bit.project":
                    raise AssertionError(item)
        if any(lock.read_bytes() != original for lock, original in locks.items()) or (tool/"bit.lock").read_bytes() != lock_before:
            raise AssertionError("a project lock changed")
        print("projtest: native and JIT reports match four individual projects, failures, links and original locks")


if __name__ == "__main__":
    main()

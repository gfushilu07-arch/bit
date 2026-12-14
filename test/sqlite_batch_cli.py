"""Verify locked independent consumers against Python's SQLite and the system SQLite ABI."""
import argparse
import base64
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile

from release_target import standalone_environment
from sqlite_scopes import check_scopes

ROOT = Path(__file__).resolve().parents[1]


def run(cmd, env, work, *args, code=0, out=b"", error=None):
    p = subprocess.run([*cmd, *args], cwd=work, env=env, capture_output=True, timeout=45)
    if p.returncode != code or p.stdout.replace(b"\r\n", b"\n") != out or (error not in p.stderr if error else p.stderr):
        raise AssertionError((cmd, args, p.returncode, p.stdout, p.stderr))


def exercise(put, get, env, root, *, get_env=None):
    if get_env is None:
        get_env = env
    root.mkdir()
    db = root / "订单.sqlite"
    empty = root / "empty"
    empty.write_bytes(b"")
    blob = root / "零.bin"
    data = bytes(range(256)) * 17
    blob.write_bytes(data)
    key = "O'Brien 的记录"
    run(put, env, root, db, key, blob, "无", "--null", "", empty, out=b"3\n")
    run(get, get_env, root, db, key, out=b"blob " + base64.b64encode(data) + b"\n")
    run(get, get_env, root, db, "无", out=b"null\n")
    run(get, get_env, root, db, "", out=b"blob \n")
    run(get, get_env, root, db, "missing", code=3, error=b"key not found")
    conn = sqlite3.connect(db, isolation_level=None)
    try:
        rows = conn.execute("SELECT name, typeof(value), value FROM blobs ORDER BY rowid").fetchall()
        if rows != [(key, "blob", data), ("无", "null", None), ("", "blob", b"")]:
            raise AssertionError(rows)
        run(put, env, root, db, "first", empty, key, "--null", code=1, error=b"SQLite 19")
        run(put, env, root, db, "second", empty, "absent-file", root / "absent", code=1, error=b"cannot read blob")
        for statement in ("BEGIN IMMEDIATE", "BEGIN"):
            conn.execute(statement)
            conn.execute("SELECT * FROM blobs").fetchone()
            run(put, env, root, db, "retry", blob, code=1, error=b"SQLite 5")
            conn.rollback()
        if conn.execute("SELECT count(*) FROM blobs").fetchone() != (3,):
            raise AssertionError("a rejected batch left rows behind")
        run(put, env, root, db, "retry", blob, out=b"1\n")
        run(get, get_env, root, db, "retry", out=b"blob " + base64.b64encode(data) + b"\n")
        conn.execute("INSERT INTO blobs VALUES ('wrong', 77)")
        run(get, get_env, root, db, "wrong", code=1, error=b"expected a BLOB or NULL")
    finally:
        conn.close()
    missing = root / "missing.db"
    run(get, get_env, root, missing, key, code=1, error=b"SQLite 14")
    if missing.exists():
        raise AssertionError("read-only open created a database")
    other = root / "rolled-back-schema.db"
    run(put, env, root, other, key, empty, key, empty, code=1, error=b"SQLite 19")
    db2 = sqlite3.connect(other)
    try:
        if db2.execute("SELECT name FROM sqlite_master WHERE name='blobs'").fetchall():
            raise AssertionError("initial schema change survived rollback")
    finally:
        db2.close()
    db.rename(root / "closed.sqlite")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--examples", type=Path, default=ROOT / "examples")
    args = ap.parse_args()
    bit = args.exe.resolve()
    with tempfile.TemporaryDirectory(prefix="sunbit SQLite batch ") as tmp:
        w = Path(tmp)
        for name in ("blobput", "blobget"):
            shutil.copytree(args.examples / name, w / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
        shutil.copytree(w / "blobget", w / "probe")
        shutil.copy2(ROOT / "test/runtime/fixtures/sqlite_bind_lifetime.goose", w / "probe/main.goose")
        # The probe also declares SQLite ABI functions in its own module.
        shutil.copy2(w / "blobput/sqlite/sqlite.build", w / "probe/main.build")
        names = ("blobput", "blobget", "probe")
        locks = {w / name / "bit.lock": (w / name / "bit.lock").read_bytes() for name in names}
        env = dict(os.environ, SUNBIT_HOME=str(w / "cache"), GIT_ALLOW_PROTOCOL="")
        check_scopes(bit, w, env)
        for opt in ("-O0", "-O2"):
            compiled, jit = [], []
            for name in names:
                flags = ["--project", w / name / "bit.project", "--locked", "--offline"]
                exe = w / (name + opt + bit.suffix)
                subprocess.run([bit, "build", opt, *flags, "-o", exe], cwd=w, env=env, check=True, timeout=120)
                compiled.append([exe])
                jit.append([bit, "run", opt, *flags, "--"])
            for mode, commands, runtime in (("native", compiled, standalone_environment()), ("JIT", jit, env)):
                exercise(commands[0], commands[1], runtime, w / (mode + opt))
                run(commands[2], runtime, w, w / "probe.sqlite",
                    out=b"bound bytes copied, statements finalized, transaction ended, connection closed\n")
                print(f"{mode} {opt}: bound SQLite rows, first error, rollback failure, contention, close and retry passed", flush=True)
        # The path package must import its own helpers, even without os in the caller.
        probe_main = w / "probe/main.goose"
        flags = ["--locked", "--offline", "--project", w / "probe/bit.project"]
        probe_main.write_text(
            'import sqlite;\nfn main() {\n'
            '    let r = sqlite::with_database("probe.sqlite", true) { sqlite::Status {} };\n'
            '    assert(r.code == 0);\n}\n', encoding="utf-8")
        run([bit, "check", *flags], env, w)
        # A propagation call must have an enclosing target on every call path.
        probe_main.write_text(
            'import sqlite;\nfn main() {\n    sqlite::require_ok(sqlite::failure(1, "outside"));\n}\n',
            encoding="utf-8")
        check = subprocess.run([bit, "check", *flags], cwd=w, env=env, capture_output=True, timeout=45)
        if (check.returncode != 1 or b"no enclosing call of steps" not in check.stderr
                or b"main.goose:3" not in check.stderr):
            raise AssertionError((check.returncode, check.stdout, check.stderr))
        if any(p.read_bytes() != original for p, original in locks.items()):
            raise AssertionError("offline build changed a lock")


if __name__ == "__main__":
    main()

"""Check offline logstore imports and restart queries against logq and an independent SQLite connection."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile

from release_target import standalone_environment

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
LOCKED = ["--locked", "--offline"]
LIMIT = 1024 * 1024


def run(command, work, env, *, code=0, out=None, errors=()):
    result = subprocess.run(command, cwd=work, env=env, capture_output=True, timeout=120)
    stdout = result.stdout.replace(b"\r\n", b"\n")
    if (result.returncode != code or (out is not None and stdout != out)
            or (not errors and result.stderr) or any(s not in result.stderr for s in errors)):
        raise AssertionError((command, result.returncode, stdout[:500], result.stderr[:2000]))
    return stdout


def check_store(command, env, work, logq):
    work.mkdir()
    db = work / "日志.sqlite"
    source = work / "input log.jsonl"

    def call(*args, out=b"", code=0, errors=()):
        return run([*command, *args], work, env, code=code, out=out, errors=errors)

    def rows():
        with closing(sqlite3.connect(db, isolation_level=None, timeout=0)) as con:
            con.execute("BEGIN EXCLUSIVE")
            return con.execute("SELECT level,record FROM logstore_events ORDER BY rowid").fetchall()

    call("count", db, "--level", code=2, errors=(b"usage:",))
    call("count", db, code=1, errors=(b"logstore:",))
    call("import", db, source, code=1, errors=(b"cannot open input",))
    call("import", db, db, code=1, errors=(b"different files",))
    assert not db.exists()

    # SQLite may unlink a file at a reserved name before the first INSERT.
    for suffix in ("-journal", "-wal", "-shm"):
        journal = db.with_name(db.name + suffix)
        journal.write_bytes(b"{}\n")
        call("import", db, journal, code=1, errors=(b"conflicting SQLite sidecar",))
        assert not db.exists() and journal.read_bytes() == b"{}\n"
        journal.unlink()
    if os.name == "posix":
        os.mkfifo(source)
        call("import", db, source, code=1, errors=(b"regular file",))
        call("count", source, code=1, errors=(b"regular database",))
        assert not db.exists()
        source.unlink()
        source.symlink_to(work)
        call("import", db, source, code=1, errors=(b"regular file",))
        source.unlink()
    db.touch()
    os.link(db, source)
    call("import", db, source, code=1, errors=(b"different files",))
    assert db.stat().st_size == 0
    source.unlink()
    source.write_bytes(b"{}\n")
    journal = db.with_name(db.name + "-journal")
    os.link(source, journal)
    call("import", db, source, code=1, errors=(b"conflicting SQLite sidecar",))
    assert journal.read_bytes() == source.read_bytes() == b"{}\n" and db.stat().st_size == 0
    journal.unlink()
    db.unlink()

    source.write_bytes(b"{}\nnot JSON")
    call("import", db, source, code=1, errors=(b"input log.jsonl:2:", b"json:"))
    with closing(sqlite3.connect(db)) as con:
        assert not con.execute("SELECT name FROM sqlite_master WHERE name LIKE 'logstore_%'").fetchall()

    source.write_bytes(b"")
    call("import", db, source, out=b"0\n")
    call("count", db, out=b"0\n")
    # Include a split CRLF, no final newline, escaped keys and strings, and
    # a NUL that must neither terminate the key nor match its prefix.
    long_level = "x" * 100
    cases = [
        ('{"level":"error","level":"ok"}'.ljust(65535), b"error"),
        ('{"level":2,"level":"error"}', None),
        ('{"level":null}', None),
        ('{}', None),
        ('{"level":""}', b""),
        (r'{"le\u0076el":"err\u006fr"}', b"error"),
        ('{"level":"Error"}', b"Error"),
        (r'{"level":"error\u0000tail"}', b"error\0tail"),
        ('{"level":"错误","message":"雪"}', "错误".encode()),
        (json.dumps({"level": long_level}), long_level.encode()),
        (json.dumps({"level": "O'Brien"}), b"O'Brien"),
    ]
    source.write_bytes("\r\n".join(text for text, _ in cases).encode())
    call("import", db, source, out=f"{len(cases)}\n".encode())
    expected = [(key, text) for text, key in cases]
    assert rows() == expected
    for level in (None, "error", "Error", "", "错误", long_level, "O'Brien", "absent"):
        flags = [] if level is None else ["--level", level]
        matches = sum(level is None or key == level.encode() for key, _ in expected)
        reference = run([logq, *flags, "--count", source], work, standalone_environment(),
                        out=f"{matches}\n".encode())
        call("count", db, *flags, out=reference)

    # Each failure follows one successful row. A fresh process and a separate
    # connection must both see the complete original batch.
    for invalid, reason in ((b"bad", b"json:"), (b"\n", b"json:"),
                            (b"[]", b"expected a JSON object"), (b'{"x":"\xff"}', b"invalid UTF-8"),
                            (b"{}".ljust(LIMIT + 1), b"exceeds 1 MiB")):
        source.write_bytes(b'{"level":"error"}\n' + invalid)
        call("import", db, source, code=1, errors=(b"input log.jsonl:2:", reason))
        assert rows() == expected
    call("count", db, "--level", "error", out=b"2\n")

    source.write_bytes(b'{}\n{"level":"stop"}\n{}\n')
    for action, reason in (("ABORT, 'stop here'", b"stop here"), ("IGNORE", b"expected one changed row")):
        with closing(sqlite3.connect(db, isolation_level=None)) as con:
            con.execute("CREATE TRIGGER stop BEFORE INSERT ON logstore_events "
                        f"WHEN new.level=x'73746f70' BEGIN SELECT RAISE({action}); END")
        call("import", db, source, code=1, errors=(b"input log.jsonl:2:", reason))
        assert rows() == expected
        with closing(sqlite3.connect(db, isolation_level=None)) as con:
            con.execute("DROP TRIGGER stop")

    # BEGIN succeeds under a shared read lock, COMMIT must fail and roll back.
    with closing(sqlite3.connect(db, isolation_level=None)) as reader:
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM logstore_events").fetchone()
        call("import", db, source, code=1, errors=(b"(5)",))
    assert rows() == expected
    source.write_bytes(b"{}".ljust(LIMIT) + b"\r\n")
    call("import", db, source, out=b"1\n")
    call("count", db, out=f"{len(cases) + 1}\n".encode())
    assert rows() == [*expected, (None, "{}".ljust(LIMIT))]

    # Retrying on a broken stdout would duplicate the committed batch.
    source.write_bytes(b'{"level":"committed"}')
    sink = work / "read-only-sink"
    sink.touch()
    with sink.open("rb") as output:
        result = subprocess.run([*command, "import", db, source], cwd=work, env=env,
                                stdout=output, stderr=subprocess.PIPE, timeout=120)
    assert result.returncode == 1 and b"import committed, cannot write output" in result.stderr, result
    call("count", db, "--level", "committed", out=b"1\n")


def main():
    if not __debug__:
        raise RuntimeError("logstore checks require Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, default=EXAMPLES)
    args = parser.parse_args()
    bit = args.exe.resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="sunbit logstore ") as tmp:
        work = Path(tmp).resolve()
        env = dict(os.environ, SUNBIT_HOME=str(work / "home"), SUNBIT_CACHE_DIR="", GIT_ALLOW_PROTOCOL="")
        for name in ("logstore", "blobput/sqlite", "logq", "projtest"):
            shutil.copytree(args.examples / name, work / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
        locks = {}
        for name in ("blobput/sqlite", "logstore/store", "logstore", "logq", "projtest"):
            project = work / name
            lock = project / "bit.lock"
            locks[lock] = lock.read_bytes()
            lock.unlink()
            run([bit, "lock", "--offline"], project, env)
            assert lock.read_bytes() == locks[lock], lock
            run([bit, "check", *LOCKED], project, env)
        graph = json.loads((work / "logstore/bit.lock").read_bytes())
        assert graph["roots"] == ["logstore"] and graph["packages"][0]["requires"] == ["sqlite"]

        def build(name, opt):
            exe = work / (name + opt + bit.suffix)
            subprocess.run([bit, "build", opt, *LOCKED, "-o", exe], cwd=work / name, env=env,
                           check=True, timeout=120)
            return exe

        runner = build("projtest", "-O2")
        report = json.loads(run([runner, work / "logstore", bit, "--file-timeout-ms", "60000"], work, env))
        assert len(report) == 2 and all(p["status"] == "exited" and p["code"] == 0
                                        and p["report"]["passed"] == 1 for p in report), report
        print("Offline relock, check and projtest passed for the CLI and library", flush=True)
        for opt in ("-O0", "-O2"):
            logq = build("logq", opt)
            exe = build("logstore", opt)
            jit = [bit, "run", opt, *LOCKED, "--project", work / "logstore/bit.project", "--"]
            for backend, cmd, runtime in (("native", [exe], standalone_environment()), ("jit", jit, env)):
                for name, n in (("blobput/sqlite", 3), ("logstore/store", 1), ("logstore", 1)):
                    report = json.loads(subprocess.check_output(
                        [bit, "test", "--json", "--" + backend, opt, *LOCKED],
                        cwd=work / name, env=env, timeout=120))
                    assert report["passed"] == n and not report["failed"], (name, report)
                check_store(cmd, runtime, work / (backend + opt), logq)
                print(f"{backend} {opt}: logq parity, bytes, limits, restart, write and commit rollback passed", flush=True)
        assert all(path.read_bytes() == data for path, data in locks.items())


if __name__ == "__main__":
    main()

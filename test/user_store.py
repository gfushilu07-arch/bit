"""Check user transactions against a second SQLite client in a locked external project."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import threading

from release_target import standalone_environment
from user_contract import EXAMPLES, FLAGS, encode

PROGRAM = r'''
import os;
import sqlite;
import std;
import userapi;
import userstore;

fn main() {
    let argv = args();
    if argv[2] == "init" { print(userstore::init(argv[1]).code); return; }
    if argv[2] == "session" {
        let ok = userstore::with_session(argv[1], false) {
            assert(sqlite::exec(it, "DELETE FROM users").code == 8);
        };
        print(ok);
        return;
    }
    var p = userapi::Profile { id: 7 };
    var action = userapi::Action.Read;
    var wait_ms: i32 = 0;
    if argv[2] == "delete" { action = userapi::Action.Delete; }
    if argv[2] == "create" { action = userapi::Action.Create; p.name.append(argv[3]); }
    if argv[2] == "update" || argv[2] == "compete" {
        action = userapi::Action.Update;
        p.version = 1;
        p.name.append(argv[3]);
        if argv[2] == "compete" { wait_ms = 3000; }
    }
    let cmd = userapi::Command { action: action, profile: p };
    let reply, status = userstore::execute(argv[1], cmd, wait_ms);
    print(status.code, " ", userapi::status(reply.result), " ", userapi::body(reply));
}
'''


def exercise(cmd, env, root):
    db = root / "用户资料.db"

    def invoke(*args):
        r = subprocess.run([*cmd, db, *args], cwd=root, env=env, capture_output=True, timeout=45)
        if r.returncode or r.stderr:
            raise AssertionError((args, r.returncode, r.stdout, r.stderr))
        return r.stdout.replace(b"\r\n", b"\n")

    def value(name, version, status=200):
        return f"0 {status} ".encode() + encode(dict(id=7, name=name, version=version)) + b"\n"

    def expect(output, *args):
        got = invoke(*args)
        if got != output:
            raise AssertionError((args, output, got))

    first = "张'OBrien"
    expect(b"false\n", "session")
    assert not db.exists()
    expect(b"0\n", "init")
    expect(value(first, 1, 201), "create", first)
    expect(b"true\n", "session")
    expect(b'0 409 {"error":"duplicate_id"}\n', "create", "other")
    expect(value(first, 1), "read")
    with closing(sqlite3.connect(db, isolation_level=None)) as con:
        def rows():
            return con.execute("SELECT id,name,version FROM users").fetchall()

        # The first lock blocks BEGIN IMMEDIATE. The second permits the
        # statement but prevents COMMIT, testing rollback after a write.
        for start in ("BEGIN IMMEDIATE", "BEGIN"):
            con.execute(start)
            rows()
            try:
                expect(b'5 503 {"error":"busy"}\n', "update", "busy")
            finally:
                con.rollback()
            assert rows() == [(7, first, 1)]
        for timing, sql, code in [
                ("BEFORE", "SELECT RAISE(IGNORE)", 1),
                ("AFTER", "SELECT RAISE(ABORT,'fixture')", 19),
                ("AFTER", "UPDATE users SET name='changed' WHERE id=7", 1)]:
            con.execute(f"CREATE TRIGGER t {timing} UPDATE ON users BEGIN {sql}; END")
            expect(f'{code} 500 '.encode() + b'{"error":"internal"}\n', "update", "bad")
            con.execute("DROP TRIGGER t")
            assert rows() == [(7, first, 1)]
        barrier = threading.Barrier(2)

        def compete(name):
            barrier.wait(timeout=10)
            return invoke("compete", name)

        with ThreadPoolExecutor(max_workers=2) as pool:
            outputs = list(pool.map(compete, ("甲", "乙")))
        winner = rows()[0][1]
        assert winner in ("甲", "乙") and rows() == [(7, winner, 2)]
        assert sorted(outputs) == [value(winner, 2), b'0 409 {"error":"version_conflict"}\n'], outputs
        expect(value(winner, 2), "read")
        expect(b"0 204 \n", "delete")
        expect(b'0 404 {"error":"not_found"}\n', "read")
        assert rows() == [] and con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    db.rename(root / "closed.db")


def check(bit, examples, root):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(SUNBIT_HOME=str(root / "cache"), GIT_ALLOW_PROTOCOL="")
    for name in ("userapi", "userstore", "blobput/sqlite"):
        shutil.copytree(examples / name, root / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    locks = {p: p.read_bytes() for p in root.rglob("bit.lock")}
    app = root / "writer"
    app.mkdir()
    (app / "bit.project").write_text('format = 1;\nname = "writer";\nentry = "main.goose";\n'
        'paths = [["userapi","../userapi"],["userstore","../userstore"],'
        '["sqlite","../blobput/sqlite"]];\n', encoding="utf-8")
    (app / "main.goose").write_text(PROGRAM, encoding="utf-8")

    def run(args, cwd=app):
        p = subprocess.run([bit, *args], cwd=cwd, env=env, capture_output=True, timeout=150)
        if p.returncode:
            raise AssertionError((args, p.stdout, p.stderr))
        return p.stdout

    run(["lock", "--offline"])
    locks[app / "bit.lock"] = (app / "bit.lock").read_bytes()
    run(["check", *FLAGS])
    for opt in ("-O0", "-O2"):
        exe = root / ("writer" + opt + bit.suffix)
        run(["build", opt, *FLAGS, "-o", exe])
        for mode, cmd, settings in (
                ("native", [exe], standalone_environment()),
                ("jit", [bit, "run", opt, *FLAGS, "--project", app / "bit.project", "--"], env)):
            report = json.loads(run(["test", opt, *FLAGS, "--" + mode, "--json"], root / "userstore"))
            assert report["passed"] and not report["failed"], report
            work = root / (mode + opt)
            work.mkdir()
            exercise(cmd, settings, work)
            print(mode, opt, "restart, commit failure, rollback, concurrent update and deletion passed", flush=True)
    assert all(path.read_bytes() == original for path, original in locks.items())


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("run without -O to enable database assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, default=EXAMPLES)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sunbit users ") as tmp:
        check(args.exe.resolve(strict=True), args.examples.resolve(strict=True), Path(tmp).resolve())

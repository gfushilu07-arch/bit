"""Replay the user API contract against a local service or the offline Sunbit codec."""
import argparse
from dataclasses import dataclass
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile

from release_target import standalone_environment

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
FLAGS = ["--locked", "--offline"]
PROJECTS = ("userapi", "http1server", "http1", "url", "httproute", "userd", "blobput/sqlite", "userstore", "workpool")


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


@dataclass(frozen=True)
class Case:
    method: str
    path: str
    data: bytes
    status: int
    result: str
    expected: bytes
    row: tuple = ()
    media: str = "application/json"

    def check(self, status, body, rows):
        if status != self.status or body != self.expected or rows != ([self.row] if self.row else []):
            raise AssertionError((self.method, self.path, self.status, status, self.expected, body, self.row, rows))


def cases():
    v1 = (7, '李"一\\', 1)
    v2 = (7, "新用户", 2)
    post = encode(dict(id=7, name=v1[1]))
    put = encode(dict(name=v2[1], version=1))
    first = encode(dict(id=7, name=v1[1], version=1))
    second = encode(dict(id=7, name=v2[1], version=2))
    yield Case("GET", "/health", b"", 200, "Healthy", b'{"ok":true}')
    yield Case("GET", "/users/7", b"", 404, "NotFound", b'{"error":"not_found"}')
    yield Case("POST", "/users", b"{", 400, "Invalid", b'{"error":"invalid_request"}')
    yield Case("POST", "/users", b" " * 4097, 413, "TooLarge", b'{"error":"too_large"}')
    yield Case("POST", "/users", post, 415, "MediaType", b'{"error":"media_type"}', media="text/plain")
    yield Case("GET", "/users", b"", 405, "Method", b'{"error":"method_not_allowed"}')
    yield Case("POST", "/users", post, 201, "Created", first, v1)
    yield Case("POST", "/users", post, 409, "Duplicate", b'{"error":"duplicate_id"}', v1)
    yield Case("GET", "/users/7", b"", 200, "Ok", first, v1)
    yield Case("PUT", "/users/7", put, 200, "Ok", second, v2)
    yield Case("PUT", "/users/7", put, 409, "Conflict", b'{"error":"version_conflict"}', v2)
    yield Case("GET", "/users/7", b"", 200, "Ok", second, v2)
    yield Case("DELETE", "/users/7", b"", 204, "Deleted", b"")
    yield Case("GET", "/users/7", b"", 404, "NotFound", b'{"error":"not_found"}')


def replay(port, database, sequence):
    """Use a fresh connection per operation, with an independent read-only database observer."""
    db = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        for c in sequence:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                fields = {"Connection": "close"}
                if c.data:
                    fields["Content-Type"] = c.media
                conn.request(c.method, c.path, c.data or None, fields)
                response = conn.getresponse()
                body = response.read()
                headers = response.headers
                length = None if c.status == 204 else [str(len(c.expected))]
                if (response.version != 11 or headers.get_all("Content-Length") != length
                        or "Transfer-Encoding" in headers
                        or (c.status != 204 and headers.get_content_type() != "application/json")
                        or (c.status == 405 and headers.get_all("Allow") != ["POST"])):
                    raise AssertionError((c, response.status, headers))
                c.check(response.status, body, db.execute("SELECT id,name,version FROM users ORDER BY id").fetchall())
            finally:
                conn.close()
    finally:
        db.close()


def offline(bit, examples, root):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(SUNBIT_HOME=str(root / "empty home"), GIT_ALLOW_PROTOCOL="")
    for name in PROJECTS:
        shutil.copytree(examples / name, root / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    locks = {p: p.read_bytes() for p in root.rglob("bit.lock")}
    app = root / "probe"
    app.mkdir()
    (app / "bit.project").write_text('format = 1;\nname = "probe";\nentry = "main.goose";\n'
        'paths = [["userapi","../userapi"],["http1server","../http1server"],'
        '["http1","../http1"],["url","../url"]];\n', encoding="utf-8")
    src = r'''
import userapi;
import http1server;
fn emit(result: userapi::Result, version: i64) {
    var p = userapi::Profile { id: 7, version: version };
    if version == 1 { p.name.append("李\"一\\"); } else { p.name.append("新用户"); }
    print(userapi::status(result), " ", userapi::body(userapi::Reply { result: result, profile: p }));
}
fn main() {
    var old = http1server::Parser {};
    http1server::feed(old, "POST /users HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n{}");
    assert(http1server::finish(old) == http1server::State.Method);
'''
    sequence = list(cases()) + [
        Case("POST", "/users", b"", 503, "Busy", b'{"error":"busy"}'),
        Case("POST", "/users", b"", 504, "Unknown", b'{"error":"outcome_unknown"}')]
    for c in sequence:
        src += f"    emit(userapi::Result.{c.result}, {c.row[-1] if c.row else 0});\n"
    (app / "main.goose").write_text(src + "}\n", encoding="utf-8")

    def run(cmd, cwd=app, settings=env):
        r = subprocess.run(cmd, cwd=cwd, env=settings, capture_output=True, timeout=120)
        if r.returncode:
            raise AssertionError((cmd, r.returncode, r.stdout, r.stderr))
        return r.stdout

    run([bit, "lock", "--offline"])
    locks[app / "bit.lock"] = (app / "bit.lock").read_bytes()
    run([bit, "check", *FLAGS])
    exe = root / ("probe-bin" + bit.suffix)
    for opt in ("-O0", "-O2"):
        run([bit, "build", *FLAGS, opt, "-o", exe])
        for backend in ("--jit", "--native"):
            for name in ("userapi", "httproute", "userd", "workpool"):
                report = json.loads(run([bit, "test", *FLAGS, opt, backend, "--json"], root / name))
                if not report["passed"] or report["failed"]:
                    raise AssertionError((name, report))
            output = run([bit, "run", *FLAGS, opt]) if backend == "--jit" else run([exe], root, standalone_environment())
            want = b"".join(str(c.status).encode() + b" " + c.expected + b"\n" for c in sequence)
            if output != want:
                raise AssertionError((output, want))
            print(opt, backend, len(sequence), "user responses and legacy GET boundary passed")
    for path, original in locks.items():
        if path.read_bytes() != original:
            raise AssertionError(f"modified lock {path}")
    c = next(c for c in sequence if c.status == 201)
    c.check(201, c.expected, [c.row])
    for changed in [(200, c.expected, [c.row]), (201, c.expected + b" ", [c.row]), (201, c.expected, [])]:
        try:
            c.check(*changed)
        except AssertionError:
            continue
        raise AssertionError("mutated status, body or database accepted")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, default=EXAMPLES)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sunbit api ") as tmp:
        offline(args.exe.resolve(strict=True), args.examples.resolve(strict=True), Path(tmp).resolve())

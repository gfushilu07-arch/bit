"""Check the independent HTTP/1.1 package against CPython using only in-memory responses."""
import argparse
import http.client
import io
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from release_target import standalone_environment

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
NEXT = b"HTTP/1.1 204 No Content\r\n\r\n"
CASES = (
    b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\na\x00\xffb" + NEXT,
    b"HTTP/1.1 200 OK\r\ncontent-length:\t00\r\n\r\n" + NEXT,
    b"HTTP/1.1 204 No Content\r\nX-Empty:\r\n\r\n" + NEXT,
    b"HTTP/1.1 304 Not Modified\r\nContent-Length: 4242\r\n\r\n" + NEXT,
    b"HTTP/1.1 304 Not Modified\r\nContent-Encoding: gzip\r\nContent-Length: 17\r\n\r\n" + NEXT,
    b"HTTP/1.1 200 OK\r\nConnection: Upgrade\r\nUpgrade: h2c\r\nContent-Length: 2\r\n\r\nok" + NEXT,
    b"HTTP/1.1 426 Upgrade Required\r\nConnection: Upgrade\r\nUpgrade: h2c\r\nContent-Length: 0\r\n\r\n" + NEXT,
    b"HTTP/1.1 205 Reset Content\r\nContent-Length: 0\r\n\r\n" + NEXT,
    b"HTTP/1.1 103 Early Hints\r\nLink: </a>\r\n\r\n" + NEXT,
    b"HTTP/1.1 302 Found\r\nLocation: /b\r\nContent-Length: 1\r\n\r\n!" + NEXT,
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: Chunked\r\n\r\n"
    b"1;k=v\r\na\r\nA\r\n0123456789\r\n0\r\nX-Final: done\r\n\r\n" + NEXT,
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n" + NEXT,
    b"HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\nabc\r\n\x00\xff",
    b"HTTP/1.1 200 OK\r\n\r\n",
)


class MemorySocket(io.BytesIO):
    def makefile(self, *args):
        return self

    def close(self):
        # Let the test inspect the stream position after HTTPResponse closes its reader.
        pass


def reference(wire):
    stream = MemorySocket(wire)
    with http.client.HTTPResponse(stream, method="GET") as response:
        response.begin()
        body = response.read()
        used = stream.tell()
        return response.status, body, used, stream.read()


def literal(data):
    return '"' + ''.join(f'\\x{b:02x}' for b in data) + '"'


# Verify the count independently for each feed, including a partial last fragment.
ORACLE = '''
import http1;
import std;

fn push(p: http1::Parser&, piece: const u8[:], expected: i64) {
    let before = p.consumed;
    let used = http1::feed(p, piece);
    assert(used == min(piece.len, expected - before) && p.consumed == before + used);
}

fn verify(wire: const u8[:], status: i64, body: const u8[:], used: i64, suffix: const u8[:]) {
    for cut in wire.len + 2 {
        var p = http1::Parser {};
        if cut > wire.len {
            for i in wire.len { push(p, wire[i..i + 1], used); }
        } else {
            push(p, wire[..cut], used);
            push(p, wire[cut..], used);
        }
        if suffix.len > 0 { assert(p.state == http1::State.Done); }
        else { assert(p.state == http1::State.More); }
        assert(http1::finish(p) == http1::State.Done && p.status == status);
        assert(used == p.consumed && p.body == body && wire[p.consumed..] == suffix);
    }
}

fn main() {
'''

ESCAPE = r'''
import http1;
fn invalid() -> const u8[:] {
    var p = http1::Parser {};
    http1::feed(p, "HTTP/1.1 204 Empty\r\nX-Foo: bar\r\n\r\n");
    let value, ok = http1::header(p, "x-foo");
    return value;
}
fn main() { print(invalid()); }
'''


def run(cmd, root, env, code=0, out=None, error=None):
    result = subprocess.run(cmd, cwd=root, env=env, capture_output=True, timeout=120)
    if (result.returncode != code or (out is not None and result.stdout != out)
            or (error is not None and error not in result.stderr)):
        raise AssertionError((cmd, result.returncode, result.stdout, result.stderr))
    return result


def check(bit, examples, root):
    env = dict(os.environ, SUNBIT_HOME=str(root / "home"))
    for key in ("SUNBIT_CACHE_DIR", "GOOSE_STDLIB", "GOOSE_TCCLIB"):
        env.pop(key, None)
    package, demo = root / "http1", root / "httpread"
    for project in (package, demo):
        shutil.copytree(examples / project.name, project, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    locks = {p / "bit.lock": (p / "bit.lock").read_bytes() for p in (package, demo)}
    flags = ["--offline", "--locked", "--project"]
    tests = [*flags, package / "bit.project"]
    app = [*flags, demo / "bit.project"]
    run([bit, "check", *app], root, env)
    cases = [(wire, *reference(wire)) for wire in CASES]
    calls = [f"    verify({literal(w)}, {status}, {literal(body)}, {n}, {literal(rest)});"
             for w, status, body, n, rest in cases]
    (package / "tests/reference_test.goose").write_text(ORACLE + "\n".join(calls) + "\n}\n", encoding="utf-8")
    exe = demo / ("httpread" + bit.suffix)
    source = root / "wire.http"
    for opt in ("-O0", "-O2"):
        run([bit, "build", opt, *app, "-o", exe], root, env)
        for native in (False, True):
            backend = ["--native"] if native else ["--jit"]
            r = run([bit, "test", opt, *backend, *tests], root, env)
            if b"ok tests/reference_test.goose" not in r.stdout:
                raise AssertionError((r.stdout, r.stderr))
            cmd, runtime = ([exe], standalone_environment()) if native else ([bit, "run", opt, *app, "--"], env)
            for wire, status, body, n, rest in cases:
                source.write_bytes(wire)
                r = run([*cmd, source], root, runtime, out=f"{status} {n}\n".encode() + body)
                if r.stderr:
                    raise AssertionError(r.stderr)
            source.write_bytes(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\n\r\nab")
            run([*cmd, source], root, runtime, code=1, out=b"", error=b"State.Truncated")
            print(opt, backend[0], len(cases), "CPython comparisons, all splits and CLI passed", flush=True)
    (demo / "main.goose").write_text(ESCAPE, encoding="utf-8")
    run([bit, "check", *app], root, env, code=1, error=b"returning a reference rooted in p.text")
    for path, original in locks.items():
        if path.read_bytes() != original:
            raise AssertionError(f"lock changed: {path}")
    print("Borrow escape rejected and both offline locks unchanged")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--examples", type=Path, default=EXAMPLES)
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="sunbit http ") as folder:
        check(args.exe.resolve(), args.examples.resolve(), Path(folder))

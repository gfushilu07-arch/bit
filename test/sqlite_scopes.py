"""Exercise the actual SQLite wrapper with a counting ABI and CLI/LSP diagnostics."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from release_target import standalone_environment

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "runtime/fixtures"
sys.path.insert(0, str(HERE.parent / "scripts"))
import toolchain as tc
from extern_dylib import LIB_PREFIX, LIB_SUFFIX
from lsp_protocol import Client, uri_of


def rejected_sources():
    # Check only. No program that attempts to release a handle twice is executed.
    for view, call, owner in (
        ("Database", 'sqlite::with_database("db", true)', "connection_owner"),
        ("Statement", 'sqlite::with_statement(db, "SELECT 1")', "statement_owner"),
    ):
        body = f"{call} {{ saved.push(it); sqlite::Status {{}} }}"
        if view == "Statement":
            body = 'sqlite::with_database("db", true) { let db = it; ' + body + ' }'
        yield (f"import sqlite;\nvar saved: sqlite::{view}[>..] = [];\n"
               f"fn main() {{\n    let r = {body};\n    assert(r.code == 0);\n}}\n",
               f"rooted at {owner}", 4)

    for kind, release in (("StatementOwner", "finalize_statement"), ("ConnectionOwner", "close_connection")):
        yield (f"import sqlite;\ntrusted fn fixture() -> linear sqlite::{kind} {{ "
               f"return sqlite::{kind} {{ handle: 42 }}; }}\nfn main() {{\n    let owner = fixture();\n"
               f"    sqlite::{release}(owner);\n    sqlite::{release}(owner);\n}}\n",
               "owner was consumed at", 6)

    yield ('''import sqlite;
fn main() {
    let r = sqlite::with_database("db", true) {
        sqlite::with_statement(it, "SELECT 1") {
            sqlite::finalize_statement(it);
            sqlite::Status {}
        }
    };
    assert(r.code == 0);
}
''', "cannot pass sqlite::Statement as linear sqlite::StatementOwner", 5)

    yield ('''import sqlite;
fn main() {
    let r = sqlite::with_database("db", true) {
        let bad = sqlite::Statement { owner: it.owner, db: it };
        sqlite::Status {}
    };
    assert(r.code == 0);
}
''', "StatementOwner&, got const sqlite::ConnectionOwner&", 4)


def check_diagnostics(bit, project, env):
    entry = project / "main.goose"
    source = entry.read_text(encoding="utf-8")
    uri = uri_of(entry)
    client = Client(bit, project)
    try:
        client.request("initialize", {"capabilities": {},
                       "workspaceFolders": [{"uri": uri_of(project), "name": project.name}]})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri, "languageId": "goose", "version": 1, "text": source}}, request=False)
        for version, (bad, reason, line) in enumerate(rejected_sources(), 2):
            entry.write_text(bad, encoding="utf-8")
            check = subprocess.run([bit, "check", "--locked", "--offline", "--diagnostics", "json"],
                                   cwd=project, env=env, capture_output=True, timeout=30)
            if check.returncode != 1 or check.stderr:
                raise AssertionError(check)
            errors = [d for d in json.loads(check.stdout) if d["severity"] == "error"]
            if (len(errors) != 1 or errors[0]["line"] != line or reason not in errors[0]["message"]
                    or (project / errors[0]["file"]).resolve() != entry):
                raise AssertionError((reason, errors))
            error = errors[0]
            # Fixtures are ASCII. CLI coordinates are one-based, LSP is zero-based.
            start = {"line": line - 1, "character": error["col"] - 1}
            client.send("textDocument/didChange", {"textDocument": {"uri": uri, "version": version},
                        "contentChanges": [{"text": bad}]}, request=False)
            client.request("workspace/symbol", {"query": "sqlite"})
            diagnostics = client.published.get(uri.lower(), [])
            if not any(d["severity"] == 1 and d["range"]["start"] == start and reason in d["message"]
                       for d in diagnostics):
                raise AssertionError((reason, start, diagnostics))
        entry.write_text(source, encoding="utf-8")
        client.send("textDocument/didChange", {"textDocument": {"uri": uri, "version": version + 1},
                    "contentChanges": [{"text": source}]}, request=False)
        client.request("workspace/symbol", {"query": "sqlite"})
        if client.published.get(uri.lower()):
            raise AssertionError(client.published[uri.lower()])
        client.request("shutdown", None)
        client.send("exit", None, request=False)
        if client.p.wait(timeout=10):
            raise RuntimeError(client.p.stderr.read())
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait()


def check_scopes(bit, work, env):
    project = work.resolve() / "scopes"
    shutil.copytree(work / "blobput", project, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    lock = project / "bit.lock"
    original = lock.read_bytes()
    check_diagnostics(bit, project, env)
    # Override the dynamic library in the temporary copy only. Use the same
    # package source and lock as blobput, including when testing an archive.
    lib = project / (LIB_PREFIX + "scope_probe" + LIB_SUFFIX)
    cc = tc.test_cc(os.environ.get("GOOSE_CC") or "native")
    ok, log = cc.compile_shared(FIXTURES / "sqlite_scopes.c", lib, opt=1)
    if not ok:
        raise RuntimeError(log)
    # Both modules declare sqlite3, including a probe-only symbol in main.
    for sidecar in ("main.build", "sqlite/sqlite.build"):
        (project / sidecar).write_text(f'dylibs = ["sqlite3=./{lib.name}"];\n', encoding="utf-8")
    shutil.copyfile(FIXTURES / "sqlite_scopes.goose", project / "main.goose")
    # Open, Prepare, Data count, column Value, Bind, Finalize, Close.
    # Transaction start and Rollback surround the statement, in that order.
    expected = [b"OPDDDVBDDVDFC", b"OPFC", b"O", b"OC", b"OPC", b"OPC", b"OTPFRC"]
    app = project / ("scope" + bit.suffix)
    for opt in ("-O0", "-O2"):
        flags = [opt, "--locked", "--offline"]
        subprocess.run([bit, "build", *flags, "-o", app], cwd=project, env=env, check=True, timeout=120)
        for cmd, runtime in (([app], standalone_environment()), ([bit, "run", *flags], env)):
            result = subprocess.run(cmd, cwd=project, env=runtime, capture_output=True, timeout=45)
            if result.returncode or result.stderr or result.stdout.splitlines() != expected:
                raise AssertionError((cmd, result.returncode, result.stdout, result.stderr))
    if lock.read_bytes() != original:
        raise AssertionError("scope checks changed the project lock")
    print("SQLite: CLI/LSP borrow diagnostics and seven resource traces passed on native and JIT at -O0/-O2")

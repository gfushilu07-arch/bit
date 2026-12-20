"""Thread, queue and workpool diagnostics, and logstore's owned query across backends."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "scripts")]
from lsp_protocol import Client, uri_of

# Put non-ASCII text before each token under test so all three column units differ.
MARK = "/* 中🌱 */ "
QUERY = """struct Filter { /* 中🌱 */ level: const u8[:] }
struct Query { code: i64, /* 中🌱 */ filter: Filter }
"""
VALUE = 'Query { code: 7, filter: Filter { level: "warn" } }'
BORROW = "Query.filter.level (const u8[:]) is a borrowed slice"


def profile(owned, send):
    # userd validates a borrowed name before copying it into a bounded value.
    # Exercise the alternative of owning exactly the decoded bytes.
    kind = "u8[]" if owned else "const u8[:]"
    name = "let owned: u8[] = text;" if owned else ""
    value = "copy(owned)" if owned else "text"
    return f'''import workpool;
import userapi;
struct Writer {{}}
struct Profile {{ id: i64, version: i64, {MARK}name: {kind} }}
struct Command {{ action: userapi::Action, {MARK}profile: Profile }}
struct Request {{ deadline: i64, {MARK}command: Command }}
fn submit(text: const u8[:]) {{
    assert(userapi::valid_name(text));
    {name}
    let request = Request {{ deadline: 100, command: Command {{ action: userapi::Action.Update,
        profile: Profile {{ id: 7, version: 1, name: {value} }} }} }};
    workpool::{send}(Writer {{}}, workpool::Ticket {{ id: 1 }}, request);
}}
fn main() {{ submit("A李"); }}
'''


def cases():
    def worker(t):
        return f"thread_fn worker({MARK}q: {t}) {{}}\n"

    def main(body=""):
        return "fn main() { " + body + " }\n"

    yield worker("const u8[:]") + main(), "q", "is a borrowed slice", ""
    yield "import model;\n" + worker("Query") + main(), "q", BORROW, "filter level"
    # A spawn and the independent check of worker must give a single diagnostic.
    yield QUERY + worker("Query") + main(f"thread_spawn(worker, {VALUE});"), "q", BORROW, "filter level"
    box = "struct Box<T> { /* 中🌱 */ data: T }\n"
    yield (QUERY + box + worker("Box<Query>") + main(), "q",
           "Box<Query>.data.filter.level (const u8[:]) is a borrowed slice", "data filter level")
    message = "enum Message { Empty, Find { /* 中🌱 */ items: Query[2] } }\n"
    yield (QUERY + message + worker("Message") + main(), "q",
           "Message.Find.items[].filter.level (const u8[:]) is a borrowed slice", "items filter level")
    variant = "enum Task { Skip { other: i64[:] }, Find { /* 中🌱 */ input: Query } }\n"
    yield (QUERY + variant + worker("Task.Find") + main(), "q",
           "Task.Find.input.filter.level (const u8[:]) is a borrowed slice", "input filter level")
    yield QUERY + worker("Query[2]") + main(), "q", "Query[].filter.level (const u8[:])", "filter level"
    for op in ("qput(value)", "qget<Query>()", "qpoll<Query>()", "qlimit<Query>(2)"):
        before = f"let value = {VALUE}; " if op.startswith("qput") else ""
        yield QUERY + main(before + MARK + op + ";"), op, BORROW, "filter level"
    send = "fn send<T>(value: T) { /* 中🌱 */ qput(value); }\n"
    yield QUERY + send + main(f"send({VALUE});"), "qput(value)", BORROW, "filter level"
    yield "import file;\n" + worker("linear file::Reader") + main(), "q", "owns a resource", ""
    readers = "import file;\nstruct Readers { /* 中🌱 */ src: linear file::Reader, dst: linear file::Reader }\n"
    yield (readers + main(MARK + "qget<Readers>();"), "qget<Readers>()",
           "Readers.src (linear file::Reader) owns a resource", "src")
    yield worker("linear u64") + main(), "q", "is linear and cannot be copied", ""
    yield worker("i64&") + main(), "q", "is a reference to borrowed storage", ""
    node = "struct Node { /* 中🌱 */ link: Node&<u32 in pool> }\nvar pool: Node[>..] = [];\n"
    yield node + worker("Node") + main(), "q", "is a relative reference", "link"
    idx = "var pool: i64[>..] = [];\nstruct Pos { /* 中🌱 */ offset: u32 in pool }\n"
    yield idx + main(MARK + "qget<Pos>();"), "qget<Pos>()", "Pos.offset (u32 in pool) is an index", "offset"
    # Queue copies do not consume their input. Separately check the old
    # binding of a moved owner, a second release and an escaping local view.
    resource = "import file;\nfn run(src: linear file::Reader) {\n"
    yield (resource + "let dst = take src; var buf: u8[>..] = [];\n"
           f"file::read_into({MARK}src, buf); file::close(take dst);\n}}\n" + main(),
           "src", "resource src was already moved", "")
    yield (resource + f"file::close(take src); file::close(take {MARK}src);\n}}\n" + main(),
           "src", "resource src was already moved", "")
    escape = "return Profile { name: local[..] }"
    yield ("struct Profile { name: const u8[:] }\nfn decode() -> Profile {\n"
           f"var local: u8[>..] = []; {MARK}{escape};\n}}\n" + main(),
           escape, "returning a reference rooted in local", "")
    yield ("struct Record { /* 中🌱 */ name: u8[:] }\n"
           f"thread_fn worker({MARK}record: Record) {{ record.name[0] = 1; }}\n" + main(),
           "record", "Record.name (u8[:]) is a borrowed slice", "name")
    # A local take can move the entire owner, but qput copies its argument.
    owner = "import slice_pool;\nstruct Payload { /* 中🌱 */ data: linear u8[:] }\n"
    handoff = "qput(take(owner))"
    yield (owner + main("var bytes = slice_pool<u8> {}; var owner = Payload { data: bytes.take_slice(3) }; "
                        f"owner.data[0] = 65; {MARK}{handoff};"),
           handoff, "Payload.data (linear u8[:]) is linear and cannot be copied between threads", "data")
    # A snapshot may be sent, but even after sending it the local view
    # cannot itself be sent. Releasing consumes the original linear claim.
    sent = ("var bytes = slice_pool<u8> {}; let s = bytes.take_slice(3); "
            "let alias = s[..]; let packet: u8[] = alias; assert(qput(packet)); bytes.release(s); ")
    yield ("import slice_pool;\n" + main(sent + MARK + "qput(alias);"),
           "qput(alias)", "is a borrowed slice", "")
    for use in ("print({}s[0]);", "bytes.release({}s);"):
        yield ("import slice_pool;\n" + main(sent + use.format(MARK)), "s", "s was consumed", "")
    # Leave the original reproducer open for the final edit to the field.
    yield QUERY + worker("Query") + main(), "q", BORROW, "filter level"


def check_range(path, source, token, item, location, encoding, offset=None):
    start = source.index(MARK + token) + len(MARK) if offset is None else offset
    before = source[:start]
    line = before.count("\n")
    prefix = before.rsplit("\n", 1)[-1]
    col = len(prefix.encode()) + 1
    assert Path(item["file"]).resolve() == path, item
    assert (item["line"], item["col"], item["endLine"], item["endCol"]) == (
        line + 1, col, line + 1, col + len(token.encode())), item

    def position(text):
        width = len(text.encode()) if encoding == "utf-8" else len(text.encode("utf-16-le")) // 2
        return {"line": line, "character": width}

    assert location == {"uri": uri_of(path), "range": {
        "start": position(prefix), "end": position(prefix + token)}}, (encoding, token, location)


def check_cli(bit, path, source, bad):
    path.write_text(source, encoding="utf-8")
    cmd = [bit, "check", path]
    plain = subprocess.run(cmd, capture_output=True, timeout=30)
    data = subprocess.run([*cmd, "--diagnostics", "json"], capture_output=True, timeout=30)
    assert plain.returncode == data.returncode == int(bad) and not plain.stdout and not data.stderr, (plain, data)
    diagnostics = json.loads(data.stdout)
    assert plain.stderr.decode().splitlines() == [line for d in diagnostics for line in d["text"].splitlines()], plain
    if not bad:
        assert diagnostics == [], diagnostics
        return
    item, = diagnostics
    assert item["severity"] == "error", item
    return item


def check_editor(bit, work, checks, encoding):
    path = work / "query.goose"
    uri = uri_of(path)
    pool = work / "workpool.goose"
    client = Client(bit, work)
    try:
        caps = {"textDocument": {"publishDiagnostics": {"relatedInformation": True}}}
        if encoding == "utf-8":
            caps["general"] = {"positionEncodings": ["utf-8"]}
        init = client.request("initialize", {"capabilities": caps,
                              "workspaceFolders": [{"uri": uri_of(work), "name": work.name}]})
        assert init["capabilities"]["positionEncoding"] == encoding, init
        client.send("initialized", {}, request=False)
        for version, (source, token, item, fields) in enumerate(checks, 1):
            doc = {"uri": uri, "version": version}
            if version == 1:
                client.send("textDocument/didOpen", {"textDocument": {
                    **doc, "languageId": "goose", "text": source}}, request=False)
            else:
                client.send("textDocument/didChange", {"textDocument": doc,
                            "contentChanges": [{"text": source}]}, request=False)
            client.request("workspace/symbol", {"query": "finish"})
            # Generic queue errors belong to the package's qput, while
            # most of the field declarations belong to the caller.
            imported = source.startswith("import workpool;")
            target = pool if imported else path
            published = client.published[uri_of(target).lower()]
            if imported:
                assert not client.published[uri.lower()], client.published
            if item is None:
                assert not published, published
                continue
            diag, = published
            message = item["message"]
            if os.name == "nt" and path.drive.endswith(":"):
                # A consumed binding names the input file. The CLI echoes
                # argv while the LSP opens the same file via its file URI.
                message = message.replace(str(path), path.drive.lower() + path.as_posix()[2:])
            assert diag["severity"] == 1 and diag["message"] == message, (diag, item)
            location = {"uri": uri_of(target), "range": diag["range"]}
            if imported:
                library = pool.read_text(encoding="utf-8")
                start = library.index("qput(", library.index(f"fn {token}<"))
                call = library[start:library.index(");", start)]
                check_range(pool, library, call, item, location, encoding, start)
            else:
                check_range(path, source, token, item, location, encoding)
            notes = [n for n in item.get("related", []) if n["message"].startswith("field '")]
            related = [n for n in diag.get("relatedInformation", []) if n["message"].startswith("field '")]
            assert len(notes) == len(related) == len(fields), (item, diag)
            for name, note, info in zip(fields, notes, related):
                label = f"field '{name}' declared at "
                assert note["message"].startswith(label) and info["message"].startswith(label), (note, info)
                if imported and name == "data":
                    start = library.index("data:", library.index("struct Envelope<"))
                    check_range(pool, library, name, note, info["location"], encoding, start)
                elif source.startswith("import model;"):
                    check_range(work / "model.goose", QUERY, name, note, info["location"], encoding)
                else:
                    check_range(path, source, name, note, info["location"], encoding)
    finally:
        client.request("shutdown", None)
        client.send("exit", request=False)
        if client.p.wait(timeout=30):
            raise RuntimeError(client.p.stderr.read())


def check_query(bit, work):
    source = HERE / "runtime/fixtures/logstore_query.goose"
    native = work / ("query.exe" if os.name == "nt" else "query")
    env = dict(os.environ, SUNBIT_HOME=str(work / "cache"), SUNBIT_CACHE_DIR="")
    limit = "x" * 32
    rows = ["error", "warn", "error", "错误", limit, ""]
    for opt in ("-O0", "-O2"):
        subprocess.run([bit, "build", opt, source, "-o", native], check=True, cwd=work, env=env, timeout=90)
        for cmd in ([native], [bit, "run", opt, source, "--"]):
            for level in ("error", "err", "错误", "", limit, limit + "x", "错" * 11):
                p = subprocess.run([*cmd, level, *rows], cwd=work, env=env, capture_output=True, timeout=30)
                expected = ((2, b"", b"level exceeds 32 bytes\n") if len(level.encode()) > 32 else
                            (0, f"{rows.count(level)}\n".encode(), b""))
                assert (p.returncode, p.stdout, p.stderr) == expected, (p, expected)
        print(f"{opt} logstore query passed on JIT and native")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--examples", type=Path, default=HERE.parent / "examples",
                        help="examples directory containing the workpool and userapi modules")
    inputs.add_argument("--logstore-only", action="store_true",
                        help="replay diagnostics for candidates predating workpool::send_copy")
    args = parser.parse_args()
    bit = args.exe.resolve()
    with TemporaryDirectory(prefix="sunbit thread diagnostics ") as tmp:
        work = Path(tmp).resolve()
        if not args.logstore_only:
            for module in ("workpool", "userapi"):
                source = args.examples / module / (module + ".goose")
                if not source.is_file():
                    parser.error(f"missing example module: {source}")
                shutil.copyfile(source, work / source.name)
        path = work / "query.goose"
        (work / "model.goose").write_text(QUERY, encoding="utf-8")
        checks = []
        for source, token, reason, fields in cases():
            item = check_cli(bit, path, source, True)
            assert reason in item["message"], item
            checks.append((source, token, item, fields.split()))
        fixed = checks[-1][0].replace("const u8[:]", "u8[32], length: i64")
        check_cli(bit, path, fixed, False)
        checks.append((fixed, None, None, []))
        if not args.logstore_only:
            for send in ("send", "send_copy"):
                source = profile(False, send)
                item = check_cli(bit, path, source, True)
                field = "workpool::Envelope<Writer, Request>.data.command.profile.name"
                assert f"{field} (const u8[:]) is a borrowed slice" in item["message"], item
                checks.append((source, send, item, ["data", "command", "profile", "name"]))
            fixed = profile(True, "send_copy")
            check_cli(bit, path, fixed, False)
            checks.append((fixed, None, None, []))
        for encoding in ("utf-16", "utf-8"):
            check_editor(bit, work, checks, encoding)
        edits = sum(item is None for _, _, item, _ in checks)
        print(f"CLI, JSON and LSP (UTF-16/UTF-8) passed with {len(checks) - edits} rejections, "
              f"{edits} clean {'edit' if edits == 1 else 'edits'}")
        check_query(bit, work)


if __name__ == "__main__":
    main()

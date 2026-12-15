"""Thread and queue copy diagnostics, and logstore's owned query across backends."""
import argparse
import json
import os
from pathlib import Path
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
    # Leave the original reproducer open for the final edit to the field.
    yield QUERY + worker("Query") + main(), "q", BORROW, "filter level"


def check_range(path, source, token, item, location, encoding):
    before, _ = source.split(MARK + token, 1)
    line = before.count("\n")
    prefix = before.rsplit("\n", 1)[-1] + MARK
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
            published = client.published[uri.lower()]
            if item is None:
                assert not published, published
                continue
            diag, = published
            assert diag["severity"] == 1 and diag["message"] == item["message"], (diag, item)
            check_range(path, source, token, item, {"uri": uri, "range": diag["range"]}, encoding)
            notes = [n for n in item.get("related", []) if n["message"].startswith("field '")]
            related = [n for n in diag.get("relatedInformation", []) if n["message"].startswith("field '")]
            assert len(notes) == len(related) == len(fields), (item, diag)
            for name, note, info in zip(fields, notes, related):
                label = f"field '{name}' declared at "
                assert note["message"].startswith(label) and info["message"].startswith(label), (note, info)
                if source.startswith("import model;"):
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
    bit = parser.parse_args().exe.resolve()
    with TemporaryDirectory(prefix="sunbit thread diagnostics ") as tmp:
        work = Path(tmp).resolve()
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
        for encoding in ("utf-16", "utf-8"):
            check_editor(bit, work, checks, encoding)
        print(f"{len(checks) - 1} rejected copies and a clean edit passed on CLI, JSON and LSP (UTF-16/UTF-8)")
        check_query(bit, work)


if __name__ == "__main__":
    main()

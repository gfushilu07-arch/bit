"""Source-level API queries with the real project resolver and an offline consumer."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from project_edit import definition
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
from project_snapshot import git, hide_git, isolated, run


LIB = """namespace calc;
import extra;
// 答案 🌲
// ```sunbit
// import calc;
// fn main() { print(calc::answer()); }
// ```
fn answer() -> i64 { return 42; }
fn answer(n: i64) -> i64 { return n; }
fn identity<T>(x: const T&) -> T { return x; }
struct Pair<T> {
    // First.
    a: T,
    b: T,
}
enum Color { Red, Gray { value: u8 } }
type Count = i64;
export "calc_c" fn c_calc(x: i64) -> i64 { return x; }
const PI: f64 = 3.14;
"""
EXTRA = """namespace other;
/* 中文 */ fn answer() -> i64 { return 0; }
fn file::finish_open() -> i64 { return 3; }
fn ::answer() -> i64 { return 1; }
// ~~~text
// ```sunbit
// Not a runnable example.
// ```
// ~~~
// ````text
// ```
// ````
// ```goose
// fn main() { print(7); }
// `````
// ```sunbit
// Missing the end.
fn fenced() {}
fn main() {}
"""


def check(bit, work, stdlib):
    env = isolated(work)
    offline = dict(env, GIT_ALLOW_PROTOCOL="")
    lib, client = work / "我的 库", work / "应用 app"

    def command(*args):
        return run(env, work, bit, *args)

    assert b"bit doc" in command("help", "doc") == command("doc", "--help")
    assert b"bit doc" not in run(env, work, bit.with_name("goose" + bit.suffix), "help")
    for args in (["--project"], ["--json", "--json"], ["--std", "../std"], ["--std", "io", "--vendored"],
                 ["--std", "std", "--package", "lib"], ["--package", "x", "--package", "x"], ["a", "b"]):
        assert not run(env, work, bit, "doc", *args, error=b"bit doc:")
    assert not run(env, work, bit, "doc", "--std", "missing", "--json", error=b"no standard module")
    for name in ("FILE", "File", "NeT", "TASK"):
        assert not run(env, work, bit, "doc", "--std", name, "--json", error=b"no standard module")

    assert not run(env, work, bit, "doc", "--std", "slice_pool_internal", "--json",
                   error=b"no public standard module")

    # An explicitly selected older library cannot borrow new modules from
    # the build tree. A command line override takes priority over the env.
    old = work / "old stdlib"
    old.mkdir()
    (old / "std.goose").touch()
    probe = work / "probe.goose"
    probe.write_text("import datetime;\nfn main() {}\n", encoding="ascii")
    pinned = dict(env, GOOSE_STDLIB=str(old))
    run(pinned, work, bit, "doc", "--std", "datetime", "--json", error=b"no standard module datetime")
    run(pinned, work, bit, "check", probe, error=b"cannot find the module datetime")
    run(pinned, work, bit, "check", "--stdlib", stdlib, probe)
    run(dict(env, GOOSE_STDLIB=str(stdlib)), work, bit, "check", "--stdlib", old, probe,
        error=b"cannot find the module datetime")

    def std(module, symbol):
        doc = json.loads(command("doc", "--std", module, symbol, "--json"))
        assert (doc["format"], doc["scope"], doc["package"]) == (1, "std", module)
        assert all(i["file"] == module + ".goose" for i in doc["items"])
        return doc["items"]

    assert [i["params"][0]["type"] for i in std("file", "close")] == ["linear Reader", "linear Writer"]
    read, = std("file", "read_into")
    assert [p["type"] for p in read["params"]] == ["const Reader&", "u8[>..]&", "i64"]
    assert read["params"][-1]["optional"] and read["returns"] == ["i64"]
    assert std("channel", "bounded")[0]["returns"] == ["linear Sender<T>", "linear Receiver<T>"]
    assert len(std("net", "net::connect")) == 2
    for operation in ("read_exact", "write_all"):
        variants = std("net", operation)
        assert len(variants) == 2 and all(v["params"][0]["type"] == "const Socket&" for v in variants)
        assert sorted(len(v["generics"]) for v in variants) == [0, 1]
    assert len(std("file", "Reader")) == 1
    assert [i["name"] for i in std("std", "valid")] == ["utf8::valid"]
    assert [i["name"] for i in std("slice_pool", "slice_pool")] == ["slice_pool", "slice_pool.items"]
    assert std("regex", "Captures.slots")[0]["kind"] == "field"
    joins = std("path", "join")
    assert len(joins) == 2 and all(i["returns"] == ["u8[>..]", "bool"] for i in joins)
    assert all(i["returns"] == ["const u8[:]", "bool"] for i in std("path", "parent"))
    example, = (s for item in joins for s in item["examples"])
    (work / "path_example.goose").write_bytes(example.encode())
    assert command("run", "path_example.goose").splitlines() == [b"app/bit.project"]
    parse, = std("datetime", "parse_rfc3339")
    assert parse["returns"] == ["Timestamp", "bool"]
    assert std("datetime", "format_rfc3339")[0]["returns"] == ["u8[..35]", "bool"]
    example, = parse["examples"]
    (work / "datetime_example.goose").write_bytes(example.encode())
    assert command("run", "datetime_example.goose").splitlines() == [b"1970-01-01T00:00:00Z"]
    for module, hidden in (("datetime", "year_start"), ("file", "native_open"), ("file", "finish_open"), ("file", "Reader.token"),
                           ("task", "enter"), ("channel", "message_width"), ("net", "backend"),
                           ("net", "reading_exact"), ("net", "writing_all"), ("net", "collect_into"),
                           ("io", "backend"), ("io", "Payload"), ("task", "Wait.IO"),
                           ("std", "float_text::bits_of"), ("std", "utf8::scan"), ("std", "sort_heap"),
                           ("json", "decode_string"), ("regex", "Regex.prog"), ("slice_pool", "slice_pool.tree"),
                           ("slot_pool", "slot_pool_detail::free_slot"), ("os", "os_dir_entry_bytes"),
                           ("process", "capture_managed_bytes"), ("net", "Hostname"), ("path", "windows_paths")):
        assert not run(env, work, bit, "doc", "--std", module, hidden, "--json", error=b"no visible declaration")

    command("init", "--lib", "--name", "calc", lib)
    entry, extra = lib / "calc.goose", lib / "extra.goose"
    generated, = json.loads(run(offline, lib, bit, "doc", "answer", "--json"))["items"]
    assert generated["examples"] == ["import calc;\nfn main() { print(calc::answer()); }\n"]
    entry.write_bytes(LIB.replace("\n", "\r\n").encode())
    extra.write_bytes(EXTRA.encode())
    # Unreachable files and tests do not contribute to the interface.
    (lib / "ignored.goose").write_bytes(b"not a module!")
    command("check", "--project", lib / "bit.project", "--locked", "--offline")

    def files(root):
        return {name: (root / name).read_bytes() for name in ("bit.lock", "bit.project")}

    before = files(lib)

    def query(*args):
        return json.loads(run(offline, lib, bit, "doc", *args, "--json"))["items"]

    full = query()
    assert full == query("--locked", "--offline")
    assert [(i["file"], i["line"], i["column"]) for i in full] == sorted(
        (i["file"], i["line"], i["column"]) for i in full)
    assert all(i["name"] != "main" for i in full)
    for i in full:
        line = (lib / i["file"]).read_bytes().splitlines()[i["line"] - 1]
        assert line[i["column"] - 1:].startswith(i["name"].split("::")[-1].split(".")[-1].encode()), i
    first, second, other, global_fn = query("answer")
    assert [first, second] == query("calc::answer")
    assert other["name"] == "other::answer" and [global_fn] == query("::answer")
    assert first["doc"].startswith("答案 🌲\n") and second["doc"] == "" and second["examples"] == []
    assert first["signature"] == "fn calc::answer() -> i64" and first["returns"] == ["i64"]
    assert second["params"] == [dict(name="n", type="i64", var=False, optional=False)]
    assert "c_export" not in first and query("c_calc")[0]["c_export"] == "calc_c"
    assert query("identity")[0]["signature"] == "fn calc::identity<T>(x: const T&) -> T"
    assert query("identity")[0]["generics"] == query("Pair")[0]["generics"] == [{"name": "T"}]
    assert query("Pair")[1]["doc"] == "First."
    assert [i["kind"] for i in query("Color.Gray")] == ["variant", "field"]
    assert query("Count")[0]["signature"] == "type calc::Count = i64"
    assert query("PI")[0]["kind"] == "const"
    assert query("file::finish_open")[0]["file"] == "extra.goose"
    assert query("fenced")[0]["examples"] == ["fn main() { print(7); }\n"]
    assert not run(offline, lib, bit, "doc", "ignored", "--json", error=b"no visible declaration")
    text = command("doc", "--project", lib / "bit.project", "calc::answer").decode()
    assert first["signature"] in text and "答案 🌲" in text and "other::answer" not in text
    assert files(lib) == before

    # Compile the example as a consumer, and compare the identifier with LSP.
    example, = first["examples"]
    assert first["examples"] == generated["examples"]
    command("init", client)
    source = client / "main.goose"
    source.write_bytes(example.encode())
    run(offline, client, bit, "add", "calc", "--path", "../" + lib.name, "--offline")
    pos = definition(bit, client, offline, source, entry)
    assert pos == dict(line=first["line"] - 1, character=first["column"] - 1), pos
    assert run(offline, client, bit, "run", "--locked", "--offline").splitlines() == [b"42"]
    binary = work / ("example" + bit.suffix)
    run(offline, client, bit, "build", "--locked", "--offline", "-o", binary)
    assert run(offline, work, binary).splitlines() == [b"42"]

    def dependency(settings, *args, error=None):
        return run(settings, work, bit, "doc", "--project", client / "bit.project",
                   "--json", "--package", "calc", *args, error=error)

    snapshot = files(client)
    path_report = dependency(offline)
    assert json.loads(path_report) == dict(format=1, scope="package", package="calc", items=full)
    assert files(client) == snapshot
    command("init", "--lib", "fixture")
    run(offline, client, bit, "add", "fixture", "--test", "--path", "../fixture", "--offline")
    scoped = files(client)
    assert not run(offline, client, bit, "doc", "--package", "fixture", "--json", error=b"no package")
    assert dependency(offline) == path_report and files(client) == scoped
    assert not run(offline, client, bit, "doc", "--package", "missing", "--json", error=b"no package")
    main, = json.loads(run(offline, client, bit, "doc", "--json"))["items"]
    assert main["name"] == "main" and main["returns"] is None
    git(env, lib, "init", "-q", "--object-format=sha1")
    git(env, lib, "add", "-f", entry.name, extra.name)
    git(env, lib, "commit", "-qm", "Test library")
    commit = git(env, lib, "rev-parse", "HEAD")
    client = work / "git client"
    command("init", client)
    (client / "main.goose").write_bytes(example.encode())
    run(env, client, bit, "add", "calc", "--git", lib.as_uri(), "--rev", commit)
    snapshot = files(client)
    assert dependency(offline) == path_report == dependency(offline)
    empty = dict(env, SUNBIT_CACHE_DIR=str(work / "empty"))
    # The repository is reachable over file://, so fetching would succeed.
    assert not dependency(empty, error=b"bit fetch") and not (work / "empty").exists()
    run(offline, client, bit, "vendor", "--locked", "--offline", "--output", "导出 dir")
    hidden = hide_git(empty, work)
    option = "--vendored=导出 dir"
    assert dependency(hidden, option) == path_report == dependency(hidden, option)
    assert not (work / "trace").exists()
    exported, = (client / "导出 dir/src").glob("*/calc.goose")
    exported.write_bytes(b"// changed\n")
    assert not dependency(hidden, option, error=b"bit vendor")
    assert files(client) == snapshot and files(lib) == before
    lock = client / "bit.lock"
    lock.unlink()
    assert not dependency(env, error=b"missing") and not lock.exists()
    print("Interface docs: stdlib, source signatures, example, LSP, path, locked Git and vendor passed")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("interface checks require Python assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--unpacked", action="store_true", help="use only the standard library beside bit")
    args = parser.parse_args()
    bit = args.exe.resolve(strict=True)
    root = bit.parent if args.unpacked else Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="Sunbit doc ") as tmp:
        check(bit, Path(tmp).resolve(), root / "stdlib")

"""Exercise the two compiler entry points from outside the toolchain directory."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from lsp_protocol import Client, uri_of
from toolchain import EXE_SUFFIX


def check_borrow_locations(bit, cwd, run, client):
    source = (cwd / "borrow.goose").resolve()
    body = """fn main() {
    var line: u8[..4] = "old";
    var parts: const u8[:][1] = [line];
    {
        var spare,
            /* 🦆 */ line: u8[..4] = "a", "new";
        let view: const u8[:] = line;
        guard view.len > 0 else { return; }
        parts[0] = view;
    /* 🦆 */ }
}
"""
    expected = [("borrowed storage 'line' declared", 6, "line"),
                ("longer-lived destination 'parts' declared", 3, "parts"),
                ("scope of 'line' ends", 10, "}")]
    check_borrow_error(bit, source, run, client, body, "rooted at line", 9, expected)

    source = (cwd / "return_from.goose").resolve()
    body = """fn outer(s: const u8[:]) -> const u8[:] {
    fn leave() {
        /* 🦆 */ var scratch: u8[1] = [66];
        /* 🦆 */ return scratch[..] from outer;
    }
    leave();
    return s;
}
fn main() { print(outer("A")); }
"""
    expected = [("borrowed storage 'scratch' declared", 3, "scratch"),
                ("scope of 'scratch' ends", 5, "}")]
    cli, lsp = check_borrow_error(bit, source, run, client, body, "rooted in scratch", 4, expected)
    prefix = body.splitlines()[3].split("return", 1)[0]
    assert cli["col"] == len(prefix.encode()) + 1, cli
    assert lsp["range"]["start"] == {"line": 3, "character": len(prefix.encode("utf-16-le")) // 2}, lsp
    uri = uri_of(source)
    client.send("textDocument/didChange", {
        "textDocument": {"uri": uri, "version": 2},
        "contentChanges": [{"text": body.replace("scratch[..]", "s[..]")}]}, request=False)
    client.diagnostics_for(uri, lambda ds: not ds)

    fixture = Path(__file__).resolve().parent / "errors_tc" / "from_recursive_replaced.goose"
    check_borrow_error(bit, (cwd / fixture.name).resolve(), run, client, fixture.read_text(encoding="utf-8"),
                       "returned through recursive walk", 4,
                       [("this call changes the storage passed to s", 6, "walk")])


def check_borrow_error(bit, source, run, client, body, message, error_line, expected):
    source.write_text(body, encoding="utf-8")
    cli, = json.loads(run([bit, "check", "--diagnostics", "json", source], status=1))
    assert cli["line"] == error_line and message in cli["message"], cli
    uri = uri_of(source)
    client.send("textDocument/didOpen", {"textDocument": {
        "uri": uri, "languageId": "goose", "version": 1, "text": body}}, request=False)
    lsp, = client.diagnostics_for(uri, lambda ds: any(d["message"] == cli["message"] for d in ds))
    for i, (label, line, token) in enumerate(expected):
        note = cli["related"][i]
        prefix = body.splitlines()[line - 1].split(token, 1)[0]
        assert note["message"].startswith(label) and note["message"] in cli["text"], note
        assert Path(note["file"]).resolve() == source and note["line"] == line, note
        assert note["col"] == len(prefix.encode()) + 1, note
        related = lsp["relatedInformation"][i]
        start = related["location"]["range"]["start"]
        assert related["location"]["uri"] == uri and related["message"].startswith(label), related
        assert start == {"line": line - 1, "character": len(prefix.encode("utf-16-le")) // 2}, related
    return cli, lsp


def check_diagnostic(bit, cwd, run):
    source = cwd / "diagnostic.goose"
    line = '\tlet text = "é🦆"; print(missing);'
    body = f"fn main() {{\n{line}\n}}\n"
    source.write_text(body, encoding="utf-8")
    prefix = line[:line.index("missing")]
    items = json.loads(run([bit, "check", "--diagnostics", "json", source], status=1))
    cli = next(item for item in items if "missing" in item["message"])
    assert (cli["line"], cli["col"]) == (2, len(prefix.encode()) + 1), cli

    client = Client(bit, cwd)
    try:
        client.request("initialize", {"processId": None, "rootUri": uri_of(cwd), "capabilities": {}})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri_of(source), "languageId": "goose", "version": 1, "text": body}}, request=False)
        reported = client.diagnostics_for(uri_of(source))
        lsp = next(item for item in reported if "missing" in item["message"])
        assert lsp["range"]["start"] == {"line": 1, "character": len(prefix.encode("utf-16-le")) // 2}, lsp
        check_borrow_locations(bit, cwd, run, client)
        client.shutdown(timeout=30)
    finally:
        client.close()


def check_profiles(command, source, binary, run):
    profiles = (["--profile", "dev-fast"], ["--profile", "small"])

    def build(flags, *args):
        # Windows discovery can select a gcc-style driver ahead of vcvars.
        cc = ["--cc", "msvc"] if os.name == "nt" and "small" in flags else []
        return run([command, "build", *cc, *flags, *args])

    for flags in (["--profile"], ["--profile", "other"]):
        run([command, "build", source.name, *flags], status=1, stderr_contains="--profile dev-fast")
    for profile in profiles:
        for other in profiles:
            run([command, "build", source.name, *profile, *other], status=1, stderr_contains="--profile")
        for option in ("--debug", "-g", "--debug-info", "--shared", "--standalone", "--jit"):
            for flags in ([option, *profile], [*profile, option]):
                run([command, "build", *flags, source.name], status=1, stderr_contains="cannot be combined")
        for verb in ("run", "check", "toolchain"):
            run([command, verb, *profile, source.name], status=1, stderr_contains="--profile")
        assert run([command, "run", source.name, "--", *profile]) == f"hello\n--profile\n{profile[1]}\n"

        # The language-level inliner is independent of the host C profile.
        for level in ("-O0", "-O1", "-O2"):
            flags = [level, *profile] if level == "-O0" else [*profile, level]
            stats = build(flags, "--stats", "-o", binary, source.name)
            assert f"optimized {level}:" in stats, stats
            assert run([binary]) == "hello\n"

    # Release overflow wraps, but a zero divisor must still fail.
    fixture = source.with_name("arithmetic.goose")
    fixture.write_text("""import os;
fn main() {
    var values: i32[>..] = [2000000000, 1000000000, 0];
    if args().len == 1 { print(values[0] + values[1]); }
    else { print(values[0] / values[2]); }
}
""", encoding="utf-8")
    for flags in ([], ["-O0"], *profiles):
        build(flags, "-o", binary, fixture.name)
        assert run([binary]) == "-1294967296\n"
        assert run([binary, "zero"], status=1, stderr_contains="division by zero") == ""

    # Stop before code generation on a different program and verify that
    # no profile reuses the stale C from the previous build.
    fixture.write_text('fn main() { print("changed"); }\n', encoding="utf-8")
    unopened = source.with_name("unopened" + EXE_SUFFIX)
    for flags in ([], *profiles):
        for inspect in ("--parse", "--tokens", "--dump", "--dump-docs", "--check"):
            output = run([command, "build", *flags, inspect, "--cc", "sunbit-no-such-cc",
                          "-o", unopened, fixture.name])
            assert "built " not in output and not unopened.exists(), (inspect, output)


def check(bin_dir, root, *, unpacked):
    bit, goose = (bin_dir / (name + EXE_SUFFIX) for name in ("bit", "goose"))
    cwd = root / "client project"
    cwd.mkdir()
    profile = root / "home"
    profile.mkdir()
    env = {**os.environ, "SUNBIT_HOME": str(root / "bit cache"), "GOOSE_HOME": str(root / "goose cache")}
    env.pop("SUNBIT_CACHE_DIR", None)
    env.pop("GOOSE_STDLIB", None)
    env.pop("GOOSE_CC", None)

    def run(args, status=0, environ=env, stderr_contains=None):
        proc = subprocess.run(args, cwd=cwd, env=environ, text=True, encoding="utf-8",
                              capture_output=True, timeout=120)
        assert proc.returncode == status, (args, proc.returncode, proc.stdout, proc.stderr)
        if stderr_contains:
            assert stderr_contains in proc.stderr, proc.stderr
        return proc.stdout

    version = run([bit, "version"])
    assert version.startswith("bit lang ") and "Goose baseline 052dc6ff" in version, version
    assert run([bit, "--version"]) == version
    assert run([goose, "version"]).startswith("goose ")
    for command, variable, default in ((bit, "SUNBIT_HOME", ".sunbit"), (goose, "GOOSE_HOME", ".goose")):
        help_text = run([command, "help"])
        assert f"usage: {command.stem} " in help_text and variable in help_text, help_text
        assert f"~/{default}" in help_text and "file.goose" in help_text
        language = "bit lang" if command == bit else "Goose"
        assert f"Rewrite {language} files" in help_text, help_text
        run_help = run([command, "help", "run"])
        build_help = run([command, "help", "build"])
        for name in ("dev-fast", "small"):
            assert f"--profile {name}" in build_help, build_help
        assert "--profile" not in run_help
        assert f"under {command.stem} run the {language} frames" in run_help, run_help
        assert "without an external C compiler" in run_help, run_help
        assert f"Use {command.stem} build for C initialization hooks" in run_help, run_help
        manual = run([command, "help", "--man"])
        assert manual.startswith(f".TH {command.stem.upper()} 1") and f"{language} Manual" in manual
        assert "@language@" not in manual and "Sunbit" not in manual
        assert Path(json.loads(run([command, "toolchain", "--json"]))["home"]) == Path(env[variable])
        fallback = {**env, "HOME": str(profile), "USERPROFILE": str(profile)}
        del fallback[variable]
        assert Path(json.loads(run([command, "toolchain", "--json"], environ=fallback))["home"]) == profile / default

    if os.name != "nt":
        # Exercise the real driver with the bytes printed by a localized cl.
        cl = cwd / "cl"
        banner = "用于 x64 的 Microsoft (R) C/C++ 优化编译器 19.44.35224 版"
        cl.write_bytes(f"#!/bin/sh\necho '{banner}' >&2\n".encode("gbk"))
        cl.chmod(0o755)
        cc = json.loads(run([bit, "toolchain", "--cc", str(cl), "--json"]))["cc"]
        assert cc["version"] == "19.44.35224" and cc["id"].startswith("msvc-19.44.35224-"), cc

    source = cwd / "hello.goose"
    source.write_text('import os;\nfn main() { assert(is_dir(".")); print("hello"); '
                      'let a = args(); for i in a.len { if i > 0 { print(a[i]); } } }\n', encoding="utf-8")
    run([bit, "check", source.name])
    if unpacked:
        # A developer's checkout may still be present on the build machine.
        # The release must diagnose a missing stdlib even on that machine.
        isolated = cwd / "isolated" / "a" / "b" / "bin"
        isolated.mkdir(parents=True)
        lone_bit = shutil.copy2(bit, isolated)
        run([lone_bit, "check", source.name], status=1, stderr_contains="found no standard library")
        run([lone_bit, "check", "--stdlib", bin_dir / "stdlib", source.name])
    assert run([bit, "run", source.name]) == "hello\n"
    binary = cwd / ("hello" + EXE_SUFFIX)
    run([bit, "build", "-o", binary, source.name])
    assert (Path(env["SUNBIT_HOME"]) / "build").is_dir()
    assert not (Path(env["GOOSE_HOME"]) / "build").exists()
    assert run([binary]) == "hello\n"
    arguments = ["中文 🦆", "", 'a"b', "with space\\"]
    expected = "hello\n" + "".join(arg + "\n" for arg in arguments)
    assert run([binary, *arguments]) == expected
    assert run([bit, "run", source.name, "--", *arguments]) == expected
    for command in (bit, goose):
        check_profiles(command, source, binary, run)
    run([bit, "build", "--cc", "sunbit-no-such-cc", source.name], status=1,
        stderr_contains="sunbit-no-such-cc")
    check_diagnostic(bit, cwd, run)
    if os.name == "nt":
        from windows_toolchain_home import check_msvc_home
        check_msvc_home(bit, goose, root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir", type=Path, required=True, help="the build or unpacked toolchain directory")
    parser.add_argument("--unpacked", action="store_true", help="also check that the release has no build-time stdlib fallback")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sunbit cli ") as temp:
        check(args.bin_dir.resolve(), Path(temp), unpacked=args.unpacked)
    print("bit lang CLI checks passed")

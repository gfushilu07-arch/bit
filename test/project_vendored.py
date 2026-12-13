"""Consume the SUNB-51/52 fixtures with the normal compiler and independent LSP."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

from project_vendor_format import check_boundaries, discard, exercise, locked_sources, verify
from project_vendor_delivery import delivery
from project_snapshot import git, hide_git, isolated, package, project, run
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from lsp_protocol import Client, uri_of


def editor(bit, env, app, other, directory, cli=False):
    options = ("--vendored=" + directory,) if cli else ()
    with patch.dict(os.environ, env, clear=True):
        client = Client(bit, app.parent, *options)

    def send(method, params):
        client.send(method, params, request=False)

    def folder(path):
        return {"name": path.name, "uri": uri_of(path)}

    def configure(value):
        send("workspace/didChangeConfiguration", {"settings": {"sunbit": {"vendored": value}}})

    def changed(path):
        send("workspace/didChangeWatchedFiles", {"changes": [{"uri": uri_of(path), "type": 2}]})

    def open_doc(file, text=None):
        send("textDocument/didOpen", {"textDocument": {"uri": uri_of(file), "languageId": "goose",
             "version": 1, "text": text if text is not None else file.read_text(encoding="utf-8")}})

    def definition(file, target, text=None):
        line = (text or file.read_text(encoding="utf-8")).splitlines()[1]
        result = client.request("textDocument/definition", {"textDocument": {"uri": uri_of(file)},
                                "position": {"line": 1, "character": line.index("value")}})
        if target:
            assert result and result["uri"] == uri_of(target), (file, result, client.published)
            assert not client.published.get(uri_of(file).lower()), client.published
        else:
            assert not result, (file, result)

    main, test = app / "main.goose", app / "tests/value_test.goose"
    exported = app / directory
    extra = next((exported / "src").glob("*/extra.goose"))
    helper = next((exported / "src").glob("*/helper.goose"))
    manifest = uri_of(app / "bit.project").lower()
    try:
        init = {} if cli else {"vendored": directory, "entryFiles": [str(main)]}
        client.request("initialize", {"processId": None, "capabilities": {},
                       "workspaceFolders": [folder(app)], "initializationOptions": init})
        send("initialized", {})
        open_doc(main)
        open_doc(test)
        definition(main, extra)
        definition(test, helper)
        if not cli:
            forbidden = main.read_text().replace("extra", "helper")
            send("textDocument/didChange", {"textDocument": {"uri": uri_of(main), "version": 2},
                 "contentChanges": [{"text": forbidden}]})
            definition(main, None, forbidden)
            assert any("test-only package" in d["message"] for d in client.published[uri_of(main).lower()])
            send("textDocument/didChange", {"textDocument": {"uri": uri_of(main), "version": 3},
                 "contentChanges": [{"text": main.read_text()}]})
            definition(main, extra)

            # Unsaved dependency text must not change the verified project.
            open_doc(extra, "namespace extra;\nfn different() -> i32 { return 9; }\n")
            definition(main, extra)
            send("textDocument/didClose", {"textDocument": {"uri": uri_of(extra)}})
            # The proof file is not an imported source. Both roots still
            # need to invalidate their old definitions and recover on repair.
            proof = exported / "objects" / helper.parent.name
            original = proof.read_bytes()
            proof.write_bytes(original + b"x")
            changed(proof)
            definition(main, None)
            definition(test, None)
            assert any("bit vendor --locked" in d["message"] for d in client.published[manifest])
            proof.write_bytes(original)
            changed(proof)
            definition(main, extra)
            definition(test, helper)
            assert not client.published.get(manifest), client.published

            configure("missing")
            definition(main, None)
            configure("")
            definition(test, None)
            assert any("nonempty directory" in d["message"] for d in client.published[manifest])
            configure(False)
            definition(main, None)
            configure(directory)
            definition(test, helper)
            definition(main, extra)

            send("workspace/didChangeWorkspaceFolders", {"event": {
                "removed": [folder(app)], "added": [folder(other)]}})
            definition(test, None)
            configure(True)
            open_doc(other / "main.goose")
            definition(other / "main.goose", next((other / "vendor/src").glob("*/extra.goose")))
            send("workspace/didChangeWorkspaceFolders", {"event": {
                "removed": [folder(other)], "added": [folder(app)]}})
            definition(main, None)
            configure(directory)
            definition(main, extra)
            definition(test, helper)
        client.request("shutdown", None)
        send("exit", None)
        assert client.p.wait(timeout=10) == 0
    finally:
        if client.p.poll() is None:
            client.p.kill()
            client.p.wait()


def mirrors(bit, work):
    work.mkdir()
    env = isolated(work)
    package(env, work, "one")
    source, mirror = work / "one", work / "mirror"
    (source / "two.goose").write_bytes(b"namespace two;\nfn value() -> i32 { return 1; }\n")
    git(env, source, "add", ".")
    git(env, source, "commit", "-qm", "both entry files")
    oid = git(env, source, "rev-parse", "HEAD")
    git(env, work, "clone", "-q", source.as_uri(), "mirror")
    # URL order is the reverse of package name order.
    app, duplicate = project(work, [["one", source.as_uri(), oid], ["two", mirror.as_uri(), oid]])
    manifest = duplicate / "bit.project"
    manifest.write_text(manifest.read_text().replace(mirror.as_uri(), source.as_uri()))
    run(env, duplicate, bit, "lock", error=b"have the same root")
    run(env, app, bit, "lock")
    assert run(env, app, bit, "run", "--offline").strip() == b"2"
    lock, nodes = locked_sources(bit, app / "bit.project", env)
    run(env, app, bit, "vendor", "--locked", "--offline")
    assert verify(app / "vendor", lock, nodes) == (2, 2)
    offline = hide_git(dict(env, SUNBIT_CACHE_DIR=str(work / "cold")), work)
    assert run(offline, app, bit, "run", "--vendored").strip() == b"2"
    assert b"1 passed" in run(offline, app, bit, "test", "--vendored")
    (app / "vendor/src" / (oid + "-2") / "one.goose").write_bytes(b"damaged")
    failure = run(offline, app, bit, "check", "--vendored", error=b"one at " + oid.encode())
    assert not failure and not (work / "trace").exists()
    print("Repository mirrors retain separate roots and share verified objects", flush=True)


def consume(bit, work):
    reports = json.loads((work / "report.json").read_bytes())
    assert not (work / "repos").exists() and not (work / "cache").exists()
    env = isolated(work)
    cache = work / "unused-cache"
    offline = hide_git(dict(env, SUNBIT_CACHE_DIR=str(cache), SUNBIT_HOME=str(work / "clean-home")), work)
    app = work / "format3"
    directory = "离线 依赖"
    (app / "vendor").rename(app / directory)
    selection = "--vendored=" + directory

    def flags(case):
        return ("--project", case / "bit.project", selection if case == app else "--vendored")

    for verb in ("check", "run", "build", "test", "lsp"):
        assert b"--vendored" in run(offline, work, bit, "help", verb)
    for invalid in (("check", "--vendored="), ("check", "--vendored", "--vendored=x"),
                    ("check", "--vendored", "main.goose"), ("fetch", "--vendored"),
                    ("lock", "--vendored"), ("test", "--vendored=", "--list")):
        run(offline, app, bit, *invalid, error=b"--vendored")
    run(offline, work, bit, "check", *flags(app))
    # These workers need neither the package cache nor native output storage.
    bad_cache = dict(offline, SUNBIT_CACHE_DIR="relative-cache")
    assert b"value_test.goose" in run(bad_cache, work, bit, "test", *flags(app), "--list")
    assert b"1 passed, 0 failed" in run(bad_cache, work, bit, "test", *flags(app), "--jit")
    run(bad_cache, work, bit, "test", *flags(app), "--native", error=b"SUNBIT_CACHE_DIR")
    assert not cache.exists()
    editor(bit, offline, app, work / "format2", directory)
    editor(bit, offline, app, work / "format2", directory, cli=True)
    assert not cache.exists(), "reading exports created a package or build cache"
    print("Offline CLI and LSP definition, scope, buffer, configuration and folder checks passed", flush=True)

    for version, report in reports.items():
        case = work / ("format" + version)
        opts = flags(case)
        run(offline, work, bit, "check", *opts)
        assert run(offline, work, bit, "run", *opts).strip().decode() == report["output"]
        program = work / ("program" + version + (".exe" if os.name == "nt" else ""))
        run(offline, work, bit, "build", *opts, "-o", program)
        assert run(offline, work, program).strip().decode() == report["output"]
        for backend in ("jit", "native"):
            result = run(offline, work, bit, "test", *opts, "--" + backend)
            assert result.decode().splitlines()[-1] == report["tests"][backend], result
        assert hashlib.sha256((case / "bit.lock").read_bytes()).hexdigest() == report["lock_sha256"]
        print(f"format {version}: verified check, JIT, binary, JIT/native tests and original lock", flush=True)

    absolute = "--vendored=" + str(app / directory)
    listing = run(offline, app, bit, "test", absolute, "--list", "--json")
    assert b"tests/value_test.goose" in listing, listing
    result = run(offline, app, bit, "test", absolute, "tests/value_test.goose", "--json")
    assert b"tests/value_test.goose" in result
    run(offline, work / "ranged", bit, "check", "--vendored")
    source = app / "main.goose"
    original = source.read_bytes()
    source.write_bytes(original.replace(b"extra", b"helper"))
    run(offline, app, bit, "check", selection, error=b"test-only package")
    source.write_bytes(original)
    assert not (cache / "pkg").exists()
    assert not (work / "trace").exists()

    # A valid populated cache must never mask a damaged or absent export.
    warm = dict(env, SUNBIT_CACHE_DIR=str(work / "retired-cache"))
    run(warm, app, bit, "check", "--offline")
    traced = dict(warm, GIT_TRACE2_EVENT=(work / "trace").as_posix())
    for case, opt, reason in ((app, "--vendored", "expected directory"),
                              (app, "--vendored=../format2/vendor", "bit.lock mismatch"),
                              (work / "changed", "--vendored", "commit does not match")):
        proc = subprocess.run([bit, "check", opt, "--diagnostics", "json"], cwd=case,
                              env=traced, capture_output=True, timeout=60)
        assert proc.returncode == 1, proc
        details = str(json.loads(proc.stdout))
        for token in ("extra", "vendor", "bit vendor --locked", reason):
            assert token in details, (token, details)
    target = next((app / directory / "src").glob("*/extra.goose"))
    raw = target.read_bytes()
    target.write_bytes(raw.replace(b"return 1", b"return 9"))
    for verb in ("check", "run", "build", "test"):
        run(traced, app, bit, verb, selection, error=b"blob does not match")
    target.write_bytes(raw)
    run(traced, app, bit, "check", selection)
    assert not (work / "trace").exists()
    run(warm, app, bit, "check", "--offline")
    print("No Git calls, package cache reads or fallback for selected exports. Ordinary resolution restored.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    parser.add_argument("--delivery", action="store_true", help="exercise independent copies and failure recovery")
    parser.add_argument("--other-volume", type=Path, help="require delivery onto this other filesystem")
    parser.add_argument("--restore-to", type=Path, help="recover lost POSIX modes through a tar on the other volume")
    parser.add_argument("--previous-exe", type=Path, help="recheck the original locks with this older bit")
    args = parser.parse_args()
    bit = args.exe.resolve()
    check_boundaries()
    work = Path(tempfile.mkdtemp(prefix="sb53-")).resolve()
    try:
        exercise(bit, work)
        if args.delivery or args.other_volume or args.restore_to or args.previous_exe:
            delivery(bit, work, args.other_volume, args.restore_to,
                     args.previous_exe.resolve() if args.previous_exe else None)
        consume(bit, work)
        mirrors(bit, work / "mirrors")
    finally:
        discard(work)

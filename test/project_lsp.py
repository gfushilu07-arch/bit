"""Verify project roots and offline source resolution through bit lsp."""
import argparse
import os
from pathlib import Path
import json
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from lsp_protocol import Client, uri_of


def check_stdlib_reset(bit, work):
    # Use the same open buffer across both changes. An empty setting must
    # restore the startup --stdlib, including when it differs from the env.
    full = Path(__file__).resolve().parents[1] / "stdlib"
    old = work / "older stdlib"
    old.mkdir()
    (old / "std.goose").touch()
    doc = work / "stamp.goose"
    body = "import datetime;\nfn main() { let t = datetime::now(); }\n"
    uri = uri_of(doc)
    with patch.dict(os.environ, GOOSE_STDLIB=str(old)):
        client = Client(bit, work, "--stdlib", full)
    try:
        client.request("initialize", {"capabilities": {}, "rootUri": uri_of(work)})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri, "languageId": "goose", "version": 1, "text": body}}, request=False)
        for settings, available in ((None, True), ({"stdlib": str(old)}, False),
                                    ({"entryFiles": []}, False), ({"stdlib": ""}, True)):
            if settings is not None:
                client.send("workspace/didChangeConfiguration", {"settings": {"sunbit": settings}}, request=False)
            loc = client.request("textDocument/definition", {"textDocument": {"uri": uri},
                                 "position": {"line": 1, "character": body.splitlines()[1].index("now")}})
            errors = client.published.get(uri.lower(), [])
            if available:
                assert not errors and loc and loc["uri"] == uri_of(full / "datetime.goose"), (settings, loc, errors)
            else:
                assert not loc and any("cannot find the module datetime" in e["message"] for e in errors), errors
        client.shutdown(timeout=10)
    finally:
        client.close()


def check_late_imports(bit, work):
    """Opening a module after the importer must invalidate earlier lookups, even successful ones."""
    stdlib = Path(__file__).resolve().parents[1] / "stdlib"
    for name in ("newmod", "math"):
        module = work / f"{name}.goose"
        entry = uri_of(work / "main.goose")
        client = Client(bit, work, "--stdlib", stdlib)

        def opened(uri, text):
            client.send("textDocument/didOpen", {"textDocument": {
                "uri": uri, "languageId": "goose", "version": 1, "text": text}}, request=False)

        def resolves(path):
            target = client.request("textDocument/definition", {"textDocument": {"uri": entry},
                                    "position": {"line": 0, "character": len("import ")}})
            errors = client.published[entry.lower()]
            if path is None:
                assert not target and any(f"cannot find the module {name}" in e["message"] for e in errors), errors
            else:
                assert not errors and target and target["uri"] == uri_of(path), (path, target, errors)

        try:
            client.request("initialize", {"capabilities": {}})
            client.send("initialized", {}, request=False)
            opened(entry, f"import {name};\nfn main() {{}}\n")
            fallback = stdlib / module.name if name == "math" else None
            resolves(fallback)
            opened(uri_of(module), f"namespace {name};\nfn value() -> i64 {{ 42 }}\n")
            resolves(module)
            client.send("textDocument/didClose", {"textDocument": {"uri": uri_of(module)}}, request=False)
            resolves(fallback)
            client.shutdown(timeout=10)
        finally:
            client.close()


def check(bit, work):
    folder = work / "workspace"
    folder.mkdir()
    manifest = folder / "bit.project"
    entry = folder / "app/main.goose"
    entry.parent.mkdir()
    source = "import dep;\nfn main() { print(dep::answer()); }\n"
    entry.write_text(source, encoding="utf-8")
    header = 'format = 1;\nname = "editor";\nentry = "app/main.goose";\n'
    config = header + 'paths = [["dep", "../first"], ["extra", "../extra"]];\n'
    manifest.write_text(config, encoding="utf-8")
    for name in ["first", "second", "extra"]:
        library = work / name
        library.mkdir()
        module = "extra" if name == "extra" else "dep"
        (library / f"{module}.goose").write_text(
            f"namespace {module};\nfn answer() -> i64 {{ return 42; }}\n", encoding="utf-8")

    test = folder / "tests/answer_test.goose"
    test.parent.mkdir()
    test.write_text(source, encoding="utf-8")
    test_uri = uri_of(test)
    # The query is on a different line in the unsaved buffer.
    test_source = "\n" + source

    lockfile = folder / "bit.lock"
    cache = work / "批次 cli cache"
    home = work / "cli home"

    def lock():
        subprocess.run([bit, "lock"], cwd=folder, check=True, capture_output=True,
                       env={**os.environ, "SUNBIT_HOME": str(home), "SUNBIT_CACHE_DIR": ""})
    lock()

    def run_test():
        return subprocess.run([bit, "test", "--locked", "--offline", "tests/answer_test.goose"],
                              cwd=folder, capture_output=True,
                              env={**os.environ, "SUNBIT_HOME": str(home), "SUNBIT_CACHE_DIR": ""})

    passed = run_test()
    assert passed.returncode == 0 and b"1 passed, 0 failed" in passed.stdout, passed
    with patch.dict(os.environ, SUNBIT_HOME=str(work / "empty cache"), SUNBIT_CACHE_DIR="", PATH=""):
        client = Client(bit, work)
    folder_uri, uri, manifest_uri = map(uri_of, (folder, entry, manifest))

    def definition(doc=None, text=None):
        lines = (text or (test_source if doc == test_uri else source)).splitlines()
        return client.request("textDocument/definition", {"textDocument": {"uri": doc or uri},
                              "position": {"line": len(lines) - 1, "character": lines[-1].index("answer")}})

    def points_to(directory):
        for doc in (uri, test_uri):
            location = definition(doc)
            assert location and location["uri"] == uri_of(work / directory / "dep.goose"), (doc, location)
            assert client.published[doc.lower()] == [], client.published

    def changed(file=manifest):
        client.send("workspace/didChangeWatchedFiles",
                    {"changes": [{"uri": uri_of(file), "type": 2}]}, request=False)

    def open_sources():
        client.request("initialize", {"processId": None, "capabilities": {},
                       "workspaceFolders": [{"uri": folder_uri, "name": "workspace"}],
                       "initializationOptions": {"entryFiles": [str(entry)]}})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri, "languageId": "goose", "version": 1, "text": source}}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": test_uri, "languageId": "goose", "version": 1, "text": test_source}}, request=False)

    try:
        open_sources()
        points_to("first")
        unlocked = test_source.replace("dep", "extra")
        test.write_text(unlocked, encoding="utf-8")
        denied = run_test()
        reason = "test dependency outside the application lock: extra"
        assert denied.returncode == 1 and reason.encode() in denied.stderr, denied
        client.send("textDocument/didChange", {"textDocument": {"uri": test_uri, "version": 2},
                    "contentChanges": [{"text": unlocked}]}, request=False)
        assert not definition(test_uri, unlocked)
        assert any(reason in d["message"] for d in client.published[test_uri.lower()]), client.published
        manifest.write_text(config.replace("format = 1", "format = 3") + 'test_packages = ["extra"];\n', encoding="utf-8")
        lock()
        changed()
        changed(lockfile)
        assert definition(test_uri, unlocked)["uri"] == uri_of(work / "extra/extra.goose")
        assert not client.published[test_uri.lower()] and run_test().returncode == 0
        manifest.write_text(config, encoding="utf-8")
        lock()
        changed()
        changed(lockfile)
        assert not definition(test_uri, unlocked)
        client.send("textDocument/didChange", {"textDocument": {"uri": test_uri, "version": 3},
                    "contentChanges": [{"text": test_source}]}, request=False)
        points_to("first")
        # Only immediate test entries of a selected workspace acquire its lock.
        nested = test.parent / "nested" / test.name
        nested.parent.mkdir()
        nested.write_text(source, encoding="utf-8")
        nested_uri = uri_of(nested)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": nested_uri, "languageId": "goose", "version": 1, "text": source}}, request=False)
        assert not definition(nested_uri)
        assert any("cannot find" in d["message"] for d in client.published[nested_uri.lower()])
        client.send("textDocument/didClose", {"textDocument": {"uri": nested_uri}}, request=False)

        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri_of(lockfile), "languageId": "json", "version": 1, "text": lockfile.read_text()}},
                    request=False)
        lockfile.unlink()
        changed(lockfile)
        assert not definition(test_uri)
        assert any("bit lock" in d["message"] for d in client.published[manifest_uri.lower()])
        lock()
        changed(lockfile)
        points_to("first")
        manifest.write_text(config.replace("../first", "../second"), encoding="utf-8")
        changed()
        assert not definition()
        assert not definition(test_uri)
        assert client.published[test_uri.lower()]
        assert any("stale" in d["message"] for d in client.published[uri.lower()])
        lock()
        changed(lockfile)
        points_to("second")
        manifest.write_text(config.replace("../first", "../missing"), encoding="utf-8")
        (work / "missing").mkdir()
        added = work / "missing" / "dep.goose"
        added.write_bytes((work / "first" / "dep.goose").read_bytes())
        lock()
        (work / "missing").rename(work / "not yet available")
        changed()
        assert not definition()
        assert any("not a directory" in d["message"] for d in client.published[uri.lower()])
        (work / "not yet available").rename(work / "missing")
        client.send("workspace/didChangeWatchedFiles", {"changes": [
            {"uri": uri_of(added), "type": 1}]}, request=False)
        points_to("missing")

        manifest.write_text(config.replace("format = 1", "format = 99"), encoding="utf-8")
        changed()
        assert not definition()
        assert any("format" in d["message"] for d in client.published[manifest_uri.lower()])
        assert not client.published.get(test_uri.lower()), client.published.get(test_uri.lower())
        manifest.write_text(config, encoding="utf-8")
        lock()
        changed()
        points_to("first")
        assert client.published[manifest_uri.lower()] == []

        # Keep the configured source entry usable when a folder goes away.
        descriptor = {"uri": folder_uri, "name": "workspace"}
        client.send("workspace/didChangeWorkspaceFolders",
                    {"event": {"added": [], "removed": [descriptor]}}, request=False)
        assert not definition()
        assert not definition(test_uri)
        assert any("cannot find" in d["message"] for d in client.published[test_uri.lower()])
        client.send("workspace/didChangeWorkspaceFolders",
                    {"event": {"added": [descriptor], "removed": []}}, request=False)
        points_to("first")

        # The editor process has an empty cache and no Git on PATH. An
        # unfetched source must report the offline remedy at the import.
        url = "https://example.invalid/other.git"
        oid = "1" * 40
        snapshot = json.loads(lockfile.read_bytes())
        snapshot["roots"].append("other")
        snapshot["packages"].append(dict(name="other", kind="git", url=url, ref="v1", commit=oid,
                                         objectFormat="sha1", requires=[]))
        lockfile.write_text(json.dumps(snapshot), encoding="utf-8")
        overlay = f'import other from "{url}@v1";\n' + source
        client.send("textDocument/didChange", {"textDocument": {"uri": uri, "version": 2},
                    "contentChanges": [{"text": overlay}]}, request=False)
        client.request("workspace/symbol", {"query": "answer"})
        assert any("bit fetch" in d["message"] and d["range"]["start"]["line"] == 0
                   for d in client.published[uri.lower()]), client.published
        assert not (work / "empty cache").exists()
        client.shutdown(timeout=10)
    finally:
        client.close()

    # Both the application and its test must use the validated Git checkout.
    repo = work / "first"
    with patch.dict(os.environ, SUNBIT_HOME=str(home), SUNBIT_CACHE_DIR="", GIT_ALLOW_PROTOCOL="file"):
        def select(directory):
            subprocess.run([bit, "cache", "dir", "--set", directory], cwd=folder, check=True, capture_output=True)
        select(cache)
        for args in (["init", "-q"], ["add", "dep.goose"],
                     ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "dep"]):
            subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
        manifest.write_text(header + f'git = [["dep", "{repo.as_uri()}", "HEAD"]];\n', encoding="utf-8")
        test.write_text(source, encoding="utf-8")
        lock()
        original = lockfile.read_bytes()
        oid = json.loads(original)["packages"][0]["commit"]
        checkout, = cache.glob(f"pkg/locked/*/*/*/{oid}")
        client = Client(bit, work)
        try:
            open_sources()
            points_to(checkout)
            # The next analysis must read the current setting without
            # restarting the server or fetching a missing package.
            empty = work / "switched"
            select(empty)
            changed(lockfile)
            assert not definition() and not definition(test_uri)
            assert not (empty / "pkg").exists() and not (home / "pkg").exists()
            select(cache)
            changed(lockfile)
            points_to(checkout)
            (checkout / "extra").write_bytes(b"untracked")
            changed(lockfile)
            for doc in (uri, test_uri):
                assert not definition(doc)
                assert any(oid in d["message"] and "bit fetch" in d["message"]
                           for d in client.published[doc.lower()]), client.published
            assert not checkout.with_name(oid + ".repair1").exists()
            subprocess.run([bit, "fetch", "--locked"], cwd=folder, check=True, capture_output=True)
            changed(lockfile)
            points_to(checkout.with_name(oid + ".repair1"))
            assert lockfile.read_bytes() == original
            client.shutdown(timeout=10)
        finally:
            client.close()


def check_trial_diagnostics(bit, work):
    """Compare one saved CLI project to its unsaved LSP buffers in both encodings."""
    folder = work / "字节计数 🧪"
    shutil.copytree(Path(__file__).resolve().parents[1] / "docs/trials/bytecount", folder)
    entry, counter = folder / "main.goose", folder / "counter/counter.goose"
    manifest, lockfile = folder / "bit.project", folder / "bit.lock"
    original_lock = lockfile.read_bytes()
    normal = {file: file.read_text(encoding="utf-8") for file in (entry, counter, manifest)}

    def message(item):
        # Windows file URIs normalize the drive letter. Compare only that
        # known path prefix case-insensitively; keep all diagnostic text exact.
        text = item["message"]
        path = folder.as_posix()
        if os.name == "nt" and folder.drive.endswith(":"):
            text = text.replace(path[0].lower() + path[1:], path[0].upper() + path[1:])
        return text

    def cli(code=0):
        result = subprocess.run([bit, "check", "--locked", "--offline", "--diagnostics", "json"],
                                cwd=folder, capture_output=True, timeout=30)
        assert result.returncode == code and not result.stderr, result
        diagnostics = json.loads(result.stdout)
        assert bool(diagnostics) == bool(code), diagnostics
        return diagnostics

    for encoding in ("utf-16", "utf-8"):
        client = Client(bit, work)
        versions = {}

        def edit(file, text):
            uri = uri_of(file)
            version = versions[file] = versions.get(file, 0) + 1
            if version == 1:
                client.send("textDocument/didOpen", {"textDocument": {
                    "uri": uri, "languageId": "json" if file == lockfile else "goose",
                    "version": version, "text": text}}, request=False)
            else:
                client.send("textDocument/didChange", {"textDocument": {"uri": uri, "version": version},
                            "contentChanges": [{"text": text}]}, request=False)

        def published(file, *, fresh=False):
            offset = len(client.pending)
            client.request("workspace/symbol", {"query": "finish"})
            if fresh:
                updates = client.diagnostics_since(offset, uri_of(file))
                assert updates, (file, versions)
                for params in updates:
                    if file == lockfile or file not in versions:
                        assert "version" not in params, params
                    else:
                        assert params.get("version") == versions[file], (versions[file], params)
            return client.published.get(uri_of(file).lower(), [])

        def span(text, token, line):
            start = text.splitlines()[line - 1].index(token)
            prefix = text.splitlines()[line - 1][:start]
            def width(s):
                return len(s.encode("utf-8")) if encoding == "utf-8" else len(s.encode("utf-16-le")) // 2
            return (len(prefix.encode()) + 1, {"line": line - 1, "character": width(prefix)},
                    {"line": line - 1, "character": width(prefix + token)})

        try:
            caps = {"textDocument": {"publishDiagnostics": {"relatedInformation": True, "versionSupport": True}}}
            if encoding == "utf-8":
                caps["general"] = {"positionEncodings": ["utf-8"]}
            init = client.request("initialize", {"capabilities": caps,
                                  "workspaceFolders": [{"uri": uri_of(folder), "name": folder.name}]})
            assert init["capabilities"]["positionEncoding"] == encoding, init
            client.send("initialized", {}, request=False)
            for file in (entry, counter):
                edit(file, normal[file])
            assert not published(entry) and not published(counter)
            # The temporary standalone entry must never flash import errors
            # while the project root is still waiting for its first analysis.
            initial = client.diagnostics_since(0, uri_of(entry))
            assert initial and initial[-1].get("version") == 1 and all(not p["diagnostics"] for p in initial), initial
            cli()

            # A later unsaved import also needs the project's package map
            # on its first publication, before the client has saved anything.
            module = folder / "added.goose"
            edit(entry, "import added; fn main() { print(added::answer()); }")
            assert any("cannot find the module added" in d["message"] for d in published(entry))
            offset = len(client.pending)
            edit(module, 'import counter; namespace added; fn answer() -> i64 { counter::bytes("sample.txt") }')
            assert not published(entry, fresh=True)
            updates = client.diagnostics_since(offset, uri_of(module))
            assert updates and all(not p["diagnostics"] and p.get("version") == 1 for p in updates), updates
            client.send("textDocument/didClose", {"textDocument": {"uri": uri_of(module)}}, request=False)
            del versions[module]
            edit(entry, normal[entry])
            assert not published(entry, fresh=True)

            transfer = "let n = finish(take reader);"
            moved = normal[counter].replace(transfer, transfer + "\n            /* 中🪴 */ file::close(take reader);")
            bad_borrow = normal[counter].replace("reader: linear file::Reader",
                                                 "\n          /* 中🪴 */ reader: const file::Reader&")
            imported = "/* 中🪴 */ import oracle;\n" + normal[entry]
            for file, text, token, line, label in (
                (counter, bad_borrow, "reader", next(i for i, v in enumerate(bad_borrow.splitlines(), 1)
                                                      if "reader: const file::Reader&" in v),
                 "To transfer ownership, use a linear file::Reader parameter and pass the handle with take"),
                (counter, moved, "reader", next(i for i, v in enumerate(moved.splitlines(), 1) if "中🪴" in v),
                 "resource reader was already moved"),
                (entry, imported, "import oracle;", 1, "test-only package oracle cannot be imported by the application"),
            ):
                edit(file, text)
                ls, = [d for d in published(file, fresh=True) if label in d["message"]]
                cli()  # The unsaved edit has not changed the compiler's disk input.
                file.write_text(text, encoding="utf-8")
                item, = [d for d in cli(1) if label in d["message"]]
                col, start, end = span(text, token, line)
                assert Path(item["file"]).resolve() == file and message(item) == message(ls), item
                assert (item["line"], item["col"]) == (line, col) and ls["range"]["start"] == start, (item, ls)
                if "endCol" in item:
                    assert (item["endLine"], item["endCol"]) == (line, col + len(token.encode())), item
                assert ls["range"]["end"] == end, ls
                if text == moved:
                    for prefix, anchor, word in (("previous move at ", transfer, "take reader"),
                                                 ("resource acquired at ", "Opened reader", "reader")):
                        note, = [r for r in item["related"] if r["message"].startswith(prefix)]
                        matches = [r["location"] for r in ls["relatedInformation"] if message(r) == message(note)]
                        assert len(matches) == 1, (note, ls["relatedInformation"])
                        loc, = matches
                        n = next(i for i, v in enumerate(text.splitlines(), 1) if anchor in v)
                        byte, begin, finish = span(text, word, n)
                        assert (note["line"], note["col"]) == (n, byte) and Path(note["file"]).resolve() == file, note
                        assert loc == {"uri": uri_of(file), "range": {"start": begin, "end": finish}}, loc
                edit(file, normal[file])
                assert not published(file, fresh=True)
                file.write_text(normal[file], encoding="utf-8")
                cli()

            # The key and its value can be on different lines. Editors
            # sometimes send an explicit BOM and sometimes omit it.
            for bom in ("", "\ufeff"):
                prefix = "/* 中🪴 */ "
                body = bom + prefix + "unknown_option =\n  1;\n" + normal[manifest]
                edit(manifest, body)
                diag, = published(manifest, fresh=True)
                cli()
                manifest.write_text(body, encoding="utf-8")
                err, = cli(1)
                key = "unknown_option"
                col, _, _ = span(body.removeprefix(bom), key, 1)
                _, start, end = span(body, key, 1)
                assert (folder / err["file"]).resolve() == manifest and key in err["message"], err
                assert (err.get("line"), err.get("col"), err.get("endLine"), err.get("endCol")) == (
                    1, col, 1, col + len(key)), err
                assert diag["range"] == {"start": start, "end": end}, diag
                edit(manifest, normal[manifest])
                assert not published(manifest, fresh=True)
                manifest.write_text(normal[manifest], encoding="utf-8")
                cli()

            # Closing discards a bad manifest overlay. Its disk-based clear
            # has no version, and on reopening the editor can start at 1.
            broken = normal[manifest].replace("format = 3", "format = 99")
            edit(manifest, broken)
            assert published(manifest, fresh=True)
            client.send("textDocument/didClose", {"textDocument": {"uri": uri_of(manifest)}}, request=False)
            del versions[manifest]
            assert not published(manifest, fresh=True)
            edit(manifest, broken)
            assert published(manifest, fresh=True)
            # When the project takes its entry back from a temporary
            # standalone root, even the first push must drop its import errors.
            offset = len(client.pending)
            edit(manifest, normal[manifest])
            assert not published(manifest, fresh=True)
            updates = client.diagnostics_since(offset, uri_of(entry))
            assert updates and all(not p["diagnostics"] and p.get("version") == versions[entry]
                                   for p in updates), updates

            # The lock is read only from disk. Even with an open editor
            # buffer, errors and clears must not claim its version.
            edit(lockfile, "{}")
            assert not published(lockfile)
            # The graph can also become stale after sources have been parsed.
            # Its diagnostic must not be published on the first parsed file.
            smaller = "fn main() {}\n"
            edit(entry, smaller)
            ls, = published(lockfile, fresh=True)
            assert not published(entry) and "reachable packages" in ls["message"], ls
            entry.write_text(smaller, encoding="utf-8")
            err, = cli(1)
            assert Path(err["file"]).resolve() == lockfile and message(err) == message(ls), err
            entry.write_text(normal[entry], encoding="utf-8")
            edit(entry, normal[entry])
            assert not published(lockfile, fresh=True)
            cli()

            # A manifest overlay invalidates the saved lock; diagnostics belong
            # to that lock even when no source has been parsed. Saving only
            # the manifest makes the same error visible to the CLI.
            renamed = normal[manifest].replace('"bytecount"', '"renamed"')
            edit(manifest, renamed)
            ls, = published(lockfile, fresh=True)
            assert not published(manifest) and not published(entry)
            cli()
            manifest.write_text(renamed, encoding="utf-8")
            err, = cli(1)
            assert Path(err["file"]).resolve() == lockfile and "line" not in err and "run bit lock" in err["message"], err
            origin = {"line": 0, "character": 0}
            assert message(ls) == message(err) and ls["range"] == {"start": origin, "end": origin}, ls
            subprocess.run([bit, "lock", "--offline"], cwd=folder, check=True, capture_output=True, timeout=30)
            def lock_changed(kind=2):
                client.send("workspace/didChangeWatchedFiles", {"changes": [
                    {"uri": uri_of(lockfile), "type": kind}]}, request=False)
            lock_changed()
            assert not published(lockfile, fresh=True)
            cli()
            manifest.write_text(normal[manifest], encoding="utf-8")
            edit(manifest, normal[manifest])
            lockfile.write_bytes(original_lock)
            lock_changed()
            assert not published(lockfile) and not published(entry) and not published(counter)
            cli()
            # A malformed saved lock is a file-wide diagnostic. A missing
            # lock has no document to open, so identify the project's manifest.
            for missing in (False, True):
                if missing:
                    lockfile.unlink()
                else:
                    lockfile.write_text("{}", encoding="utf-8")
                lock_changed(3 if missing else 2)
                target, other = (manifest, lockfile) if missing else (lockfile, manifest)
                ls, = published(target, fresh=True)
                err, = cli(1)
                assert not published(other) and message(err) == message(ls), ls
                assert Path(err["file"]).resolve() == target and "line" not in err, err
            lockfile.mkdir()  # A lock path which exists but cannot be read as a file.
            try:
                lock_changed(1)
                ls, = published(lockfile)
                err, = cli(1)
                assert "cannot read" in err["message"] and message(ls) == message(err), (ls, err)
                assert Path(err["file"]).resolve() == lockfile, err
            finally:
                lockfile.rmdir()
            lockfile.write_bytes(original_lock)
            lock_changed()
            assert not published(manifest) and not published(lockfile)
            cli()
            client.shutdown(timeout=10)
        finally:
            client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--trial-only", action="store_true", help="run the offline CLI/LSP diagnostic trial only")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        if not args.trial_only:
            check_stdlib_reset(args.exe.resolve(), Path(tmp).resolve())
            check_late_imports(args.exe.resolve(), Path(tmp).resolve())
            check(args.exe.resolve(), Path(tmp).resolve())
        check_trial_diagnostics(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit project LSP checks passed")

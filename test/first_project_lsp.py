"""Exercise editor changes against a newly created, locked application."""
from contextlib import closing
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from lsp_protocol import Client, _apply_edits, uri_of


def exercise_lsp(bit: Path, app: Path, env: dict) -> float:
    """Save the server's safe rename and return seconds to diagnose an unsaved typo."""
    path = app / "logic.goose"
    source = path.read_bytes().decode("utf-8")
    uri = uri_of(path)
    doc = {"uri": uri}

    def position(token):
        # The tutorial fixture is ASCII. Keep positions independent of blank lines.
        prefix = source[:source.index(token)]
        return {"line": prefix.count("\n"), "character": len(prefix.split("\n")[-1])}

    with closing(Client(bit, app, env=env)) as client:
        client.request("initialize", {"capabilities": {}, "rootUri": uri_of(app)})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            **doc, "languageId": "goose", "version": 1, "text": source}}, request=False)
        diagnostics = client.diagnostics_for(uri)
        if diagnostics:
            raise ValueError(f"unexpected initial diagnostics: {diagnostics}")

        def change(version, text):
            client.send("textDocument/didChange", {
                "textDocument": {**doc, "version": version},
                "contentChanges": [{"text": text}]}, request=False)
            return client.diagnostics_for(uri)

        broken = source.replace("min(total,", "min(missing_total,")
        start = perf_counter()
        diagnostics = change(2, broken)
        elapsed = perf_counter() - start
        if not any(d["severity"] == 1 and "missing_total" in d["message"]
                   and d["range"]["start"] == position("total,") for d in diagnostics):
            raise ValueError(f"expected a diagnostic at missing_total: {diagnostics}")
        diagnostics = change(3, source)
        if diagnostics:
            raise ValueError(f"diagnostics after correcting the typo: {diagnostics}")

        query = {"textDocument": doc, "position": position("total =")}
        refusal = client.request("textDocument/rename", {**query, "newName": "a"}, raw=True)
        error = refusal.get("error", {})
        if error.get("code") != -32803 or uri not in error.get("message", ""):
            raise ValueError(f"expected a rename conflict with parameter a: {refusal}")

        result = client.request("textDocument/rename", {**query, "newName": "result"})
        changes = result["changes"]
        if set(changes) != {uri} or len(changes[uri]) != 2:
            raise ValueError(f"expected just the local declaration and its use: {result}")
        edited = _apply_edits(source, changes[uri])
        if edited != source.replace("total", "result") or path.read_bytes() != source.encode("utf-8"):
            raise ValueError(f"rename changed unrelated text or disk: {result}")
        diagnostics = change(4, edited)
        if diagnostics:
            raise ValueError(f"diagnostics after applying rename: {diagnostics}")
        path.write_bytes(edited.encode("utf-8"))
        client.shutdown()
        return elapsed

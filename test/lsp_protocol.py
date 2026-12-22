"""The language server, `goose lsp` (docs/design/language_server.md), driven
over its own protocol: a client of this runner's starts it on a pipe,
initializes with test/lsp/basics.goose as its entry file, opens it, waits
for its diagnostics, and asks what its `// lsp:` lines say to ask, comparing
the answers. Then it edits the document into an error and back, checking the
diagnostics follow, with the edits arriving in a burst so that one analysis
is cancelled by the next, and asks a hover right behind a change, which must
answer from the changed text. It opens the other fixtures of test/lsp/, and
errors_tc/recovery/inside_braces.goose and exemplar_unchecked.goose, waiting
for their diagnostics and asking their queries; opens and closes
roots_lib.goose and the roots_app fixtures importing it as roots come and
go; and closes the entry file while helper.goose, which only it reached,
stays open. It formats documents that are open and not saved: the edits
must turn the text into what `goose format` writes, change only the lines
that change, and be none for a formatted document; a document that does
not parse, or one not open, gets null. A second client, with two_a.goose and two_b.goose as its entry
files, renames a function both import and finds its references and callers
in both programs. Then a client per offer of position encodings opens
encodings.goose and checks its columns are UTF-8 bytes where it offered
those, else UTF-16 units. Further clients check versioned pushes for shared
files and the legacy message format. Each server is seen out. The row of
docs/testing.md on this file has the details."""
from contextlib import closing
import json
import queue
import re
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path

if __name__ == "__main__":
    import argparse
    import os
    import sys
    from tempfile import TemporaryDirectory

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import toolchain as tc

HERE = Path(__file__).resolve().parent
# The features whose workspace/<feature>/refresh the client takes.
REFRESHED = ("codeLens", "semanticTokens", "inlayHint")


def uri_of(path):
    """A path's URI as the server spells one (UriOfPath in src/lsp_rpc.h):
    the drive letter in lower case, and everything but unreserved characters
    escaped, so a `#` or a space in the path matches its replies."""
    p = Path(path).resolve().as_posix()
    if re.match(r"^[A-Za-z]:/", p):
        p = p[0].lower() + p[1:]
    return "file:///" + urllib.parse.quote(p.lstrip("/"), safe="/")


def _read_frame(stream):
    """Blocking reads belong only to the reader thread, never to the timed wait."""
    length = None
    while True:
        line = stream.readline(8193)
        if not line:
            raise EOFError("the server closed its output")
        if not line.endswith(b"\n"):
            raise ValueError("incomplete or oversized LSP header")
        if line in (b"\r\n", b"\n"):
            break
        name, sep, value = line.partition(b":")
        if not sep:
            raise ValueError(f"invalid LSP header {line[:120]!r}")
        if name.strip().lower() == b"content-length":
            if length is not None or not value.strip().isdigit():
                raise ValueError("invalid or duplicate Content-Length")
            length = int(value)
    if length is None or not 0 < length <= 64 * 1024 * 1024:
        raise ValueError(f"missing or out-of-range Content-Length: {length}")
    body = stream.read(length)
    if len(body) != length:
        raise EOFError(f"incomplete LSP body ({len(body)} of {length} bytes)")
    message = json.loads(body.decode("utf-8"))
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        raise ValueError("expected a JSON-RPC 2.0 object")
    # Match the envelopes emitted by Server::Respond and Workspace::Request.
    # Python otherwise treats a JSON true as the integer request id 1.
    if "id" in message and type(message["id"]) not in (str, int):
        raise ValueError("invalid JSON-RPC id")
    if "method" in message:
        if not isinstance(message["method"], str) or "result" in message or "error" in message:
            raise ValueError("invalid JSON-RPC method message")
        if message["method"] == "textDocument/publishDiagnostics":
            params = message.get("params")
            if ("id" in message or not isinstance(params, dict) or not isinstance(params.get("uri"), str)
                    or not isinstance(params.get("diagnostics"), list)):
                raise ValueError("invalid publishDiagnostics notification")
            if "version" in params and (type(params["version"]) is not int or not -2**31 <= params["version"] < 2**31):
                raise ValueError("invalid publishDiagnostics version")
    elif "id" not in message or ("result" in message) == ("error" in message):
        raise ValueError("expected an id and exactly one of result or error")
    elif "error" in message:
        error = message["error"]
        if (not isinstance(error, dict) or type(error.get("code")) is not int
                or not isinstance(error.get("message"), str)):
            raise ValueError("invalid JSON-RPC error")
    return message


class Client:
    def __init__(self, exe, cwd, *options, env=None):
        self.p = subprocess.Popen([exe, "lsp", *options], cwd=cwd, env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.seq = 0
        self.pending = []    # Notifications and replies in arrival order.
        self.requests = []   # Server requests, each answered with null.
        self.published = {}  # Last diagnostics per URI, as seen by the caller.
        self._incoming = queue.Queue(maxsize=64)
        self._outgoing = queue.SimpleQueue()
        self._stopped = threading.Event()
        self._stderr = b""
        self._threads = []
        try:
            for fn in (self._read, self._write, self._drain):
                thread = threading.Thread(target=fn, name="lsp" + fn.__name__, daemon=True)
                thread.start()
                self._threads.append(thread)
        except BaseException:
            self.close()
            raise

    def _read(self):
        while not self._stopped.is_set():
            try:
                item = _read_frame(self.p.stdout)
            except (OSError, EOFError, ValueError, RecursionError) as error:
                item = error
            # Bound read-ahead even if a faulty peer floods stdout. Closing
            # the client must also unblock a reader waiting for queue space.
            while not self._stopped.is_set():
                try:
                    self._incoming.put(item, timeout=0.02)
                    break
                except queue.Full:
                    pass
            if isinstance(item, Exception):
                return

    def _write(self):
        # A server can keep requesting refreshes without reading our replies.
        # Never block the caller on a pipe write, including automatic replies.
        while (job := self._outgoing.get()) is not None:
            frame, done = job
            try:
                self.p.stdin.write(frame)
                self.p.stdin.flush()
            except OSError as error:
                done.put(error)
                return
            done.put(None)

    def _drain(self):
        while data := self.p.stderr.read1(16384):
            self._stderr = (self._stderr + data)[-8192:]

    def close(self):
        """Abort an unfinished exchange and release the pipes, also on timeout."""
        if self._stopped.is_set():
            return
        self._stopped.set()
        self._outgoing.put(None)
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait(timeout=2)
        for thread in self._threads:
            thread.join(timeout=2)
            if thread.is_alive():
                raise RuntimeError(f"{thread.name} did not stop after server exit")
        for stream in (self.p.stdin, self.p.stdout, self.p.stderr):
            try:
                stream.close()
            except BrokenPipeError:
                pass

    def _failure(self, reason):
        self.close()
        return RuntimeError(f"{reason} (exit {self.p.returncode}):\n{tc.decode(self._stderr)}")

    def _get(self, messages, deadline, what):
        remaining = deadline - time.monotonic()
        if remaining > 0:
            try:
                item = messages.get(timeout=remaining)
            except queue.Empty:
                pass
            else:
                if isinstance(item, Exception):
                    # A pipe can close just before the exit code becomes available.
                    try:
                        self.p.wait(timeout=max(0, min(0.05, deadline - time.monotonic())))
                    except subprocess.TimeoutExpired:
                        pass
                    raise self._failure(f"{what}: {item}") from item
                return item
        raise self._failure(f"timeout waiting for {what}")

    def write(self, msg, deadline, what):
        if self._stopped.is_set():
            raise RuntimeError("the LSP client is closed")
        body = json.dumps(msg).encode()
        done = queue.SimpleQueue()
        self._outgoing.put((b"Content-Length: %d\r\n\r\n" % len(body) + body, done))
        self._get(done, deadline, what)

    def send(self, method, params=None, request=True, *, deadline=None):
        if deadline is None:
            deadline = time.monotonic() + 30
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if request:
            self.seq += 1
            msg["id"] = self.seq
        self.write(msg, deadline, f"writing {method}")
        return self.seq if request else None

    def _take(self, match, deadline, what, accept=lambda message: True):
        # Scan pending just once even when a burst of edits produced many
        # obsolete diagnostics. Preserve every unrelated message in order.
        pending = iter(self.pending)
        self.pending = []
        try:
            for message in pending:
                if time.monotonic() >= deadline:
                    self.pending.append(message)
                    raise self._failure(f"timeout waiting for {what}")
                if not match(message):
                    self.pending.append(message)
                elif accept(message):
                    return message
        finally:
            self.pending.extend(pending)
        while True:
            message = self._get(self._incoming, deadline, what)
            if "method" in message and "id" in message:
                self.requests.append(message["method"])
                self.write({"jsonrpc": "2.0", "id": message["id"], "result": None}, deadline, what)
                continue
            if message.get("method") == "textDocument/publishDiagnostics":
                params = message["params"]
                self.published[params["uri"].lower()] = params["diagnostics"]
            if not match(message):
                self.pending.append(message)
            elif accept(message):
                return message

    def _reply(self, rid, deadline, raw):
        msg = self._take(lambda m: m.get("id") == rid, deadline, f"reply to request {rid}")
        if raw:
            return msg
        if "error" in msg:
            raise RuntimeError(f"request {rid} failed: {msg['error']}")
        return msg.get("result")

    def reply(self, rid, timeout=30, raw=False):
        """Return a reply by id, including a reply seen while waiting for another."""
        return self._reply(rid, time.monotonic() + timeout, raw)

    def request(self, method, params, raw=False, timeout=30):
        deadline = time.monotonic() + timeout
        rid = self.send(method, params, deadline=deadline)
        return self._reply(rid, deadline, raw)

    def notification(self, method, timeout=30):
        deadline = time.monotonic() + timeout
        return self._take(lambda m: m.get("method") == method, deadline, method).get("params")

    def diagnostics_since(self, offset, uri):
        """All unconsumed pushes for uri since a pending-list checkpoint."""
        return [m["params"] for m in self.pending[offset:]
                if m.get("method") == "textDocument/publishDiagnostics" and m["params"]["uri"].lower() == uri.lower()]

    def diagnostics_for(self, uri, accept=lambda diags: True, timeout=30):
        """Consume rejected versions only for this URI, within one time budget."""
        deadline = time.monotonic() + timeout
        key = uri.lower()

        def matches(message):
            return (message.get("method") == "textDocument/publishDiagnostics" and
                    message["params"]["uri"].lower() == key)

        last = None

        def accepted(message):
            nonlocal last
            last = message["params"]["diagnostics"]
            accepted_in_time = accept(last)
            if time.monotonic() >= deadline:
                raise self._failure(f"timeout waiting for diagnostics for {uri}")
            return accepted_in_time

        try:
            self._take(matches, deadline, f"diagnostics for {uri}", accepted)
            return last
        except RuntimeError as error:
            raise RuntimeError(f"{error}\nlast diagnostics for {uri}:\n{json.dumps(last, indent=1)[:2000]}") from error

    def shutdown(self, timeout=30):
        """Complete the LSP shutdown handshake, or abort without a second wait."""
        deadline = time.monotonic() + timeout
        try:
            rid = self.send("shutdown", deadline=deadline)
            self._reply(rid, deadline, False)
            self.send("exit", request=False, deadline=deadline)
            try:
                code = self.p.wait(timeout=max(0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired as error:
                raise self._failure("timeout waiting for server exit") from error
            if code:
                raise self._failure("language server failed")
        finally:
            self.close()


def check_builtin_docs_sync(repo):
    """Checks src/builtins.h builtindocs against docs/reference.md and docs/goose_spec.md §12."""
    builtins_text = (repo / "src" / "builtins.h").read_text(encoding="utf-8")
    ref_text = (repo / "docs" / "reference.md").read_text(encoding="utf-8")
    spec_text = (repo / "docs" / "goose_spec.md").read_text(encoding="utf-8")

    m_macro = re.search(r"#define BUILTINS\s*\\\n(.*?)\n\nenum BuiltinKind", builtins_text, re.S)
    if not m_macro:
        raise RuntimeError("cannot find BUILTINS macro in src/builtins.h")
    defs = {}
    for line in m_macro.group(1).splitlines():
        m = re.match(r'\s*F\(\s*(\w+)\s*,\s*"([^"]+)"\s*,[^,]+,[^,]+,[^,]+,[^,]+,[^,]+,[^,]+,\s*([^)\\]+)', line)
        if m:
            kind, name, flags = m.groups()
            defs[kind] = (name, flags.strip())

    m_docs = re.search(r"builtindocs\[\]\s*=\s*\{\n(.*?)\n\};", builtins_text, re.S)
    if not m_docs:
        raise RuntimeError("cannot find builtindocs[] in src/builtins.h")

    def parse_cpp_str(raw):
        return raw.replace('\\"', '"').replace("\\n", "\n")

    def parse_sig(sig, member_recv=None):
        sig = sig.strip().replace("…", "...")
        rets = ""
        if " -> " in sig:
            sig, rets = sig.split(" -> ", 1)
            rets = rets.strip()
        if "(" not in sig:
            # Property access like .len -> i64
            name = sig.lstrip(".")
            return name, None, rets
        head, rest = sig.split("(", 1)
        params_raw = rest.rsplit(")", 1)[0].strip()
        tyargs = ""
        if "<" in head:
            head, tyargs = head.split("<", 1)
            tyargs = "<" + tyargs
        if "." in head:
            recv, name = head.split(".", 1)
            recv = recv.strip() or member_recv
        else:
            recv, name = None, head.strip()
        raw_parts = [p.strip() for p in params_raw.split(",")] if params_raw else []
        # Expand optional `x?` and normalize prose variadics (`a, b, ...` -> `values...`, `x, ...` -> `x...`).
        variants = [[]]
        i = 0
        while i < len(raw_parts):
            p = raw_parts[i]
            if i + 2 == len(raw_parts) - 1 and raw_parts[i] == "a" and raw_parts[i + 1] == "b" and raw_parts[i + 2] == "...":
                for v in variants:
                    v.append("values...")
                break
            if i + 1 == len(raw_parts) - 1 and raw_parts[i + 1] == "...":
                for v in variants:
                    v.append(p + "...")
                break
            if p.endswith("?"):
                base = p[:-1]
                variants = variants + [v + [base] for v in variants]
            else:
                for v in variants:
                    v.append(p)
            i += 1
        forms = []
        for plist in variants:
            norm = []
            if recv is not None:
                norm.append((recv, ""))
            for p in plist:
                variadic = p.endswith("...")
                left, _, ptype = p.partition(":")
                pname = left.removesuffix("...").strip()
                norm.append((pname + ("..." if variadic else ""), ptype.removesuffix("...").strip()))
            forms.append((tyargs, tuple(norm), rets))
        return name, forms, ""

    cpp_docs = {}
    cpp_text_docs = {}
    for line in m_docs.group(1).splitlines():
        m = re.match(r'\s*\{\s*(\w+)\s*,\s*"((?:[^"\\]|\\.)*)"\s*,\s*"((?:[^"\\]|\\.)*)"\s*\},', line)
        if not m:
            continue
        kind, forms_raw, doc_raw = m.groups()
        name, flags = defs[kind]
        forms_str = parse_cpp_str(forms_raw)
        cpp_text_docs[name] = parse_cpp_str(doc_raw)
        if "BF_PROPERTY" in flags:
            cpp_docs[name] = ("property", [])
        else:
            parsed = []
            for f in forms_str.split("\n"):
                fn, fforms, _ = parse_sig(f)
                if fn != name:
                    raise RuntimeError(f"builtindocs name mismatch for {kind}: {fn} != {name}")
                parsed.extend(fforms)
            cpp_docs[name] = ("fn", parsed)

    if set(cpp_docs) != {n for n, _ in defs.values()}:
        raise RuntimeError(f"builtindocs set mismatch: {set(cpp_docs) ^ {n for n, _ in defs.values()}}")
    if "shrink" not in cpp_text_docs["resize"].lower():
        raise RuntimeError(f"resize doc must reflect shrink-only 2-arg form: {cpp_text_docs['resize']}")

    def section_block(text, start_pat, end_pat):
        m = re.search(start_pat + r"(.*?)" + end_pat, text, re.S)
        if not m:
            raise RuntimeError(f"cannot find section: {start_pat}")
        return m.group(1)

    def table_entries(block, member_recv=None, share_row_ret=False):
        entries = {}
        in_table = False
        for line in block.splitlines():
            if line.startswith("|---"):
                in_table = True
                continue
            if in_table:
                if not line.startswith("|"):
                    in_table = False
                    continue
                col0 = line.split("|")[1]
                codes = re.findall(r"`([^`]+)`", col0)
                row_ret = ""
                if share_row_ret and " or " in col0 and " -> " in col0:
                    row_ret = col0.rsplit(" -> ", 1)[1].rstrip("` ").strip()
                for code in codes:
                    if code.endswith("(...)"):
                        continue
                    if row_ret and " -> " not in code:
                        code = f"{code} -> {row_ret}"
                    name, forms, prop_ret = parse_sig(code, member_recv=member_recv)
                    if forms is None:
                        entries[name] = ("property", prop_ret)
                    else:
                        entries.setdefault(name, ("fn", []))[1].extend(forms)
        return entries

    ref_members = table_entries(section_block(ref_text, r"### Members\n", r"\n### "), member_recv="a")
    pools = section_block(ref_text, r"## 14\. Reusable pools\n", r"\n## ")
    # The linear operations tabled there are the library's, written in Goose, and no builtins.
    pools = re.sub(r"\n### Linear handles\n.*?(?=\n### |\Z)", "\n", pools, flags=re.S)
    ref_pools = table_entries(pools, member_recv="a")
    ref_threads = table_entries(section_block(ref_text, r"## 22\. Threads\n", r"\n---"))
    ref_serial = table_entries(section_block(ref_text, r"## 23\. Serialization\n", r"\n---"))
    sec25 = section_block(ref_text, r"## 25\. Builtins\n", r"\n---")
    ref_sec25 = table_entries(sec25)

    spec_sec12 = section_block(spec_text, r"## 12\. Builtins, the standard library, and what v1 leaves out\n", r"\nFor serialization,")
    spec_fns = table_entries(section_block(spec_sec12, r"The language's own functions:\n", r"\nAnd the array members"), share_row_ret=True)
    spec_members = table_entries(section_block(spec_sec12, r"And the array members.*?:\n", r"\Z"), member_recv="a")
    spec_all = {**spec_fns, **spec_members}

    canonical = {}
    for tbl in (ref_members, ref_pools, ref_threads, ref_serial):
        canonical.update(tbl)
    for name in ("print", "str", "format", "assert", "abort", "exit", "copy", "default",
                 "take", "replace", "embed_file", "embed_shader", "src_file", "src_line"):
        if name not in ref_sec25:
            raise RuntimeError(f"reference.md §25 missing {name}")
        canonical[name] = ref_sec25[name]

    for name in cpp_docs:
        if not re.search(rf"\b{re.escape(name)}\b", sec25):
            raise RuntimeError(f"reference.md §25 fails to mention builtin {name}")
    if set(canonical) != set(cpp_docs):
        raise RuntimeError(f"reference.md tables vs builtins.h mismatch: {set(canonical) ^ set(cpp_docs)}")
    if set(spec_all) != set(cpp_docs):
        raise RuntimeError(f"goose_spec.md §12 vs builtins.h mismatch: {set(spec_all) ^ set(cpp_docs)}")

    # Parameters whose runtime acceptance is polymorphic / CheckByteOut and must stay untyped.
    must_be_untyped = {
        ("print", 0), ("str", 0), ("format", 0), ("format", 1), ("assert", 0),
        ("thread_spawn", 0), ("thread_spawn", 1), ("thread_spawn_contained", 0), ("thread_spawn_contained", 1),
        ("thread_wait", 1), ("to_bytes", 0), ("to_bytes", 1), ("bytes_of", 0), ("append", 1),
    } | {(n, 0) for n, fl in defs.values() if "BF_MEMBER" in fl and "BF_PROPERTY" not in fl and n != "move_from"}

    def normalize_doc_forms(name, forms, strip_types=True, spec_fallback=None):
        out = []
        for tyargs, params, rets in forms:
            if name == "move_from" and tuple(p for p, _ in params) == ("a", "src"):
                params = (("dst", params[0][1]), params[1])
            if name == "from_bytes":
                tyargs = tyargs.replace("T[>..]", "A")
                rets = rets.replace("T[>..]", "A")
            if spec_fallback and name in spec_fallback:
                rets = spec_fallback[name]
            if strip_types:
                params = tuple((p, "") for p, _ in params)
            out.append((tyargs, params, rets))
        return sorted(out)

    spec_ret_only = {n: spec_all[n][1][0][2] for n in ("embed_file", "src_file", "src_line")}
    for name, (kind, c_forms) in cpp_docs.items():
        r_kind, r_forms = canonical[name]
        s_kind, s_forms = spec_all[name]
        if kind == "property":
            if r_kind != "property" or r_forms != "i64" or s_kind != "property" or s_forms != "i64":
                raise RuntimeError(f"property mismatch for {name}: ref={r_kind}:{r_forms}, spec={s_kind}:{s_forms}")
            continue
        for _ty, params, _ret in c_forms:
            for idx, (_pn, pt) in enumerate(params):
                if (name, idx) in must_be_untyped and pt:
                    raise RuntimeError(f"{name} param {idx} must be untyped in builtindocs, got {pt!r}")
        norm_c_untyped = normalize_doc_forms(name, c_forms, strip_types=True)
        norm_s_untyped = normalize_doc_forms(name, s_forms, strip_types=True)
        if norm_s_untyped != norm_c_untyped:
            raise RuntimeError(f"builtin spec drift for {name}:\n  builtins.h:   {norm_c_untyped}\n  goose_spec:   {norm_s_untyped}")
        if name != "embed_shader":
            norm_r_untyped = normalize_doc_forms(name, r_forms, strip_types=True, spec_fallback=spec_ret_only)
            if norm_r_untyped != norm_c_untyped:
                raise RuntimeError(f"builtin reference drift for {name}:\n  builtins.h:   {norm_c_untyped}\n  reference.md: {norm_r_untyped}")
        # Whenever reference.md or spec states a parameter type (e.g. abort(msg: u8[:]), exit(code: i64), from_bytes(b: u8[:])), verify exact match.
        for doc_src, d_forms in (("reference.md", r_forms), ("goose_spec.md", s_forms)):
            for d_ty, d_params, _ in d_forms:
                for c_ty, c_params, _ in c_forms:
                    if len(d_params) == len(c_params):
                        for idx, ((dp, dt), (cp, ct)) in enumerate(zip(d_params, c_params)):
                            if dt and dt != ct:
                                raise RuntimeError(f"{name} param {idx} ({cp}) type drift vs {doc_src}: {ct!r} != {dt!r}")


def _apply_edits(text, edits, encoding="utf-16"):
    codec, unit = ("utf-8", 1) if encoding == "utf-8" else ("utf-16-le", 2)
    lines = text.split("\n")
    starts = [0]
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    def offset(pos):
        line = pos["line"]
        prefix = (lines[line] if line < len(lines) else "").encode(codec)[:pos["character"] * unit]
        return min(starts[line] + len(prefix.decode(codec)), len(text))
    for e in sorted(edits, key=lambda e: offset(e["range"]["start"]), reverse=True):
        text = text[:offset(e["range"]["start"])] + e["newText"] + text[offset(e["range"]["end"]):]
    return text


def check_lsp_protocol(exe, base):
    """Raises RuntimeError on a failure."""
    check_builtin_docs_sync(HERE.parent)
    base = Path(base).resolve()
    base.mkdir(parents=True, exist_ok=True)
    code, out, err = tc.run_capture([exe, "lsp", "--probe"])
    if code != 0 or not out.startswith("goose lsp 3."):
        raise RuntimeError(f"goose lsp --probe (exit {code}):\n{out}{err}")
    fixtures = HERE / "lsp"

    def position(spec):
        line, col = (int(x) for x in spec.split(":"))
        return {"line": line - 1, "character": col - 1}

    def fail(what, got):
        raise RuntimeError(f"lsp {what}:\n{json.dumps(got, indent=1)[:3000]}")

    with closing(Client(exe, fixtures)) as client:
        _check_fixtures(client, exe, fixtures, position, fail)
        client.shutdown()
    with closing(Client(exe, fixtures)) as two:
        _check_shared_module(two, exe, fixtures, base, position, fail)
        two.shutdown()
    check_local_rename(exe, base, fail)
    check_buffer_imports(exe, base / "buffer_imports")
    check_position_encodings(exe, fixtures, fail)
    check_diagnostic_versions(exe, fixtures, fail)


def _check_fixtures(client, exe, fixtures, position, fail):
    main = fixtures / "basics.goose"
    helper = fixtures / "helper.goose"
    text = main.read_text(encoding="utf-8")
    main_uri, helper_uri = uri_of(main), uri_of(helper)

    # The client has the commands of the VS Code extension's that code
    # lenses name.
    client.request("initialize", {"processId": None, "rootUri": uri_of(fixtures),
                                  "capabilities": {"workspace": {f: {"refreshSupport": True} for f in REFRESHED}},
                                  "initializationOptions": {"entryFiles": [str(main)],
                                                            "commands": ["goose.run", "goose.showInstantiations"]}})
    client.send("initialized", {}, request=False)

    def open_fixture(path, text):
        """Opens a fixture and returns the diagnostics published for it."""
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri_of(path), "languageId": "goose", "version": 1, "text": text}}, request=False)
        return client.diagnostics_for(uri_of(path))

    def queries(path, text, diags):
        """Asks what the fixture's `// lsp:` lines say to ask, and checks the
        answers; its `error` lines are the lines its diagnostics must be at,
        all of them."""
        uri = uri_of(path)
        doc = {"textDocument": {"uri": uri}}
        errors = []
        lines = text.splitlines()

        def text_at(rng):
            """The fixture's text in a range on one line."""
            s, e = rng["start"], rng["end"]
            if s["line"] != e["line"]:
                return None
            return lines[s["line"]][s["character"]:e["character"]]

        def whole_range():
            return {"start": {"line": 0, "character": 0}, "end": {"line": len(lines), "character": 0}}

        for line in text.splitlines():
            m = re.match(r"// lsp: (\w+) (.*)$", line)
            if not m or line.startswith("// lsp: fixture"):
                continue
            kind, rest = m.groups()
            if kind == "error":
                errors.append(int(rest))
            elif kind == "hover":
                pos, want = rest.split(" ", 1)
                got = client.request("textDocument/hover", {**doc, "position": position(pos)})
                if not got or json.loads(want) not in got["contents"]["value"]:
                    fail(f"hover {pos} lacks {want}", got)
            elif kind == "definition":
                # `-> none`: a name that resolves to no declaration.
                pos, _, target = rest.split(" ", 2)
                got = client.request("textDocument/definition", {**doc, "position": position(pos)})
                if target == "none":
                    if got:
                        fail(f"definition {pos} is not none", got)
                    continue
                if not got:
                    fail(f"definition {pos}", got)
                if target.endswith(".goose"):
                    if not got["uri"].lower().endswith(target):
                        fail(f"definition {pos} is not in {target}", got)
                else:
                    want = position(target)
                    if got["uri"].lower() != uri.lower() or got["range"]["start"] != want:
                        fail(f"definition {pos} is not at {target}", got)
            elif kind == "symbol":
                name, symkind = rest.split()
                kinds = {"function": 12, "struct": 23, "enum": 10, "constant": 14, "variable": 13}
                got = client.request("textDocument/documentSymbol", doc)
                if not any(s["name"] == name and s["kind"] == kinds[symkind] for s in got or []):
                    fail(f"symbol {name} ({symkind})", got)
            elif kind == "signature":
                if rest.endswith(" none"):
                    pos = rest[:-5]
                    got = client.request("textDocument/signatureHelp", {**doc, "position": position(pos)})
                    if got:
                        fail(f"signature {pos} is not none", got)
                    continue
                pos, want, active, param_label, only = re.match(
                    r'(\S+) "([^"]*)" (\d+)(?: "([^"]*)")?( only)?$', rest).groups()
                got = client.request("textDocument/signatureHelp", {**doc, "position": position(pos)})
                if (not got or got["signatures"][got["activeSignature"]]["label"] != want or
                        got["activeParameter"] != int(active) or (only and len(got["signatures"]) != 1)):
                    fail(f"signature {pos}", got)
                if param_label is not None:
                    sig = got["signatures"][got["activeSignature"]]
                    if (got["activeParameter"] >= len(sig["parameters"]) or
                            sig["parameters"][got["activeParameter"]]["label"] != param_label or
                            not sig.get("documentation", {}).get("value")):
                        fail(f"signature {pos} param {param_label}", got)
            elif kind == "complete":
                # `has NAME` / `lacks NAME`: labels; optional text checks detail and doc.
                # `inserts NAME`: the item inserts that spelling, as a client would.
                pos, mode, name, detail, doc_sub = re.match(
                    r'(\S+) (has|lacks|inserts) (\S+)(?: "([^"]*)")?(?: "([^"]*)")?$', rest).groups()
                got = client.request("textDocument/completion", {**doc, "position": position(pos)})
                items = {item["label"]: item for item in (got or {}).get("items", [])}
                if mode == "inserts":
                    item = items.get(name, {})
                    insert = item.get("textEdit", {}).get("newText", item.get("insertText", item.get("label")))
                    if insert != name:
                        fail(f"completion {pos} inserts {name}", item)
                elif (name in items) != (mode == "has"):
                    fail(f"completion {pos} {mode} {name}", sorted(items))
                if detail and detail not in items[name].get("detail", ""):
                    fail(f"completion {pos} {name}'s detail lacks {detail}", items[name])
                if doc_sub and doc_sub not in items[name].get("documentation", {}).get("value", ""):
                    fail(f"completion {pos} {name}'s documentation lacks {doc_sub}", items[name])
            elif kind == "token":
                # `none`: no token at the place; `type+mod1+mod2` or `type+none` checks modifiers too.
                pos, want = rest.split()
                got = client.request("textDocument/semanticTokens/full", doc)
                legend = ["namespace", "type", "struct", "enum", "enumMember", "typeParameter",
                          "parameter", "variable", "property", "function", "method"]
                mod_legend = ["declaration", "readonly", "defaultLibrary"]
                data = got["data"]
                tokens = {}
                line = char = 0
                for i in range(0, len(data), 5):
                    dline, dchar, length, ttype, mods = data[i:i + 5]
                    line += dline
                    char = char + dchar if dline == 0 else dchar
                    tokens[(line, char)] = (legend[ttype], [mod_legend[b] for b in range(3) if mods & (1 << b)])
                p = position(pos)
                tok = tokens.get((p["line"], p["character"]))
                if not tok:
                    got_tok = "none"
                elif "+" in want:
                    got_tok = "+".join([tok[0]] + (tok[1] or ["none"]))
                else:
                    got_tok = tok[0]
                if got_tok != want:
                    fail(f"token {pos} is not {want}", {"at": p, "got": tok})
            elif kind == "references":
                pos, want = rest.split()
                got = client.request("textDocument/references",
                                     {**doc, "position": position(pos), "context": {"includeDeclaration": True}})
                if len(got or []) != int(want):
                    fail(f"references {pos} are not {want}", got)
            elif kind == "rename":
                # `rename L:C NAME -> N` renames to NAME with N edits, each
                # replacing the leaf of the name at the position; `-> error`
                # is a refusal.
                pos, name, _, want = rest.split()
                m = client.request("textDocument/rename", {**doc, "position": position(pos), "newName": name}, raw=True)
                if want == "error":
                    if "error" not in m:
                        fail(f"rename {pos} was not refused", m)
                    continue
                if "error" in m:
                    fail(f"rename {pos} was refused", m)
                changes = (m.get("result") or {}).get("changes", {})
                edits = [e for es in changes.values() for e in es]
                p = position(pos)
                leaf = re.match(r"\w+", lines[p["line"]][p["character"]:]).group()
                if len(edits) != int(want) or any(e["newText"] != name for e in edits):
                    fail(f"rename {pos} does not make {want} edits to {name}", m)
                for e in changes.get(uri, changes.get(uri.lower(), [])):
                    if text_at(e["range"]) != leaf:
                        fail(f"rename {pos} edits more than the name {leaf}", m)
            elif kind == "hint":
                pos, want = re.match(r'(\S+) "(.*)"$', rest).groups()
                got = client.request("textDocument/inlayHint", {**doc, "range": whole_range()})
                p = position(pos)
                if not any(h["position"] == p and h["label"] == want for h in got or []):
                    fail(f"hint {pos} is not {want}", got)
            elif kind == "hints":
                # `hints L N`: line L has N hints, no more.
                at, want = (int(x) for x in rest.split())
                got = client.request("textDocument/inlayHint", {**doc, "range": whole_range()})
                if sum(h["position"]["line"] == at - 1 for h in got or []) != want:
                    fail(f"line {at} has not {want} hints", got)
            elif kind == "lens":
                # `lens L "title"`: a lens on line L with that title. A count
                # of instantiations has as many lines as its data, which its
                # command shows; "Run" runs the file.
                at, want = re.match(r'(\d+) "(.*)"$', rest).groups()
                got = client.request("textDocument/codeLens", doc)
                lens = next((x for x in got or [] if x["range"]["start"]["line"] == int(at) - 1 and
                             x["command"]["title"] == want), None)
                if not lens:
                    fail(f"lens {at} {want}", got)
                command = lens["command"]
                count = re.match(r"(\d+) instantiations?$", want)
                if want == "Run":
                    ok = command["command"] == "goose.run" and command["arguments"] == [uri]
                elif count:
                    ok = (len(lens["data"]) == int(count.group(1)) and
                          command["command"] == "goose.showInstantiations" and command["arguments"][1] == lens["data"])
                else:
                    ok = want == "not instantiated" and lens["data"] == [] and command["command"] == ""
                if not ok:
                    fail(f"lens {at} {want}", lens)
            elif kind in ("incoming", "outgoing"):
                # `incoming L:C -> NAME@L,L ...` / `outgoing ...`: the calls
                # of (or made by) the function named at the position, by the
                # function at their other end with the lines of the calls;
                # `-` for none, `none` where no function is named there.
                pos, _, want = rest.split(" ", 2)
                items = client.request("textDocument/prepareCallHierarchy", {**doc, "position": position(pos)})
                if want == "none":
                    if items:
                        fail(f"call hierarchy {pos} is not none", items)
                    continue
                if not items or len(items) != 1:
                    fail(f"call hierarchy {pos}", items)
                calls = client.request(f"callHierarchy/{kind}Calls", {"item": items[0]})
                end = "from" if kind == "incoming" else "to"
                got = sorted(c[end]["name"] + "@" + ",".join(str(r["start"]["line"] + 1) for r in c["fromRanges"])
                             for c in calls or [])
                if got != ([] if want == "-" else sorted(want.split())):
                    fail(f"{kind} calls {pos} are not {want}", got)
            elif kind == "folding":
                a, b = (int(x) for x in rest.split("-"))
                got = client.request("textDocument/foldingRange", doc)
                if not any(r["startLine"] == a - 1 and r["endLine"] == b - 1 for r in got or []):
                    fail(f"folding {a}-{b}", got)
            elif kind == "selection":
                # `selection L:C -> L:C-L:C`: the chain at the position holds
                # that range, and each range holds the one before it.
                pos, _, want = rest.split()
                s, e = want.split("-")
                got = client.request("textDocument/selectionRange", {**doc, "positions": [position(pos)]})
                chain = []
                r = (got or [None])[0]
                while r:
                    chain.append(r["range"])
                    r = r.get("parent")
                before = lambda a, b: (a["line"], a["character"]) <= (b["line"], b["character"])
                nested = all(before(outer["start"], inner["start"]) and before(inner["end"], outer["end"])
                             for inner, outer in zip(chain, chain[1:]))
                if {"start": position(s), "end": position(e)} not in chain or not nested:
                    fail(f"selection {pos} lacks {want}", got)
            else:
                raise RuntimeError(f"lsp: unknown query {kind} in {path.name}")
        got = sorted(d["range"]["start"]["line"] + 1 for d in diags if d["severity"] == 1)
        if got != sorted(errors):
            fail(f"{path.name} has errors at lines {got}, not {sorted(errors)}", diags)

    diags = open_fixture(main, text)
    queries(main, text, diags)
    # The analysis answering the queries asked for the lenses, semantic
    # tokens and inlay hints again, since an editor asks as a file opens.
    for f in REFRESHED:
        if f"workspace/{f}/refresh" not in client.requests:
            fail(f"no workspace/{f}/refresh after an analysis", client.requests)
    doc = {"textDocument": {"uri": main_uri}}
    got = client.request("workspace/symbol", {"query": "twi"})
    if not any(s["name"] == "twice" and s["location"]["uri"].lower() == helper_uri.lower() for s in got):
        fail("workspace symbol twice", got)

    # An edit into an error, and back, as a burst of changes: the server
    # drops the analysis a change interrupts, and the diagnostics that
    # stand are the last text's.
    broken = text.replace("let sum = add(p.x, p.y);", "let sum = add(p.x, p.y) + \"s\";")
    for version, body in ((2, broken), (3, text), (4, broken)):
        client.send("textDocument/didChange", {"textDocument": {"uri": main_uri, "version": version},
                                               "contentChanges": [{"text": body}]}, request=False)
    diags = client.diagnostics_for(main_uri, lambda d: len(d) > 0)
    if len(diags) != 1 or diags[0]["severity"] != 1 or diags[0]["range"]["start"]["line"] != 30:
        fail("diagnostics after an edit into an error", diags)
    client.send("textDocument/didChange", {"textDocument": {"uri": main_uri, "version": 5},
                                           "contentChanges": [{"text": text}]}, request=False)
    client.diagnostics_for(main_uri, lambda d: len(d) == 0)
    # The analysis stands again: a query answers as before.
    got = client.request("textDocument/hover", {**doc, "position": position("33:11")})
    if not got or "let sum: i64" not in got["contents"]["value"]:
        fail("hover after the edits", got)
    # A request right behind the change it asks about is answered from the
    # analysis that change made due, not from the one before it: a line put
    # above everything, and the hover asked at once where `sum` now is.
    client.send("textDocument/didChange", {"textDocument": {"uri": main_uri, "version": 6},
                                           "contentChanges": [{"text": "// a line above\n" + text}]}, request=False)
    got = client.request("textDocument/hover", {**doc, "position": position("34:11")})
    if not got or "let sum: i64" not in got["contents"]["value"]:
        fail("hover right after an edit", got)
    client.send("textDocument/didChange", {"textDocument": {"uri": main_uri, "version": 7},
                                           "contentChanges": [{"text": text}]}, request=False)
    client.diagnostics_for(main_uri, lambda d: len(d) == 0)
    # An incremental edit (a range plus its fragment, as a client with
    # incremental sync sends) applies where the range says, and never
    # reads as the whole file: the line it adds above shifts the hint
    # below it down by one. The sleep lets the debounce and the analysis
    # run, so the hints answer from them rather than from the analysis
    # before the edit (which a client taking the refresh is served).
    client.send("textDocument/didChange", {"textDocument": {"uri": main_uri, "version": 8},
                                           "contentChanges": [{"range": {
                                               "start": {"line": 0, "character": 0},
                                               "end": {"line": 0, "character": 0}},
                                               "text": "// a comment above\n"}]}, request=False)
    time.sleep(2)
    got = client.request("textDocument/inlayHint", {**doc, "range": {
        "start": {"line": 0, "character": 0}, "end": {"line": len(text.splitlines()) + 1, "character": 0}}})
    if not any(h["position"] == position("31:10") and h["label"] == ": Point" for h in got or []):
        fail("hint after an incremental edit", got)
    client.send("textDocument/didChange", {"textDocument": {"uri": main_uri, "version": 9},
                                           "contentChanges": [{"text": text}]}, request=False)
    client.diagnostics_for(main_uri, lambda d: len(d) == 0)
    # A program with errors in two functions, opened as a root of its own,
    # its symbols asked at once: they are its analysis's, not none from
    # before it. Both errors are published, and the queries answer from
    # what was checked.
    recovery = fixtures / "recovery.goose"
    rtext = recovery.read_text(encoding="utf-8")
    client.send("textDocument/didOpen", {"textDocument": {
        "uri": uri_of(recovery), "languageId": "goose", "version": 1, "text": rtext}}, request=False)
    got = client.request("textDocument/documentSymbol", {"textDocument": {"uri": uri_of(recovery)}})
    if not got:
        fail("symbols right after opening", got)
    queries(recovery, rtext, client.diagnostics_for(uri_of(recovery)))
    # Declarations with errors inside them, and an import that finds
    # nothing: each published, and the rest of the program checked.
    broken = fixtures / "broken_decls.goose"
    btext = broken.read_text(encoding="utf-8")
    queries(broken, btext, open_fixture(broken, btext))
    # The names as written where the check rewrites a global's initializer
    # in place, the bindings of the arms a const for generates, and the
    # commas in literals and comments, which are no argument's.
    sindex = fixtures / "source_index.goose"
    stext = sindex.read_text(encoding="utf-8")
    queries(sindex, stext, open_fixture(sindex, stext))
    coroutine = fixtures / "coroutine.goose"
    coroutine_text = coroutine.read_text(encoding="utf-8")
    queries(coroutine, coroutine_text, open_fixture(coroutine, coroutine_text))
    asynchronous = fixtures / "async_task.goose"
    asynchronous_text = asynchronous.read_text(encoding="utf-8")
    queries(asynchronous, asynchronous_text, open_fixture(asynchronous, asynchronous_text))
    reader = fixtures / "file_reader.goose"
    reader_text = reader.read_text(encoding="utf-8")
    queries(reader, reader_text, open_fixture(reader, reader_text))
    tcp = fixtures / "async_tcp.goose"
    tcp_text = tcp.read_text(encoding="utf-8")
    queries(tcp, tcp_text, open_fixture(tcp, tcp_text))
    channels = fixtures / "async_channel.goose"
    channel_text = channels.read_text(encoding="utf-8")
    queries(channels, channel_text, open_fixture(channels, channel_text))
    # UFCS calls on a namespaced type, which resolve in its namespace before
    # the global one: signature help, and the hover and definition of a call
    # the check resolved and of one that matched no overload.
    ufcs = fixtures / "ufcs_ns.goose"
    utext = ufcs.read_text(encoding="utf-8")
    queries(ufcs, utext, open_fixture(ufcs, utext))
    # Names spelled through a namespace alias, `g::x` for geo::x: the
    # occurrence is the spelling as written, not the name it is read as.
    alias = fixtures / "ns_alias.goose"
    atext = alias.read_text(encoding="utf-8")
    queries(alias, atext, open_fixture(alias, atext))

    # Statements with errors inside the braces of a struct literal or a
    # match they opened: each published where it is, and nothing after
    # them lost to the function it is in.
    braces = HERE / "errors_tc" / "recovery" / "inside_braces.goose"
    ibtext = braces.read_text(encoding="utf-8")
    queries(braces, ibtext, open_fixture(braces, ibtext))
    # Completion, on a program whose last statement is the `p.` an editor
    # has when it asks.
    complete = fixtures / "complete.goose"
    ctext = complete.read_text(encoding="utf-8")
    queries(complete, ctext, open_fixture(complete, ctext))
    # Root structs and the stdlib pools: the generic functions taking an
    # instantiation of a generic struct first are its value's members.
    pools = fixtures / "pools.goose"
    ptext = pools.read_text(encoding="utf-8")
    queries(pools, ptext, open_fixture(pools, ptext))
    # Generic functions nothing calls, which the server checks as exemplars:
    # the queries answer from them, and one whose body no binding could make
    # right reports nothing, as `goose check` does not (its errors_tc
    # recovery fixture, whose one error is main's).
    for exemplar in (fixtures / "exemplar.goose",
                     HERE / "errors_tc" / "recovery" / "exemplar_unchecked.goose"):
        etext = exemplar.read_text(encoding="utf-8")
        queries(exemplar, etext, open_fixture(exemplar, etext))
    # Builtin functions and array properties: hover, definition, signature help,
    # completion, semantic tokens, and inlay hints.
    builtins = fixtures / "builtins.goose"
    buitext = builtins.read_text(encoding="utf-8")
    queries(builtins, buitext, open_fixture(builtins, buitext))

    # Roots as files open and close (docs/design/language_server.md §4),
    # judged by the diagnostics an editor has once a request has had the
    # analyses due run, and by the queries answering. A module with an
    # error, opened alone, is a root of its own; a program opened after it
    # takes it over, and its error stays; the program closed, the module is
    # a root again; two programs reaching it report its error once, and it
    # stays when one stops importing it.
    lib, app, app2 = (fixtures / f"roots_{n}.goose" for n in ("lib", "app", "app2"))

    def close_doc(path):
        client.send("textDocument/didClose", {"textDocument": {"uri": uri_of(path)}}, request=False)

    def change_doc(path, body):
        client.send("textDocument/didChange", {"textDocument": {"uri": uri_of(path), "version": 2},
                                               "contentChanges": [{"text": body}]}, request=False)

    def lib_error(when):
        client.request("workspace/symbol", {"query": "nothing is named this"})
        got = client.published.get(uri_of(lib).lower())
        if [d["range"]["start"]["line"] + 1 for d in got or []] != [6]:
            fail(f"roots_lib.goose's diagnostics {when}", got)

    def hover_has(path, pos, want, when):
        got = client.request("textDocument/hover", {"textDocument": {"uri": uri_of(path)}, "position": position(pos)})
        if not got or want not in got["contents"]["value"]:
            fail(f"hover {pos} in {path.name} {when} lacks {want}", got)

    open_fixture(lib, lib.read_text(encoding="utf-8"))
    lib_error("opened alone")
    open_fixture(app, app.read_text(encoding="utf-8"))
    lib_error("once roots_app.goose, which imports it, is open")
    close_doc(app)
    lib_error("once roots_app.goose closes")
    hover_has(lib, "6:4", "fn roots_lib::helperfn", "once roots_app.goose closes")
    if not client.request("textDocument/documentSymbol", {"textDocument": {"uri": uri_of(lib)}}):
        fail("roots_lib.goose's symbols once roots_app.goose closes", None)
    atext = app.read_text(encoding="utf-8")
    open_fixture(app, atext)
    open_fixture(app2, app2.read_text(encoding="utf-8"))
    lib_error("with two programs importing it")
    change_doc(app, atext.replace("import roots_lib;", "").replace("roots_lib::helperfn(1)", "1"))
    lib_error("once one of the two programs stops importing it")
    # The configured entry goes while a file only it reached is open: the
    # file gets a root of its own.
    open_fixture(helper, helper.read_text(encoding="utf-8"))
    close_doc(complete)
    close_doc(main)
    client.send("workspace/didChangeConfiguration", {"settings": {"goose": {"entryFiles": []}}}, request=False)
    hover_has(helper, "4:4", "fn helper::twice", "once basics.goose is no entry file")

    # Formatting, of the editor's text, which is not on disk.
    unsaved = fixtures / "format_unsaved.goose"
    messy = ("fn  f(a:i64)->i64 {\r\n    a+1\r\n}\r\n\r\n\r\n\r\nfn g() {}\r\n"
             "fn h() {\r\n    let x = 1;\r\n    x\r\n}\r\nfn  k() {}")
    formatted = subprocess.run([str(exe), "format", "-"], input=messy.encode(), capture_output=True).stdout.decode()
    open_fixture(unsaved, messy)
    fmt = lambda: client.request("textDocument/formatting", {"textDocument": {"uri": uri_of(unsaved)},
                                                             "options": {"tabSize": 4, "insertSpaces": True}})
    edits = fmt()
    if not edits or _apply_edits(messy, edits).replace("\r\n", "\n") != formatted:
        fail("formatting a document", edits)
    # Only the lines that change: the first two, the blank lines, the last.
    touched = {line for e in edits
               for line in range(e["range"]["start"]["line"],
                                 e["range"]["end"]["line"] + (e["range"]["end"]["character"] > 0))}
    if any(line in touched for line in (2, 6, 7, 8, 9, 10)):
        fail("formatting changes only the lines that change", edits)
    change_doc(unsaved, formatted)
    if fmt() != []:
        fail("formatting a formatted document", fmt())
    change_doc(unsaved, "fn f( {\n")
    if fmt() is not None:
        fail("formatting a document that does not parse", fmt())
    close_doc(unsaved)
    if fmt() is not None:
        fail("formatting a document that is not open", fmt())

    # A lone surrogate is one UTF-16 unit, as is the escape after it, which
    # json.dumps writes as é and which is no low surrogate to pair with.
    surrogates = fixtures / "lone_surrogate.goose"
    line = '    let s = "\ud800é"; let y: i64 = true;'
    diags = open_fixture(surrogates, "fn main() {\n" + line + "\n}\n")
    col = len(line[:line.index("true")].encode("utf-16-le", "surrogatepass")) // 2
    if [d["range"]["start"]["character"] for d in diags] != [col]:
        fail(f"a diagnostic after a lone surrogate is not at column {col}", diags)
    close_doc(surrogates)


def _check_shared_module(two, exe, fixtures, base, position, fail):
    # Two programs importing one module, both entry files of a client of
    # their own (docs/design/language_server.md §10): the module's twice is
    # renamed, and its references and callers found, in both programs, each
    # place once, though the first program's analysis answers for the
    # module; and its second half, which only a generic function the second
    # program alone instantiates calls, is found called there.
    shared = fixtures / "two_shared.goose"
    two.request("initialize", {"processId": None, "rootUri": uri_of(fixtures), "capabilities": {},
                               "initializationOptions": {"entryFiles": [str(fixtures / "two_a.goose"),
                                                                        str(fixtures / "two_b.goose")]}})
    two.send("initialized", {}, request=False)
    two.send("textDocument/didOpen", {"textDocument": {"uri": uri_of(shared), "languageId": "goose", "version": 1,
                                                       "text": shared.read_text(encoding="utf-8")}}, request=False)
    sdoc = {"textDocument": {"uri": uri_of(shared)}}

    def places(locations):
        """Each location as file:line:column, sorted."""
        return sorted(f"{loc['uri'].rsplit('/', 1)[-1]}:{loc['range']['start']['line'] + 1}:"
                      f"{loc['range']['start']['character'] + 1}" for loc in locations)

    def renamed(pos):
        changes = two.request("textDocument/rename", {**sdoc, "position": position(pos), "newName": "renamed"})
        return places({"uri": uri, "range": e["range"]} for uri, es in changes["changes"].items() for e in es)

    def callers(pos):
        items = two.request("textDocument/prepareCallHierarchy", {**sdoc, "position": position(pos)})
        calls = two.request("callHierarchy/incomingCalls", {"item": items[0]}) if items else None
        return sorted(f"{c['from']['uri'].rsplit('/', 1)[-1]}:{c['from']['name']}@" +
                      ",".join(str(r["start"]["line"] + 1) for r in c["fromRanges"]) for c in calls or [])

    for what, got, want in (
            ("rename 5:4", renamed("5:4"), ["two_a.goose:5:31", "two_b.goose:6:23", "two_shared.goose:5:4"]),
            ("references 5:4", places(two.request("textDocument/references", {
                **sdoc, "position": position("5:4"), "context": {"includeDeclaration": True}})),
             ["two_a.goose:5:19", "two_b.goose:6:11", "two_shared.goose:5:4"]),
            ("incoming 5:4", callers("5:4"), ["two_a.goose:main@5", "two_b.goose:main@6"]),
            ("rename 8:4", renamed("8:4"), ["two_shared.goose:13:44", "two_shared.goose:8:4"]),
            ("incoming 8:4", callers("8:4"), ["two_shared.goose:apply@13"])):
        if got != want:
            fail(f"two entry files: {what} are not {want}", got)
    # A module used in two programs can have different specializations.
    # The local-name exception must not cross this boundary.
    shared_local = two.request("textDocument/rename", {
        **sdoc, "position": position("5:10"), "newName": "y"}, raw=True)
    if shared_local.get("error", {}).get("code") != -32803 or uri_of(shared) not in shared_local["error"]["message"]:
        fail("shared local rename did not report its conflict", shared_local)
    safety = base / "rename_safety.goose"
    source = ("import std;\nfn main() {\n"
              "    /* 🪿 */ let first = 1; let second = 2;\n"
              "    fn inner(value) { let stop: i64 = value; return capture_name; }\n"
              "    print(first + second);\n}\n"
              "fn unrelated(value) { let stop: i64 = value; return q; }\n")
    safety.write_text(source, encoding="utf-8")
    two.send("textDocument/didClose", sdoc, request=False)
    two.send("workspace/didChangeConfiguration", {"settings": {"goose": {"entryFiles": [str(safety)]}}}, request=False)
    body, uri = "// unsaved\n" + source, uri_of(safety)
    two.send("textDocument/didOpen", {"textDocument": {
        "uri": uri, "languageId": "goose", "version": 1, "text": body}}, request=False)
    if two.diagnostics_for(uri):
        fail("rename safety fixture has diagnostics", two.published.get(uri.lower()))
    before = body[:body.index("first")]
    params = {"textDocument": {"uri": uri}, "position": {
        "line": before.count("\n"), "character": len(before.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2}}
    for name in ("second", "capture_name", "q"):
        result = two.request("textDocument/rename", {**params, "newName": name}, raw=True)
        if (result.get("error", {}).get("code") != -32803 or
                "already used at" not in result.get("error", {}).get("message", "")):
            fail(f"colliding rename to {name} was not refused with its location", result)
    result = two.request("textDocument/rename", {**params, "newName": "renamed_value"})
    edits = result.get("changes", {}).get(uri, [])
    if len(edits) != 2:
        fail("safe Unicode-position rename has wrong edits", result)
    renamed_body = _apply_edits(body, edits)
    before = body[:body.index("unrelated")]
    function_params = {"textDocument": {"uri": uri}, "position": {
        "line": before.count("\n"), "character": len(before.rsplit("\n", 1)[-1].encode("utf-16-le")) // 2}}
    result = two.request("textDocument/rename", {**function_params, "newName": "x"})
    function_body = _apply_edits(body, result.get("changes", {}).get(uri, []))
    if function_body != body.replace("fn unrelated(", "fn x("):
        fail("function rename to a stdlib parameter name has wrong edits", result)
    result = two.request("textDocument/rename", {**function_params, "newName": "abs"}, raw=True)
    if result.get("error", {}).get("code") != -32803:
        fail("function rename to a stdlib declaration was not refused", result)
    for candidate, expected in ((body, "3\n"), (body.replace("first", "second"), "4\n"),
                               (renamed_body, "3\n"), (function_body, "3\n")):
        safety.write_text(candidate, encoding="utf-8")
        code, out, err = tc.run_capture([exe, "run", str(safety), "--offline"])
        if code or out != expected:
            fail("rename runtime output", {"exit": code, "out": out, "err": err, "expected": expected})


def check_local_rename(exe, base, fail):
    """Independent local bindings can share names. A nested use must keep its binding."""
    source = """import task;
namespace short = geometry;
async fn normal(arg: i64) -> i64 { return arg; }
fn local(val: i64) -> i64 { return val; }
fn guarded() -> i64 { let saved = 4; fn bar() -> i64 { return (saved) from guarded; } bar() }
/* 🦆 */ fn add(a: i64) -> i64 { a + 1 }
fn sub(b: i64) -> i64 { b - 1 }
fn left() -> i64 { /* 🦆 */ let total = 4; total + 1 }
fn right() -> i64 { let count = 6; count + 1 }
fn geometry::length() -> i64 { 0 }
fn from_alias() -> i64 { short::length() }
fn outer() -> i64 {
    let bound = 2;
    fn inner(taken: i64) -> i64 { bound + taken }
    if bound > 0 { let shadow = 3; return bound + shadow + inner(4); }
    0
}
fn main() { print(add(2) + sub(7) + left() + right() + outer()); }
"""
    (base / "constants.goose").write_text("let N = 2;\n", encoding="utf-8")
    path = base / "rename_local.goose"
    uri = uri_of(path)
    disk = b"fn main() {}\n"
    path.write_bytes(disk)
    candidates = [source]
    for enc in ("utf-16", "utf-8"):
        with closing(Client(exe, base)) as client:
            client.request("initialize", {"capabilities": {"general": {"positionEncodings": [enc]}}})
            client.send("initialized", {}, request=False)
            client.send("textDocument/didOpen", {"textDocument": {
                "uri": uri, "languageId": "goose", "version": 1, "text": source}}, request=False)
            if client.diagnostics_for(uri):
                fail("local rename fixture has diagnostics", client.published.get(uri.lower()))

            def rename(token, new):
                lines = source[:source.index(token)].split("\n")
                col = len(lines[-1].encode()) if enc == "utf-8" else len(lines[-1].encode("utf-16-le")) // 2
                return client.request("textDocument/rename", {"textDocument": {"uri": uri}, "newName": new,
                                      "position": {"line": len(lines) - 1, "character": col}}, raw=True)

            for name in ("taken", "shadow", "length"):
                error = rename("bound =", name).get("error", {})
                if error.get("code") != -32803 or uri not in error.get("message", ""):
                    fail(f"{enc} rename capturing bound as {name} was not refused with a location", error)
            for token, new, expected in (
                    ("a:", "b", source.replace("add(a:", "add(b:").replace("{ a +", "{ b +")),
                    ("total +", "count", source.replace("total", "count")),
                    ("arg:", "yield", source.replace("arg", "yield")),
                    ("val:", "from", source.replace("val", "from")),
                    ("saved =", "from", source.replace("saved", "from"))):
                reply = rename(token, new)
                changes = reply.get("result", {}).get("changes", {})
                if set(changes) != {uri} or len(changes[uri]) != 2:
                    fail(f"{enc} local rename to {new} should edit just two places", reply)
                edited = _apply_edits(source, changes[uri], enc)
                if edited != expected or path.read_bytes() != disk:
                    fail(f"{enc} local rename to {new} changed unrelated text or disk", reply)
                if edited not in candidates:
                    candidates.append(edited)
            # A declaration can capture a use even without a normal
            # occurrence, e.g. a const-for variable or an implicit it.
            block = "fn foo<F: fn(i64)>(x: i64) { F(x); } fn main() { let a = 1; foo(42) { print(a) } }"
            for version, (body, token, new) in enumerate((
                    ("fn main() { let a = 4; const for <C> in [1] { print(a); } } fn other(C: i64) -> i64 { C }",
                     "a =", "C"),
                    ("import constants; fn fill(a: i64) -> i64[N] { [a; 2] } fn other(N: i64) -> i64 { N } "
                     "fn main() { print(fill(4)); }", "a:", "N"),
                    (block, "a =", "it"),
                    ("import task; async fn val(a: i64) -> i64 { return a; } fn main() {}", "a:", "await"),
                    ("import task; async coro fn values(a: i64) yields i64 -> i64 { yield a; return a; } "
                     "fn main() {}", "a:", "yield"),
                    ("fn foo() -> i64 { let a = 4; fn bar() -> i64 { return a /* value */ from foo; } bar() } "
                     "fn main() { print(foo()); } fn other(from: i64) -> i64 { from }", "a =", "from"),
                    # A fresh name can leave uses behind in an unchecked
                    # generic tail, a recovered block or a stale tree.
                    ("fn add(a) { let stop: i64 = a; return a; } fn main() {}", "a)", "fresh"),
                    ("fn add(a: i64) -> i64 { let x = ; a } fn main() {}", "a:", "fresh"),
                    ("fn add(a: i64) -> i64 { fn inner(v) { let n: i64 = v; return a; } a } fn main() {}",
                     "a:", "fresh"),
                    ("/*", "", "fresh")), 2):
                client.send("textDocument/didChange", {"textDocument": {"uri": uri, "version": version},
                            "contentChanges": [{"text": body}]}, request=False)
                pos = {"line": 0, "character": body.index(token) if token else 7}
                query = {"textDocument": {"uri": uri}, "position": pos}
                reply = client.request("textDocument/rename", {**query, "newName": new}, raw=True)
                if reply.get("error", {}).get("code") != -32803 or "file:" not in reply["error"]["message"]:
                    fail(f"{enc} unsafe rename to {new} for {body}", reply)
                if body == block:
                    edits = client.request("textDocument/rename", {**query, "newName": "kept"})["changes"][uri]
                    if _apply_edits(body, edits, enc) != block.replace("a =", "kept =").replace("print(a)", "print(kept)"):
                        fail("safe rename in a trailing block", edits)
            client.shutdown()

    for candidate in candidates:
        path.write_text(candidate, encoding="utf-8")
        for command in ("check", "run"):
            code, out, err = tc.run_capture([exe, command, str(path), "--offline"])
            if code or (command == "run" and out != "32\n"):
                fail(f"local rename {command}", {"source": candidate, "exit": code, "out": out, "err": err})


def check_buffer_imports(exe, base):
    """Unsaved modules take the same import precedence as saved ones."""
    base = Path(base).resolve()
    for case, name in (("plain", "buffer_module"), ("local", "math"), ("blessed", "gfx"),
                       ("stdlib", "math"), ("empty", "math"), ("package", "buffer_pkg")):
        directory = base / case
        directory.mkdir(parents=True, exist_ok=True)
        root = directory / "main.goose"
        libdir = directory / "stdlib" if case == "stdlib" else directory
        libdir.mkdir(exist_ok=True)
        module = libdir / f"{name}.goose"
        if module.exists():
            raise RuntimeError(f"buffer import fixture must not exist on disk: {module}")
        options = {"entryFiles": [str(root)]}
        if case == "stdlib":
            options["stdlib"] = str(libdir)
        declaration = f"namespace {name};\nfn buffered_value() -> i64 {{ 42 }}\n"
        text = f"import {name};\nfn main() {{ let value = {name}::buffered_value(); }}\n"
        if case == "empty":
            declaration = ""
            text = f"import {name};\nfn main() {{}}\n"
        if case == "package":
            package = directory / "package"
            package.mkdir(exist_ok=True)
            (package / f"{name}.goose").write_text(declaration, encoding="utf-8")
            text = f'import {name} from "./package";\nimport {name};\nfn main() {{}}\n'
        with closing(Client(exe, directory)) as client:
            client.request("initialize", {"capabilities": {}, "initializationOptions": options})
            client.send("initialized", {}, request=False)
            for path, body in ((module, declaration), (root, text)):
                client.send("textDocument/didOpen", {"textDocument": {
                    "uri": uri_of(path), "languageId": "goose", "version": 1, "text": body}}, request=False)
            doc = {"textDocument": {"uri": uri_of(root)}}
            target = client.request("textDocument/definition", {**doc, "position": {"line": 0, "character": 7}})
            errors = [d for d in client.published.get(uri_of(root).lower(), []) if d.get("severity") == 1]
            if case == "package":
                if not any("is both a file of this package" in d["message"] for d in errors):
                    raise RuntimeError(f"unsaved package conflict was not diagnosed: {errors}")
            elif errors or not target or target["uri"].lower() != uri_of(module).lower():
                raise RuntimeError(f"{case} buffer import: errors={errors}, definition={target}")
            client.shutdown()


def _token_lengths(data):
    tokens, line, char = {}, 0, 0
    for i in range(0, len(data), 5):
        dline, dchar, length = data[i:i + 3]
        line += dline
        char = char + dchar if dline == 0 else dchar
        tokens[(line, char)] = length
    return tokens


def check_diagnostic_versions(exe, fixtures, fail):
    """Check every push, including intermediate replacements for a shared module."""
    uri = uri_of(fixtures / "roots_lib.goose")
    entries = [str(fixtures / f"roots_app{s}.goose") for s in ("", "2")]
    prefix = "fn helperfn(x: i64) -> i64 { /* 🦆 */ x + "
    good = "namespace roots_lib;\n" + prefix + "1 }\n"
    bad = good.replace("1 }", "missing }")

    def run(client, support, encoding):
        caps = {"general": {"positionEncodings": [encoding]}}
        if support is not None:
            caps["textDocument"] = {"publishDiagnostics": {"versionSupport": support}}
        client.request("initialize", {"capabilities": caps, "initializationOptions": {"entryFiles": entries}})
        client.send("initialized", {}, request=False)

        def width(s):
            return len(s.encode()) if encoding == "utf-8" else len(s.encode("utf-16-le")) // 2

        column = width(prefix)
        offset = 0

        def check(version, expected, *, interrupted=None):
            nonlocal offset
            # The request settles all dirty roots. A fast server can have
            # published the interrupted edit before seeing its replacement.
            client.request("workspace/symbol", {"query": "finish"})
            updates = client.diagnostics_since(offset, uri)
            offset = len(client.pending)
            if not updates:
                fail(f"no diagnostics for version {version}", updates)
            for i, params in enumerate(updates):
                want = expected
                if interrupted is not None and params.get("version") == interrupted and i + 1 < len(updates):
                    want = "missing"
                elif support is True and version is not None:
                    if params.get("version") != version:
                        fail(f"expected diagnostics version {version}", updates)
                elif "version" in params:
                    fail("unexpected diagnostics version", params)
                errors = params["diagnostics"]
                if len(errors) != int(bool(want)):
                    fail(f"expected {want or 'a clear'} for version {version}", updates)
                if want == "missing" and ("missing" not in errors[0]["message"] or
                                          errors[0]["range"]["start"] != {"line": 1, "character": column}):
                    fail(f"wrong {encoding} diagnostic for version {version}", params)

        def edit(version, text, *, opening=False, span=None):
            doc = {"uri": uri, "version": version}
            if opening:
                doc.update(languageId="goose", text=text)
                client.send("textDocument/didOpen", {"textDocument": doc}, request=False)
            else:
                change = {"text": text}
                if span:
                    change["range"] = {"start": {"line": 1, "character": column},
                                       "end": {"line": 1, "character": column + span}}
                client.send("textDocument/didChange", {"textDocument": doc, "contentChanges": [change]}, request=False)

        check(None, "disk")
        edit(0, good, opening=True)
        check(0, "")
        edit(3, "missing", span=1)
        check(3, "missing")
        edit(7, "1", span=len("missing"))
        check(7, "")
        if support is True:
            edit(8, bad)
            edit(42, good)
            check(42, "", interrupted=8)
            client.send("textDocument/didClose", {"textDocument": {"uri": uri}}, request=False)
            check(None, "disk")
            edit(0, bad, opening=True)
            check(0, "missing")
            edit(2**31 - 1, good)
            check(2**31 - 1, "")
            client.send("textDocument/didClose", {"textDocument": {"uri": uri}}, request=False)
            check(None, "disk")
            edit(-2**31, bad, opening=True)
            check(-2**31, "missing")
            for invalid in (True, 2**31, -2**31 - 1, 1.0, 1.5, None):
                edit(invalid, good)
                check(None, "")

            # An explicit BOM counts in both the error range and the
            # instantiation site even though the parser strips it.
            app = uri_of(Path(entries[0]))
            source = "\ufefffn f(x: i64) -> i64 { /* 🦆 */ x + missing } fn main() { print(f(12)); }"
            client.send("textDocument/didOpen", {"textDocument": {
                "uri": app, "languageId": "goose", "version": 1, "text": source}}, request=False)
            client.request("workspace/symbol", {"query": "finish"})
            updates = client.diagnostics_since(offset, app)
            if not updates:
                fail("no diagnostics for open file with BOM", updates)

            def span(token, length):
                start = width(source[:source.index(token)])
                return {"start": {"line": 0, "character": start}, "end": {"line": 0, "character": start + length}}

            for params in updates:
                diag, = params["diagnostics"]
                related = [r["location"] for r in diag["relatedInformation"]]
                if (params.get("version") != 1 or diag["range"] != span("missing", 7) or
                        {"uri": app, "range": span("f(12)", 1)} not in related):
                    fail(f"incorrect {encoding} range after a BOM", params)

            # Query the last character of the declaration. Forgetting the
            # prefix on input misses it. The next line has no prefix.
            source = "\ufefffn main() { /* 🦆 */ let first = 1;\n    print(first); }"
            doc = {"textDocument": {"uri": app}}
            client.send("textDocument/didChange", {"textDocument": {"uri": app, "version": 2},
                        "contentChanges": [{"text": source}]}, request=False)
            decl = span("first", 5)
            col = decl["start"]["character"]
            params = {**doc, "position": {"line": 0, "character": col + 4}}
            hover = client.request("textDocument/hover", params)
            if not hover or hover["range"] != decl:
                fail(f"incorrect {encoding} hover after a BOM", hover)
            tokens = _token_lengths(client.request("textDocument/semanticTokens/full", doc)["data"])
            use = source.splitlines()[1].index("first")
            if tokens.get((0, col)) != 5 or tokens.get((1, use)) != 5:
                fail(f"incorrect {encoding} tokens after a BOM", sorted(tokens.items()))
            result = client.request("textDocument/rename", {**doc, "position": {"line": 1, "character": use},
                                                            "newName": "renamed"})
            edits = result.get("changes", {}).get(app, [])
            if len(edits) != 2 or _apply_edits(source, edits, encoding) != source.replace("first", "renamed"):
                fail(f"incorrect {encoding} rename after a BOM", result)
        client.shutdown()

    for support, encoding in ((True, "utf-16"), (True, "utf-8"), (False, "utf-16"), (None, "utf-16")):
        with closing(Client(exe, fixtures)) as client:
            run(client, support, encoding)


def check_position_encodings(exe, fixtures, fail):
    """Position encodings (docs/design/language_server.md §10): a client
    offering UTF-8 gets byte columns, and one that does not, UTF-16 units,
    in what it asks and in what it is told. Each client opens
    encodings.goose, whose names follow characters that differ in the two."""
    path = fixtures / "encodings.goose"
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    uri = uri_of(path)
    doc = {"textDocument": {"uri": uri}}

    def line_of(needle):
        """The 1-based line holding needle."""
        return next(i + 1 for i, line in enumerate(lines) if needle in line)

    def check_offer(client, offered, want):
        what = f"offering {offered}"

        def col(line, needle, nth=0):
            """needle's 0-based column on the 1-based line, in the encoding."""
            at = -1
            for _ in range(nth + 1):
                at = lines[line - 1].index(needle, at + 1)
            prefix = lines[line - 1][:at]
            return len(prefix.encode()) if want == "utf-8" else len(prefix.encode("utf-16-le")) // 2

        def pos(line, needle, nth=0):
            return {"line": line - 1, "character": col(line, needle, nth)}

        caps = {} if offered is None else {"general": {"positionEncodings": offered}}
        init = client.request("initialize", {"processId": None, "rootUri": uri_of(fixtures), "capabilities": caps,
                                             "initializationOptions": {"entryFiles": [str(path)]}})
        got = init["capabilities"].get("positionEncoding")
        if got != want:
            fail(f"{what}: the position encoding is not {want}", init["capabilities"])
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri, "languageId": "goose", "version": 1, "text": text}}, request=False)
        diags = client.diagnostics_for(uri, lambda d: len(d) > 0)

        # The error at `missing`, after é and 🦆 on its line.
        bad = line_of("missing")
        errors = [d for d in diags if d["severity"] == 1]
        if (len(errors) != 1 or errors[0]["range"]["start"] != pos(bad, "missing") or
                errors[0]["range"]["end"] != {"line": bad - 1, "character": col(bad, "missing") + len("missing")}):
            fail(f"{what}: the error is not at `missing` in {want} columns", diags)

        # A use after 🦆🦆, and its declaration after é∑🦆: the position
        # asked is read in the encoding, and the place answered written in it.
        decl, use = line_of("let total"), line_of("print(")
        got = client.request("textDocument/definition", {**doc, "position": pos(use, "total")})
        if not got or got["range"]["start"] != pos(decl, "total"):
            fail(f"{what}: the definition of total is not at {decl}:{col(decl, 'total')}", got)
        got = client.request("textDocument/hover", {**doc, "position": pos(use, "total")})
        if not got or "total" not in got["contents"]["value"]:
            fail(f"{what}: no hover of total", got)
        got = client.request("textDocument/references", {**doc, "position": pos(decl, "total"),
                                                         "context": {"includeDeclaration": True}})
        if sorted((r["range"]["start"]["line"], r["range"]["start"]["character"]) for r in got or []) != \
                sorted([(decl - 1, col(decl, "total")), (use - 1, col(use, "total"))]):
            fail(f"{what}: the references of total", got)

        # Semantic tokens: total's at its use starts where it does in the
        # encoding and is five units long in both.
        got = client.request("textDocument/semanticTokens/full", doc)
        tokens = _token_lengths(got["data"])
        if tokens.get((use - 1, col(use, "total"))) != len("total"):
            fail(f"{what}: no five-unit token for total at {use}:{col(use, 'total')}", tokens)

        # A UTF-8 column inside 🦆 is taken back to the duck's start, which
        # holds no name; in UTF-16 the same number is a column of its own.
        if want == "utf-8":
            inside = {"line": use - 1, "character": col(use, "🦆") + 2}
            got = client.request("textDocument/hover", {**doc, "position": inside})
            if got:
                fail(f"{what}: a hover inside 🦆", got)

    for offered, want in ((None, "utf-16"), (["utf-16"], "utf-16"), (["utf-32"], "utf-16"),
                          (["utf-8", "utf-16"], "utf-8"), (["utf-32", "utf-16", "utf-8"], "utf-8")):
        with closing(Client(exe, fixtures)) as client:
            check_offer(client, offered, want)
            client.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Exercise the language server over stdio.")
    parser.add_argument("--exe", type=Path, required=True)
    exe = parser.parse_args().exe.resolve()
    with TemporaryDirectory() as tmp:
        os.environ["GOOSE_HOME"] = os.environ["SUNBIT_HOME"] = str(Path(tmp) / "cache")
        check_lsp_protocol(exe, Path(tmp))
    print("Language server protocol checks passed")

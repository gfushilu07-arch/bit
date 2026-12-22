"""Act as an LLDB DAP peer, and audit the entire request stream independently."""
import json
import os
from pathlib import Path
import subprocess
import sys


SETTINGS = {"target.load-cwd-lldbinit": "false",
            "target.load-script-from-symbol-file": "false",
            "target.prefer-dynamic-value": "no-dynamic-values"}
ENTRY = "tests/area_test.goose"


def frame(payload):
    sys.stdout.buffer.write(b"Content-Length: %d\r\n\r\n" % len(payload) + payload)
    sys.stdout.buffer.flush()


def send(**message):
    frame(json.dumps(dict(seq=0, **message), ensure_ascii=False).encode())


def event(kind, **fields):
    send(type="event", event=kind, body=fields)


def receive():
    stream = sys.stdin.buffer
    while header := stream.readline():
        if not header.startswith(b"Content-Length: ") or stream.readline() != b"\r\n":
            raise ValueError(header)
        yield json.loads(stream.read(int(header.split()[1])))


def backend(mode):
    # The peer never opens the program. Its transcript survives even a forced
    # shutdown, so an unexpected command cannot masquerade as a negative test.
    program = source = None
    stepped = False
    thread = 110
    with Path(os.environ["SUNBIT_DAP_REPLAY_LOG"]).open("a", encoding="utf-8") as log:
        print(json.dumps(sys.argv[2:]), file=log, flush=True)
        for q in receive():
            print(json.dumps(q), file=log, flush=True)
            cmd, args = q["command"], q.get("arguments", {})

            def respond(success=True, offset=0, **body):
                send(type="response", command=cmd, request_seq=q["seq"] + offset, success=success, body=body)

            if cmd == "initialize":
                for key, value in SETTINGS.items():
                    if mode == "unsafe" and key == "target.load-cwd-lldbinit":
                        value = "warn"
                    event("output", category="console", output=f"{key} (enum) = {value}\n")
                if mode == "conflict":
                    event("output", category="console", output="target.load-cwd-lldbinit (enum) = warn\n")
                respond(supportsConfigurationDoneRequest=mode != "unsupported", supportTerminateDebuggee=True,
                        supportsSteppingGranularity=True, **{"$__lldb_version": "lldb-2103.0.37.1\n"})
            elif cmd == "launch":
                program = args["program"]
                if mode == "launch-failed":
                    respond(False)
                    continue
                # LLDB normally orders these the other way around.
                event("initialized")
                event("module", reason="new", module=dict(id="demo", path=program))
                respond()
            elif cmd == "setBreakpoints":
                source = args["source"]
                bp = dict(id=41, verified=True, source=source, line=3 if mode == "moved" else 2, column=31)
                if mode == "virtual-breakpoint":
                    bp["source"] = dict(source, sourceReference=42)
                if mode == "early-shift" and args["breakpoints"]:
                    event("breakpoint", reason="changed", breakpoint=dict(bp, line=3))
                respond(breakpoints=[bp] if args["breakpoints"] else [])
                if mode == "stale-step" and not args["breakpoints"]:
                    event("stopped", reason="step", threadId=thread, allThreadsStopped=True)
            elif cmd == "configurationDone":
                name = program + ".other" if mode == "wrong-program" else program
                for _ in range({"no-process": 0, "two-process": 2}.get(mode, 1)):
                    event("process", name=name, systemProcessId=99999999, startMethod="launch", isLocalProcess=True)
                if mode == "cancel":
                    respond()
                    Path("cancel.ready").touch()
                    continue
                if mode == "ok":
                    for i in range(1024):
                        event("module", reason="new", module=dict(id=i, name="SECRET"))
                    event("output", category="stdout", output='{"event":"stopped","body":{"reason":"exception"}}')
                if mode == "shift":
                    event("breakpoint", reason="changed", breakpoint=dict(id=41, line=3, verified=True))
                for verified in ((False,) if mode in ("unresolved", "unverified-hit") else (False, True)):
                    event("breakpoint", reason="changed", breakpoint=dict(id=41, line=2, verified=verified))
                if mode in ("miss", "unresolved"):
                    event("exited", exitCode=124)
                    event("terminated")
                else:
                    event("stopped", threadId=thread, reason="breakpoint", allThreadsStopped=True,
                          hitBreakpointIds=[13 if mode == "wrong-id" else 41])
                    if mode == "premature":
                        event("stopped", threadId=thread, reason="step", allThreadsStopped=True)
                    if mode == "resumed":
                        event("continued", threadId=thread, allThreadsContinued=True)
                respond()
            elif cmd == "threads":
                if mode in ("duplicate-key", "surrogate"):
                    bad = b'"id":110,"id":110' if mode == "duplicate-key" else br'"id":110,"name":"\ud800"'
                    frame(b'{"type":"response","seq":0,"request_seq":%d,"command":"threads",'
                          b'"success":true,"body":{"threads":[{%s}]}}' % (q["seq"], bad))
                    continue
                if mode == "bad-command":
                    send(type="response", command="stackTrace", request_seq=q["seq"], success=True, body={})
                    continue
                respond(threads=[dict(id=thread, name="Thread 1")], offset=int(mode == "bad-seq"))
                if mode == "duplicate":
                    respond(threads=[dict(id=thread, name="Thread 1")])
            elif cmd == "stackTrace":
                # Reuse both frame IDs. Only the current line and PC change.
                line = 3 if stepped or mode == "wrong-line" else 2
                frames = [dict(id=524288, name="area_g", source=source, line=line, column=31,
                               instructionPointerReference="0x1008" if stepped else "0x1004", moduleId="demo"),
                          dict(id=524289, name="main_g", source=source, line=6, column=10,
                               instructionPointerReference="0x2004", moduleId="demo")]
                if mode == "foreign-module":
                    frames[0]["moduleId"] = "external"
                if mode == "bad-pc":
                    frames[1]["instructionPointerReference"] = "?"
                if mode == "duplicate-frame":
                    frames[1]["id"] = frames[0]["id"]
                if mode == "caller-pc" and stepped:
                    frames[1]["instructionPointerReference"] = "0x2008"
                if mode == "runtime" and stepped:
                    frames[0]["name"] = "SECRET"
                if mode == "same-line" and stepped:
                    frames[0]["line"] = 2
                if mode == "same-pc" and stepped:
                    frames[0]["instructionPointerReference"] = "0x1004"
                if mode == "module-change" and stepped:
                    frames[0]["moduleId"] = "other"
                if mode == "virtual-frame" or (mode == "virtual-step" and stepped):
                    frames[0]["source"] = dict(source, sourceReference=42)
                if mode == "wrong-path":
                    path = Path(source["path"])
                    frames[0]["source"] = dict(source, path=(path.parent / "other" / path.name).as_posix())
                respond(stackFrames=frames, totalFrames=len(frames))
            elif cmd == "scopes":
                respond(scopes=[dict(name="Locals", presentationHint="locals", expensive=False,
                                     variablesReference=9 if stepped and mode == "lost-ref" else 1, namedVariables=4),
                                dict(name="Registers", presentationHint="registers", expensive=False,
                                     variablesReference=1 if mode == "duplicate-scope" else 2)])
            elif cmd == "variables":
                raw = dict(w_g="6", h_g="7", a_g="48" if stepped else "4294969764", t0="987654321")
                locals_ = []
                for i, (k, v) in enumerate(raw.items()):
                    slot = dict(name=k, type="int64_t" if mode == "alias" else "gs_i64", value=v,
                                variablesReference=0, evaluateName="SECRET")
                    if mode != "missing-memory":
                        slot["memoryReference"] = hex(8192 + i * 8)
                    if mode in ("zero-slot", "shared-slot"):
                        slot["memoryReference"] = "0x0" if mode == "zero-slot" else "0x100"
                    locals_.append(slot)
                if mode == "invalidated":
                    event("invalidated", areas=["variables"])
                respond(variables=locals_)
            elif cmd == "next":
                stepped = True
                if mode == "stale-step":
                    respond()
                    continue
                event("continued", threadId=thread, allThreadsContinued=True)
                if mode == "early":
                    event("exited", exitCode=7)
                    event("terminated")
                else:
                    if mode == "thread":
                        thread += 1
                    if mode == "thread-life":
                        # The OS reused the ID, but the original thread is gone.
                        event("thread", reason="exited", threadId=thread)
                        event("thread", reason="started", threadId=thread)
                    hits = {"hitBreakpointIds": 41} if mode == "wrong-hits" else {}
                    event("stopped", reason="exception" if mode in ("signal", "cleanup-exit") else "step",
                          threadId=thread, allThreadsStopped=True, **hits)
                respond()
            elif cmd == "continue":
                if mode == "double-exit":
                    event("exited", exitCode=1)
                    event("exited", exitCode=2)
                    respond()
                    continue
                respond(allThreadsContinued=True)
                if mode == "extra-stop":
                    event("stopped", reason="breakpoint", threadId=thread, allThreadsStopped=True,
                          hitBreakpointIds=[41])
                    continue
                if mode != "terminated":
                    event("exited", exitCode=1)
                if mode == "late-exit":
                    event("exited", exitCode=2)
                event("terminated")
            elif cmd == "disconnect":
                if mode == "cleanup-exit":
                    event("exited", exitCode=99)
                if mode == "after-disconnect":
                    def packet(message):
                        payload = json.dumps(dict(seq=0, **message)).encode()
                        return b"Content-Length: %d\r\n\r\n" % len(payload) + payload
                    ack = dict(type="response", command=cmd, request_seq=q["seq"], success=True)
                    late = dict(type="event", event="exited", body=dict(exitCode=2))
                    sys.stdout.buffer.write(packet(ack) + packet(late))
                    sys.stdout.buffer.flush()
                    return
                respond(mode not in ("cancel", "disconnect-failed"))
                return
            else:
                raise ValueError(cmd)


def check_replay(probe, work):
    from debug_artifacts import require
    from debug_validate import validate_report

    no_comparison = ("missing-memory", "caller-pc", "bad-pc", "zero-slot", "shared-slot")

    cases = set()

    def run(mode, outcome):
        require(mode not in cases, mode)
        cases.add(mode)
        (work / "cancel.ready").unlink(missing_ok=True)
        transcript = work / (mode + ".jsonl")
        transcript.write_bytes(b"")
        env = dict(os.environ, SUNBIT_DAP_REPLAY_LOG=str(transcript), PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([probe, sys.executable, Path(__file__).resolve(), mode], cwd=work, env=env,
                           timeout=12, capture_output=True)
        records = [json.loads(line) for line in transcript.read_text(encoding="utf-8").splitlines()]
        require(records and not p.stderr, (mode, p))
        flags, requests = records[0], records[1:]
        expected = ["--repl-mode", "variable"]
        for k, v in SETTINGS.items():
            expected.extend(["--pre-init-command", f"!settings set {k} {v}", "--pre-init-command", f"!settings show {k}"])
        require(flags == expected, flags)
        require(requests and all(q["type"] == "request" for q in requests), requests)
        commands = [q["command"] for q in requests]
        seqs = [q["seq"] for q in requests]
        require(seqs == sorted(set(seqs)) and seqs[0] > 0, seqs)
        require(commands[0] == "initialize" and commands.count("initialize") == 1, commands)
        require(set(commands) <= {"initialize", "launch", "setBreakpoints", "configurationDone", "threads",
                                  "stackTrace", "scopes", "variables", "next", "continue", "disconnect"}, commands)
        require(commands.count("launch") == int(outcome != "unsupported_backend"), (mode, commands))
        require(commands.count("disconnect") == 1 and commands[-1] == "disconnect", (mode, commands))
        stepped = False
        for q in requests:
            cmd, args = q["command"], q.get("arguments", {})
            if cmd == "initialize":
                require(args.get("$__lldb_sourceInitFile") is False, args)
            elif cmd == "launch":
                require(Path(args["program"]) == work / "test-program" and Path(args["cwd"]) == work, args)
                require(args.get("disableSTDIO") is True and args.get("detachOnError") is False
                        and args.get("console") == "internalConsole" and not args.get("runInTerminal")
                        and args.get("enableAutoVariableSummaries") is False
                        and args.get("enableSyntheticChildDebugging") is False
                        and not args.get("shellExpandArguments") and not any(k.endswith("Commands") for k in args), args)
            elif cmd == "setBreakpoints":
                require(Path(args["source"]["path"]) == work / ENTRY, args)
            elif cmd == "disconnect":
                require(args.get("terminateDebuggee") is True, args)
            elif cmd in ("next", "continue", "stackTrace"):
                require(args["threadId"] == (111 if stepped and mode == "thread" else 110), args)
                if cmd == "next":
                    stepped = True
            elif cmd == "variables":
                require(args["variablesReference"] == (9 if stepped and mode == "lost-ref" else 1), args)
            elif cmd == "scopes":
                require(args["frameId"] == 524288, args)
        for sentinel in (b"0x", b"4294969764", b"987654321", b"SECRET", b"area_g", b"w_g"):
            require(sentinel not in p.stdout, (mode, p))
        r = validate_report(p.stdout, p.returncode)
        require(r["outcome"] == outcome, (mode, r, commands))
        if outcome == "observed":
            cleanup = "unconfirmed" if mode == "disconnect-failed" else "confirmed"
            require(r["cleanup"] == cleanup, (mode, r, commands))
            require(r["program"] == dict(state="exited", exit_code=1), r)
            require(r["resolved"] == dict(path=ENTRY, line=2), r)
            require([s["frames"][0]["line"] for s in r["stops"]] == [2, 3], r)
            for i, stop in enumerate(r["stops"]):
                require([v.get("value", v.get("reason")) for v in stop["variables"]]
                        == ["6", "7", "48" if i else "declaration_line"], r)
            if mode in no_comparison:
                require(not r.get("changes"), r)
            else:
                binding = r["stops"][0]["variables"][2]["binding"]
                require(r.get("changes") == [{"kind": "first_readable", "binding": binding, "from": 1, "to": 2}], r)
            require([q["arguments"]["breakpoints"] for q in requests if q["command"] == "setBreakpoints"]
                    == [[{"line": 2}], []], commands)
            require(commands.count("next") == commands.count("continue") == 1, commands)
            require(max(i for i, c in enumerate(commands) if c == "setBreakpoints") < commands.index("next"), commands)
            for cmd in ("threads", "stackTrace", "scopes", "variables"):
                require(commands[:commands.index("next")].count(cmd) == 1
                        and commands[commands.index("next"):commands.index("continue")].count(cmd) == 1, commands)
        return r

    for mode in ("ok", "alias", "lost-ref", *no_comparison, "unverified-hit", "disconnect-failed"):
        run(mode, "observed")
    for mode in ("unsupported", "unsafe", "conflict"):
        run(mode, "unsupported_backend")
    run("launch-failed", "launch_failed")
    for mode in ("bad-seq", "duplicate", "bad-command", "premature", "double-exit", "resumed",
                 "duplicate-key", "surrogate", "late-exit", "wrong-hits", "stale-step",
                 "duplicate-frame", "duplicate-scope", "invalidated", "after-disconnect"):
        run(mode, "protocol_error")
    for mode in ("no-process", "wrong-program", "two-process"):
        r = run(mode, "protocol_error")
        require(r["program"] == dict(state="unknown") and r["cleanup"] == "unconfirmed", (mode, r))
    for mode in ("moved", "wrong-line", "wrong-path", "unresolved", "shift", "early-shift",
                 "virtual-breakpoint", "virtual-frame", "foreign-module"):
        run(mode, "breakpoint_unresolved")
    for mode, reason in (("thread", "thread_changed"), ("wrong-id", "other_breakpoint"),
                         ("thread-life", "thread_changed"), ("same-pc", "unexpected_stop"),
                         ("module-change", "unmapped_frame"), ("virtual-step", "unmapped_frame"),
                         ("runtime", "unmapped_frame"), ("same-line", "unexpected_stop"),
                         ("extra-stop", "other_breakpoint"), ("cleanup-exit", "signal"),
                         ("signal", "signal"), ("early", "early_exit")):
        r = run(mode, "interrupted")
        expected = {"wrong-id": 0, "extra-stop": 2}.get(mode, 1)
        require(r["interruption"]["reason"] == reason and len(r["stops"]) == expected, r)
        if mode == "early":
            require(r["program"] == dict(state="exited", exit_code=7), r)
        elif mode in ("runtime", "virtual-step", "module-change"):
            require("actual" not in r["interruption"], r)
        elif mode == "cleanup-exit":
            require(r["program"]["state"] != "exited", r)
        elif mode in ("signal", "thread", "extra-stop"):
            actual = r["interruption"]["actual"]
            require(actual["path"] == ENTRY and actual["line"] == 3, r)
            require((r["interruption"]["thread"] != r["stops"][0]["thread"]) == (mode == "thread"), r)
    r = run("miss", "not_hit")
    require(r["program"] == dict(state="exited", exit_code=124), r)
    r = run("terminated", "protocol_error")
    require(r["program"]["state"] == "unknown", r)
    r = run("cancel", "cancelled")
    require(r["cleanup"] == "unconfirmed", r)
    print(f"LLDB DAP replay passed ({len(cases)} cases) including a breakpoint at line 2, "
          "next to line 3, refreshed locals, interruption and cleanup", flush=True)


if __name__ == "__main__":
    backend(sys.argv[1])

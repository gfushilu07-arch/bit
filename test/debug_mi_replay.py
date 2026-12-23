"""Replay GDB 12.1 MI2 records with a short-lived, isolated Linux process for PID checks."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ENTRY = "tests/area_test.goose"
OPTIONS = ["--nx", "--nh", "--quiet", "--interpreter=mi2", "-iex", "set auto-load off"]
SETTINGS = {"-gdb-set " + s for s in (
    "may-call-functions off", "startup-with-shell off", "debuginfod enabled off",
    "disable-randomization off", "print elements 32", "mi-async on", "confirm off")}
CHECKS = {"-gdb-show auto-load " + name for name in (
    "local-gdbinit", "python-scripts", "gdb-scripts", "libthread-db")}
CHECKS.update(("-gdb-show may-call-functions", "-gdb-show startup-with-shell"))
TTY = "-inferior-tty-set /dev/null"
VERIFY_TTY = "-inferior-tty-show"


def quoted(s):
    return json.dumps(s, ensure_ascii=False)


def commands(work):
    project = work / "调试 工程"
    return [f'-environment-cd {quoted(project.as_posix())}',
            f'-file-exec-and-symbols {quoted((work / "test-program").as_posix())}',
            f'-break-insert --source {quoted((project / ENTRY).as_posix())} --line 2']


def emit(*records):
    # GDB escapes bytes, so a single CJK character produces three octal escapes.
    record = "\n".join(records)
    escaped = "".join(chr(b) if b < 128 else f"\\{b:03o}" for b in record.encode())
    sys.stdout.buffer.write(escaped.encode("ascii") + b"\n")
    sys.stdout.buffer.flush()


def exited(code, *, group="i1", status=None):
    emit('=thread-exited,id="1",group-id="i1"')
    emit(f'=thread-group-exited,id="{group}",exit-code="{status or code}"')
    if code == "0":
        emit('*stopped,reason="exited-normally"')
    else:
        emit(f'*stopped,reason="exited",exit-code="{code}"')


def backend(mode):
    work = Path.cwd()
    source = work / "调试 工程" / ENTRY
    setup = commands(work)
    thread, line = 1, 2
    child = None

    def frame(level=0, *, stopped=False):
        path = source
        if mode == "wrong-source" and not level:
            path = source.parent / "other" / source.name
        file = quoted(path.as_posix())
        pc = "0x6010" if level else ("0x641d" if line == 2 else "0x6459")
        if not level and mode == "wrong-pc":
            pc = "0x6400"
        if not level and mode == "same-pc":
            pc = "0x641d"
        if level == 1 and line == 3 and mode == "caller-pc":
            pc = "0x6080"
        func = "main_g" if level else "area_g"
        if level >= 2:
            func = f"native_{level}"
        prefix = "" if stopped else f'level="{level}",'
        if mode == "shared-frame" and not level:
            prefix += 'from="/tmp/SECRET.so",'
        return ('{' + prefix + f'addr="{pc}",func="{func}",file={file},fullname={file},'
                f'line="{6 if level else line}",arch="i386:x86-64"' + '}')

    def stop(reason):
        emit(f'*stopped,{reason},frame={frame(stopped=True)},thread-id="{thread}",stopped-threads="all"')

    with Path(os.environ["SUNBIT_MI_REPLAY_LOG"]).open("a", encoding="utf-8") as log:
        print(json.dumps(sys.argv[2:]), file=log, flush=True)
        emit('=thread-group-added,id="i1"')
        emit("(gdb) ")
        for raw in sys.stdin.buffer:
            text = raw.decode().rstrip("\r\n")
            print(json.dumps(text), file=log, flush=True)
            token, cmd = re.fullmatch(r"([0-9]+)(-.*)", text).groups()

            def reply(payload="done"):
                emit(token + "^" + payload)
                emit("(gdb) ")

            if cmd == "-gdb-exit":
                # Keep the trailing contradiction in the same pipe write.
                if mode == "late-exit":
                    emit(token + "^exit", '*stopped,reason="exited",exit-code="01"')
                elif mode == "late-group":
                    emit(token + "^exit", token + "^exit", '=thread-group-started,id="i2",pid="99999998"')
                elif mode == "signal-duplicate":
                    emit(str(int(token) - 1) + "^running", token + "^exit")
                elif mode != "no-exit-ack":
                    emit(token + "^exit")
                return
            if cmd == TTY and mode == "tty-error":
                reply('error,msg="SECRET"')
            elif cmd in SETTINGS or cmd in (TTY, *setup[:2], "-break-delete 1", "-gdb-set print repeats 0"):
                reply()
            elif cmd in CHECKS or cmd in ("-gdb-show debuginfod enabled", "-gdb-show confirm"):
                enabled = mode == "unsafe" and cmd == "-gdb-show auto-load local-gdbinit"
                reply('done,value="on"' if enabled else 'done,value="off"')
            elif cmd == VERIFY_TTY:
                terminal = "/dev/tty" if mode == "tty" else "/dev/null"
                reply(f'done,inferior_tty_terminal="{terminal}"')
            elif cmd == setup[2]:
                path = quoted(source.as_posix())
                bp = ('{number="1",type="breakpoint",disp="keep",enabled="y",addr="0x641d",'
                      f'func="area_g",file={path},fullname={path},line="{3 if mode == "moved" else 2}",'
                      'thread-groups=["i1"],times="0"}')
                reply("done,bkpt=" + bp)
            elif cmd.startswith("-exec-"):
                if cmd == "-exec-run":
                    if mode == "launch-failed":
                        reply('error,msg="SECRET"')
                        continue
                    group = "i2" if mode == "wrong-group" else "i1"
                    pid = 99999999
                    if sys.platform == "linux":
                        child = subprocess.Popen([work / "test-program"], start_new_session=True,
                                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                 stderr=subprocess.DEVNULL)
                        (work / "inferior.pid").write_text(str(child.pid))
                        if mode == "dead-inferior":
                            child.terminate()
                            child.wait(timeout=2)
                        if mode != "missing-pid":
                            pid = child.pid
                    emit(f'=thread-group-started,id="{group}",pid="{pid}"')
                    if mode != "missing-thread":
                        owner = "i2" if mode == "foreign-thread" else "i1"
                        emit(f'=thread-created,id="1",group-id="{owner}"')
                    if mode == "wrong-function":
                        bp = bp.replace('func="area_g"', 'func="other_g"')
                    emit("=breakpoint-modified,bkpt=" + bp)
                if child and (mode == "miss" or cmd == "-exec-continue --thread 1" and mode != "disconnect"
                              or mode == "early" and cmd == "-exec-next --thread 1"):
                    child.terminate()
                    child.wait(timeout=2)
                if mode != "early-stop":
                    reply("running")
                if mode == "before-running" and cmd == "-exec-run":
                    stop('reason="breakpoint-hit",disp="keep",bkptno="1"')
                    continue
                if cmd == "-exec-next --thread 1" and mode == "late-modified":
                    emit("=breakpoint-modified,bkpt=" + bp.replace('number="1"', 'number="9"'))
                running = "2" if mode == "wrong-running" and cmd == "-exec-next --thread 1" else "all"
                emit(f'*running,thread-id="{running}"')
                if mode == "stream":
                    for prefix in "~@&":
                        emit(prefix + quoted('*stopped,reason="exited",exit-code="0174"\nSECRET'))
                    for i in range(1024):
                        emit(f'=library-loaded,id="SECRET{i}",thread-group="i1",ranges=[{{from="0x4010"}}]')
                if cmd == "-exec-run":
                    if mode == "dead-thread":
                        emit('=thread-exited,id="1",group-id="i1"')
                    if mode == "miss":
                        exited("0174")
                    else:
                        stop('reason="breakpoint-hit",disp="keep",bkptno="1"')
                        if mode == "premature":
                            stop('reason="end-stepping-range"')
                elif cmd == "-exec-next --thread 1":
                    line = 3
                    if mode == "early":
                        exited("052")
                    elif mode in ("signal", "signal-duplicate"):
                        stop('reason="signal-received",signal-name="SIGABRT",signal-meaning="Aborted"')
                    elif mode == "other":
                        stop('reason="breakpoint-hit",disp="keep",bkptno="2"')
                    else:
                        if mode == "thread":
                            thread = 2
                        if mode == "reused-thread":
                            emit('=thread-exited,id="1",group-id="i1"', '=thread-created,id="1",group-id="i1"')
                        stop('reason="end-stepping-range"')
                elif cmd == "-exec-continue --thread 1":
                    if mode == "disconnect":
                        return
                    if mode == "group-only":
                        emit('=thread-group-exited,id="i1",exit-code="01"')
                        return
                    if mode == "signalled":
                        emit('=thread-exited,id="1",group-id="i1"', '=thread-group-exited,id="i1"',
                             '*stopped,reason="exited-signalled",signal-name="SIGKILL",signal-meaning="Killed"')
                        continue
                    exited({"exit42": "052", "normal": "0", "bad-octal": "08"}.get(mode, "01"),
                           group="i2" if mode == "exit-group" else "i1",
                           status="052" if mode == "exit-mismatch" else None)
                else:
                    raise ValueError(cmd)
                if mode == "early-stop":
                    reply("running")
            elif cmd == f"-thread-info {thread}":
                if mode == "moved-during-stop" and line == 2:
                    emit("=breakpoint-modified,bkpt=" + bp.replace("0x641d", "0x6543"))
                data = f'done,threads=[{{id="{thread}",target-id="Thread 0x123 (LWP 99999999)",'
                if mode != "missing-top":
                    top = frame().replace('line="2"', 'line="9"') if mode == "wrong-top" else frame()
                    data += f'frame={top},'
                data += 'name="test-program",state="stopped"}]'
                if mode == "unknown-token":
                    emit(str(int(token) + 100) + "^" + data)
                else:
                    reply(data)
                    if mode == "duplicate-token":
                        reply(data)
            elif cmd == f"-stack-list-frames --thread {thread} 0 8":
                depth = 9 if mode == "truncated" else 2
                reply("done,stack=[" + ",".join("frame=" + frame(i) for i in range(depth)) + "]")
            elif cmd == f"-stack-list-variables --thread {thread} --frame 0 --simple-values":
                a = "48" if line == 3 else "140722925511576"
                if line == 2 and mode == "first-optimized":
                    a = "<optimized out>"
                a_type = "gs_u64" if line == 2 and mode == "first-type" else "gs_i64"
                a_arg = 'arg="1",' if mode == "local-as-arg" else ""
                w_arg = {"missing-arg": "", "invalid-arg": 'arg="yes",'}.get(mode, 'arg="1",')
                duplicate = ',value="48"' if mode == "duplicate-key" else ""
                reply(f'done,variables=[{{name="w_g",{w_arg}type="gs_i64",value="6"}},'
                      '{name="h_g",arg="1",type="gs_i64",value="7"},'
                      f'{{name="a_g",{a_arg}type="{a_type}",value="{a}"{duplicate}}},'
                      '{name="t0",type="gs_i64",value="4294967297"}]')
            else:
                raise ValueError(cmd)


def check_replay(probe, work):
    from debug_artifacts import require
    from debug_validate import validate_report
    from debug_values import variables

    if sys.platform == "linux":
        # A renamed /bin/sleep can be a multicall executable that exits
        # immediately. Keep a private image for the real pidfd checks.
        import toolchain as tc
        source = work / "inferior.c"
        source.write_text("#include <unistd.h>\nint main(void) { sleep(8); return 0; }\n", encoding="ascii")
        ok, output = tc.test_cc("native").compile(source, work / "test-program")
        require(ok, output)
    setup = commands(work)
    queries = ["-thread-info 1", "-stack-list-frames --thread 1 0 8",
               "-stack-list-variables --thread 1 --frame 0 --simple-values"]
    expected = (["-exec-run"] + queries + ["-break-delete 1", "-exec-next --thread 1"]
                + queries + ["-exec-continue --thread 1", "-gdb-exit"])
    allowed = (SETTINGS | CHECKS | set(setup + expected) |
               {TTY, VERIFY_TTY, "-gdb-set print repeats 0", "-gdb-show debuginfod enabled", "-gdb-show confirm",
                "-thread-info 2", "-stack-list-frames --thread 2 0 8"})
    cases = set()

    def run(mode, outcome):
        cases.add(mode)
        log = work / (mode + ".jsonl")
        marker = work / "inferior.pid"
        marker.unlink(missing_ok=True)
        log.write_bytes(b"")
        env = dict(os.environ, SUNBIT_MI_REPLAY_LOG=str(log), PYTHONDONTWRITEBYTECODE="1")
        p = subprocess.run([probe, sys.executable, Path(__file__).resolve(), mode], cwd=work,
                           capture_output=True, env=env, timeout=12)
        if marker.exists():
            require(not Path("/proc", marker.read_text()).exists(), (mode, "live inferior"))
        records = [json.loads(s) for s in log.read_text(encoding="utf-8").splitlines()]
        require(records and not p.stderr and records[0] == OPTIONS, (mode, p, records[:2]))
        tokens, requests = [], []
        for record in records[1:]:
            match = re.fullmatch(r"([0-9]+)(-.*)", record)
            require(match and match[2] in allowed, (mode, record))
            tokens.append(int(match[1]))
            requests.append(match[2])
        require(tokens and tokens[0] > 0 and tokens == sorted(set(tokens)), tokens)
        launches = int(mode not in ("unsafe", "tty", "tty-error", "moved"))
        require(requests.count("-exec-run") == launches, (mode, requests))
        if launches:
            before = requests[:requests.index("-exec-run")]
            require(SETTINGS | CHECKS | set(setup + [TTY, VERIFY_TTY]) <= set(before), before)
            require(before.index(TTY) < before.index(VERIFY_TTY), before)
            for key in ("may-call-functions", "startup-with-shell"):
                require(before.index("-gdb-set " + key + " off") < before.index("-gdb-show " + key), before)
        for sentinel in (b"SECRET", b"0x", b"140722925511576", b"4294967297", b"area_g", b"w_g", os.fsencode(work)):
            require(sentinel not in p.stdout, (mode, p))
        r = validate_report(p.stdout, p.returncode)
        require(r["outcome"] == outcome and r["adapter"] == "gdb-mi2", (mode, r, requests))
        return r, requests

    for mode, code in (("ok", 1), ("early-stop", 1), ("stream", 1), ("exit42", 42), ("normal", 0),
                       ("caller-pc", 1), ("truncated", 1), ("first-type", 1), ("first-optimized", 1)):
        r, requests = run(mode, "observed")
        require(requests[requests.index("-exec-run"):] == expected, requests)
        require(r["program"] == dict(state="exited", exit_code=code) and r["cleanup"] == "confirmed", r)
        require(r["resolved"] == dict(path=ENTRY, line=2), r)
        require([s["frames"][0] for s in r["stops"]] ==
                [dict(path=ENTRY, line=n, function="area") for n in (2, 3)], r)
        require(variables(r) == dict(w="6", h="7", a="declaration_line")
                and variables(r, 1) == dict(w="6", h="7", a="48"), r)
        if mode in ("caller-pc", "truncated", "first-type", "first-optimized"):
            require(not r.get("changes"), r)
        else:
            key = r["stops"][0]["variables"][2]["binding"]
            require(r.get("changes") == [{"binding": key, "kind": "first_readable", "from": 1, "to": 2}], r)
    for mode in ("missing-arg", "invalid-arg", "local-as-arg"):
        r, _ = run(mode, "observed")
        w, a = ("6", "unavailable") if mode == "local-as-arg" else ("unavailable", "48")
        require(variables(r) == dict(w=w, h="7", a="declaration_line")
                and variables(r, 1) == dict(w=w, h="7", a=a), r)
        unavailable = r["stops"][1]["variables"][2 if mode == "local-as-arg" else 0]
        require(unavailable["state"] == "unknown" and "value" not in unavailable, r)
    for mode in ("unsafe", "tty", "tty-error"):
        r, requests = run(mode, "unsupported_backend")
        require(r["program"]["state"] == "not_started" and setup[1] not in requests, requests)
    run("launch-failed", "launch_failed")
    for mode in ("moved", "wrong-source", "shared-frame", "wrong-pc", "wrong-function", "moved-during-stop"):
        r, _ = run(mode, "breakpoint_unresolved")
        require(not r["stops"], r)
        if mode == "moved":
            require(r["resolved"] == dict(path=ENTRY, line=3), r)
    r, _ = run("miss", "not_hit")
    require(r["program"] == dict(state="exited", exit_code=124), r)
    r, _ = run("signalled", "interrupted")
    require(r["program"] == dict(state="signaled", signal=9) and r["observation"] == "complete"
            and r["interruption"] == dict(reason="signal"), r)
    r, _ = run("group-only", "protocol_error")
    require(r["program"] == dict(state="unknown"), r)
    for mode in ("missing-thread", "foreign-thread", "dead-thread"):
        r, _ = run(mode, "protocol_error")
        require(not r["stops"], r)
    for mode, why in (("early", "early_exit"), ("thread", "thread_changed"), ("signal", "signal"),
                      ("other", "other_breakpoint"), ("same-pc", "unexpected_stop"),
                      ("reused-thread", "thread_changed")):
        r, _ = run(mode, "interrupted")
        require(r["interruption"]["reason"] == why and r["observation"] == "partial", r)
        if mode == "early":
            require(r["program"] == dict(state="exited", exit_code=42), r)
        else:
            require(r["interruption"]["actual"] == dict(path=ENTRY, line=3), r)
            require((r["interruption"]["thread"] != r["stops"][0]["thread"]) == (mode == "thread"), r)
    for mode in ("unknown-token", "duplicate-token", "bad-octal", "duplicate-key", "disconnect", "premature",
                 "before-running", "exit-group", "exit-mismatch", "missing-top", "wrong-top", "late-modified",
                 "wrong-group", "wrong-running", "signal-duplicate"):
        r, _ = run(mode, "protocol_error")
        require(r["program"]["state"] != "exited", r)
        if mode == "wrong-group":
            require(r["cleanup"] == "unconfirmed", r)
    if sys.platform == "linux":
        r, requests = run("dead-inferior", "protocol_error")
        require(not r["stops"] and "-thread-info 1" not in requests and r["cleanup"] == "confirmed", r)
        r, _ = run("missing-pid", "protocol_error")
        require(not r["stops"] and r["cleanup"] == "unconfirmed", r)
    for mode in ("late-exit", "no-exit-ack", "late-group"):
        r, _ = run(mode, "protocol_error")
        require(r["program"] == dict(state="exited", exit_code=1), r)
        if mode == "late-group":
            require(r["cleanup"] == "unconfirmed", r)
    print(f"GDB MI2 replay passed ({len(cases)} cases) including area:2 w=6 h=7, next to area:3 a=48, "
          "octal paths and exit codes, stream isolation and interruptions", flush=True)


if __name__ == "__main__":
    backend(sys.argv[1])

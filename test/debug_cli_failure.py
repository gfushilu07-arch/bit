"""Exercise bit debug failure handling without requiring a host debugger."""
import os
from pathlib import Path
import re
import subprocess
import sys
import time

from debug_artifacts import ENTRY, require, setup
from debug_mi_replay import CHECKS, OPTIONS, SETTINGS, TTY, VERIFY_TTY, emit, quoted


def backend(name):
    """Answer only the setup commands and one run of this fixture."""
    root = Path(os.environ["DEBUG_FIXTURE"])
    app = Path(os.environ["DEBUG_APP"])
    source = quoted((app / ENTRY).as_posix())
    program = Path.cwd() / "test-program"
    setup_commands = {TTY, "-environment-cd " + quoted(app.as_posix() + "/"),
                      "-environment-cd " + quoted(app.as_posix()),
                      "-file-exec-and-symbols " + quoted(program.as_posix())}
    with (root / "attempts").open("a") as log:
        print(name, file=log, flush=True)
        require(name == "gdb" and sys.argv[2:] == OPTIONS, sys.argv)
        emit('=thread-group-added,id="i1"', '(gdb) ')
        for raw in sys.stdin.buffer:
            token, cmd = re.fullmatch(r"([0-9]+)(-.*)", raw.decode().rstrip()).groups()
            result = "done"
            if cmd in CHECKS:
                result += ',value="off"'
            elif cmd == VERIFY_TTY:
                result += ',inferior_tty_terminal="/dev/null"'
            elif cmd == f"-break-insert --source {source} --line 4":
                result += (',bkpt={number="1",type="breakpoint",enabled="y",addr="0x641d",'
                           f'func="main_g",fullname={source},line="4",thread-groups=["i1"]}}')
            elif cmd == "-exec-run":
                print(cmd, file=log, flush=True)
                emit('~"PRIVATE_MI_OUTPUT\\n"')
                print("PRIVATE_DEBUG_LOG", file=sys.stderr, flush=True)
                if os.environ["DEBUG_FAILURE"] == "launch_failed":
                    result = 'error,msg="PRIVATE_LAUNCH_DETAIL"'
                else:
                    child = subprocess.Popen([program], cwd=app, start_new_session=True, stdin=subprocess.DEVNULL,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    emit(f'=thread-group-started,id="i1",pid="{child.pid}"',
                         '=thread-created,id="1",group-id="i1"', token + '^running', '*running,thread-id="all"')
                    # Wait for an MI query to ensure the driver has consumed
                    # the PID before dropping the backend. Never assume that
                    # the reader has advanced just because the pipe flushed.
                    emit('*stopped,reason="breakpoint-hit",bkptno="1",thread-id="1",stopped-threads="all",'
                         f'frame={{addr="0x641d",func="main_g",fullname={source},line="4"}}')
                    require(re.fullmatch(rb"[0-9]+-thread-info 1", sys.stdin.buffer.readline().strip()), cmd)
                    deadline = time.monotonic() + 5
                    while time.monotonic() < deadline and child.poll() is None:
                        if (app / "pid").exists():
                            require(int((app / "pid").read_text()) == child.pid, child.pid)
                            print("disconnect", file=log, flush=True)
                            return  # Drop both pipes while the compiled test is still running.
                        time.sleep(.01)
                    raise AssertionError("test did not publish its PID")
            elif cmd == "-gdb-exit":
                emit(token + "^exit")
                return
            else:
                require(cmd in SETTINGS or cmd in setup_commands, cmd)
            emit(token + "^" + result, "(gdb) ")


def check_failures(bit, work):
    if sys.platform != "linux":
        print("Skipped CLI launch refusal and backend loss (Linux MI2 fixture required)", flush=True)
        return

    from debug_dap_live import WAIT
    from debug_mi_live import check_gone
    from debug_validate import validate_report

    root = work.resolve()
    tools = root / "tools"
    tools.mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
    env.update(SUNBIT_HOME=str(root / "cache"), GIT_ALLOW_PROTOCOL="", DEBUG_FIXTURE=str(root),
               PYTHONDONTWRITEBYTECODE="1")
    app, _, _ = setup(bit, root, env)
    (app / ENTRY).write_text(WAIT.replace("60000", "12000"), encoding="utf-8")
    lock = (app / "bit.lock").read_bytes()
    for name in ("gdb", "lldb-dap", "lldb"):
        tool = tools / name
        tool.write_text(f'#!/bin/sh\nexec "$DEBUG_PYTHON" -B "$DEBUG_SCRIPT" {name} "$@"\n')
        tool.chmod(0o755)
    env.update(PATH=str(tools) + os.pathsep + env["PATH"], DEBUG_PYTHON=sys.executable, DEBUG_APP=str(app),
               DEBUG_SCRIPT=str(Path(__file__).resolve()))
    args = [bit, "debug", "--json=1", "--test", ENTRY, "--break", f"{ENTRY}:4", "--watch", "pid",
            "--timeout-ms", "30000"]
    attempts = root / "attempts"
    for outcome in ("launch_failed", "protocol_error"):
        attempts.write_bytes(b"")
        p = subprocess.run(args, cwd=app, env=dict(env, DEBUG_FAILURE=outcome), capture_output=True, timeout=36)
        require(p.returncode == 1 and not p.stderr and b"PRIVATE_" not in p.stdout
                and os.fsencode(root) not in p.stdout, (p.returncode, p.stdout[:256], p.stderr[:256]))
        r = validate_report(p.stdout, p.returncode)
        require(r["outcome"] == outcome and r["cleanup"] == "confirmed" and r["adapter"] == "gdb-mi2"
                and r["build"]["source"] == "matched" and r["observation"] == "none", r)
        expected = ["gdb", "-exec-run"]
        if outcome == "launch_failed":
            require(not (app / "runs").exists() and not (app / "pid").exists(), r)
        else:
            expected.append("disconnect")
            require((app / "runs").read_text() == "x" and r["program"] == {"state": "terminated"}, r)
            check_gone(app / "pid")
        require(attempts.read_text().splitlines() == expected, attempts.read_text())
        require((app / "bit.lock").read_bytes() == lock, "lock changed")
        require(not list((root / "cache").glob("build/prog/*/debug-*")), "private outputs survived")
        print(f"CLI {outcome} with one backend, one run request and confirmed cleanup", flush=True)


if __name__ == "__main__":
    backend(sys.argv[1])

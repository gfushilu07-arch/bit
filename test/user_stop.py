"""Signal only the child server, using a private console on Windows."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys

from countd_stop import child, line, send
from logstored_service import STOP_EVENT


def stop(cmd, db, env):
    with child([*cmd, db], db.parent, env, STOP_EVENT) as proc:
        port = int(line(proc.stdout).split()[1])
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("GET", "/health")
            reply = conn.getresponse()
            assert reply.read() == b'{"ok":true}' and conn.sock is not None
            send(proc, STOP_EVENT)
            out, err = proc.communicate(timeout=12)
            assert proc.returncode == 0 and out.split() == b"STOP 1 1 0 0 0 1 0".split() and not err, (out, err)
            try:
                assert not conn.sock.recv(1)
            except ConnectionResetError:
                pass
        finally:
            conn.close()


def check_stop(cmd, db, env):
    if os.name != "nt":
        stop(cmd, db, env)
        return
    args = json.dumps([list(map(str, cmd)), str(db)])
    result = subprocess.run([sys.executable, Path(__file__).resolve(), args], cwd=db.parent, env=env,
                            capture_output=True, timeout=90, creationflags=subprocess.CREATE_NEW_CONSOLE)
    if result.returncode:
        raise AssertionError((result.returncode, result.stdout, result.stderr))


if __name__ == "__main__":
    command, database = json.loads(sys.argv[1])
    stop(command, Path(database), os.environ.copy())

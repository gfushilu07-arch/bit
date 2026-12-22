"""Run copied SUNB-124 executables with no compiler, cache or loader overrides."""
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic_ns

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "test"))
sys.path.append(str(ROOT / "bench/edit_build"))
from countd_service import request, server
from release_target import standalone_environment
from workloads import ARGS, RECORDS


def _check(code, out, err, expected, *, failure="", status=0):
    def normalize(data):
        return data.replace(b"\r\n", b"\n") if os.name == "nt" else data

    if (code, normalize(out), normalize(err)) != (status, expected.encode(), failure.encode()):
        raise ValueError(f"unexpected application result: exit {code}, stdout {out[:200]!r}, stderr {err[:200]!r}")


def exercise(binary: Path, app: str) -> dict:
    """Validate success and diagnostic paths. Exclude input setup and negative tests from timing."""
    cwd = binary.parent
    if app not in ARGS:
        raise ValueError(f"unknown application: {app}")
    if not binary.is_absolute() or binary.is_symlink() or not binary.is_file() or list(cwd.iterdir()) != [binary]:
        raise ValueError("expected one copied executable in a private directory")
    env = standalone_environment()
    # Do not rediscover default per-user caches or preload a library from the build host.
    env = {k: v for k, v in env.items() if not k.startswith(("LD_", "XDG_"))}
    env.update(HOME=str(cwd), USERPROFILE=str(cwd), LOCALAPPDATA=str(cwd), APPDATA=str(cwd))
    argv = [binary, *ARGS[app]]

    def run(command, expected, **checks):
        begin = monotonic_ns()
        result = subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, timeout=45)
        elapsed = monotonic_ns() - begin
        _check(result.returncode, result.stdout, result.stderr, expected, **checks)
        return elapsed

    if app == "hello":
        output, failure = "Hello, Sunbit!\n", ""
        start_ns = run_ns = run(argv, output)
    elif app == "logq":
        output, failure = "100000\n", "records.jsonl:3: expected a JSON object\n"
        fixture = cwd / ARGS[app][-1]
        if fixture == binary:
            raise ValueError("executable name conflicts with input")
        records = RECORDS.encode()
        try:
            fixture.write_bytes(records)
            start_ns = run(argv, "2\n")
            fixture.write_bytes(records * 50_000)
            run_ns = run(argv, output)
            fixture.write_bytes(records + b"[]\n")
            run(argv, "", failure=failure, status=1)
        finally:
            fixture.unlink(missing_ok=True)
    elif app == "countd":
        output, failure = "STOP 1 0\n", "usage: countd [positive-request-count]\n"
        begin = monotonic_ns()
        with server(argv, cwd, env) as (proc, address):
            ready = monotonic_ns()
            start_ns = ready - begin
            request(address, [bytes(range(16))], 16)
            out, err = proc.communicate(timeout=15)
            run_ns = monotonic_ns() - ready
            _check(proc.returncode, out, err, output)
        run([binary, "0"], "", failure=failure, status=2)
    else:
        raise ValueError(f"unknown application: {app}")
    if list(cwd.iterdir()) != [binary]:
        raise ValueError("unexpected files in deployment directory after execution")
    return dict(start_ns=start_ns, run_ns=run_ns, output=output, failure=failure)

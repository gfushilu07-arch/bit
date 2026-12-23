"""Foreground timing, semantic preflight and finite TCP client (no external Python packages)."""
import ctypes
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "test"))
sys.path.insert(0, str(ROOT / "scripts"))
import countd_concurrency
import countd_service
from toolchain import windows_memory_counters

WINDOWS = os.name == "nt"
REQUESTS = 64
PAYLOAD = bytes(range(256)) * 16
MAX_OUTPUT = 1 << 20


def require(condition, message):
    if not condition:
        raise ValueError(message)


def logq_contract(exe, cwd, env):
    """Same byte outputs, exit codes and error *locations*. Parser prose can differ."""
    info = b'{ "level":"info", "message":"one" }'
    warn = br'{"level":"w\u0061rn","level":"info"}'
    data = info + b"\r\n" + warn
    large = b'{"message":"' + b"x" * (65535 - len(b'{"message":"')) + "🦆".encode() + b'"}'
    path = cwd / "input log.jsonl"
    path.write_bytes(large + b"\r\n" + info)
    usage = b"usage: logq [--level VALUE] [--count] [FILE|-]\n"
    mixed = b'{"level":null,"level":"info"}\n{"inner":{"level":"info"}}\n{"level":3}\n'
    cases = [
        ([], data, 0, info + b"\n" + warn + b"\n", b""),
        (["--level", "info", "-"], data, 0, info + b"\n", b""),
        (["--count", "--level", "warn"], data, 0, b"1\n", b""),
        (["--count", "--level", "info"], mixed, 0, b"0\n", b""),
        (["--count"], b"", 0, b"0\n", b""),
        (["--help"], b"", 0, usage, b""),
        (["--level", "--count"], b"", 2, b"", usage),
        (["a", "b"], b"", 2, b"", usage),
        (["absent.jsonl"], b"", 1, b"", b"absent.jsonl: cannot read file\n"),
        ([path.name], b"", 0, large + b"\n" + info + b"\n", b""),
    ]
    for bad in (b"{", b"[]", b"", b'{"level":"info",}', b'{"x":"\xff"}', b"{}{}"):
        broken = info + b"\n" + bad + b"\n"
        cases.append(([], broken, 1, info + b"\n", b"stdin:2: "))
        cases.append((["--count"], broken, 1, b"", b"stdin:2: "))

    for flags, stdin, code, out, err in cases:
        result = subprocess.run([exe, *flags], input=stdin, capture_output=True, cwd=cwd, env=env, timeout=30)
        matches = (re.fullmatch(rb"stdin:2: [^\r\n]+\r?\n", result.stderr) if err == b"stdin:2: "
                   else result.stderr == err)
        require(result.returncode == code and result.stdout == out and matches,
                (flags, stdin[:100], code, result.returncode, result.stdout[:120], result.stderr[:120]))
    return len(cases)


def countd_contract(exe, cwd, env):
    for flag in ("0", "2147483648", "-1"):
        result = subprocess.run([exe, flag], cwd=cwd, env=env, capture_output=True, timeout=30)
        require(result.returncode == 2 and not result.stdout and result.stderr.splitlines() ==
                [b"usage: countd [--log-accept] [positive-request-count]"], result)
    countd_service.exercise([exe, "7"], cwd, env)
    countd_concurrency.run_case([exe], cwd, env, finite=True)


def process_usage(proc, timeout):
    if WINDOWS:
        proc.wait(timeout=timeout)
        handle = ctypes.c_void_p(int(proc._handle))
        values = [ctypes.c_ulonglong() for _ in range(4)]
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        if not kernel.GetProcessTimes(handle, *(ctypes.byref(v) for v in values)):
            raise ctypes.WinError(ctypes.get_last_error())
        cpu = (values[2].value + values[3].value) * 100
        return cpu, windows_memory_counters(int(proc._handle)).PeakWorkingSetSize
    # Use the foreground process's own wait status, before Popen can reap it.
    _, status, usage = os.wait4(proc.pid, 0)
    proc.returncode = os.waitstatus_to_exitcode(status)
    return round((usage.ru_utime + usage.ru_stime) * 1e9), usage.ru_maxrss * (1 if sys.platform == "darwin" else 1024)


def terminate(proc):
    if WINDOWS:
        kill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
        subprocess.run([kill, "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10)
        proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def timed(command, cwd, env, *, diagnostic=None, requests=0, timeout=180):
    """Read both streams concurrently. Only a complete line qualifies for first-result timing."""
    output, errors, latencies = bytearray(), bytearray(), []
    first_ns = None
    failed = []

    def consume(stream, buf):
        nonlocal first_ns
        try:
            while line := stream.readline(MAX_OUTPUT + 1):
                now = perf_counter_ns()
                if len(buf) + len(line) > MAX_OUTPUT:
                    raise ValueError("unexpected volume of child output")
                buf.extend(line)
                if not line.endswith(b"\n") or first_ns is not None:
                    continue
                if diagnostic:
                    match = buf is errors and diagnostic in line and b"error" in line
                else:
                    match = buf is output
                if not match:
                    continue
                first_ns = now - start
                if requests:
                    ready = re.fullmatch(rb"READY ([1-9][0-9]{0,4})\r?\n", line)
                    require(ready, line)
                    for _ in range(requests):
                        before = perf_counter_ns()
                        countd_service.request(("127.0.0.1", int(ready[1])), [PAYLOAD], len(PAYLOAD))
                        latencies.append(perf_counter_ns() - before)
        except Exception as exc:
            failed.append(exc)
            terminate(proc)
        finally:
            stream.close()

    start = perf_counter_ns()
    proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=not WINDOWS)
    watchdog = threading.Timer(timeout, terminate, (proc,))
    watchdog.daemon = True
    readers = [threading.Thread(target=consume, args=(stream, buf), daemon=True)
               for stream, buf in ((proc.stdout, output), (proc.stderr, errors))]
    try:
        watchdog.start()
        for reader in readers:
            reader.start()
        cpu_ns, peak_bytes = process_usage(proc, timeout)
        elapsed = perf_counter_ns() - start
    finally:
        watchdog.cancel()
        if proc.returncode is None:
            terminate(proc)
            proc.wait()
        for reader in readers:
            if reader.ident is not None:
                reader.join(timeout=5)
    require(not any(r.is_alive() for r in readers), "open pipe after process exit")
    if failed:
        raise failed[0]
    require(elapsed < timeout * 1e9, "child exceeded timeout")
    require(proc.returncode == 0 if not diagnostic else proc.returncode != 0 and first_ns,
            (command, proc.returncode, bytes(output[-700:]), bytes(errors[-1200:])))
    stats = dict(wall_ns=elapsed, cpu_ns=cpu_ns, peak_bytes=peak_bytes, code=proc.returncode)
    if requests:
        require(len(latencies) == requests and not errors and output.splitlines()[1:] ==
                [f"STOP {requests} 0".encode()], (latencies, output, errors))
        stats.update(request_ns=latencies, ready_ns=first_ns)
    return stats, bytes(output), bytes(errors), first_ns

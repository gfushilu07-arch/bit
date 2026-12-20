"""Replay two failures and a recoverable load delay against a Linux countd build."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import signal
import socket
import sys
import time
from types import SimpleNamespace
from unittest.mock import patch

import soak
from soak_report import inspect_log


def command(args, target, seconds):
    return ["soak.py", "--reuse-build", str(args.reuse_build), "--source-revision", args.source_revision,
            "--output", str(target), "--seconds", str(seconds), "--wave-seconds", "1", "--sample-seconds", "5"]


def report(args, target, *, failed):
    result = inspect_log(target / "samples.jsonl", progress=failed, short=not failed, hourly=True,
                         original_build=args.reuse_build / "samples.jsonl", verify_app=target / "countd",
                         verify_sampler=Path(soak.__file__), verify_project=soak.PROJECT)
    expected = {"app", "sampler"} | {"inputs/" + name for name in soak.PROJECT_FILES}
    if not result["original_build_matched"] or result["verified_files"].keys() != expected:
        raise AssertionError(f"{target.name} lost build provenance")
    if result["state"] != ("error" if failed else "complete") or result["completed_48h"]:
        raise AssertionError(f"{target.name} reported an unexpected outcome")
    return result


def check_first_request(sock, proc):
    # A clean process exit alone does not prove the empty request succeeded.
    # Keep stderr open for the next admission attempt.
    sock.shutdown(socket.SHUT_WR)
    with sock.makefile("rb") as stream:
        reply = stream.read(5)
    if reply != bytes(4):
        raise RuntimeError(f"expected zero count and EOF, got {reply!r}")
    code = proc.wait(timeout=10)
    output = proc.stdout.read()
    if code != 0 or output.splitlines() != [b"STOP 1 0"]:
        raise RuntimeError(f"unexpected first stop: {code}, {output!r}")


def replay(args, delayed):
    case = "late-client" if delayed else "finite-service"
    target = args.output / case
    exchange, admitted, child = soak.exchange, soak.admitted, soak.child

    def late(sock, trace, proc):
        # The first slow client after warm-up keeps its usual 50 ms write gap.
        if trace["connection"] == 6:
            time.sleep(3.5)
        return exchange(sock, trace, proc)

    def finite(cmd, *a, **kw):
        return child([*cmd, "1"], *a, **kw)

    def finish_first(stack, proc, address, traces):
        # Reap before attempting connection 2 to avoid a race between EOF
        # on the acceptance pipe and a process exit visible to poll().
        first = admitted(stack, proc, address, traces[:1])
        check_first_request(first[0], proc)
        return first + admitted(stack, proc, address, traces[1:])

    with ExitStack() as patches:
        patches.enter_context(patch.object(sys, "argv", command(args, target, 15)))
        if delayed:
            patches.enter_context(patch.object(soak, "exchange", late))
        else:
            patches.enter_context(patch.object(soak, "child", finite))
            patches.enter_context(patch.object(soak, "admitted", finish_first))
        try:
            soak.main()
        except (AssertionError, OSError):
            pass
        else:
            raise AssertionError(f"{case} unexpectedly succeeded")

    error = report(args, target, failed=True)["error"]
    cleanup = error["cleanup"]
    lane = error["clients"][1]
    if not (lane["failed_ns"] <= error["wave_failed_ns"] <= cleanup["before_ns"] <= cleanup["after_ns"]):
        raise AssertionError(f"{case} lost failure chronology")
    observed = (lane["connection"], lane["returncode_at_failure"], cleanup["returncode_before"],
                cleanup["kill_requested"], cleanup["returncode_after"])
    expected = (6, None, None, True, -signal.SIGKILL) if delayed else (2, 0, 0, False, 0)
    if observed != expected:
        raise AssertionError((case, observed, expected))
    if delayed and lane["after_accept_ms"]["first_write"] < 3500:
        raise AssertionError("client delay missing from the trace")
    print(case, lane["failed_stage"], observed)


def check_gap(result, starts):
    peak = result["max_wave_gap_window"]
    if not peak or not peak["previous"] or not peak["next"] or peak["observed"]["sample"] != 2:
        raise AssertionError(("load gap was not located", peak))
    # Check actual starts independently. An unchanged cumulative maximum
    # cannot by itself show whether subsequent waves recovered.
    long_gap = starts[1] - starts[0]
    following = starts[2] - starts[1]
    if not (long_gap >= 5 and following < long_gap
            and round(long_gap, 4) == result["max_wave_gap_s"] == peak["observed"]["max_wave_gap_s"]
            and peak["previous"]["waves"] == peak["observed"]["waves"] == 1
            and peak["next"]["max_wave_gap_s"] == peak["observed"]["max_wave_gap_s"]):
        raise AssertionError((starts, peak))
    return long_gap, following


def replay_gap(args):
    target = args.output / "delayed-wave"
    starts = []
    wave = soak.wave
    latest = None

    def monotonic():
        nonlocal latest
        latest = time.monotonic()
        return latest

    def delayed(pool, proc, address, accepted, *rest):
        if accepted:
            # measure's last monotonic() before wave is the batch start.
            # Sampling anew here would include arbitrary scheduling delays.
            starts.append(latest)
        result = wave(pool, proc, address, accepted, *rest)
        if len(starts) == 1:
            # All four clients have finished. Pause only the load generator.
            time.sleep(5)
        return result

    clock = SimpleNamespace(monotonic=monotonic, monotonic_ns=time.monotonic_ns, sleep=time.sleep)
    with ExitStack() as patches:
        patches.enter_context(patch.object(sys, "argv", command(args, target, 22)))
        patches.enter_context(patch.object(soak, "wave", delayed))
        patches.enter_context(patch.object(soak, "time", clock))
        soak.main()
    result = report(args, target, failed=False)
    long_gap, following = check_gap(result, starts)
    print(target.name, round(long_gap, 3), round(following, 3), result["stop"], result["restart"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse-build", required=True, type=Path)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "linux":
        parser.error("requires the Linux countd sampler")
    args.output.mkdir(parents=True, exist_ok=False)
    for delayed in (True, False):
        replay(args, delayed)
    replay_gap(args)


if __name__ == "__main__":
    main()

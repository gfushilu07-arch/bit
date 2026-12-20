"""Replay two real Linux service failures against a trusted countd smoke build."""
import argparse
from contextlib import ExitStack
from pathlib import Path
import signal
import socket
import sys
import time
from unittest.mock import patch

import soak
from soak_report import inspect_log


def replay(args, delayed):
    case = "late-client" if delayed else "finite-service"
    target = args.output / case
    argv = ["soak.py", "--reuse-build", str(args.reuse_build), "--source-revision", args.source_revision,
            "--output", str(target), "--seconds", "15", "--wave-seconds", "1", "--sample-seconds", "5"]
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
        first[0].shutdown(socket.SHUT_WR)
        proc.wait(timeout=10)
        return first + admitted(stack, proc, address, traces[1:])

    with ExitStack() as patches:
        patches.enter_context(patch.object(sys, "argv", argv))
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

    result = inspect_log(target / "samples.jsonl", progress=True, hourly=True,
                         original_build=args.reuse_build / "samples.jsonl", verify_app=target / "countd",
                         verify_sampler=Path(soak.__file__), verify_project=soak.PROJECT)
    if not result["original_build_matched"] or len(result["verified_files"]) != 5:
        raise AssertionError(f"{case} lost build provenance")
    if result["state"] != "error" or result["completed_48h"]:
        raise AssertionError(f"{case} reported as a valid run")
    error = result["error"]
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


if __name__ == "__main__":
    main()

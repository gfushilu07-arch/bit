"""Validate a countd soak log or inspect a read-only snapshot of the run."""
import argparse
from datetime import datetime, timedelta
import gzip
import json
from math import isfinite
from pathlib import Path
import re
from statistics import median
import sys

FULL_RUN = 48 * 3600
START = ["build", "ready", "warm"]
TAIL = ("drained", "stop", "restart")


def number(value, minimum=0):
    return type(value) in (float, int) and isfinite(value) and value >= minimum


def counter(value):
    return type(value) is int and value >= 0


def timestamp(row):
    value = row.get("utc")
    if not isinstance(value, str) or datetime.fromisoformat(value).utcoffset() != timedelta(0):
        raise ValueError(f"expected UTC timestamp on {row.get('event')}")
    return value


def check_build(build):
    if (not counter(build["duration_s"]) or not build["duration_s"]
            or not number(build["wave_s"], .1)
            or not number(build["sample_s"], max(4, build["wave_s"]))):
        raise ValueError("invalid measurement schedule")
    if (not re.fullmatch(r"[0-9a-f]{40}", build["revision"]) or build.get("optimization") != "-O2"
            or not all(isinstance(build.get(k), str) and build[k].strip() for k in ("platform", "machine"))):
        raise ValueError("missing or invalid build information")
    inputs = build.get("inputs")
    if not isinstance(inputs, dict) or inputs.keys() != {"main.goose", "bit.project", "bit.lock"}:
        raise ValueError("expected the three countd input digests")
    digests = [build.get(k) for k in ("bit_sha256", "app_sha256", "sampler_sha256")]
    if build.get("prebuilt"):
        digests.append(build.get("runner_sha256"))
    if not all(isinstance(d, str) and re.fullmatch(r"[0-9a-f]{64}", d)
               for d in [*digests, *inputs.values()]):
        raise ValueError("missing or invalid build digest")


def check_usage(usage, established):
    if (not counter(usage["established"]) or usage["established"] != established
            or not counter(usage["open_fds"]) or usage["open_fds"] < established
            or not counter(usage["rss_bytes"])):
        raise ValueError("unexpected socket or resource sample")


def split_log(records, progress):
    # A snapshot can end between any two shutdown events. Never synthesize
    # a shutdown, a zero exit code or an extra latency window.
    events = [row["event"] for row in records]
    failure = None
    if progress and events and events[-1] == "error":
        failure = records[-1]
        events.pop()
        if not isinstance(failure.get("detail"), str) or not failure["detail"]:
            raise ValueError("missing failure detail")
        if events == START[:len(events)]:
            return [], {}, failure
    if events[:3] != START:
        raise ValueError("expected build, ready and warm records")
    end = 3
    while end < len(events) and events[end] == "sample":
        end += 1
    rest = tuple(events[end:])
    if end == 3 or rest != TAIL[:len(rest)] or (failure and rest == TAIL):
        raise ValueError("expected samples followed by drained, stop and restart in order")
    if not progress and rest != TAIL:
        raise ValueError("incomplete run: require drained, stop and restart (use --progress for a snapshot)")
    return records[3:end], dict(zip(rest, records[end:])), failure


def resource_summary(field, ready, warm, samples, drained, elapsed):
    idle = [r["idle"][field] for r in samples]
    busy = [r["busy"][field] for r in samples]
    first = [r["idle"][field] for r in samples if r["seconds"] <= 3600]
    last = [r["idle"][field] for r in samples if r["seconds"] > elapsed - 3600]
    return dict(ready=ready["idle"][field], warm=warm["idle"][field],
                latest=idle[-1], final=drained["idle"][field] if drained else None,
                idle_min=min(idle), idle_max=max(idle), active_min=min(busy), active_max=max(busy),
                first_hour_idle_median=median(first) if first else None,
                last_hour_idle_median=median(last) if last else None)


def summarize(records, minimum_seconds, *, progress=False):
    samples, tail, failure = split_log(records, progress)
    for row in records:
        timestamp(row)
    if not samples:
        # An exception before the first wave can be the only line on disk.
        return dict(state="error", error=failure, completed_48h=False, samples=0,
                    revision=records[0].get("revision"), pid=records[1].get("pid") if len(records) > 2 else None,
                    stop=None, restart=None)
    build, ready, warm = records[:3]
    drained, stop, restart = (tail.get(k) for k in TAIL)
    lanes = build["clients"]
    check_build(build)
    if not counter(ready["pid"]) or not ready["pid"]:
        raise ValueError("invalid service PID")
    profile = warm["accepted"], warm["expected_failures"], lanes
    if not all(map(counter, profile)) or profile != (4, 2, 4):
        raise ValueError("unexpected warm-up profile")
    check_usage(ready["idle"], 0)
    check_usage(warm["busy"], lanes)
    check_usage(warm["idle"], 0)
    accepted, failed = lanes, 2
    row_time = worst_gap = 0
    gap_limit = max(30, 4 * build["wave_s"])
    total = {"normal": 0, "slow": 0}
    windows = samples + ([drained] if drained else [])
    for index, row in enumerate(windows, 1):
        fault = row["event"] == "sample"
        current = row["seconds"]
        if not counter(row["accepted"]) or not counter(row["expected_failures"]):
            raise ValueError(f"invalid connection counters in window {index}")
        delta = row["accepted"] - accepted
        if (not number(current) or current < row_time or (fault and current == row_time)
                or current - row_time > build["sample_s"] + gap_limit
                or delta < (lanes if fault else 0) or delta % lanes):
            raise ValueError(f"invalid sampling gap or wave in window {index}")
        # The first wave always injects faults. Further injections follow
        # absolute deadlines, even if the preceding wave finished late.
        if fault and ((index == 1 and delta != lanes)
                      or current + .001 < (index - 1) * build["sample_s"]):
            raise ValueError(f"fault injection outside schedule in window {index}")
        # The sampler bounds the gap between wave starts and the final
        # drain. Allow one extra interval for a wave crossing a boundary
        # and 1 ms for the two rounded timestamps.
        if current - row_time > (delta // lanes + 1) * gap_limit + .001:
            raise ValueError(f"too few waves to cover window {index}")
        check_usage(row["idle"], 0)
        failures = 2 if fault else 0
        if not isinstance(row["latency_ms"], dict):
            raise ValueError(f"invalid latency data in window {index}")
        counts = {k: v["count"] for k, v in row["latency_ms"].items()}
        if (set(counts) - total.keys() or counts.get("slow", 0) != delta // lanes or
                counts.get("normal", 0) != delta - delta // lanes - failures):
            raise ValueError(f"latency sample count disagrees with workload in window {index}")
        for k, v in row["latency_ms"].items():
            if (not number(v["p50"]) or not number(v["p95"]) or not 0 < v["p50"] <= v["p95"]
                    or not counter(v["count"]) or not v["count"]):
                raise ValueError(f"invalid latency in window {index}")
            total[k] += v["count"]
        if fault:
            check_usage(row["busy"], lanes)
            if (not number(row["window_seconds"]) or abs(row["window_seconds"] - (current - row_time)) > .002
                    or any(not counter(row[k]) or row[k] != index for k in ("resets", "deadlines"))
                    or not number(row["max_wave_gap_s"], worst_gap) or row["max_wave_gap_s"] > gap_limit):
                raise ValueError(f"fault counts or wave spacing disagree in window {index}")
            worst_gap = row["max_wave_gap_s"]
        accepted += delta
        failed += failures
        if failed != row["expected_failures"]:
            raise ValueError(f"failure count disagrees with injected faults in window {index}")
        row_time = current

    elapsed = stop["elapsed_seconds"] if stop else row_time
    if not number(elapsed) or abs(row_time - elapsed) > .001:
        raise ValueError("inconsistent measured duration")
    if drained and elapsed + (0 if stop else .001) < max(minimum_seconds, build["duration_s"]):
        raise ValueError("measured duration is short")
    if stop and (not counter(stop["pid"]) or stop["pid"] != ready["pid"]
                 or not counter(stop["exit_code"]) or stop["exit_code"] != 0
                 or stop["stdout"] != f"STOP {accepted+lanes} {failed+lanes}"):
        raise ValueError("service stop counters, PID or exit code disagree with the client")
    if restart and (not counter(restart["pid"]) or not restart["pid"]
                    or not counter(restart["exit_code"]) or restart["exit_code"] != 0
                    or restart["stdout"] != "STOP 1 0"):
        raise ValueError("failed restart")

    resources = {field: resource_summary(field, ready, warm, samples, drained, elapsed)
                 for field in ("open_fds", "rss_bytes")}
    latency = {}
    for k, count in total.items():
        observed = [r for r in windows if k in r["latency_ms"]]
        worst = max(observed, key=lambda r: r["latency_ms"][k]["p95"])
        latency[k] = dict(requests=count, median_window_p95_ms=median(r["latency_ms"][k]["p95"] for r in observed),
                          max_window_p95_ms=worst["latency_ms"][k]["p95"], max_window_utc=worst["utc"])
    # UTC can jump on a suspended host. Use it only for correlation, and
    # compare both clocks at the same last confirmed measurement boundary.
    end_utc = windows[-1]["utc"]
    wall_span = (datetime.fromisoformat(end_utc) - datetime.fromisoformat(warm["utc"])).total_seconds()
    state = ("sampling", "drained", "stopped", "complete")[len(tail)]
    return dict(state="error" if failure else state, error=failure,
                completed_48h=bool(restart) and elapsed >= FULL_RUN,
                revision=build["revision"], pid=ready["pid"], start_utc=warm["utc"],
                measured_through_utc=end_utc, stop_utc=stop["utc"] if stop else None,
                target_seconds=build["duration_s"], elapsed_seconds=elapsed,
                remaining_seconds=max(0, build["duration_s"] - elapsed),
                utc_span_seconds=wall_span, utc_minus_monotonic_seconds=round(wall_span - elapsed, 3),
                samples=len(samples), accepted_before_stop=accepted, expected_failures_before_stop=failed,
                resets=len(samples), deadlines=len(samples), max_wave_gap_s=worst_gap,
                stop=stop["stdout"] if stop else None, restart=restart["stdout"] if restart else None,
                resources=resources, latency=latency)


def read_log(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as log:
        return log.read()


def unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate field {key!r}")
        result[key] = value
    return result


def finite_float(token):
    value = float(token)
    if not isfinite(value):
        raise ValueError(f"non-finite value {token}")
    return value


def inspect_log(path, *, progress=False, short=False, previous=None):
    data = read_log(path)
    if previous:
        prefix = read_log(previous)
        if not prefix.endswith(b"\n") or not data.startswith(prefix):
            raise ValueError("previous snapshot is truncated or the recorded prefix changed")
    # The writer commits one JSON object per line. Validate every complete
    # line, including explicit error records, even while the writer is active.
    partial = False
    rows = []
    decoder = json.JSONDecoder(object_pairs_hook=unique_fields, parse_constant=finite_float,
                               parse_float=finite_float)
    for line_no, line in enumerate(data.splitlines(keepends=True), 1):
        try:
            row = decoder.decode(line.decode("utf-8"))
        except ValueError as exc:
            if (progress and not line.endswith(b"\n") and rows
                    and rows[-1].get("event") not in ("error", "restart")
                    and isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError))):
                partial = True
                break
            raise ValueError(f"line {line_no}: {exc}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"expected an object on line {line_no}")
        rows.append(row)
    report = summarize(rows, 0 if short or progress else FULL_RUN, progress=progress)
    report["partial_line"] = partial
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("log", type=Path)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--short", action="store_true", help="validate the recorded smoke-test duration")
    mode.add_argument("--progress", action="store_true", help="inspect a snapshot without certifying a 48-hour run")
    ap.add_argument("--previous", type=Path, help="require an exact prefix match with an earlier snapshot")
    args = ap.parse_args()
    try:
        result = inspect_log(args.log, progress=args.progress, short=args.short, previous=args.previous)
    except (OSError, EOFError, KeyError, ValueError, TypeError, OverflowError) as exc:
        ap.error(f"{args.log}: {exc}")
    print(json.dumps(result, indent=2, allow_nan=False))
    return 1 if result["state"] == "error" else 0


if __name__ == "__main__":
    sys.exit(main())

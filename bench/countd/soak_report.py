"""Validate a countd soak log or inspect a read-only snapshot of the run."""
import argparse
from datetime import datetime, timedelta
import gzip
import hashlib
from io import BytesIO
from itertools import groupby
import json
from math import ceil, isfinite
import os
from pathlib import Path
import re
from statistics import median
import sys
from tempfile import NamedTemporaryFile
import zlib

FULL_RUN = 48 * 3600
LANES = 4
# Bounds from soak.exchange and soak.measure, in monotonic seconds.
IDLE_TIME = .1
FAULT_TIME = 2.85 + IDLE_TIME
SLOW_TIME = .05
END_ROUNDING = .0005
GAP_ROUNDING = .00005
START = ["build", "ready", "warm"]
TAIL = ("drained", "stop", "restart")
RESOURCES = ("open_fds", "rss_bytes")
CLIENTS = ("normal", "slow")
PROJECT_FILES = ("main.goose", "bit.project", "bit.lock")
BUILD_FIELDS = (
    "utc", "run_id", "revision", "platform", "machine", "python", "native_compiler", "optimization",
    "bit_sha256", "app_sha256", "inputs", "sampler_sha256", "prebuilt", "runner_sha256",
    "built_utc", "build_platform", "build_sampler_sha256", "clients", "duration_s", "wave_s", "sample_s",
)


def run_directory(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", name):
        raise ValueError("invalid run ID: use a single name starting with a letter or digit")
    base = Path(os.environ.get("XDG_STATE_HOME", ""))
    if not base.is_absolute():
        base = Path.home() / ".local/state"
    return base / "sunbit/countd" / name


def read_live_log(path):
    # Only probe a named run on the sampler's machine. An exported copy
    # has no writer lock, even when the original is still being appended.
    if os.name != "posix":
        raise ValueError("check a live run on the sampler host, or pass a log path for a snapshot")
    import fcntl
    with path.open("rb") as log:
        try:
            fcntl.flock(log, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return log.read(), True
        return log.read(), False


def number(value, minimum=0):
    return type(value) in (float, int) and isfinite(value) and value >= minimum


def counter(value):
    return type(value) is int and value >= 0


def timestamp(row, field="utc"):
    value = row.get(field)
    if not isinstance(value, str) or datetime.fromisoformat(value).utcoffset() != timedelta(0):
        raise ValueError(f"expected UTC timestamp for {field} on {row.get('event')}")
    return value


def check_build(build):
    if not counter(build.get("clients")) or build["clients"] != LANES:
        raise ValueError("expected a four-client measurement")
    if (not counter(build["duration_s"]) or not build["duration_s"]
            or not number(build["wave_s"], .1)
            or not number(build["sample_s"], max(4, build["wave_s"]))):
        raise ValueError("invalid measurement schedule")
    if (not re.fullmatch(r"[0-9a-f]{40}", build["revision"]) or build.get("optimization") != "-O2"
            or not all(isinstance(build.get(k), str) and build[k].strip() for k in ("platform", "machine"))):
        raise ValueError("missing or invalid build information")
    inputs = build.get("inputs")
    if not isinstance(inputs, dict) or inputs.keys() != set(PROJECT_FILES):
        raise ValueError("expected the three countd input digests")
    for key in ("native_compiler", "python", "run_id"):
        if key in build and (not isinstance(build[key], str) or not build[key].strip()):
            raise ValueError(f"invalid build field {key}")
    digests = [build.get(k) for k in ("bit_sha256", "app_sha256", "sampler_sha256")]
    prebuilt = build.get("prebuilt", False)
    reuse_fields = {"runner_sha256", "build_platform", "built_utc", "build_sampler_sha256"}
    if type(prebuilt) is not bool or (not prebuilt and reuse_fields.intersection(build)):
        raise ValueError("inconsistent prebuilt metadata")
    if prebuilt:
        timestamp(build, "built_utc")
        if not isinstance(build.get("build_platform"), str) or not build["build_platform"].strip():
            raise ValueError("missing original build platform")
        digests.append(build.get("runner_sha256"))
        # The old external replay driver left sampler_sha256 pointing at
        # the original build. Only --reuse-build runs the sampler directly.
        if "build_sampler_sha256" in build:
            digests.append(build["build_sampler_sha256"])
            if build.get("runner_sha256") != build.get("sampler_sha256"):
                raise ValueError("runner and current sampler digests disagree")
    if not all(isinstance(d, str) and re.fullmatch(r"[0-9a-f]{64}", d)
               for d in [*digests, *inputs.values()]):
        raise ValueError("missing or invalid build digest")


def build_summary(build):
    """Expose only the sampler's recorded fields, separate from local checks."""
    check_build(build)
    return {key: build[key] for key in BUILD_FIELDS if key in build}


def verify_files(build, *, app, bit, sampler, runner, project):
    """Read only explicitly selected files. Never resolve paths from a log."""
    verified = {}

    def verify(name, path, expected):
        if expected is None:
            raise ValueError(f"no recorded digest for {name}")
        if not path.is_file():
            raise ValueError(f"expected a regular file for {name}: {path}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        actual = digest.hexdigest()
        if actual != expected:
            raise ValueError(f"{name} SHA-256 mismatch: expected {expected}, got {actual}")
        verified[name] = actual

    for name, path in (("app", app), ("bit", bit), ("sampler", sampler), ("runner", runner)):
        if path is not None:
            verify(name, path, build.get(name + "_sha256"))
    if project is not None:
        if not build:
            raise ValueError("no recorded build for project verification")
        for name in PROJECT_FILES:
            verify("inputs/" + name, project / name, build["inputs"][name])
    return verified


def check_usage(usage, established):
    # The Linux sampler reads VmRSS in KiB. The service keeps its three
    # standard streams and the listener open in both sampling phases.
    if (not counter(usage["established"]) or usage["established"] != established
            or not counter(usage["open_fds"]) or usage["open_fds"] < established + 4
            or not counter(usage["rss_bytes"]) or not usage["rss_bytes"] or usage["rss_bytes"] % 1024):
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
    return dict(ready=ready["idle"][field], warm=warm["idle"][field], warm_busy=warm["busy"][field],
                latest=idle[-1], final=drained["idle"][field] if drained else None,
                idle_min=min(idle), idle_max=max(idle), active_min=min(busy), active_max=max(busy),
                first_hour_idle_median=median(first) if first else None,
                last_hour_idle_median=median(last) if last else None)


def latency_summary(windows):
    result = {}
    for kind in CLIENTS:
        observed = [r for r in windows if kind in r["latency_ms"]]
        if not observed:
            continue
        values = [r["latency_ms"][kind] for r in observed]
        worst = max(observed, key=lambda r: r["latency_ms"][kind]["p95"])
        result[kind] = dict(requests=sum(v["count"] for v in values),
                            median_window_p95_ms=median(v["p95"] for v in values),
                            max_window_p95_ms=worst["latency_ms"][kind]["p95"],
                            max_window_utc=worst["utc"])
    return result


def gap_limit(build):
    return max(30, 4 * build["wave_s"])


def gap_window(samples, worst_gap):
    """Locate the first *observation* of a cumulative peak, not its start time."""
    if not worst_gap:
        return None
    peak = next(i for i, row in enumerate(samples) if row["max_wave_gap_s"] == worst_gap)

    def describe(i):
        if not 0 <= i < len(samples):
            return None
        row = samples[i]
        accepted = row["accepted"] - (samples[i - 1]["accepted"] if i else LANES)
        latency = row["latency_ms"]
        usage = {phase: {key: row[phase][key] for key in ("established", *RESOURCES)}
                 for phase in ("idle", "busy")}
        return dict(sample=i + 1, utc=row["utc"], seconds=row["seconds"], window_seconds=row["window_seconds"],
                    max_wave_gap_s=row["max_wave_gap_s"], accepted=accepted, waves=accepted // LANES,
                    normal_p95_ms=latency["normal"]["p95"], slow_p95_ms=latency["slow"]["p95"], **usage)

    return dict(previous=describe(peak - 1), observed=describe(peak), next=describe(peak + 1))


def wave_limits(build, samples):
    """Bound gaps ending at a wave start in each sample, allowing for rounding."""
    limit = gap_limit(build)
    worst_gap = 0
    limits = []
    for index, row in enumerate(samples, 1):
        recorded = row["max_wave_gap_s"]
        if (not number(recorded, worst_gap) or recorded != round(recorded, 4) or recorded > round(limit, 4)
                or (index > 1 and recorded + GAP_ROUNDING < build["wave_s"])):
            raise ValueError(f"invalid maximum wave gap in window {index}")
        limits.append(min(limit, recorded + GAP_ROUNDING))
        worst_gap = recorded
    # A drain (or the end of a snapshot) has no new recorded maximum.
    limits.append(limit)
    return limits


def check_latency(row, previous, gaps, index):
    # A normal wave finishes before the next start in this window.
    # The final fault and its idle check precede a start in the next one.
    fault = row["event"] == "sample"
    idle = IDLE_TIME if fault else 0
    budget = (row["seconds"] - previous + 2 * END_ROUNDING - idle) * 1000
    ordinary = min(budget, gaps[index - 1] * 1000)
    terminal = min(budget, (gaps[index] - idle) * 1000) if fault else ordinary
    for kind, values in row["latency_ms"].items():
        count, p50, p95 = values["count"], values["p50"], values["p95"]
        # Only one success of each kind belongs to the fault wave. If
        # two or more values reach a rank, at least one is ordinary.
        maximum = terminal if count == 1 else max(ordinary, terminal)
        if (not counter(count) or not count or not number(p50) or not number(p95)
                or not 0 < p50 <= p95 <= maximum
                or (count >= 2 and p50 > ordinary) or (count >= 20 and p95 > ordinary)
                or (count == 1 and p50 != p95)):
            raise ValueError(f"invalid {kind} latency in window {index}")
        # latency.percentiles uses nearest ranks. Count the disjoint
        # portions below P50, from P50 to P95, and at or above P95.
        below50 = (count - 1) // 2
        above95 = count // 20
        slow = kind == "slow"
        floor_ms = SLOW_TIME * 1000 if slow else 0
        minimum = below50 * floor_ms + (count - below50 - above95 - 1) * p50 + (above95 + 1) * p95
        if p50 < floor_ms or minimum > budget * (1 if slow else 3):
            raise ValueError(f"{kind} latency cannot fit window {index}")
    return ordinary, terminal


def collect_phases(peaks, row, before, ordinary_limit=None, terminal_limit=None):
    """Validate phase minima per connection. Exclude warm-up from maxima."""
    if "phase_peaks" not in row:
        raise ValueError("missing per-window phase peaks")
    groups = row["phase_peaks"]
    warming = row["event"] == "warm"
    kinds = set(CLIENTS) if warming else row["latency_ms"].keys()
    if not isinstance(groups, dict) or groups.keys() != kinds:
        raise ValueError("phase peaks disagree with the window client kinds")
    for kind, phases in groups.items():
        if not isinstance(phases, dict) or phases.keys() != {"accept_wait", "before_write", "between_writes"}:
            raise ValueError("invalid client phases")
        durations = {}
        sleep_ms = SLOW_TIME * 1000 if kind == "slow" else 0
        for name, peak in phases.items():
            n, ms = peak["connection"], peak["ms"]
            if (not counter(n) or not before < n <= row["accepted"] or not number(ms)
                    or (n % 4 == 2) != (kind == "slow")
                    or (name == "between_writes" and ms < sleep_ms)
                    or (row["event"] != "drained" and n > row["accepted"] - 2)):
                raise ValueError("invalid phase peak or connection")
            if warming:
                continue
            # Only phases of the same request are additive. Every slow
            # request slept, even if another held the longest pause.
            extra = ms - sleep_ms if name == "between_writes" else ms
            durations[n] = durations.get(n, sleep_ms) + extra
            best = peaks.setdefault(kind, {})
            if name not in best or ms > best[name]["ms"]:
                best[name] = dict(connection=n, ms=ms, window_utc=row["utc"])
        if warming:
            continue
        for connection, duration in durations.items():
            limit = terminal_limit if connection > row["accepted"] - LANES else ordinary_limit
            if duration > limit + 1e-6:
                raise ValueError(f"{kind} phases exceed the available time at {row['seconds']} s")
        values = row["latency_ms"][kind]
        # For 20 samples the largest may exceed P95. For 19 none may.
        for key, divisor in (("p50", 2), ("p95", 20)):
            outliers = sum(ms > values[key] + 1e-6 for ms in durations.values())
            if outliers > values["count"] // divisor:
                raise ValueError(f"phase peaks disagree with {kind} {key} at {row['seconds']} s")


def median_trend(points, *, warm=None, ready=None):
    """Compare full hours only. A missing hour or a plateau breaks a rise."""
    if not points:
        return None
    start = best_start = best_end = 0
    for i in range(1, len(points)):
        hour, value = points[i]
        prior_hour, prior_value = points[i - 1]
        if hour != prior_hour + 1 or value <= prior_value:
            start = i
        if i - start > best_end - best_start:
            best_start, best_end = start, i
    rise = None
    if best_end > best_start:
        first, last = points[best_start], points[best_end]
        rise = dict(from_hour=first[0], to_hour=last[0], delta=last[1] - first[1])
    last_median = points[-1][1]
    trend = dict(hours=len(points), first_hour=points[0][0], last_hour=points[-1][0],
                 delta=last_median - points[0][1] if len(points) > 1 else None,
                 longest_rise=rise)
    if warm is not None:
        trend.update(last_median=last_median, delta_from_warm=last_median - warm)
    if ready is not None:
        trend["delta_from_ready"] = last_median - ready
    return trend


def hourly_summary(windows, elapsed, resources=None):
    # The sampler reports aggregates, so assign each *whole* window to
    # its monotonic end time. Do not interpolate counts or percentiles.
    hours = []
    points = {phase: {field: [] for field in RESOURCES} for phase in ("idle", "busy")}
    previous_hour = 0
    for hour, group in groupby(windows, key=lambda r: ceil(r["seconds"] / 3600)):
        batch = list(group)
        samples = [r for r in batch if r["event"] == "sample"]
        latency = latency_summary(batch)
        complete = hour * 3600 <= elapsed
        faults = 2 * len(samples)
        item = dict(hour=hour, full_hour=complete, skipped_hours_before=hour - previous_hour - 1,
                    samples=len(samples), expected_failures=faults,
                    accepted=faults + sum(v["requests"] for v in latency.values()), latency=latency)
        for phase, fields in points.items():
            # A drain can carry requests but has no matching busy reading.
            if not samples:
                item[phase] = None
                continue
            item[phase] = {}
            for field, series in fields.items():
                peak = max(samples, key=lambda r: r[phase][field])
                value = median(r[phase][field] for r in samples)
                item[phase][field] = dict(median=value, peak=peak[phase][field],
                                          peak_seconds=peak["seconds"], peak_utc=peak["utc"])
                if complete:
                    series.append((hour, value))
        hours.append(item)
        previous_hour = hour
    # Compare like phases. Only idle has a reading before warm-up.
    trends = {"idle": {}, "busy": {}}
    for field in RESOURCES:
        baseline = resources[field] if resources else {}
        trends["idle"][field] = median_trend(points["idle"][field], warm=baseline.get("warm"),
                                             ready=baseline.get("ready"))
        trends["busy"][field] = median_trend(points["busy"][field], warm=baseline.get("warm_busy"))
    return dict(hours=hours, trends=trends)


def check_schedule(build, windows, gaps):
    """Bound the start of the last wave, carrying both bounds across windows."""
    interval, period, target = build["wave_s"], build["sample_s"], build["duration_s"]
    limit = gap_limit(build)
    accepted = LANES  # warm-up
    previous = earliest = latest = worst_gap = 0
    for index, row in enumerate(windows, 1):
        fault = row["event"] == "sample"
        end = row["seconds"]
        waves = (row["accepted"] - accepted) // LANES
        new_gap = 0
        if fault:
            recorded = row["max_wave_gap_s"]
            if recorded > worst_gap:
                new_gap = recorded - GAP_ROUNDING
            worst_gap = recorded

        # A sample ends in a fault wave. A drain has only ordinary waves.
        # A late fault does not move the next scheduled injection.
        due = (index - 1) * period
        ordinary = waves - int(fault)
        gap = gaps[index - 1]
        if waves:
            first = 0 if index == 1 else max(previous - END_ROUNDING, earliest + interval)
            # The previous fault must have finished by the very next
            # start. Later waves cannot make up for a gap at this boundary.
            if first > latest + gap + 1e-6:
                raise ValueError(f"invalid starting gap in window {index}")
            if ordinary and first + (ordinary - 1) * interval >= due:
                raise ValueError(f"missed scheduled fault in window {index}")
            # A new maximum occurred in this window. Even if the entire
            # delay preceded its first wave, the other gaps still count.
            earliest = max(first, earliest + new_gap) + (waves - 1) * interval
            if fault:
                earliest = max(earliest, due)
            # Only the final sleep may be truncated. The last wave still
            # needs time for the deadline and idle check, or the slow client.
            last = end + END_ROUNDING - (FAULT_TIME if fault else SLOW_TIME)
            if earliest >= target or earliest > last + 1e-6:
                raise ValueError(f"waves cannot fit the measurement schedule in window {index}")
            # A batch cannot borrow the gap allowance of a future window.
            latest = min(last, target, latest + waves * gap)
            if ordinary:
                latest = min(latest, due + (gap if fault else 0))
        if earliest > latest + 1e-6 or end > latest + limit + END_ROUNDING + 1e-6:
            raise ValueError(f"too few waves to cover window {index}")
        accepted, previous = row["accepted"], end
    return worst_gap


def summarize(records, minimum_seconds, *, progress=False):
    samples, tail, failure = split_log(records, progress)
    for row in records:
        timestamp(row)
    if not samples:
        # An exception before the first wave can be the only line on disk.
        return dict(state="error", error=failure, completed_48h=False, samples=0,
                    build=build_summary(records[0]) if records[0]["event"] == "build" else {},
                    revision=records[0].get("revision"), pid=records[1].get("pid") if len(records) > 2 else None,
                    stop=None, restart=None)
    build, ready, warm = records[:3]
    drained, stop, restart = (tail.get(k) for k in TAIL)
    identity = build_summary(build)
    lanes = build["clients"]
    if not counter(ready["pid"]) or not ready["pid"]:
        raise ValueError("invalid service PID")
    profile = warm["accepted"], warm["expected_failures"]
    if not all(map(counter, profile)) or profile != (lanes, 2):
        raise ValueError("unexpected warm-up profile")
    check_usage(ready["idle"], 0)
    check_usage(warm["busy"], lanes)
    check_usage(warm["idle"], 0)
    accepted, failed = lanes, 2
    row_time = 0
    gaps = wave_limits(build, samples)
    windows = samples + ([drained] if drained else [])
    phases = {}
    traced = "phase_peaks" in warm or any("phase_peaks" in row for row in windows)
    if build.get("prebuilt") and traced != ("build_sampler_sha256" in build):
        raise ValueError("inconsistent sampler metadata for the recorded client phases")
    if traced:
        phases["phase_peaks"] = {}
        collect_phases(phases["phase_peaks"], warm, 0)
    for index, row in enumerate(windows, 1):
        fault = row["event"] == "sample"
        current = row["seconds"]
        if not counter(row["accepted"]) or not counter(row["expected_failures"]):
            raise ValueError(f"invalid connection counters in window {index}")
        delta = row["accepted"] - accepted
        if (not number(current) or current != round(current, 3) or current < row_time or (fault and current == row_time)
                or delta < (lanes if fault else 0) or delta % lanes):
            raise ValueError(f"invalid sampling gap or wave in window {index}")
        check_usage(row["idle"], 0)
        failures = 2 if fault else 0
        if not isinstance(row["latency_ms"], dict):
            raise ValueError(f"invalid latency data in window {index}")
        counts = {k: v["count"] for k, v in row["latency_ms"].items()}
        if (any(k not in CLIENTS for k in counts) or counts.get("slow", 0) != delta // lanes or
                counts.get("normal", 0) != delta - delta // lanes - failures):
            raise ValueError(f"latency sample count disagrees with workload in window {index}")
        limits = check_latency(row, row_time, gaps, index)
        if traced:
            collect_phases(phases["phase_peaks"], row, accepted, *limits)
        if fault:
            check_usage(row["busy"], lanes)
            if (not number(row["window_seconds"], FAULT_TIME)
                    or row["window_seconds"] != round(row["window_seconds"], 3)
                    or abs(row["window_seconds"] - (current - row_time)) > 3 * END_ROUNDING
                    or any(not counter(row[k]) or row[k] != index for k in ("resets", "deadlines"))):
                raise ValueError(f"fault counts or window duration disagree in window {index}")
        accepted += delta
        failed += failures
        if failed != row["expected_failures"]:
            raise ValueError(f"failure count disagrees with injected faults in window {index}")
        row_time = current

    worst_gap = check_schedule(build, windows, gaps)
    elapsed = stop["elapsed_seconds"] if stop else row_time
    if not number(elapsed) or (stop and row_time != round(elapsed, 3)):
        raise ValueError("inconsistent measured duration")
    if drained and elapsed < max(minimum_seconds, build["duration_s"]):
        raise ValueError("measured duration is short")
    # Custom schedules are useful for diagnostics. They cannot weaken
    # the published load and fault cadence for 48-hour acceptance.
    full_profile = build["duration_s"] >= FULL_RUN and build["wave_s"] <= 5 and build["sample_s"] <= 60
    if minimum_seconds >= FULL_RUN and not full_profile:
        raise ValueError("expected at least the 48-hour workload (5 s waves, 60 s samples)")
    if stop and (not counter(stop["pid"]) or stop["pid"] != ready["pid"]
                 or not counter(stop["exit_code"]) or stop["exit_code"] != 0
                 or stop["stdout"] != f"STOP {accepted+lanes} {failed+lanes}"):
        raise ValueError("service stop counters, PID or exit code disagree with the client")
    if restart and (not counter(restart["pid"]) or not restart["pid"]
                    or not counter(restart["exit_code"]) or restart["exit_code"] != 0
                    or restart["stdout"] != "STOP 1 0"):
        raise ValueError("failed restart")

    resources = {field: resource_summary(field, ready, warm, samples, drained, elapsed) for field in RESOURCES}
    # UTC can jump on a suspended host. Use it only for correlation, and
    # compare both clocks at the same last confirmed measurement boundary.
    end_utc = windows[-1]["utc"]
    wall_span = (datetime.fromisoformat(end_utc) - datetime.fromisoformat(warm["utc"])).total_seconds()
    state = ("sampling", "drained", "stopped", "complete")[len(tail)]
    return dict(state="error" if failure else state, error=failure, build=identity,
                completed_48h=bool(restart) and full_profile and elapsed >= FULL_RUN,
                revision=build["revision"], pid=ready["pid"], start_utc=warm["utc"],
                measured_through_utc=end_utc, stop_utc=stop["utc"] if stop else None,
                target_seconds=build["duration_s"], elapsed_seconds=elapsed,
                remaining_seconds=max(0, build["duration_s"] - elapsed),
                utc_span_seconds=wall_span, utc_minus_monotonic_seconds=round(wall_span - elapsed, 3),
                samples=len(samples), accepted_before_stop=accepted, expected_failures_before_stop=failed,
                resets=len(samples), deadlines=len(samples), max_wave_gap_s=worst_gap,
                max_wave_gap_window=gap_window(samples, worst_gap),
                stop=stop["stdout"] if stop else None, restart=restart["stdout"] if restart else None,
                resources=resources, latency=latency_summary(windows), **phases)


def read_log(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as log:
        return log.read()


def write_snapshot(path, data, records):
    """Publish exactly the bytes checked by this report, without replacing a file."""
    temp = NamedTemporaryFile(dir=path.parent, prefix=".countd-", delete=False)
    try:
        with temp:
            if path.suffix == ".gz":
                with gzip.GzipFile(filename="", mode="wb", fileobj=temp, mtime=0) as packed:
                    packed.write(data)
            else:
                temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        # A concurrent export may have claimed the name while we were writing.
        os.link(temp.name, path)
    finally:
        os.unlink(temp.name)
    return dict(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data), records=records)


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


DECODER = json.JSONDecoder(object_pairs_hook=unique_fields, parse_constant=finite_float,
                           parse_float=finite_float)


def read_original_build(path):
    """Apply the same first-build requirements before reuse and offline comparison."""
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as stream:
        original = DECODER.decode(stream.readline().decode("utf-8"))
        if path.suffix == ".gz":
            # Reach the gzip trailer to check CRC and length. Ignore later events.
            while stream.read(1024 * 1024):
                pass
    if not isinstance(original, dict) or original.get("event") != "build" or original.get("prebuilt"):
        raise ValueError("expected the original build record")
    check_build(original)
    timestamp(original)
    if "native_compiler" not in original or not original["platform"].startswith("Linux-"):
        raise ValueError("expected the original Linux build and native compiler")
    return original


def check_original(build, path):
    """Compare fixed inputs with the first build, not its workload or results."""
    if not build.get("prebuilt"):
        raise ValueError("--original-build requires a reused build")
    original = read_original_build(path)
    for key in ("revision", "optimization", "machine", "inputs", "app_sha256", "bit_sha256", "native_compiler"):
        if original[key] != build.get(key):
            raise ValueError(f"original build disagrees on {key}")
    for key, value in (("utc", build["built_utc"]), ("platform", build["build_platform"]),
                       ("sampler_sha256", build.get("build_sampler_sha256", build["sampler_sha256"]))):
        if original[key] != value:
            raise ValueError(f"original build disagrees on {key}")


def inspect_log(path, *, progress=False, short=False, previous=None, hourly=False, run_id=None,
                verify_app=None, verify_bit=None, verify_sampler=None, verify_runner=None, verify_project=None,
                original_build=None, snapshot=None):
    active = None
    if run_id is not None:
        data, active = read_live_log(path)
        if active and not progress:
            raise ValueError("the log writer is still active (use --progress or wait for it to finish)")
    elif snapshot is not None and os.name == "posix" and path.suffix != ".gz":
        # A path may point directly to a named writer. Do not publish its
        # not-yet-synced restart record as a completed offline run.
        data, locked = read_live_log(path)
        if locked:
            raise ValueError("log has an active writer, use --run-id with --progress to export it")
    else:
        data = read_log(path)
    if previous:
        prefix = read_log(previous)
        if not prefix.endswith(b"\n") or not data.startswith(prefix):
            raise ValueError("previous snapshot is truncated or the recorded prefix changed")
    # The writer commits one JSON object per line. Validate every complete
    # line, including explicit error records, even while the writer is active.
    partial = False
    rows = []
    # Only LF ends a JSONL record. A bare CR inside a damaged line must
    # not hide the rest of the file as an unfinished final write.
    for line_no, line in enumerate(BytesIO(data), 1):
        try:
            row = DECODER.decode(line.decode("utf-8"))
        except ValueError as exc:
            if (progress and not line.endswith(b"\n") and rows
                    and rows[-1].get("event") not in ("error", "restart")
                    and isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError))):
                partial = True
                data = data[:-len(line)]
                break
            raise ValueError(f"line {line_no}: {exc}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"expected an object on line {line_no}")
        rows.append(row)
    if run_id is not None and rows and rows[0].get("run_id") != run_id:
        raise ValueError("log does not belong to the requested run ID")
    if progress and active is not None and [row["event"] for row in rows] == START[:len(rows)]:
        # The first sample follows the startup and warm-up requests. Never
        # accept these rows alone for a short test or a full measurement.
        for row in rows:
            timestamp(row)
        report = dict(state="starting", samples=0, completed_48h=False,
                      build=build_summary(rows[0]) if rows else {})
    else:
        report = summarize(rows, 0 if short or progress else FULL_RUN, progress=progress)
    if active is not None:
        report.update(run_id=run_id, writer_active=active)
        # The restart record is visible before the writer's final fsync.
        if active and report["state"] == "complete":
            report.update(state="finalizing", completed_48h=False)
        elif not active and report["state"] not in ("complete", "error"):
            report["last_state"] = report["state"]
            report["state"] = "interrupted"
    if original_build is not None:
        check_original(report["build"], original_build)
        report["original_build_matched"] = True
    report["verified_files"] = verify_files(report["build"], app=verify_app, bit=verify_bit,
                                            sampler=verify_sampler, runner=verify_runner, project=verify_project)
    report["partial_line"] = partial
    if hourly:
        windows = (r for r in rows if r["event"] in ("sample", "drained"))
        report["hourly"] = hourly_summary(windows, report.get("elapsed_seconds", 0), report.get("resources"))
    if snapshot is not None:
        if report["state"] == "finalizing":
            raise ValueError("run is finalizing, wait for the writer to finish before exporting")
        if not report["samples"] and report["state"] != "error":
            raise ValueError("snapshot requires a sample or an error record")
        if not data.endswith(b"\n") and report["state"] != "error":
            raise ValueError("snapshot needs a complete newline-terminated record")
        report["snapshot"] = write_snapshot(snapshot, data, len(rows))
    return report


class Once(argparse.Action):
    """Never silently discard an earlier evidence source."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            raise argparse.ArgumentError(self, "specify only once")
        setattr(namespace, self.dest, values)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    source = ap.add_mutually_exclusive_group(required=True)
    source.add_argument("log", nargs="?", type=Path)
    source.add_argument("--run-id", action=Once, help="inspect a persistent run on the sampler host")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--short", action="store_true", help="validate the recorded smoke-test duration")
    mode.add_argument("--progress", action="store_true", help="inspect a snapshot without certifying a 48-hour run")
    ap.add_argument("--previous", action=Once, type=Path, help="require an exact prefix match with an earlier snapshot")
    ap.add_argument("--snapshot", action=Once, type=Path, metavar="FILE",
                    help="export the checked JSONL records to a new file (gzip for .gz)")
    ap.add_argument("--original-build", action=Once, type=Path, metavar="LOG",
                    help="match a reused build against the first line of the original measurement log")
    ap.add_argument("--hourly", action="store_true", help="include hourly load, resource peaks and median trends")
    files = ap.add_argument_group("compare local files with the recorded SHA-256 digests")
    files.add_argument("--verify-app", action=Once, type=Path, metavar="FILE", help="countd binary")
    files.add_argument("--verify-bit", action=Once, type=Path, metavar="FILE", help="bit used to compile countd")
    files.add_argument("--verify-sampler", action=Once, type=Path, metavar="FILE", help="script recorded as sampler_sha256")
    files.add_argument("--verify-runner", action=Once, type=Path, metavar="FILE", help="driver recorded for a reused build")
    files.add_argument("--verify-project", action=Once, type=Path, metavar="DIR", help="directory with the three countd inputs")
    args = ap.parse_args()
    try:
        path = run_directory(args.run_id) / "samples.jsonl" if args.run_id is not None else args.log
        result = inspect_log(path, progress=args.progress, short=args.short, previous=args.previous,
                             hourly=args.hourly, run_id=args.run_id, verify_app=args.verify_app,
                             verify_bit=args.verify_bit, verify_sampler=args.verify_sampler,
                             verify_runner=args.verify_runner, verify_project=args.verify_project,
                             original_build=args.original_build, snapshot=args.snapshot)
    except (OSError, EOFError, KeyError, ValueError, TypeError, OverflowError, zlib.error) as exc:
        ap.error(f"{args.log or args.run_id}: {exc}")
    print(json.dumps(result, indent=2, allow_nan=False))
    return 1 if result["state"] in ("error", "interrupted") else 0


if __name__ == "__main__":
    sys.exit(main())

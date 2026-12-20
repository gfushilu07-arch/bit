"""Verify the progress and acceptance paths without opening sockets or sleeping."""
from copy import deepcopy
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from soak_report import FULL_RUN, hourly_summary, inspect_log, run_directory, summarize


def fixture():
    idle = dict(established=0, open_fds=12, rss_bytes=1000)
    busy = dict(established=4, open_fds=16, rss_bytes=1100)
    latency = dict(normal=dict(count=1, p50=1, p95=2), slow=dict(count=1, p50=50, p95=51))
    rows = [
        dict(event="build", revision="a" * 40, clients=4, duration_s=10, sample_s=5, wave_s=1,
             platform="Linux", machine="x86_64", optimization="-O2",
             app_sha256="b"*64, sampler_sha256="c"*64, bit_sha256="d"*64,
             inputs={name: "e"*64 for name in ("main.goose", "bit.project", "bit.lock")}),
        dict(event="ready", pid=12, idle=idle),
        dict(event="warm", accepted=4, expected_failures=2, idle=idle, busy=busy),
        dict(event="sample", seconds=3, window_seconds=3, accepted=8, expected_failures=4,
             resets=1, deadlines=1, idle=idle, busy=busy, max_wave_gap_s=0, latency_ms=latency),
        dict(event="sample", seconds=8, window_seconds=5, accepted=12, expected_failures=6,
             resets=2, deadlines=2, idle=idle, busy=busy, max_wave_gap_s=5, latency_ms=latency),
        dict(event="drained", seconds=10, accepted=12, expected_failures=6, idle=idle, latency_ms={}),
        dict(event="stop", pid=12, elapsed_seconds=10, stdout="STOP 16 10", exit_code=0),
        dict(event="restart", pid=13, stdout="STOP 1 0", exit_code=0),
    ]
    # A wall clock jump must not make a short run look 48 hours old.
    for i, row in enumerate(rows):
        row["utc"] = f"2026-12-{10 if i < 4 else 13}T12:00:{i:02d}+00:00"
    return [deepcopy(row) for row in rows]


def encode(rows):
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def traced_fixture():
    rows = fixture()
    for i, row in enumerate(rows[2:5]):
        # A slow warm-up should never become the reported peak.
        row["phase_peaks"] = {
            kind: {phase: dict(connection=1 + slot + 4*i, ms=9+i if i else 500)
                   for phase in ("accept_wait", "before_write", "between_writes")}
            for slot, kind in enumerate(("normal", "slow"))
        }
    rows[5]["phase_peaks"] = {}
    return rows


class SoakReport(unittest.TestCase):
    def test_persistent_run_names(self):
        with TemporaryDirectory() as tmp:
            with patch.dict(os.environ, XDG_STATE_HOME=tmp):
                self.assertEqual(run_directory("test-01"), Path(tmp) / "sunbit/countd/test-01")
            with patch.dict(os.environ, XDG_STATE_HOME="relative"):
                self.assertEqual(run_directory("x"), Path.home() / ".local/state/sunbit/countd/x")
            for name in ("", ".", "..", "../escape", "/tmp", "a/b", "a\\b", "a" * 81):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    run_directory(name)

    @unittest.skipUnless(os.name == "posix", "live probes use flock on the sampling host")
    def test_live_writer_and_interrupted_snapshot(self):
        import fcntl
        with TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_STATE_HOME=tmp):
            folder = run_directory("trial")
            folder.mkdir(parents=True)
            path = folder / "samples.jsonl"
            rows = fixture()
            rows[0]["run_id"] = "trial"

            def progress(code):
                result = subprocess.run([sys.executable, Path(__file__).with_name("soak_report.py"),
                                         "--run-id", "trial", "--progress", "--hourly"],
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, code, result)
                return json.loads(result.stdout)

            with path.open("xb", buffering=0) as log:
                fcntl.flock(log, fcntl.LOCK_EX)
                log.write(encode(rows[:3]))
                self.assertEqual(progress(0)["state"], "starting")
                log.write(encode(rows[3:5]))
                self.assertTrue(progress(0)["writer_active"])
            data = path.read_bytes()
            lost = progress(1)
            self.assertFalse(lost["writer_active"])
            self.assertEqual((lost["state"], lost["last_state"], lost["samples"]), ("interrupted", "sampling", 2))
            self.assertFalse(lost["completed_48h"])
            self.assertEqual(inspect_log(path, progress=True)["state"], "sampling")
            with self.assertRaisesRegex(ValueError, "run ID"):
                inspect_log(path, progress=True, run_id="another")
            for short in (False, True):
                with self.assertRaises(ValueError):
                    inspect_log(path, short=short)
            self.assertEqual(path.read_bytes(), data)
            path.write_bytes(encode(rows[:7]))
            self.assertEqual(progress(1)["last_state"], "stopped")
            path.write_bytes(encode(rows))
            complete = progress(0)
            self.assertEqual(complete["state"], "complete")
            self.assertFalse(complete["writer_active"] or complete["completed_48h"])
            path.write_bytes(encode([dict(event="error", run_id="trial", utc=rows[0]["utc"], detail="failed")]))
            self.assertEqual(progress(1)["state"], "error")

    def test_client_phase_peaks(self):
        self.assertNotIn("phase_peaks", summarize(fixture(), 0))
        rows = traced_fixture()
        peaks = summarize(rows, 0)["phase_peaks"]
        self.assertEqual(peaks["normal"]["before_write"], dict(connection=9, ms=11, window_utc=rows[4]["utc"]))
        self.assertEqual(peaks["slow"]["between_writes"]["connection"], 10)
        for n in (True, 5, 10, 11, 12, 13):
            rows[4]["phase_peaks"]["normal"]["accept_wait"]["connection"] = n
            with self.assertRaisesRegex(ValueError, "invalid phase peak"):
                summarize(rows, 0)

    def test_missing_or_inconsistent_phase_evidence(self):
        for missing in [(2,), (3,), (5,), (3, 4, 5)]:
            rows = traced_fixture()
            for i in missing:
                del rows[i]["phase_peaks"]
            with self.subTest(missing=missing), self.assertRaisesRegex(ValueError, "missing per-window"):
                summarize(rows, 0)
        rows = traced_fixture()
        rows[2]["phase_peaks"]["normal"]["accept_wait"]["connection"] = 4
        with self.assertRaisesRegex(ValueError, "invalid phase peak"):
            summarize(rows, 0)

    def test_build_reuse_metadata(self):
        old = fixture()
        old[0].update(prebuilt=True, runner_sha256="f"*64, built_utc=old[0]["utc"], build_platform="Linux")
        self.assertEqual(summarize(old, 0)["state"], "complete")
        rows = traced_fixture()
        rows[0] = dict(old[0], build_sampler_sha256=old[0]["sampler_sha256"],
                       sampler_sha256=old[0]["runner_sha256"])
        self.assertEqual(summarize(rows, 0)["state"], "complete")
        for key, value in (("prebuilt", 1), ("prebuilt", False), ("built_utc", "2026-12-15"),
                           ("build_platform", " "), ("build_sampler_sha256", "wrong"),
                           ("runner_sha256", "a"*64), ("sampler_sha256", "b"*64)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                summarize([dict(rows[0], **{key: value})] + rows[1:], 0)
        with self.assertRaises(ValueError):
            summarize(rows[:1] + old[1:], 0)
        with self.assertRaises(ValueError):
            summarize(old[:1] + rows[1:], 0)

    def test_full_duration_still_needs_restart(self):
        rows = fixture()
        rows[0].update(duration_s=FULL_RUN, sample_s=60, wave_s=5)
        header, end = rows[:4], rows[-3:]
        sample = rows[4]
        sample["latency_ms"]["normal"]["count"] = 34
        sample["latency_ms"]["slow"]["count"] = 12
        for n in range(1, FULL_RUN // 60):
            header.append(dict(sample, seconds=60*n+3, window_seconds=60,
                               accepted=8+48*n, expected_failures=4+2*n,
                               resets=n+1, deadlines=n+1, max_wave_gap_s=5))
        last = header[-1]
        # Eleven non-fault waves fill the last 57 s before the final drain.
        end[0].update(seconds=FULL_RUN, accepted=last["accepted"] + 44,
                      expected_failures=last["expected_failures"],
                      latency_ms=dict(normal=dict(count=33, p50=1, p95=2),
                                      slow=dict(count=11, p50=50, p95=51)))
        end[1].update(elapsed_seconds=FULL_RUN,
                      stdout=f'STOP {end[0]["accepted"]+4} {last["expected_failures"]+4}')
        self.assertTrue(summarize(header + end, FULL_RUN)["completed_48h"])
        self.assertFalse(summarize(header + end[:-1], 0, progress=True)["completed_48h"])
        with self.assertRaises(ValueError):
            summarize(header + end[:-1], FULL_RUN)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "full.jsonl"
            path.write_bytes(encode(header + end))
            result = inspect_log(path, hourly=True)
            self.assertTrue(result["completed_48h"])
            hours = result["hourly"]["hours"]
            self.assertEqual(len(hours), 48)
            self.assertTrue(all(h["full_hour"] and h["samples"] == 60 for h in hours))
            self.assertEqual(sum(h["accepted"] for h in hours) + 4, result["accepted_before_stop"])
            self.assertEqual(sum(h["expected_failures"] for h in hours) + 2,
                             result["expected_failures_before_stop"])
            for k in result["latency"]:
                self.assertEqual(sum(h["latency"][k]["requests"] for h in hours),
                                 result["latency"][k]["requests"])

    def test_hourly_boundaries_and_resource_recovery(self):
        rows = fixture()
        # UTC jumps between the first two samples, both in the first hour.
        readings = [(3, 900), (3600, 1100), (3600.001, 1200), (10800, 1400),
                    (14400, 1000), (14410, 3000)]
        samples = [dict(rows[3 if i == 0 else 4], seconds=t, idle=dict(rows[3]["idle"], rss_bytes=rss))
                   for i, (t, rss) in enumerate(readings)]
        report = hourly_summary(samples, 14410)
        hours = report["hours"]
        self.assertEqual([h["samples"] for h in hours], [2, 1, 1, 1, 1])
        self.assertEqual(hours[0]["idle"]["rss_bytes"],
                         dict(median=1000, peak=1100, peak_seconds=3600, peak_utc=rows[4]["utc"]))
        self.assertFalse(hours[-1]["full_hour"])
        self.assertEqual(report["trends"]["idle"]["rss_bytes"],
                         dict(hours=4, first_hour=1, last_hour=4, delta=0,
                              longest_rise=dict(from_hour=1, to_hour=3, delta=400)))
        self.assertIsNone(report["trends"]["busy"]["rss_bytes"]["longest_rise"])

    def test_hourly_gaps_and_drain_only(self):
        r = fixture()
        drain_latency = deepcopy(r[4]["latency_ms"])
        drain_latency["normal"]["count"] = 3
        windows = [r[3], dict(r[4], seconds=8000, idle=dict(r[4]["idle"], open_fds=19)),
                   dict(r[5], seconds=10801, latency_ms=drain_latency)]
        result = hourly_summary(windows, 10801)
        hours = result["hours"]
        self.assertEqual([h["hour"] for h in hours], [1, 3, 4])
        self.assertEqual(hours[1]["skipped_hours_before"], 1)
        self.assertIsNone(result["trends"]["idle"]["open_fds"]["longest_rise"])
        self.assertEqual(hours[2]["samples"], 0)
        self.assertEqual(hours[2]["accepted"], 4)
        self.assertIsNone(hours[2]["idle"])
        self.assertIsNone(hours[2]["busy"])

    def test_hourly_is_optional_and_does_not_relax_acceptance(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "short.jsonl.gz"
            path.write_bytes(gzip.compress(encode(fixture())))
            result = inspect_log(path, short=True, hourly=True)
            details = result.pop("hourly")
            self.assertEqual(result, inspect_log(path, short=True))
            self.assertFalse(details["hours"][0]["full_hour"])
            self.assertIsNone(details["trends"]["idle"]["open_fds"])
            with self.assertRaisesRegex(ValueError, "duration is short"):
                inspect_log(path, hourly=True)

    def test_sparse_traffic_cannot_certify_a_long_run(self):
        rows = fixture()
        rows[0].update(duration_s=FULL_RUN, sample_s=FULL_RUN)
        rows[-3].update(seconds=FULL_RUN, accepted=8, expected_failures=4)
        rows[-2].update(elapsed_seconds=FULL_RUN, stdout="STOP 12 8")
        with self.assertRaisesRegex(ValueError, "too few waves"):
            summarize(rows[:4] + rows[-3:], FULL_RUN)
        # The same gap inside the sampling period must fail before drain.
        rows[4].update(seconds=FULL_RUN, window_seconds=FULL_RUN - 3)
        with self.assertRaisesRegex(ValueError, "too few waves"):
            summarize(rows[:5], 0, progress=True)

    def test_sparse_windows_cannot_borrow_a_wave_at_every_boundary(self):
        rows = fixture()
        rows[0].update(duration_s=FULL_RUN, sample_s=60, wave_s=5)
        # One wave per minute can pass an isolated (1 + 1) * 30 s check.
        # The complete run cannot have a maximum gap of just 30 seconds.
        windows = [dict(rows[4], seconds=60*n+3, window_seconds=60,
                        accepted=8+4*n, expected_failures=4+2*n, resets=n+1,
                        deadlines=n+1, max_wave_gap_s=30) for n in range(1, FULL_RUN // 60)]
        end = rows[-3:]
        end[0].update(seconds=FULL_RUN, accepted=windows[-1]["accepted"] + 4,
                      expected_failures=windows[-1]["expected_failures"],
                      latency_ms=dict(normal=dict(count=3, p50=1, p95=2),
                                      slow=dict(count=1, p50=50, p95=51)))
        end[1].update(elapsed_seconds=FULL_RUN, stdout="STOP 11532 5766")
        with self.assertRaisesRegex(ValueError, "too few waves"):
            summarize(rows[:4] + windows + end, FULL_RUN)

    def test_reported_wave_gap_bounds_the_fault_schedule(self):
        # The second fault wave has to start at or after the 5 s deadline.
        # A 4-decimal gap may be rounded down, but not by a whole tick.
        rows = fixture()
        rows[0]["sample_s"] = 5.00004
        self.assertEqual(summarize(rows, 0)["state"], "complete")
        rows[4]["max_wave_gap_s"] = 4.9999
        with self.assertRaisesRegex(ValueError, "too few waves"):
            summarize(rows[:5], 0, progress=True)

    def test_shutdown_boundaries(self):
        rows = fixture()
        for length, state in [(4, "sampling"), (5, "sampling"), (6, "drained"), (7, "stopped"), (8, "complete")]:
            progress = summarize(rows[:length], 0, progress=True)
            self.assertEqual(progress["state"], state)
            self.assertEqual(progress["stop"] is not None, length >= 7)
            self.assertEqual(progress["restart"] is not None, length >= 8)
            self.assertFalse(progress["completed_48h"])
            with self.assertRaises(ValueError):
                summarize(rows[:length], FULL_RUN)
            if length < 8:
                with self.assertRaises(ValueError):
                    summarize(rows[:length], 0)
        complete = summarize(rows, 0)
        self.assertEqual(complete["stop"], "STOP 16 10")
        self.assertEqual(complete["measured_through_utc"], rows[5]["utc"])
        self.assertEqual(complete["stop_utc"], rows[6]["utc"])
        report = summarize(rows[:5], 0, progress=True)
        self.assertEqual(report["remaining_seconds"], 2)
        self.assertEqual(report["utc_minus_monotonic_seconds"], 3 * 86400 - 6)
        self.assertIsNone(report["resources"]["open_fds"]["final"])

    def test_corrupt_records(self):
        for i, changes in [(0, dict(revision="")), (0, dict(sample_s=1)), (1, dict(pid=0)),
                           (0, dict(app_sha256="broken")), (0, dict(inputs={})),
                           (0, dict(machine="")), (0, dict(prebuilt=True)),
                           (1, dict(utc="2026-01-01")), (2, dict(accepted=4.0)),
                           (2, dict(expected_failures=2.0)), (3, dict(utc="invalid")),
                           (4, dict(accepted=8)), (4, dict(window_seconds=float("nan"))),
                           (4, dict(deadlines=1)), (4, dict(max_wave_gap_s=31)),
                           (4, dict(latency_ms={})), (4, dict(latency_ms=[])), (4, dict(seconds=2)),
                           (5, dict(event="stop")), (6, dict(pid=99)), (6, dict(exit_code=False)),
                           (6, dict(stdout="STOP 12 6")), (7, dict(pid=None)), (7, dict(exit_code=1))]:
            rows = fixture()
            rows[i].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                summarize(rows[:max(4, i+1)], 0, progress=True)

    def test_sample_schedule_uses_elapsed_time(self):
        rows = fixture()
        rows[0]["sample_s"] = 60
        with self.assertRaisesRegex(ValueError, "schedule"):
            summarize(rows, 0)
        with self.assertRaisesRegex(ValueError, "schedule"):
            summarize(rows[:5], 0, progress=True)
        # Scheduling delays are allowed. A window need not be exactly one period.
        rows[0]["sample_s"] = 5
        rows[4].update(seconds=9, window_seconds=6)
        self.assertEqual(summarize(rows, 0)["samples"], 2)

    def test_ambiguous_or_trailing_data(self):
        data = encode(fixture())
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.jsonl"
            for bad in [data.replace(b'"exit_code": 0', b'"exit_code": 1, "exit_code": 0'),
                        data.replace(b'"p95": 2', b'"p95": 10, "p95": 2'),
                        data.replace(b'"pid": 13', b'"pid": 13, "extra": NaN'),
                        data + b'{"event":"error"']:
                path.write_bytes(bad)
                for mode in (dict(short=True), dict(progress=True)):
                    with self.subTest(bad=bad[-80:], mode=mode), self.assertRaises(ValueError):
                        inspect_log(path, **mode)

    def test_errors_before_first_sample(self):
        error = dict(event="error", utc="2026-12-10T12:00:05+00:00", detail="startup failed")
        for n in range(4):
            rows = fixture()[:n] + [error]
            result = summarize(rows, 0, progress=True)
            self.assertEqual((result["state"], result["samples"], result["error"]), ("error", 0, error))
            self.assertFalse(result["completed_48h"])
            with self.assertRaises(ValueError):
                summarize(rows, 0)

    def test_reading_during_append(self):
        with TemporaryDirectory() as tmp:
            previous, current = Path(tmp) / "previous.gz", Path(tmp) / "live.jsonl"
            rows = fixture()
            previous.write_bytes(gzip.compress(encode(rows[:4])))
            fragment = encode(rows[:5]) + b'{"event":"drai'
            current.write_bytes(fragment)
            report = inspect_log(current, progress=True, previous=previous)
            self.assertEqual(report["samples"], 2)
            self.assertTrue(report["partial_line"])
            self.assertEqual(current.read_bytes(), fragment)
            with self.assertRaises(ValueError):
                inspect_log(current, short=True)
            current.write_bytes(fragment + b"\n")
            with self.assertRaises(ValueError):
                inspect_log(current, progress=True)
            rows[1]["pid"] += 1
            current.write_bytes(encode(rows[:5]))
            with self.assertRaisesRegex(ValueError, "prefix changed"):
                inspect_log(current, progress=True, previous=previous)

    def test_terminal_error_is_not_a_live_snapshot(self):
        rows = fixture()[:5]
        rows.append(dict(event="error", utc="2026-12-13T12:00:05+00:00", detail="missing EOF"))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "error.jsonl"
            path.write_bytes(encode(rows).rstrip())
            proc = subprocess.run([sys.executable, Path(__file__).with_name("soak_report.py"),
                                   path, "--progress", "--hourly"], capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(result["state"], "error")
            self.assertEqual(result["error"]["detail"], "missing EOF")
            self.assertEqual(result["samples"], 2)
            self.assertEqual(result["hourly"]["hours"][0]["samples"], 2)
            self.assertIsNone(result["stop"])


if __name__ == "__main__":
    unittest.main()

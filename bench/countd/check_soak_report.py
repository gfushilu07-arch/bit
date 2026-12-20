"""Verify the progress and acceptance paths without opening sockets or sleeping."""
from contextlib import ExitStack
from copy import deepcopy
import gzip
import hashlib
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
    idle = dict(established=0, open_fds=12, rss_bytes=2048000)
    busy = dict(established=4, open_fds=16, rss_bytes=2052096)
    latency = dict(normal=dict(count=1, p50=2, p95=2), slow=dict(count=1, p50=51, p95=51))
    rows = [
        dict(event="build", revision="a" * 40, clients=4, duration_s=10, sample_s=5, wave_s=1,
             platform="Linux-test", machine="x86_64", optimization="-O2",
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


def full_fixture():
    rows = fixture()
    rows[0].update(duration_s=FULL_RUN, sample_s=60, wave_s=5)
    header, end = rows[:4], rows[-3:]
    sample = rows[4]
    sample["latency_ms"]["normal"].update(count=34, p50=1)
    sample["latency_ms"]["slow"].update(count=12, p50=50)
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
    return header + end


def encode(rows):
    return b"".join(json.dumps(row).encode() + b"\n" for row in rows)


def traced_fixture():
    rows = fixture()
    for i, row in enumerate(rows[2:5]):
        # A slow warm-up should never become the reported peak.
        row["phase_peaks"] = {
            kind: {phase: dict(connection=1 + slot + 4*i, ms=i/10 if i else 500)
                   for phase in ("accept_wait", "before_write", "between_writes")}
            for slot, kind in enumerate(("normal", "slow"))
        }
        row["phase_peaks"]["slow"]["between_writes"]["ms"] += 50
    rows[5]["phase_peaks"] = {}
    return rows


def replay_fixture(external=False):
    original = dict(fixture()[0], native_compiler="gcc", duration_s=25)
    rows = fixture() if external else traced_fixture()
    rows[0].update(prebuilt=True, native_compiler="gcc", built_utc=original["utc"],
                   build_platform=original["platform"], platform="Linux-new", runner_sha256="f"*64)
    if not external:
        rows[0].update(build_sampler_sha256=original["sampler_sha256"], sampler_sha256="f"*64)
    return original, rows


def traced_waves(count):
    # After the first fault finishes at 3 s, issue one wave per second.
    # The last wave starts at count + 2 s and injects the second fault.
    rows = traced_fixture()[:5]
    rows[0].update(sample_s=count + 2, duration_s=count + 5)
    rows[4].update(accepted=8 + 4 * count, seconds=count + 5,
                   window_seconds=count + 2, max_wave_gap_s=3)
    rows[4]["latency_ms"]["slow"]["count"] = count
    rows[4]["latency_ms"]["normal"]["count"] = 3 * count - 2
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
                snapshot = Path(tmp) / "saved.jsonl"
                with self.assertRaisesRegex(ValueError, "sample or an error"):
                    inspect_log(path, run_id="trial", progress=True, snapshot=snapshot)
                log.write(encode(rows[3:5]))
                self.assertTrue(progress(0)["writer_active"])
            data = path.read_bytes()
            lost = progress(1)
            self.assertFalse(lost["writer_active"])
            self.assertEqual((lost["state"], lost["last_state"], lost["samples"]), ("interrupted", "sampling", 2))
            self.assertFalse(lost["completed_48h"])
            saved = inspect_log(path, run_id="trial", progress=True, snapshot=snapshot)
            self.assertEqual(saved["state"], "interrupted")
            self.assertEqual(snapshot.read_bytes(), data)
            self.assertEqual(inspect_log(snapshot, progress=True)["state"], "sampling")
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
        self.assertEqual(peaks["normal"]["before_write"], dict(connection=9, ms=.2, window_utc=rows[4]["utc"]))
        self.assertEqual(peaks["slow"]["between_writes"]["connection"], 10)
        for n in (True, 5, 10, 11, 12, 13):
            rows[4]["phase_peaks"]["normal"]["accept_wait"]["connection"] = n
            with self.assertRaisesRegex(ValueError, "invalid phase peak"):
                summarize(rows, 0)

    @unittest.skipUnless(os.name == "posix", "live probes use flock on the sampling host")
    def test_restart_while_writer_still_holds_the_log(self):
        import fcntl
        rows = full_fixture()
        rows[0]["run_id"] = "finishing"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "samples.jsonl"
            with path.open("xb", buffering=0) as log:
                fcntl.flock(log, fcntl.LOCK_EX)
                log.write(encode(rows))
                pending = inspect_log(path, run_id="finishing", progress=True)
                self.assertTrue(pending["writer_active"])
                self.assertEqual(pending["state"], "finalizing")
                self.assertFalse(pending["completed_48h"])
                snapshot = Path(tmp) / "final.jsonl"
                with self.assertRaisesRegex(ValueError, "finalizing"):
                    inspect_log(path, run_id="finishing", progress=True, snapshot=snapshot)
                with self.assertRaisesRegex(ValueError, "active writer"):
                    inspect_log(path, progress=True, snapshot=snapshot)
                self.assertFalse(snapshot.exists())
                for short in (False, True):
                    with self.assertRaisesRegex(ValueError, "writer"):
                        inspect_log(path, run_id="finishing", short=short)
            final = inspect_log(path, run_id="finishing", snapshot=snapshot)
            self.assertTrue(final["completed_48h"])
            self.assertEqual(final["state"], "complete")
            self.assertEqual(snapshot.read_bytes(), path.read_bytes())

    def test_named_startup_cannot_pass_a_short_run(self):
        rows = fixture()[:3]
        rows[0]["run_id"] = "starting"
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "samples.jsonl"
            path.write_bytes(encode(rows))
            with self.assertRaises(ValueError):
                inspect_log(path, run_id="starting", short=True)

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

    def test_latency_ranks_and_idle_time(self):
        for kind in ("normal", "slow"):
            rows = fixture()
            rows[3]["latency_ms"][kind]["p95"] += 1
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                summarize(rows, 0)
        # A three-second fault window includes 100 ms of idle time
        # after all replies. Neither latency nor a phase can use it.
        rows = fixture()
        rows[3]["latency_ms"]["normal"].update(p50=2950, p95=2950)
        with self.subTest(field="latency"), self.assertRaises(ValueError):
            summarize(rows, 0)
        rows = traced_waves(20)
        rows[4]["phase_peaks"]["normal"]["before_write"]["ms"] = 21950
        with self.subTest(field="phase"), self.assertRaises(ValueError):
            summarize(rows, 0, progress=True)

    def test_serial_slow_clients_must_fit_the_window(self):
        # Twelve waves give ranks 6 and 12. Six requests take at least
        # 8 s each and another at least 13 s, already over a minute.
        rows = full_fixture()[:5]
        rows[4]["latency_ms"]["slow"].update(p50=8000, p95=13000)
        with self.assertRaises(ValueError):
            summarize(rows, 0, progress=True)

    def test_wave_duration_limits_single_requests(self):
        rows = full_fixture()[:5]
        rows[4]["latency_ms"]["normal"]["p95"] = 31000
        with self.assertRaisesRegex(ValueError, "latency"):
            summarize(rows, 0, progress=True)

    def test_latency_respects_recorded_gaps_and_final_fault(self):
        rows = full_fixture()
        rows[4]["latency_ms"] = deepcopy(rows[4]["latency_ms"])
        rows[4]["latency_ms"]["slow"]["p95"] = 22000
        with self.assertRaisesRegex(ValueError, "slow latency in window 2"):
            summarize(rows, FULL_RUN)

        # Starts at 0, 5, 10 and 18 s. The final fault at 10 s can
        # take 7 s even though the observed peak is still 5 s there.
        rows = fixture()[:5]
        rows[0].update(duration_s=22, wave_s=5, sample_s=9)
        rows[4].update(seconds=17.1, window_seconds=14.1, accepted=16)
        rows[4]["latency_ms"]["slow"].update(count=2, p95=7000)
        rows[4]["latency_ms"]["normal"]["count"] = 4
        rows.append(dict(fixture()[4], seconds=21, window_seconds=3.9, max_wave_gap_s=8,
                         accepted=20, expected_failures=8, deadlines=3, resets=3))
        self.assertEqual(summarize(rows, 0, progress=True)["samples"], 3)
        rows[4]["latency_ms"]["slow"]["p50"] = 5100
        with self.assertRaisesRegex(ValueError, "slow latency in window 2"):
            summarize(rows, 0, progress=True)

    def test_ordinary_wave_cannot_use_a_future_peak(self):
        rows = traced_waves(20)
        rows[0].update(sample_s=24, duration_s=30)
        rows[4].update(seconds=27.01, window_seconds=24.01)
        # Earlier waves fit the 3 s cumulative gap. The start after
        # the last fault hasn't been recorded in this snapshot.
        phases = rows[4]["phase_peaks"]["slow"]
        phases["accept_wait"]["connection"] = 14
        phases["before_write"]["connection"] = 14
        phases["between_writes"].update(connection=10, ms=3000.04)
        self.assertEqual(summarize(rows, 0, progress=True)["samples"], 2)
        phases["between_writes"]["ms"] = 3000.06
        with self.assertRaisesRegex(ValueError, "slow phases"):
            summarize(rows, 0, progress=True)
        phases["between_writes"].update(connection=86, ms=3500)
        rows[4].update(seconds=28, window_seconds=25)
        self.assertEqual(summarize(rows, 0, progress=True)["samples"], 2)
        rows[4]["latency_ms"]["slow"]["p95"] = 3500
        with self.assertRaisesRegex(ValueError, "slow latency in window 2"):
            summarize(rows, 0, progress=True)

    def test_final_fault_needs_idle_time_before_next_start(self):
        # Only one batch within the window. Its reported latency has
        # to leave 100 ms before the first start in the following window.
        rows = fixture()[:5]
        rows[0].update(duration_s=16)
        rows[4].update(seconds=10, window_seconds=7)
        rows.append(dict(fixture()[4], seconds=13, window_seconds=3, accepted=16,
                         expected_failures=8, deadlines=3, resets=3))
        rows[4]["latency_ms"]["slow"].update(p50=4900, p95=4900)
        self.assertEqual(summarize(rows, 0, progress=True)["samples"], 3)
        rows[4]["latency_ms"]["slow"].update(p50=4950, p95=4950)
        with self.assertRaisesRegex(ValueError, "slow latency in window 2"):
            summarize(rows, 0, progress=True)

    def test_linux_usage_includes_pipes_and_listener(self):
        for field, value in (("open_fds", 7), ("rss_bytes", 2048001)):
            rows = fixture()
            rows[3]["busy"][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "resource"):
                summarize(rows, 0)

    def test_phase_bounds_apply_per_connection(self):
        for index in (2, 3):
            rows = traced_fixture()
            rows[index]["phase_peaks"]["slow"]["between_writes"]["ms"] = 49.99
            with self.subTest(index=index), self.assertRaises(ValueError):
                summarize(rows, 0)
        rows = traced_waves(4)
        phases = rows[4]["phase_peaks"]["normal"]
        phases["accept_wait"].update(connection=9, ms=1.1)
        phases["between_writes"].update(connection=13, ms=1.1)
        # Each request fits the 2 ms maximum separately.
        self.assertEqual(summarize(rows, 0, progress=True)["samples"], 2)
        phases["between_writes"]["connection"] = 9
        with self.assertRaises(ValueError):
            summarize(rows, 0, progress=True)

    def test_phase_outliers_follow_nearest_rank(self):
        # At 19 slow requests P95 is the maximum. At 20 one request
        # can exceed it, but two distinct requests cannot.
        for count in (19, 20):
            rows = traced_waves(count)
            phases = rows[4]["phase_peaks"]["slow"]
            phases["between_writes"]["ms"] = 80
            if count == 20:
                self.assertEqual(summarize(rows, 0, progress=True)["samples"], 2)
                phases["accept_wait"].update(connection=14, ms=60)
            with self.subTest(count=count), self.assertRaises(ValueError):
                summarize(rows, 0, progress=True)

    def test_build_reuse_metadata(self):
        old = fixture()
        old[0].update(prebuilt=True, runner_sha256="f"*64, built_utc=old[0]["utc"], build_platform="Linux-test")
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

    def test_verify_build_files_and_compressed_prefix(self):
        with TemporaryDirectory(prefix="countd evidence ") as tmp, ExitStack() as cleanup:
            root = Path(tmp)
            rows = fixture()
            build = rows[0]
            build.update(prebuilt=True, built_utc=build["utc"], build_platform="Linux-test",
                         native_compiler="cc", python="3.11", run_id="trial-01", unrelated="omit")
            project = root / "project sources"
            project.mkdir()
            files = {name: root / (name + " copy") for name in ("app", "bit", "sampler", "runner")}
            files.update({"inputs/" + name: project / name for name in build["inputs"]})
            expected = {}
            for key, path in files.items():
                data = key.encode() + b"\0\xff\r\n"
                path.write_bytes(data)
                expected[key] = hashlib.sha256(data).hexdigest()
                if key.startswith("inputs/"):
                    build["inputs"][path.name] = expected[key]
                else:
                    build[key + "_sha256"] = expected[key]
            log, prefix = root / "current log.gz", root / "early log.gz"
            log.write_bytes(gzip.compress(encode(rows)))
            prefix.write_bytes(gzip.compress(encode(rows[:4])))
            original = {p: p.read_bytes() for p in (*files.values(), log, prefix)}
            for p in original:
                p.chmod(0o444)
                cleanup.callback(p.chmod, 0o644)
            args = [sys.executable, Path(__file__).with_name("soak_report.py"), log,
                    "--short", "--previous", prefix]
            command = subprocess.run([*args, "--verify-app", files["app"]], capture_output=True, timeout=10)
            self.assertEqual(command.returncode, 0, command.stderr)
            self.assertEqual(json.loads(command.stdout)["verified_files"], {"app": expected["app"]})
            result = inspect_log(log, short=True, previous=prefix)
            self.assertEqual(result["verified_files"], {})
            self.assertEqual(result["build"], {k: v for k, v in build.items() if k not in ("event", "unrelated")})
            for name in ("app", "bit", "sampler", "runner", "project"):
                source = project if name == "project" else files[name]
                args.extend(["--verify-" + name, source])
                checked = inspect_log(log, short=True, previous=prefix, **{"verify_" + name: source})
                keys = [k for k in expected if k.startswith("inputs/")] if name == "project" else [name]
                self.assertEqual(checked["verified_files"], {k: expected[k] for k in keys})
            command = subprocess.run(args, capture_output=True, timeout=10)
            self.assertEqual(command.returncode, 0, command.stderr)
            report = json.loads(command.stdout)
            self.assertEqual(report["verified_files"], expected)
            self.assertEqual(report["build"], result["build"])
            self.assertNotIn(json.dumps(str(root))[1:-1], command.stdout.decode())
            for name, other in (("app", "bit"), ("sampler", "runner"), ("runner", "sampler")):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                    inspect_log(log, short=True, previous=prefix, **{"verify_" + name: files[other]})
            args[args.index("--verify-bit") + 1] = files["app"]
            bad = subprocess.run(args, capture_output=True, timeout=10)
            self.assertEqual(bad.returncode, 2)
            self.assertIn(b"SHA-256 mismatch", bad.stderr)
            self.assertFalse(bad.stdout)
            with self.assertRaises((ValueError, OSError)):
                inspect_log(log, short=True, previous=prefix, verify_bit=root / "missing")
            with self.assertRaises((ValueError, OSError)):
                inspect_log(log, short=True, previous=root / "missing.gz", verify_app=files["app"])
            changed = root / "different prefix.gz"
            changed.write_bytes(gzip.compress(encode([dict(build, machine="other")])))
            with self.assertRaises(ValueError):
                inspect_log(log, short=True, previous=changed, verify_app=files["app"])
            incomplete = root / "different project"
            incomplete.mkdir()
            with self.assertRaises((ValueError, OSError)):
                inspect_log(log, short=True, verify_project=incomplete)
            for name in build["inputs"]:
                (incomplete / name).write_bytes((project / name).read_bytes())
            (incomplete / "bit.lock").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                inspect_log(log, short=True, verify_project=incomplete)
            for p, data in original.items():
                self.assertEqual(p.read_bytes(), data)

    def test_missing_build_or_runner_cannot_be_verified(self):
        with TemporaryDirectory() as tmp:
            log, runner = Path(tmp) / "samples.jsonl", Path(tmp) / "runner"
            runner.write_bytes(b"runner")
            rows = fixture()
            rows[0]["sampler_sha256"] = hashlib.sha256(runner.read_bytes()).hexdigest()
            log.write_bytes(encode(rows))
            self.assertNotIn("runner_sha256", inspect_log(log, short=True)["build"])
            with self.assertRaises(ValueError):
                inspect_log(log, short=True, verify_runner=runner)
            log.write_bytes(encode([dict(event="error", utc=rows[0]["utc"], detail="build failed")]))
            with self.assertRaises(ValueError):
                inspect_log(log, progress=True, verify_sampler=runner)

    def test_cli_rejects_duplicate_evidence_options(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            original, rows = replay_fixture()
            app, source, log = root / "app", root / "original", root / "log"
            app.write_bytes(b"countd")
            original["app_sha256"] = rows[0]["app_sha256"] = hashlib.sha256(app.read_bytes()).hexdigest()
            source.write_bytes(encode([original]))
            log.write_bytes(encode(rows))
            for option, valid in (("--previous", log), ("--original-build", source), ("--verify-app", app),
                                  ("--verify-bit", app), ("--verify-sampler", app), ("--verify-runner", app),
                                  ("--verify-project", root), ("--run-id", "trial"), ("--snapshot", root / "out")):
                with self.subTest(option=option):
                    args = [] if option == "--run-id" else [log]
                    result = subprocess.run([sys.executable, Path(__file__).with_name("soak_report.py"),
                                             *args, "--short", option, "missing", option, valid],
                                            env=dict(os.environ, XDG_STATE_HOME=str(root)),
                                            capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(b"only once", result.stderr)
                    self.assertFalse(result.stdout)

    def test_cli_rejects_corrupt_gzip_inputs(self):
        with TemporaryDirectory() as tmp:
            log, broken = Path(tmp) / "log", Path(tmp) / "broken.gz"
            original, rows = replay_fixture()
            log.write_bytes(encode(rows))
            data = bytearray(gzip.compress(encode([original])))
            data[10] |= 6  # Reserved DEFLATE block type after the gzip header.
            broken.write_bytes(data)
            for args in ([broken], [log, "--previous", broken], [log, "--original-build", broken]):
                with self.subTest(args=args):
                    result = subprocess.run([sys.executable, Path(__file__).with_name("soak_report.py"),
                                             "--short", *args], capture_output=True, timeout=10)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertNotIn(b"Traceback", result.stderr)
                    self.assertFalse(result.stdout)

    def test_original_build_requires_sampler_metadata(self):
        with TemporaryDirectory() as tmp:
            source, replay = Path(tmp) / "original", Path(tmp) / "replay"
            for key in ("native_compiler", "platform", "clients"):
                original, rows = replay_fixture()
                if key == "native_compiler":
                    del original[key], rows[0][key]
                elif key == "platform":
                    original[key] = rows[0]["build_platform"] = "Darwin-24"
                else:
                    original[key] = 3
                source.write_bytes(encode([original]))
                replay.write_bytes(encode(rows))
                with self.subTest(field=key), self.assertRaises(ValueError):
                    inspect_log(replay, short=True, original_build=source)

    def test_reuse_must_match_the_original_build_record(self):
        with TemporaryDirectory() as tmp:
            source, replay = Path(tmp) / "original.gz", Path(tmp) / "replay.jsonl"
            for external in (False, True):
                original, rows = replay_fixture(external)
                source.write_bytes(gzip.compress(encode([original]) + b'{"event":"sample"'))
                replay.write_bytes(encode(rows))
                result = inspect_log(replay, short=True, original_build=source)
                self.assertTrue(result["original_build_matched"])
                self.assertEqual(result["verified_files"], {})
                self.assertNotIn("original_build_matched", inspect_log(replay, short=True))
                source.write_bytes(gzip.compress(encode([original]) + b" " * 16384)[:-4])
                with self.assertRaises(EOFError):
                    inspect_log(replay, short=True, original_build=source)
                for key, value in (("bit_sha256", "0"*64), ("machine", "arm64"), ("sampler_sha256", "1"*64),
                                   ("utc", rows[1]["utc"]), ("native_compiler", "different")):
                    with self.subTest(external=external, field=key), self.assertRaisesRegex(ValueError, key):
                        source.write_bytes(gzip.compress(encode([dict(original, **{key: value})])))
                        inspect_log(replay, short=True, original_build=source)
                source.write_bytes(gzip.compress(encode([original])))
                with self.assertRaises(ValueError):
                    inspect_log(replay, short=True, original_build=replay)
            replay.write_bytes(encode(fixture()))
            with self.assertRaises(ValueError):
                inspect_log(replay, short=True, original_build=source)

    def test_full_duration_still_needs_restart(self):
        rows = full_fixture()
        self.assertTrue(summarize(rows, FULL_RUN)["completed_48h"])
        self.assertFalse(summarize(rows[:-1], 0, progress=True)["completed_48h"])
        with self.assertRaises(ValueError):
            summarize(rows[:-1], FULL_RUN)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "full.jsonl"
            path.write_bytes(encode(rows))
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

    def test_full_duration_requires_consistent_measurements(self):
        for field, value in (("wave_s", 60), ("sample_s", 30), ("duration_s", 1)):
            rows = full_fixture()
            rows[0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                summarize(rows, FULL_RUN)
        rows = full_fixture()
        rows[3].update(seconds=2.949, window_seconds=2.949)
        rows[4]["window_seconds"] = 60.051
        with self.subTest(field="deadline"), self.assertRaisesRegex(ValueError, "window duration"):
            summarize(rows, FULL_RUN)
        for i, kind, field in ((1, "idle", "open_fds"), (3, "busy", "rss_bytes")):
            rows = full_fixture()
            rows[i][kind][field] = 0
            with self.subTest(field=field), self.assertRaises(ValueError):
                summarize(rows, FULL_RUN)
        rows = full_fixture()
        rows[3]["latency_ms"]["normal"].update(p50=1e8, p95=1e8)
        with self.subTest(field="latency"), self.assertRaises(ValueError):
            summarize(rows, FULL_RUN)
        rows = full_fixture()
        rows[-2]["elapsed_seconds"] = FULL_RUN + .00091
        with self.subTest(field="elapsed_seconds"), self.assertRaisesRegex(ValueError, "measured duration"):
            summarize(rows, FULL_RUN)

    def test_injection_must_have_time_to_finish(self):
        rows = fixture()
        rows[4].update(seconds=7.950, window_seconds=4.950)
        self.assertEqual(summarize(rows, 0)["samples"], 2)
        rows[4].update(seconds=7.949, window_seconds=4.949)
        with self.assertRaisesRegex(ValueError, "schedule in window 2"):
            summarize(rows, 0)

    def test_wave_density_within_and_across_windows(self):
        rows = full_fixture()[:6]
        # Move one ordinary wave from the second to the third window.
        # The total fits, but twelve ordinary waves and a fault cannot
        # finish in the third window at five-second spacing.
        rows[4]["accepted"] -= 4
        for row, waves in zip(rows[4:], (11, 13)):
            row.update(max_wave_gap_s=6, latency_ms=deepcopy(row["latency_ms"]))
            row["latency_ms"]["normal"]["count"] = 3 * waves - 2
            row["latency_ms"]["slow"]["count"] = waves
        self.assertEqual(summarize(rows[:5], 0, progress=True)["samples"], 2)
        with self.subTest(density="window"), self.assertRaises(ValueError):
            summarize(rows, 0, progress=True)

        # Each window alone has room for 12 waves, but 60 gaps at
        # 5.001 s put the sixth fault at 300.060 s at the earliest.
        rows = full_fixture()[:9]
        rows[0]["wave_s"] = 5.001
        for row in rows[4:]:
            row["max_wave_gap_s"] = 5.001
        self.assertEqual(summarize(rows[:8], 0, progress=True)["samples"], 5)
        with self.subTest(density="cumulative"), self.assertRaises(ValueError):
            summarize(rows, 0, progress=True)

    def test_drained_wave_spacing_and_short_final_sleep(self):
        rows = fixture()
        rows[0].update(duration_s=6, wave_s=4, sample_s=8)
        # The fault starts at zero, the next wave at four seconds.
        # The sampler sleeps only until the six-second target.
        rows[5].update(seconds=6, expected_failures=4, latency_ms=deepcopy(rows[4]["latency_ms"]))
        rows[5]["latency_ms"]["normal"]["count"] = 3
        rows[6].update(elapsed_seconds=6, stdout="STOP 16 8")
        del rows[4]
        self.assertEqual(summarize(rows, 0)["state"], "complete")
        # The last ordinary wave cannot finish before its slow client.
        rows[0]["wave_s"] = 5.96
        with self.subTest(reason="slow client"), self.assertRaises(ValueError):
            summarize(rows, 0)
        # A further ordinary wave would start at or after the next fault.
        rows[0].update(duration_s=10, wave_s=4.2)
        rows[4].update(seconds=10, accepted=16)
        rows[4]["latency_ms"]["normal"]["count"] = 6
        rows[4]["latency_ms"]["slow"]["count"] = 2
        rows[5].update(elapsed_seconds=10, stdout="STOP 20 8")
        with self.subTest(reason="overdue fault"), self.assertRaises(ValueError):
            summarize(rows, 0)

    def test_delayed_fault_can_catch_up_on_absolute_schedule(self):
        rows = fixture()
        rows[0]["duration_s"] = 13
        # First fault runs past the 5 s deadline. The next two start
        # immediately at 7 and 10 s, with no ordinary wave in between.
        rows[3].update(seconds=7, window_seconds=7)
        rows[4].update(seconds=10, window_seconds=3, max_wave_gap_s=7)
        rows[5].update(seconds=13, accepted=16, expected_failures=8)
        rows[6].update(elapsed_seconds=13, stdout="STOP 20 12")
        rows.insert(5, dict(rows[4], seconds=13, accepted=16, expected_failures=8,
                            resets=3, deadlines=3))
        self.assertEqual(summarize(rows, 0)["samples"], 3)

    def test_next_wave_cannot_start_before_previous_sample_finishes(self):
        rows = full_fixture()
        rows[0]["wave_s"] = 4
        rows[3].update(seconds=9, window_seconds=9)
        rows[4]["window_seconds"] = 54
        with self.assertRaisesRegex(ValueError, "gap in window 2"):
            summarize(rows, FULL_RUN)

    def test_delays_before_and_after_injection_are_independent(self):
        rows = fixture()
        rows[0].update(duration_s=100, sample_s=60, wave_s=5)
        rows[3].update(seconds=3.1, window_seconds=3.1)
        # Starts at 0, 29, 58 and 87. The final idle check is delayed
        # to 97 s. No gap between starts or up to drain exceeds 29 s.
        rows[4].update(seconds=97, window_seconds=93.9, max_wave_gap_s=29, accepted=20)
        rows[4]["latency_ms"]["normal"]["count"] = 7
        rows[4]["latency_ms"]["slow"]["count"] = 3
        rows[5].update(seconds=100, accepted=20)
        rows[6].update(elapsed_seconds=100, stdout="STOP 24 10")
        self.assertEqual(summarize(rows, 0)["state"], "complete")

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

    def test_hourly_baselines_compare_matching_phases_in_last_full_hour(self):
        rows = full_fixture()[:64]  # 60 samples in hour 1, one in hour 2.
        rows[1]["idle"]["rss_bytes"] = 2048000 - 1024
        rows[2]["idle"]["rss_bytes"] = 2048000 + 2048
        rows[2]["busy"].update(rss_bytes=2052096 + 8192, open_fds=17)
        rows[-1]["idle"] = dict(rows[-1]["idle"], rss_bytes=4096000)
        rows[-1]["busy"] = dict(rows[-1]["busy"], rss_bytes=4096000)
        with TemporaryDirectory() as tmp:
            log = Path(tmp) / "progress.jsonl"
            log.write_bytes(encode(rows))
            result = inspect_log(log, progress=True, hourly=True)
        self.assertEqual(result["resources"]["rss_bytes"]["warm_busy"], 2052096 + 8192)
        trends = result["hourly"]["trends"]
        idle = trends["idle"]["rss_bytes"]
        self.assertIsNone(idle["delta"])  # Only one complete hour.
        self.assertEqual(idle["last_median"], 2048000)
        self.assertEqual(idle["delta_from_ready"], 1024)
        self.assertEqual(idle["delta_from_warm"], -2048)
        busy = trends["busy"]["rss_bytes"]
        self.assertEqual(busy["last_median"], 2052096)
        self.assertEqual(busy["delta_from_warm"], -8192)
        self.assertNotIn("delta_from_ready", busy)
        self.assertEqual(trends["busy"]["open_fds"]["delta_from_warm"], -1)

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
        # A single batch is feasible for a custom interval of two days,
        # but cannot meet the continuous workload even in diagnostic modes.
        custom = [dict(rows[0], wave_s=FULL_RUN)] + rows[1:4] + rows[-3:]
        with self.assertRaisesRegex(ValueError, "48-hour workload"):
            summarize(custom, FULL_RUN)
        for progress in (False, True):
            self.assertFalse(summarize(custom, 0, progress=progress)["completed_48h"])
        # The same gap inside the sampling period must fail before drain.
        rows[4].update(seconds=FULL_RUN, window_seconds=FULL_RUN - 3)
        with self.assertRaisesRegex(ValueError, "schedule in window 2"):
            summarize(rows[:5], 0, progress=True)

    def test_short_run_can_use_a_custom_wave_interval(self):
        rows = fixture()
        rows[0].update(duration_s=80, sample_s=40, wave_s=40)
        rows[4].update(seconds=43, window_seconds=40, max_wave_gap_s=40)
        rows[5]["seconds"] = rows[6]["elapsed_seconds"] = 80
        self.assertFalse(summarize(rows, 0)["completed_48h"])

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
                                      slow=dict(count=1, p50=51, p95=51)))
        end[1].update(elapsed_seconds=FULL_RUN, stdout="STOP 11532 5766")
        with self.assertRaisesRegex(ValueError, "too few waves"):
            summarize(rows[:4] + windows + end, FULL_RUN)

    def test_wave_gap_window_first_peak_and_neighbors(self):
        rows = fixture()
        rows[0].update(duration_s=185, wave_s=5, sample_s=60)
        samples = rows[:4]
        # Between 60 and 120 s, one 26.6736 s gap and six 5.5544 s
        # gaps allow seven waves. The following window recovers to twelve.
        for n, waves, gap in ((2, 12, 5), (3, 7, 26.6736), (4, 12, 26.6736)):
            samples.append(dict(rows[4], utc=f"2026-12-10T12:0{n-1}:03+00:00",
                                seconds=60*(n-1)+3, window_seconds=60, max_wave_gap_s=gap,
                                accepted=samples[-1]["accepted"] + 4*waves,
                                resets=n, deadlines=n, expected_failures=2+2*n,
                                idle=dict(rows[4]["idle"], rss_bytes=2048000+n*1024),
                                busy=dict(rows[4]["busy"], open_fds=14+n),
                                latency_ms=dict(normal=dict(count=3*waves-2, p50=1, p95=n),
                                                slow=dict(count=waves, p50=51, p95=50+n))))
        report = summarize(samples, 0, progress=True)
        self.assertEqual(report["max_wave_gap_s"], 26.6736)
        window = report["max_wave_gap_window"]
        for key, n, count, gap in (("previous", 2, 48, 5), ("observed", 3, 28, 26.6736),
                                   ("next", 4, 48, 26.6736)):
            row = samples[n+2]
            self.assertEqual(window[key], dict(sample=n, utc=row["utc"], seconds=row["seconds"],
                                               window_seconds=60, max_wave_gap_s=gap, accepted=count,
                                               waves=count//4, normal_p95_ms=n, slow_p95_ms=50+n,
                                               idle=row["idle"], busy=row["busy"]))

    def test_wave_gap_window_boundaries(self):
        rows = fixture()
        self.assertIsNone(summarize(rows[:4], 0, progress=True)["max_wave_gap_window"])
        rows[3].update(seconds=3.001, window_seconds=3.001, max_wave_gap_s=.001)
        first = summarize(rows[:4], 0, progress=True)["max_wave_gap_window"]
        self.assertIsNone(first["previous"])
        self.assertIsNone(first["next"])
        self.assertEqual(first["observed"]["accepted"], 4)
        rows[4].update(seconds=8.001)
        last = summarize(rows, 0)["max_wave_gap_window"]
        self.assertEqual(last["previous"], first["observed"])
        self.assertEqual(last["observed"]["sample"], 2)
        self.assertIsNone(last["next"])  # The drained row is not a sample.

    def test_reported_wave_gap_bounds_the_fault_schedule(self):
        # The second fault wave has to start at or after the 5 s deadline.
        # A 4-decimal gap may be rounded down, but not by a whole tick.
        rows = fixture()
        rows[0]["sample_s"] = 5.00004
        self.assertEqual(summarize(rows, 0)["state"], "complete")
        rows[4]["max_wave_gap_s"] = 4.9999
        with self.assertRaisesRegex(ValueError, "too few waves"):
            summarize(rows[:5], 0, progress=True)

    def test_maximum_gap_can_round_up_at_the_limit(self):
        rows = fixture()
        rows[0].update(duration_s=34, wave_s=7.500015, sample_s=30)
        # A legal 30.000059 s gap rounds above the 30.000060 s limit.
        rows[4].update(seconds=33, window_seconds=30, max_wave_gap_s=30.0001)
        rows[5]["seconds"] = rows[6]["elapsed_seconds"] = 34
        self.assertEqual(summarize(rows, 0)["max_wave_gap_s"], 30.0001)
        rows[4]["max_wave_gap_s"] = 30.0002
        with self.assertRaisesRegex(ValueError, "maximum wave gap"):
            summarize(rows, 0)

    def test_increased_maximum_gap_must_fit_the_window(self):
        # The first gap runs from the end of warm-up to the first start.
        # A later maximum must also leave room for the final fault.
        for index, gap in ((3, 1), (4, 6)):
            rows = fixture()
            rows[index]["max_wave_gap_s"] = gap
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "schedule"):
                summarize(rows, 0)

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

    def test_snapshot_uses_one_live_read_and_preserves_the_committed_prefix(self):
        rows = fixture()
        rows[0]["run_id"] = "trial"
        prefix = encode(rows[:5]).replace(b": ", b":  ")
        tail = encode(rows[5:])
        with TemporaryDirectory() as tmp:
            live, packed, plain = (Path(tmp) / name for name in ("live", "prefix.gz", "copy.jsonl"))
            live.write_bytes(prefix + tail[:10])

            def read_then_append(path):
                data = path.read_bytes()
                with path.open("ab") as log:
                    log.write(tail[10:])
                return data, True

            with patch("soak_report.read_live_log", side_effect=read_then_append) as read:
                result = inspect_log(live, run_id="trial", progress=True, snapshot=packed)
                read.assert_called_once_with(live)
            self.assertTrue(result["partial_line"])
            self.assertEqual(result["state"], "sampling")
            self.assertEqual(result["snapshot"], dict(sha256=hashlib.sha256(prefix).hexdigest(),
                                                      bytes=len(prefix), records=5))
            self.assertEqual(gzip.decompress(packed.read_bytes()), prefix)
            proc = subprocess.run([sys.executable, Path(__file__).with_name("soak_report.py"),
                                   packed, "--progress", "--snapshot", plain], capture_output=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            copied = json.loads(proc.stdout)
            self.assertFalse(copied["partial_line"])
            self.assertEqual(copied["snapshot"], result["snapshot"])
            self.assertEqual(plain.read_bytes(), prefix)
            for previous in (packed, plain):
                self.assertEqual(inspect_log(live, previous=previous, short=True)["state"], "complete")

    def test_snapshot_never_overwrites_or_exports_failed_checks(self):
        with TemporaryDirectory() as tmp:
            log, dest = Path(tmp) / "live", Path(tmp) / "snapshot.gz"
            data = encode(fixture())
            log.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                inspect_log(log, short=True, verify_app=log, snapshot=dest)
            self.assertFalse(dest.exists())
            log.write_bytes(encode(fixture()[:5]) + b'{"event":"drai')
            with self.assertRaises(ValueError):
                inspect_log(log, short=True, snapshot=dest)
            self.assertFalse(dest.exists())
            log.write_bytes(data)
            dest.write_bytes(b"existing evidence")
            with self.assertRaises((OSError, ValueError)):
                inspect_log(log, short=True, snapshot=dest)
            self.assertEqual(dest.read_bytes(), b"existing evidence")

    def test_snapshot_cleanup_and_record_boundaries(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            log, dest = root / "input", root / "out.gz"
            data = encode(fixture()[:5]).replace(b"\n", b"\r\n")
            for damaged in (data + b'{"x":\rjunk\n', data.rstrip(b"\r\n")):
                log.write_bytes(damaged)
                with self.subTest(tail=damaged[-12:]), self.assertRaises(ValueError):
                    inspect_log(log, progress=True, snapshot=dest)
                self.assertFalse(dest.exists())
            log.write_bytes(data)
            for failure in ("fsync", "link"):
                with patch("soak_report.os." + failure, side_effect=OSError("write failed")):
                    with self.subTest(failure=failure), self.assertRaisesRegex(OSError, "write failed"):
                        inspect_log(log, progress=True, snapshot=dest)
                self.assertEqual(list(root.iterdir()), [log])
            inspect_log(log, progress=True, snapshot=dest)
            self.assertEqual(gzip.decompress(dest.read_bytes()), data)

    def test_terminal_error_is_not_a_live_snapshot(self):
        rows = fixture()[:5]
        rows.append(dict(event="error", utc="2026-12-13T12:00:05+00:00", detail="missing EOF"))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "error.jsonl"
            dest = Path(tmp) / "error-copy.jsonl"
            data = encode(rows).rstrip(b"\n")
            path.write_bytes(data)
            proc = subprocess.run([sys.executable, Path(__file__).with_name("soak_report.py"),
                                   path, "--progress", "--hourly", "--snapshot", dest], capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            result = json.loads(proc.stdout)
            self.assertEqual(dest.read_bytes(), data)
            self.assertFalse(result["partial_line"])
            self.assertEqual(result["snapshot"], dict(sha256=hashlib.sha256(data).hexdigest(),
                                                      bytes=len(data), records=len(rows)))
            self.assertEqual(result["state"], "error")
            self.assertEqual(result["error"]["detail"], "missing EOF")
            self.assertEqual(result["samples"], 2)
            self.assertEqual(result["hourly"]["hours"][0]["samples"], 2)
            self.assertIsNone(result["stop"])


if __name__ == "__main__":
    unittest.main()

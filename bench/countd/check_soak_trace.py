"""Check the countd sampler's diagnostic paths with isolated processes."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import platform
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import soak
from check_soak_failures import check_first_request, check_gap
from soak_report import summarize


class SoakTrace(unittest.TestCase):
    def test_finite_service_requires_reply_eof_and_stop(self):
        for reply, output in ((b"", b"STOP 1 0\n"), (bytes(5), b"STOP 1 0\n"),
                              (bytes(4), b"STOP 1 1\n")):
            sock = Mock()
            sock.makefile.return_value = BytesIO(reply)
            proc = Mock(stdout=BytesIO(output), **{"wait.return_value": 0})
            with self.subTest(reply=reply, output=output), self.assertRaises(RuntimeError):
                check_first_request(sock, proc)

    def test_delayed_wave_must_match_reported_gap(self):
        starts = [1, 9.11504, 12.22504]
        for gap in (8.115, 8.2):
            peak = dict(previous=dict(waves=1), observed=dict(sample=2, waves=1, max_wave_gap_s=gap),
                        next=dict(max_wave_gap_s=gap))
            report = dict(max_wave_gap_s=gap, max_wave_gap_window=peak)
            if gap == 8.115:
                check_gap(report, starts)
            else:
                with self.assertRaises(AssertionError):
                    check_gap(report, starts)

    def test_failure_before_accept(self):
        evidence = {}
        with TemporaryDirectory() as work, ThreadPoolExecutor(4) as pool:
            with self.assertRaises(ConnectionRefusedError), patch.object(
                    soak.socket, "create_connection", side_effect=ConnectionRefusedError):
                soak.wave(pool, Mock(**{"poll.return_value": 23}), None, 12, False, False, evidence, {})
        first = evidence["clients"][0]
        self.assertEqual(first["connection"], 13)
        self.assertEqual(first["failed_stage"], "connect")
        self.assertEqual(first["returncode_at_failure"], 23)
        self.assertNotIn("accept_seen_ns", first)
        self.assertNotIn("after_accept_ms", first)

    def test_second_write_before_cleanup(self):
        # The client fails at 3.55s. Reporting after the executor joins must
        # not move the failure timestamp or add a successful second write.
        trace = dict(kind="normal", connection=5, connect_ns=0, accept_seen_ns=100)
        sock = Mock()
        sock.sendall.side_effect = [None, BrokenPipeError(32, "Broken pipe")]
        stamps = [3500000100, 3500000110, 3500000120, 3550000100, 3550000200]
        with patch.object(soak.time, "monotonic_ns", side_effect=stamps), self.assertRaises(BrokenPipeError):
            soak.exchange(sock, trace, Mock(**{"poll.return_value": None}))
        self.assertEqual(trace["failed_stage"], "second_write")
        self.assertEqual(trace["after_accept_ms"]["second_write"], 3550)
        self.assertEqual(trace["failed_ns"], stamps[-1])
        self.assertIsNone(trace["returncode_at_failure"])
        self.assertNotIn("second_sent_ns", trace)
        failure = dict(event="error", detail="client write", utc=trace["failed_utc"], clients=[trace])
        report = summarize([failure], 0, progress=True)
        self.assertEqual(report["error"]["clients"], [trace])
        self.assertFalse(report["completed_48h"])

    def test_live_and_exited_children(self):
        for exited in (True, False):
            script = "raise SystemExit(23)" if exited else "import sys; sys.stdin.read()"
            evidence = {}
            with self.subTest(exited=exited), TemporaryDirectory() as work:
                with self.assertRaises(BrokenPipeError):
                    with soak.child([sys.executable, "-c", script], work, None, None, diagnostics=evidence) as proc:
                        if exited:
                            self.assertEqual(proc.wait(timeout=10), 23)
                        raise BrokenPipeError("probe failed")
                cleanup = evidence["cleanup"]
                self.assertEqual(cleanup["returncode_before"], 23 if exited else None)
                self.assertEqual(cleanup["kill_requested"], not exited)
                self.assertEqual(cleanup["returncode_after"], proc.returncode)
                self.assertLessEqual(cleanup["before_ns"], cleanup["after_ns"])
                if exited:
                    self.assertEqual(proc.returncode, 23)
                else:
                    self.assertNotEqual(proc.returncode, 0)

    def test_peaks_do_not_mix_client_kinds(self):
        peaks = {}
        for kind, i, gap in [("normal", 1, 2), ("slow", 2, 50), ("normal", 3, 1)]:
            soak.record_peaks(peaks, [dict(kind=kind, connection=i, connect_ns=0, accept_seen_ns=5,
                                           first_write_ns=10, first_sent_ns=20, second_write_ns=20 + gap * 10**6)])
        self.assertEqual(peaks["normal"]["between_writes"], dict(ms=2, connection=1))
        self.assertEqual(peaks["slow"]["between_writes"], dict(ms=50, connection=2))

    def test_only_reuse_original_matching_build(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            inputs = {key: "c"*64 for key in ("main.goose", "bit.project", "bit.lock")}
            (root / "countd").write_bytes(b"fixture")
            row = dict(event="build", revision="e"*40, inputs=inputs, utc="2026-12-10T00:00:00+00:00",
                       machine=platform.machine(), platform="Linux-test", native_compiler="gcc",
                       optimization="-O2", app_sha256=soak.sha(root / "countd"), sampler_sha256="a"*64,
                       bit_sha256="b"*64, clients=4, duration_s=172800, sample_s=60, wave_s=5)
            log = root / "samples.jsonl"
            log.write_text(json.dumps(row) + '\n{"event":"sample","accepted":400}\n')
            dest = root / "copy"
            meta = soak.reuse_build(root, dest, row["revision"], inputs)
            self.assertEqual(meta["build_sampler_sha256"], row["sampler_sha256"])
            self.assertNotIn("accepted", meta)
            self.assertNotIn("duration_s", meta)
            self.assertEqual(soak.sha(dest), row["app_sha256"])
            with self.assertRaisesRegex(ValueError, "revision"):
                soak.reuse_build(root, dest, "f"*40, inputs)
            with self.assertRaisesRegex(ValueError, "lock"):
                soak.reuse_build(root, dest, row["revision"], {**inputs, "bit.lock": "d"*64})
            dest.unlink()
            for change in (dict(native_compiler=None), dict(utc="bad"), dict(clients=3),
                           dict(platform="Darwin-24"), dict(extra=float("nan"))):
                invalid = {**row, **change}
                if invalid["native_compiler"] is None:
                    del invalid["native_compiler"]
                log.write_text(json.dumps(invalid) + "\n")
                with self.subTest(change=change), self.assertRaises(ValueError):
                    soak.reuse_build(root, dest, row["revision"], inputs)
                self.assertFalse(dest.exists())
            log.write_text(json.dumps(row) + "\n")
            (root / "countd").write_bytes(b"different")
            with self.assertRaisesRegex(ValueError, "binary"):
                soak.reuse_build(root, dest, row["revision"], inputs)
            self.assertFalse(dest.exists())


if __name__ == "__main__":
    unittest.main()

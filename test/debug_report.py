"""Exercise the internal debug request and format 1 producer. No debugger is needed."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from debug_legacy import check_legacy
from debug_validate import DebugValidationTest, SCHEMA, validate_report

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import toolchain as tc

ENTRY = "tests/area_test.goose"
OPTIONS = ["--json=1", "--test", ENTRY, "--break", ENTRY + ":2", "--watch", "w,h,a"]


class Reports(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SCHEMA.check_schema(SCHEMA.schema)
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.exe = Path(tmp.name) / ("report" + tc.EXE_SUFFIX)
        cc = tc.test_cc("native")
        flags = ["/utf-8"] if cc.style == "msvc" else []
        ok, log = cc.compile(HERE / "debug_report.cpp", cls.exe, cpp=True, extra=flags)
        if not ok:
            raise AssertionError(log)

    def invoke(self, case, options=OPTIONS, size=0, **kw):
        args = [self.exe, case, str(size)]
        data = json.dumps(options, ensure_ascii=False).encode()
        return subprocess.run(args, input=data, stderr=subprocess.PIPE, timeout=10, **kw)

    def report(self, case, code, options=OPTIONS, size=0):
        r = self.invoke(case, options, size, stdout=subprocess.PIPE)
        self.assertEqual(r.returncode, code, r)
        self.assertFalse(r.stderr, r)
        return validate_report(r.stdout, r.returncode)

    def test_request(self):
        r = self.report("observed", 0)
        self.assertEqual((r["timeout_ms"], r["requested"]["next"]), (10000, 0))
        self.assertEqual(r["build"]["flags"], ["-g", "-O0"])
        self.assertEqual(len(r["stops"]), 1)
        tests = "tests/中文 入口_test.goose"
        path = "@calc/计算 库/area:demo.goose"
        names = [f"item_{i}" for i in range(16)]
        options = ["--test", tests, "--break", path + ":12", "--watch", ",".join(names),
                   "--json=1", "--project", "中文 工程/bit.project", "--locked", "--offline",
                   "--next", "1", "--timeout-ms", "2147483647"]
        r = self.report("observed", 0, options)
        self.assertEqual((r["test"], r["timeout_ms"]), (tests, 2147483647))
        self.assertEqual(r["requested"], dict(path=path, line=12, watch=names, next=1))
        self.assertEqual(len(r["stops"][1]["variables"]), 16)
        self.assertNotIn("bit.project", json.dumps(r))
        options = [*OPTIONS[:4], ENTRY + ":2147483647", "--watch", "w", "--timeout-ms", "1"]
        r = self.report("observed", 0, options)
        self.assertEqual(r["requested"], dict(path=ENTRY, line=2147483647, watch=["w"], next=0))

    def test_scalar_states(self):
        r = self.report("scalars", 0, OPTIONS[:-1] + ["w,h,a,b,c,d,e", "--next", "1"])
        self.assertEqual(r["adapter"], "gdb-mi2")
        self.assertEqual(r["changes"], [{"binding": "v1", "kind": "changed", "from": 1, "to": 2}])
        for i, stop in enumerate(r["stops"]):
            v = stop["variables"]
            self.assertEqual([x["value"] for x in v[:3]],
                             [("false", "true")[i], str(2**64 - 1), str(-2**63)])
            self.assertEqual([x["state"] for x in v[3:]],
                             ["redacted", "out_of_scope", "optimized_out", "unknown"])
            self.assertFalse(any("value" in x for x in v[3:]))

    def test_rejections(self):
        for options in [OPTIONS[1:], ["--json=2", *OPTIONS[1:]], [*OPTIONS, "--json=4"]]:
            r = self.invoke("observed", options, stdout=subprocess.PIPE)
            self.assertEqual((r.returncode, r.stdout), (2, b""))
            self.assertTrue(r.stderr)
        bad = [OPTIONS[:i] + OPTIONS[i+2:] for i in (1, 3, 5)]
        bad += [OPTIONS + flags for flags in (["--test", ENTRY], ["--watch", "a"], ["--break", "x:2"],
                ["--next", "2"], ["--next", "00"], ["--next", "0", "--next", "1"], ["--timeout-ms", "0"],
                ["--timeout-ms", "-1"], ["--timeout-ms", "2147483648"], ["--timeout-ms", " 1"],
                ["--timeout-ms", "3", "--timeout-ms", "3"], ["--project"], ["--locked", "--locked"],
                ["--offline", "--offline"], ["--jit"], ["--json=1"], ["--evaluate", "a"])]
        for index, invalid in (
            (2, ["main.goose", "tests/nested/a_test.goose", "/tests/a_test.goose", "tests/../x_test.goose"]),
            (4, ["x", ":3", "a:0", "a:1.0", "a:+2", "a:2147483648", "/src/a:2", "C:/a:2", "../a:2",
                 "dir/../a:1", "a//b:1", "@/a:3", "@calc:2", "@a-b/x:2", "a\\b:3"]),
            (6, ["", "if", "w,w", "a,,b", "a,", "a.h", "*w", "&w", "a()", "a + b", "a[0]", "1w",
                 ",".join(f"x{i}" for i in range(17))]),
        ):
            bad.extend(OPTIONS[:index] + [value] + OPTIONS[index+1:] for value in invalid)
        for options in bad:
            with self.subTest(options=options):
                self.assertEqual(self.report("observed", 2, options)["outcome"], "invalid_request")
        self.assertEqual(self.report("bad-path", 2)["outcome"], "unsupported_source_path")

    def test_outcomes(self):
        for case, code, outcome, observation, state, cleanup in [
            ("observed", 0, "observed", "complete", "exited", "confirmed"),
            ("exit124", 0, "observed", "complete", "exited", "confirmed"),
            ("not_hit", 1, "not_hit", "none", "exited", "confirmed"),
            ("build_failed", 1, "build_failed", "none", "not_started", "confirmed"),
            ("launch_failed", 1, "launch_failed", "none", "not_started", "confirmed"),
            ("unsupported_backend", 2, "unsupported_backend", "none", "not_started", "not_needed"),
            ("unsupported_dirty", 1, "unsupported_backend", "none", "not_started", "unconfirmed"),
            ("breakpoint_unresolved", 1, "breakpoint_unresolved", "none", "terminated", "confirmed"),
            ("interrupted", 1, "interrupted", "partial", "exited", "confirmed"),
            ("signal", 1, "interrupted", "partial", "signaled", "confirmed"),
            ("timeout", 1, "timeout", "complete", "terminated", "confirmed"),
            ("cancelled", 1, "cancelled", "none", "not_started", "not_needed"),
            ("terminated_only", 1, "protocol_error", "complete", "unknown", "unconfirmed"),
            ("dirty", 1, "observed", "complete", "exited", "unconfirmed"),
            ("stale_source", 1, "stale_source", "none", "exited", "confirmed"),
        ]:
            with self.subTest(case=case):
                r = self.report(case, code, OPTIONS + ["--next", "1"])
                self.assertEqual((r["outcome"], r["observation"], r["program"]["state"], r["cleanup"]),
                                 (outcome, observation, state, cleanup))
                if state == "exited":
                    self.assertEqual(r["program"]["exit_code"], 124 if case in ("not_hit", "exit124")
                                     else 0 if case == "interrupted" else 1)
                if case == "observed":
                    self.assertEqual(r["changes"], [{"binding": "v3", "kind": "first_readable", "from": 1, "to": 2}])
                    self.assertEqual(r["stops"][1]["variables"][-1]["value"], "48")
                if case == "signal":
                    self.assertEqual(r["program"]["signal"], 11)

    def test_budget(self):
        flags = OPTIONS + ["--next", "1"]
        deep = self.report("deep", 0, flags)
        self.assertEqual([len(s["frames"]) for s in deep["stops"]], [8, 8])
        self.assertEqual(deep["omitted"], dict(frames=4, variables=0, changes=1))
        self.assertFalse(deep.get("changes"))
        base = self.invoke("pad", flags, stdout=subprocess.PIPE)
        pad = 16384 - len(base.stdout)
        exact = self.invoke("pad", flags, pad, stdout=subprocess.PIPE)
        self.assertEqual(len(exact.stdout), 16384)
        self.assertFalse(validate_report(exact.stdout, exact.returncode)["truncated"])
        clipped = self.report("pad", 0, flags, pad + 1)
        self.assertEqual(clipped["omitted"], dict(frames=0, variables=0, changes=1))
        small = self.report("pad", 0, flags, pad + 128)
        self.assertGreater(small["omitted"]["variables"], 0)
        self.assertFalse(small.get("changes"))
        direct = self.invoke("direct-pad", flags, 16384, stdout=subprocess.PIPE)
        self.assertEqual((direct.returncode, direct.stdout), (1, b""))
        minimal = self.report("pad", 1, flags, 16384)
        self.assertEqual((minimal["outcome"], minimal["stops"]), ("report_limit", []))
        self.assertEqual(minimal["omitted"], dict(frames=2, variables=6, changes=1))
        self.assertEqual(minimal["program"], dict(state="exited", exit_code=1))
        self.assertEqual(minimal["cleanup"], "confirmed")

    def test_invalid_evidence(self):
        self.report("cross", 0, OPTIONS + ["--next", "1"])
        for mode in ("reuse", "false-value", "wrong-line", "same-line", "wrong-stop", "lost-binding", "stolen-thread", "bad-range",
                     "wrong-state", "wrong-name", "wrong-count", "unknown-exit", "bad-text",
                     "ambiguous", "wrong-caller", "host-path", "direct",
                     "policy-change", "skipped-init", "recursive-change"):
            with self.subTest(mode=mode):
                r = self.invoke(mode, OPTIONS + ["--next", "1"], stdout=subprocess.PIPE)
                self.assertEqual((r.returncode, r.stdout), (1, b""), r)
        with (HERE / "debug_report.cpp").open("rb") as stream:
            r = self.invoke("observed", stdout=stream)
            self.assertEqual(r.returncode, 1, r)
        if os.name != "nt":
            reader, writer = os.pipe()
            os.close(reader)
            with os.fdopen(writer, "wb") as pipe:
                r = self.invoke("observed", stdout=pipe)
                self.assertEqual(r.returncode, 1, r)

    def test_legacy(self):
        with TemporaryDirectory() as root:
            check_legacy(BIT, Path(root).resolve())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path)
    args, rest = parser.parse_known_args()
    BIT = args.exe.resolve() if args.exe else tc.find_goose().with_name("bit" + tc.EXE_SUFFIX)
    unittest.main(argv=[sys.argv[0], *rest])

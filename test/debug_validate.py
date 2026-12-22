"""Independent wire checks for the internal Sunbit native debug report."""
import json
from pathlib import Path
import re
import unittest

from jsonschema import Draft202012Validator, ValidationError

ROOT = Path(__file__).resolve().parents[1]
DESIGN = ROOT / "docs/design"
SCHEMA = Draft202012Validator(json.loads((DESIGN / "sunbit-debug-v1.schema.json").read_bytes()))
LEXER = (ROOT / "src/lexer.h").read_text(encoding="utf-8")
KEYWORD_TABLE = LEXER.split("#define TOKENS_KEYWORDS", 1)[1].split("\n\n", 1)[0]
KEYWORDS = set(re.findall(r'F\(T_\w+,\s*"([^"]+)"\)', KEYWORD_TABLE))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate key")
    return obj


def reject_number(_):
    raise ValueError("only integer JSON numbers are allowed")


def bindings(stop, watch):
    result = {}
    variables = stop["variables"]
    require([v["name"] for v in variables] == watch[:len(variables)], "watch order")
    for v in variables:
        if "binding" in v:
            require(v["binding"] not in result, "reused binding")
            result[v["binding"]] = v
        if v["state"] == "known" and v["type"] != "bool":
            number = int(v["value"])
            signed = v["type"][0] == "i"
            limit = 1 << (int(v["type"][1:]) - signed)
            require(str(number) == v["value"] and (-limit if signed else 0) <= number < limit,
                    "noncanonical or out-of-range integer")
    return result


def metadata(report):
    program = report["program"]
    require(-(2**31) <= program.get("exit_code", 0) < 2**31 and program.get("signal", 0) < 2**31,
            "program status out of range")
    require(report["elapsed_ms"] < 2**63, "elapsed_ms out of range")
    require(KEYWORDS.isdisjoint(report.get("requested", {}).get("watch", [])), "reserved watch name")
    locations = [report.get("requested"), report.get("resolved"), report.get("interruption", {}).get("actual")]
    for stop in report["stops"]:
        locations.extend(stop["frames"])
    # Schema checks relative components. A dependency also has its own path root.
    for loc in locations:
        if loc and loc["path"].startswith("@"):
            alias, path = loc["path"][1:].split("/", 1)
            require(alias not in KEYWORDS and not re.match("[a-zA-Z]:", path), "invalid dependency path")
    if report["stops"] or report["outcome"] == "not_hit":
        require(all(report["requested"][k] == report["resolved"][k] for k in ("path", "line")),
                "breakpoint resolved elsewhere")


def observations(report, omitted):
    stops = report["stops"]
    watch = report.get("requested", {}).get("watch", [])
    if omitted:
        require(omitted["frames"] < 2**63 and omitted["variables"] <= 32 and omitted["changes"] <= 16,
                "invalid omission counts")
    if report["outcome"] == "report_limit":
        frames, variables, changes = (omitted[k] for k in ("frames", "variables", "changes"))
        require(bool(frames) == bool(variables) and variables <= frames * 16, "inconsistent omitted stops")
        if changes:
            require(frames % 2 == 0, "different omitted caller depths")
        if changes or variables > 16:
            require(frames >= 2 and variables % 2 == 0 and variables >= changes * 2,
                    "inconsistent omitted pair")
        return  # Even the request may have been withdrawn.
    missing = sum(len(watch) - len(stop["variables"]) for stop in stops)
    require(missing == omitted.get("variables", 0), "omitted.variables")
    require(not omitted or (stops and any(omitted.values())), "empty truncation")
    changes = report.get("changes", [])
    require(len(changes) + omitted.get("changes", 0) <= (len(watch) if len(stops) == 2 else 0),
            "omitted.changes")
    if not stops:
        return

    if missing:
        require(all(len(s["frames"]) == 1 for s in stops), "deeper frames must be omitted first")
    if omitted.get("changes"):
        require(not changes and (omitted["frames"] or all(len(s["frames"]) == 1 for s in stops)),
                "changes dropped before trimming callers")
    first = stops[0]
    for key in ("path", "line"):
        require(report["resolved"][key] == first["frames"][0][key], "breakpoint mismatch")
    before = bindings(first, watch)
    if len(stops) == 1:
        return
    second = stops[1]
    require(first["thread"] == second["thread"], "unexpected step thread")
    require(any(first["frames"][0][k] != second["frames"][0][k] for k in ("path", "line")),
            "step did not leave the line")
    after = bindings(second, watch)
    shared = before.keys() & after.keys()
    require(0 <= len(second["variables"]) - len(first["variables"]) <= 1, "uneven variable trimming")
    if shared or changes or omitted.get("changes"):
        require(all(first["frames"][0][k] == second["frames"][0][k] for k in ("path", "function")),
                "binding across functions")
    if changes or omitted.get("changes"):
        require((len(first["frames"]) + len(second["frames"]) + omitted.get("frames", 0)) % 2 == 0,
                "different original caller depths")
    if changes:
        require(not omitted, "changes retained in a truncated report")
        frames = first["frames"]
        require(len({(f["path"], f["function"]) for f in frames}) == len(frames), "recursive stack")
    if changes or omitted.get("changes"):
        a, b = first["frames"], second["frames"]
        require(abs(len(a) - len(b)) <= min(omitted.get("frames", 0), 1), "different stack depth")
        require(all(x == y for x, y in zip(a[1:], b[1:])), "change across callers")
    for key in shared:
        old, new = before[key], after[key]
        require(old["name"] == new["name"], "binding renamed")
        if "type" in old and "type" in new:
            require(old["type"] == new["type"], "binding type changed")
    for change in changes:
        key = change["binding"]
        require(key in before and key in after, "dangling change")
        old, new = before[key], after[key]
        require(new["state"] == "known", "unreadable change")
        require(old.get("type") == new["type"], "change without matching types")
        if change["kind"] == "first_readable":
            require(old.get("reason") == "declaration_line" and
                    second["frames"][0]["line"] == first["frames"][0]["line"] + 1, "unproven initialization")
        else:
            require(old["state"] == "known" and old["value"] != new["value"], "unproven difference")


def validate_report(raw: bytes, code: int) -> dict:
    """Validate the entire stdout and tool exit status together, raising ValueError on failure."""
    require(isinstance(raw, bytes) and len(raw) <= 16384 and raw.endswith(b"\n"), "size or missing LF")
    try:
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=unique,
                            parse_float=reject_number, parse_constant=reject_number)
        # Escaped unpaired surrogates survive UTF-8 decoding and Python's JSON parser.
        json.dumps(report, ensure_ascii=False).encode("utf-8")
        SCHEMA.validate(report)
    except (ValidationError, RecursionError) as exc:
        raise ValueError("invalid debug document") from exc

    metadata(report)
    observations(report, report.get("omitted", {}))
    outcome = report["outcome"]
    if report["cleanup"] == "unconfirmed":
        expected = 1
    elif outcome in ("invalid_request", "unsupported_backend", "unsupported_source_path"):
        expected = 2
    else:
        expected = 0 if outcome == "observed" else 1
    require(type(code) is int and code == expected, "tool exit mismatch")
    return report


class DebugValidationTest(unittest.TestCase):
    def setUp(self):
        doc = (DESIGN / "sunbit-ai-debugging.md").read_text(encoding="utf-8")
        self.raw = doc.split("```json\n", 1)[1].split("```", 1)[0].encode()
        self.example = json.loads(self.raw)

    def test_envelope(self):
        self.assertEqual(validate_report(self.raw, 0), self.example)
        encoded = self.raw.replace(b"area_test.goose", "中文 测试_test.goose".encode())
        exact = encoded[:-1].ljust(16383) + b"\n"
        validate_report(exact, 0)
        for wire in (b"", self.raw[:-1], self.raw + self.raw, self.raw + b"warning\n",
                     b" " + exact, b"\xff\n", b"[" * 2000 + b"]" * 2000 + b"\n",
                     self.raw.replace(b'"area"', b'"\\ud800"'), self.raw.replace(b'820', b'820.0'),
                     self.raw.replace(b'820', b'NaN'), self.raw.replace(b'"line": 2', b'"line": 3, "line": 2')):
            with self.assertRaises(ValueError):
                validate_report(wire, 0)
        with self.assertRaises(ValueError):
            validate_report(self.raw, 1)
        self.example["cleanup"] = "unconfirmed"
        wire = json.dumps(self.example).encode() + b"\n"
        validate_report(wire, 1)
        with self.assertRaises(ValueError):
            validate_report(wire, 0)

    def test_contradictions(self):
        for mutate in (
            lambda r: r["resolved"].update(line=3),
            lambda r: r["stops"][0]["frames"][0].update(path="other.goose"),
            lambda r: r["stops"][1].update(thread="t2"),
            lambda r: r["stops"][1]["frames"][0].update(line=2),
            lambda r: r["stops"][1]["frames"][1].update(path="@calc/C:/src.goose"),
            lambda r: r["stops"][1]["frames"][1].update(path="@if/src.goose"),
            lambda r: r["stops"][1]["frames"][1].update(path="src/./main.goose"),
            lambda r: r["stops"][1]["frames"][1].update(function="main\n"),
            lambda r: r["stops"][1]["frames"][1].update(function="other"),
            lambda r: r["stops"][0]["variables"][2].update(reason="ambiguous_binding"),
            lambda r: r["stops"][0]["variables"][2].update(state="redacted", reason="policy"),
            lambda r: r["stops"][1]["frames"][0].update(line=4),
            lambda r: [s["frames"].append(dict(s["frames"][0], line=7)) for s in r["stops"]],
            lambda r: r["stops"][0]["frames"][1].update(function="/tmp/main"),
            lambda r: r["program"].update(exit_code=2**31),
            lambda r: r["program"].update(exit_code=-(2**31)-1),
            lambda r: r.update(elapsed_ms=2**63),
            lambda r: r["stops"][1]["variables"].reverse(),
            lambda r: r["stops"][0]["variables"][2].update(value="7"),
            lambda r: r["stops"][1]["variables"][1].update(binding="v1"),
            lambda r: r["changes"][0].update(binding="lost"),
            lambda r: r["changes"][0].update(binding="v1", kind="changed"),
            lambda r: r["changes"][0].update(kind="changed"),
            lambda r: r["stops"][0]["variables"].pop(),
            lambda r: r.update(truncated=True, omitted=dict(frames=0, variables=1, changes=0)),
            lambda r: r["stops"][1]["frames"][0].update(function="other"),
            lambda r: r["program"].update(signal=9),
            lambda r: r["stops"][0]["frames"].extend(r["stops"][0]["frames"] * 4),
        ):
            report = json.loads(self.raw)
            mutate(report)
            with self.subTest(report=report), self.assertRaises(ValueError):
                validate_report(json.dumps(report).encode() + b"\n", 0)

    def test_identity_and_omissions(self):
        report = self.example
        def rejected():
            with self.assertRaises(ValueError):
                validate_report(json.dumps(report).encode() + b"\n", 0)
        report.update(truncated=True, omitted=dict(frames=1, variables=0, changes=0))
        rejected()
        report.pop("changes")
        frame = report["stops"][1]["frames"][0]
        frame["function"] = "other"
        rejected()
        frame["function"] = "area"
        report["stops"][0]["variables"].clear()
        report.update(omitted=dict(frames=0, variables=3, changes=1))
        rejected()
        for stop in report["stops"]:
            stop["frames"].pop()
        report["omitted"]["frames"] = 2
        rejected()  # Only one side lost all variables.
        report["stops"][1]["variables"].pop()
        report["stops"][1]["variables"].pop()
        report["omitted"]["variables"] = 5
        validate_report(json.dumps(report).encode() + b"\n", 0)

    def test_no_stops(self):
        report = self.example
        report.pop("changes")
        report.update(outcome="not_hit", observation="none", stops=[])
        validate_report(json.dumps(report).encode() + b"\n", 1)
        report["resolved"]["line"] += 1
        with self.assertRaises(ValueError):
            validate_report(json.dumps(report).encode() + b"\n", 1)
        report["resolved"]["line"] -= 1
        report["requested"]["watch"] = ["if"]
        with self.assertRaises(ValueError):
            validate_report(json.dumps(report).encode() + b"\n", 1)
        for key in ("requested", "resolved", "test", "timeout_ms", "build", "adapter"):
            del report[key]
        report.update(outcome="report_limit", truncated=True, omitted=dict(frames=0, variables=0, changes=0))
        validate_report(json.dumps(report).encode() + b"\n", 1)
        for frames, variables, changes in [(2, 33, 0), (2, 32, 17), (0, 0, 1), (1, 2, 1), (2, 1, 1)]:
            report["omitted"] = dict(frames=frames, variables=variables, changes=changes)
            with self.assertRaises(ValueError):
                validate_report(json.dumps(report).encode() + b"\n", 1)

    def test_change(self):
        report = self.example
        report["stops"][1]["variables"][0]["value"] = "8"
        report["changes"].append({"binding": "v1", "kind": "changed", "from": 1, "to": 2})
        validate_report(json.dumps(report).encode() + b"\n", 0)
        report["stops"][1]["variables"][0]["type"] = "u64"
        with self.assertRaises(ValueError):
            validate_report(json.dumps(report).encode() + b"\n", 0)

    def test_scalars_and_truncation(self):
        report = self.example
        report.pop("changes")
        report["stops"][0]["variables"].pop()
        for stop in report["stops"]:
            stop["frames"].pop()
        report.update(truncated=True, omitted=dict(frames=2, variables=1, changes=1))
        v = report["stops"][1]["variables"][2]
        for kind, lo, hi in (("i8", -128, 127), ("u64", 0, 2**64 - 1)):
            for number in (lo, hi):
                v.update(type=kind, value=str(number))
                validate_report(json.dumps(report).encode() + b"\n", 0)
            for bad in (str(lo - 1), str(hi + 1), "-0", "01", "0\n"):
                v["value"] = bad
                with self.assertRaises(ValueError):
                    validate_report(json.dumps(report).encode() + b"\n", 0)


if __name__ == "__main__":
    unittest.main()

"""Replay typed stops against the declarations of an actual private build."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from debug_artifacts import ENTRY, WINDOWS, command, finish, require, session, setup

from debug_validate import validate_report

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import toolchain as tc

AREA = """fn area(w: i64, h: i64) -> i64 {
    let a = w * (h + 1);
    return a;
}
fn main() {
    let answer = area(6, 7);
    assert(answer == 42);
}
"""


SHADOW = """fn triple(w: i64) {
    let a = w + 1;
    if w > 0 { let a = w + 6; print(a); } else { let a = w + 3; print(a); }
    print(a);
}
fn main() { triple(7); }
"""
BINDINGS = """fn sample(w: i64, low: i64, high: u64, flag: bool, text: string) {
    let folded = 6 * 7;
    let multi = w +
        3;
    var value = w;
    value += 1;
    print(value);
    for i in 0..3 {
        let repeated = w + i;
        print(repeated);
    }
    let split = 6 *
        7;
    print(folded, multi, low, high, flag, text, split);
}
fn main() { sample(7, -1, 0, true, "private"); }
"""


def build(bit, app, env, source, line):
    (app / ENTRY).write_text(source, encoding="utf-8")
    with session(command(bit, f"{ENTRY}:{line}"), app, env) as proc:
        msg = json.loads(proc.stdout.readline())
        require(msg.get("stage") == "ready", msg)
        directory = Path(msg["directory"])
        result = json.loads((directory / "manifest.json").read_bytes())
        legacy = json.loads((directory / "obj/test.debug.json").read_bytes())
        finish(proc, directory)
    require(result.get("declarations"), "private build lacks declaration evidence")
    require(legacy["version"] == 1 and "declarations" not in legacy, legacy.keys())
    old = {f["c"]: f for f in legacy["functions"]}
    for fn in result["declarations"]:
        require(old[fn["c"]]["name"] == fn["name"] and fn["file"] == ENTRY, fn)
        slots = {v["c"]: v["name"] for v in old[fn["c"]]["locals"]}
        for v in fn["locals"]:
            if v["c"]:
                require(slots.get(v["c"]) == v["name"], v)
    return dict(id=result["id"], declarations=result["declarations"], test=ENTRY)


def function(data, name):
    fn, = [fn for fn in data["declarations"] if fn["name"] == name]
    return fn


def pause(data, fn, line, raw, seq=1):
    names = {}
    for v in fn["locals"]:
        names.setdefault(v["name"], v)
    locals_ = [dict(c=names[k]["c"], type=names[k]["type"], kind="scalar", value=text)
               for k, text in raw.items()]
    locals_.append(dict(c="gs_temp", type="i64", kind="scalar", value="987654321"))
    return dict(build=data["id"], run="run1", thread="t1", invocation="call1", sequence=seq,
                c=fn["c"], top=True, complete=True, frames=[dict(function=fn["name"], path=fn["file"], line=line)],
                locals=locals_)


def replay(probe, data, watch, *pauses, wire=True, code=0):
    request = dict(data, pauses=pauses, watch=watch.split(","), wire=wire)
    r = subprocess.run([probe], input=json.dumps(request).encode() + b"\n", capture_output=True, timeout=15)
    require(r.returncode == code and not r.stderr, r)
    for sentinel in (b"987654321", b"0x", b"SECRET", b"gs_temp", b"4294969764", b"private"):
        require(sentinel not in r.stdout, r.stdout[:700])
    return validate_report(r.stdout, code) if wire else json.loads(r.stdout)


def variables(report, index=0):
    return {v["name"]: v.get("value", v.get("reason")) for v in report["stops"][index]["variables"]}


def area_checks(probe, data):
    fn = function(data, "area")
    local, = [d for d in fn["locals"] if d["name"] == "a"]
    require(local["line"] == local["init_line"] == 2 and local["col"] == 5
            and local["init_col"] > local["col"] and local["end"] == 4, local)
    before = pause(data, fn, 2, dict(w="6", h="7", a="4294969764"))
    after = pause(data, fn, 3, dict(w="6", h="7", a="48"), 2)
    for p in (before, after):
        p["frames"].append(dict(function="main", path=ENTRY, line=6))
    r = replay(probe, data, "w,h,a", before, after)
    require(variables(r) == dict(w="6", h="7", a="declaration_line"), r)
    require(variables(r, 1) == dict(w="6", h="7", a="48"), r)
    key = r["stops"][0]["variables"][2]["binding"]
    require(r["changes"] == [{"binding": key, "kind": "first_readable", "from": 1, "to": 2}], r)
    require(variables(replay(probe, data, "a", after)) == {"a": "48"}, "read after initialization")
    stale = replay(probe, data, "a", before, dict(after, build="older"), code=1)
    require(stale["outcome"] == "stale_source" and not stale["stops"] and not stale.get("changes"), stale)
    long_caller = dict(before["frames"][1], function="x" * 8500)
    clipped = replay(probe, data, "a", *[dict(p, frames=[p["frames"][0], long_caller])
                                        for p in (before, after)])
    require(not clipped.get("changes") and clipped["omitted"] == dict(frames=1, changes=1, variables=0), clipped)
    for change in (dict(complete=False), dict(thread="t2"), dict(run="other"), dict(invocation="call2"),
                   dict(invocation=""), dict(sequence=1), dict(sequence=3),
                   dict(frames=[after["frames"][0], dict(after["frames"][1], line=8)])):
        result = replay(probe, data, "a", before, dict(after, **change), wire=False)
        require(not result.get("changes") and variables(result, 1)["a"] == "48", result)
    caller = before["frames"][1]
    for callers in ([before["frames"][0]], [caller, dict(caller, line=7)],
                    [dict(caller, function=f"outer{i}") for i in range(8)]):
        result = replay(probe, data, "a", *[dict(p, frames=[p["frames"][0], *callers])
                                            for p in (before, after)])
        require(not result.get("changes") and variables(result, 1) == {"a": "48"}, result)
    for incomplete in (dict(after, top=False), dict(after, build="older"), dict(after, c="different"), dict(after, frames=[
            dict(after["frames"][0], path="other.goose")])):
        result = replay(probe, data, "a", incomplete, wire=False)
        require(variables(result)["a"] == "missing_mapping", result)
    for evidence in (dict(data, declarations=[]), dict(data, declarations=[fn, fn])):
        result = replay(probe, evidence, "a", after)
        require(variables(result)["a"] == "missing_mapping", result)
    for field, expected in (("end", "missing_mapping"), ("init_col", "unproven_init")):
        previous, local[field] = local[field], 0
        result = replay(probe, data, "a", after)
        require(variables(result)["a"] == expected, result)
        local[field] = previous
    for kind, text, expected in (("optimized_out", "SECRET", "optimized_out"),
                                  ("redacted", "SECRET", "policy"), ("scalar", "0x123", "unavailable"),
                                  ("scalar", "1+2", "unavailable"), ("unavailable", "SECRET", "unavailable")):
        value = dict(after["locals"][2], kind=kind, value=text)
        result = replay(probe, data, "a", dict(after, locals=[value]))
        require(variables(result) == dict(a=expected), result)
    for slots in ([], [after["locals"][2]] * 2, [dict(after["locals"][2], type="u64")],
                  [dict(after["locals"][2], type="u64", kind="optimized_out")]):
        r = replay(probe, data, "a", dict(after, locals=slots))
        require(variables(r) == dict(a="unavailable"), r)


def shadow_checks(probe, data):
    fn = function(data, "triple")
    candidates = [d for d in fn["locals"] if d["name"] == "a"]
    require(len(candidates) == 3 and len({d["ordinal"] for d in candidates}) == 3, candidates)
    before = pause(data, fn, 3, {})
    after = pause(data, fn, 4, {}, 2)
    for p in (before, after):
        p["locals"] += [dict(c=d["c"], type=d["type"], kind="scalar", value="8" if d["line"] == 2 else "13")
                        for d in candidates]
    r = replay(probe, data, "a", before, after)
    require(variables(r)["a"] == "ambiguous_binding" and variables(r, 1)["a"] == "8"
            and "binding" not in r["stops"][0]["variables"][0] and not r.get("changes"), r)


def scalar_checks(probe, data):
    fn = function(data, "sample")
    values = dict(low="-9223372036854775808", high="18446744073709551615", flag="true", text="SECRET",
                  folded="41", multi="0", repeated="3", value="7")
    a = pause(data, fn, 6, values)
    b = pause(data, fn, 7, dict(values, value="8"), 2)
    watch = "low,high,flag,text,folded,multi,repeated,value,missing"
    r = replay(probe, data, watch, a, b)
    require(variables(r) == dict(low=values["low"], high=values["high"], flag="true", text="unsupported_type",
                                 folded="optimized_out", multi="unproven_init", repeated="out_of_scope",
                                 value="7", missing="missing_mapping"), r)
    require(variables(r, 1)["value"] == "8" and len(r["changes"]) == 1
            and r["changes"][0]["kind"] == "changed", r)
    for low, high in (("-9223372036854775809", "18446744073709551616"), ("+2", "-1"), ("-0", "01")):
        p = pause(data, fn, 7, dict(low=low, high=high, flag="2"))
        result = replay(probe, data, "low,high,flag", p)
        require(set(variables(result).values()) == {"unavailable"}, result)
    for name, line in (("multi", 4), ("repeated", 10), ("split", 13)):
        p = pause(data, fn, line, values)
        result = replay(probe, data, name, p)
        require(variables(result)[name] == "unproven_init", result)
    result = replay(probe, data, "split", pause(data, fn, 14, {}))
    require(variables(result)["split"] == "optimized_out", result)


def check(bit, work):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
    env.update(SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="")
    if WINDOWS:
        env["GOOSE_CC"] = "msvc"
        # Force cold discovery even in a developer prompt. Leaving its
        # activation markers after hiding cl can make vcvars skip setup.
        env = {k: v for k, v in env.items() if not k.startswith(("VSCMD_", "__VSCMD_"))}
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep)
                                      if p and not (Path(p.strip('"')) / "cl.exe").is_file())
    app, _, _ = setup(bit, work, env)
    if WINDOWS:
        cache = work / "cache/toolchain"
        require(not list(cache.glob("vcvars64-*.env")), "expected an empty MSVC cache")
    area = build(bit, app, env, AREA, 2)
    if WINDOWS:
        require(len(list(cache.glob("vcvars64-*.env"))) == 1, "missing MSVC discovery snapshot")
    probe = work / ("values" + tc.EXE_SUFFIX)
    cc = tc.test_cc("native")
    flags = ["/utf-8"] if cc.style == "msvc" else []
    ok, log = cc.compile(HERE / "debug_values.cpp", probe, cpp=True, extra=flags)
    require(ok, log)
    area_checks(probe, area)
    shadow_checks(probe, build(bit, app, env, SHADOW, 3))
    scalar_checks(probe, build(bit, app, env, BINDINGS, 6))
    print("Sunbit debug source value and invocation checks passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    with TemporaryDirectory() as temp:
        check(parser.parse_args().exe.resolve(), Path(temp).resolve())

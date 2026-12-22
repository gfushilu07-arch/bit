"""Compare three native build modes of one compiler on the SUNB-124 edit sequence."""
import argparse
from datetime import datetime
from itertools import permutations
import os
from pathlib import Path
import platform
import re
from statistics import median
import tempfile

if __package__:
    from . import host, measure, runner, workloads
else:
    import host, measure, runner, workloads

require = measure.require
MODES = ("default", "O0", "dev-fast")
ORDERS = tuple(permutations(MODES))
CACHE = "private tool cache per app and mode; cold once; OS cache retained"
MIN_ROUNDS = 20
MIN_GAIN = 15


def schedule(rounds):
    # Each block of six covers all possible orders. Never run competing
    # builds on the same machine while collecting a triple.
    for app, case, pair in workloads.edits(rounds):
        for mode in ORDERS[pair % len(ORDERS)]:
            yield (app, case, pair, "local", "build-" + mode), 0
            if case != "error":
                for launch in (1, 2):
                    yield (app, case, pair, "local", "start-" + mode), launch


def validate(data):
    try:
        _validate(data)
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError) as error:
        raise ValueError(f"malformed record: {error}") from error


def check_optimization(calls, op):
    for call in calls:
        expected = "-O0" if op == "build-dev-fast" and call["phase"] == "compile_link" else "-O2"
        require(call.get("opt") == (None if call["phase"] == "probe" else expected),
                f"unexpected host invocation: {op}")


def _validate(data):
    measure.validate_environment(data)
    system, arch = {"macos-arm64": ("macOS", "arm64"), "linux-x64": ("Linux", "x86_64")}[data["target"]]
    require(data["os"].startswith(system + "-") and arch in data["os"].split("-"),
            "target disagrees with recorded host")
    require(data["format"] == "native-profiles-1" and data["cache"] == CACHE, "invalid experiment")
    require(measure.digest(data["bit_sha256"]) and re.fullmatch(
        r"(?:bit lang|Sunbit) (\S+) \(Goose baseline [a-f0-9]{40}, build \1, runtime [a-f0-9]{12}\)", data["version"]),
        "invalid bit identity")
    rounds = data["rounds"]
    rows = data["rows"]
    previous = None
    seen, errors, artifacts = {}, {}, {}
    for n, (spec, launch) in enumerate(schedule(rounds)):
        app, case, pair, _, op = spec
        row = rows[n]
        require(type(row["launch"]) is int and row["launch"] == launch, f"launch order: {spec}")
        files, expected = workloads.edit(data["inputs"][app], app, case, pair)
        measure.check_row(row, spec, files, expected, previous)
        if case == "error":
            diagnostic = row["stderr"].replace("/" + op + "/", "/<mode>/")
            require(errors.setdefault(app, diagnostic) == diagnostic, f"diagnostic drift: {spec}")
        elif not launch:
            check_optimization(row["cc"], op)
            digest = row["artifact"]["sha256"]
            key = app, op, digest
            require(seen.setdefault(key, row["source"]) == row["source"], f"reused binary after edit: {spec}")
            # The two optimized modes can produce identical code. For the
            # fixed applications (unlike hello) the C profile changes bytes.
            if app in ("logq", "countd"):
                group = app, case, pair, digest
                fast = op == "build-dev-fast"
                require(artifacts.setdefault(group, fast) == fast, f"dev-fast reused optimized executable: {spec}")
        previous = row
    require(len(rows) == n + 1, "extra samples")
    if "logq_runtime" in data:
        validate_runtime(data)


def environment_info():
    return dict(target=measure.target(), os=platform.platform(), python=platform.python_version(),
                cpu_count=os.cpu_count())


def collect(args, root):
    bit = args.bit.resolve()
    with bit.open("rb") as stream:
        measure.check_executable(stream, measure.target(), bit)
    inputs = workloads.read_inputs(args.examples)
    env, cc = measure.environment(root)
    identity = runner.run([bit, "version"], root, env)
    require(identity["code"] == 0 and not identity["stderr"] and not host.collect(env), identity)
    rows = []
    data = dict(format="native-profiles-1", **environment_info(), clock="monotonic_ns",
                rss=measure.RSS, started=measure.stamp(), cc=cc, cache=CACHE, revision=workloads.REV,
                inputs=inputs, bit_sha256=workloads.sha(bit.read_bytes()), version=identity["stdout"].strip(),
                rounds=args.rounds, rows=rows, load=[])
    for spec, launch in schedule(args.rounds):
        app, case, pair, _, op = spec
        if not launch and op == "build-" + ORDERS[pair % len(ORDERS)][0]:
            print(measure.stamp(), app, case, pair, flush=True)
            data["load"].append(os.getloadavg())
        row = measure.measure_one(root, env, bit, inputs, spec, rows[-1] if rows else None)
        row["launch"] = launch
        rows.append(row)
    require(data["bit_sha256"] == workloads.sha(bit.read_bytes()), "compiler changed")
    data["finished"] = measure.stamp()
    return data


# Two lines suffice to prove each edit ran. Use a separate, larger input to
# expose the execution cost of turning off C optimization on a hot path.
BLOCKS = 50_000


def runtime(data, bit, work):
    validate(data)
    require(all(data[k] == v for k, v in environment_info().items()), "different host environment")
    with bit.open("rb") as stream:
        measure.check_executable(stream, measure.target(), bit)
    require(data["bit_sha256"] == workloads.sha(bit.read_bytes()), "expected the original compiler")
    env, cc = measure.environment(work)
    require(cc == data["cc"], "different host toolchain")
    files = data["inputs"]["logq"]
    measure.set_sources(work, files)
    fixture = work / "records.jsonl"
    fixture.write_bytes(workloads.RECORDS.encode() * BLOCKS)
    samples = []
    records = dict(started=measure.stamp(), input_sha256=workloads.sha(fixture.read_bytes()),
                   builds={}, samples=samples)
    for mode in MODES:
        cmd = measure.command("build-" + mode, "logq")
        # Each mode uses the default output name, then runs a private copy.
        child = dict(env, SUNBIT_HOME=str(work / "cache"), GOOSE_HOME=str(work / "cache"))
        result = runner.run([bit, *cmd[1:]], work, child)
        calls = host.collect(child)
        require(result["code"] == 0 and result["stdout"] == "built app\n" and calls, result)
        (work / "app").rename(work / mode)
        records["builds"][mode] = dict(argv=cmd, cc=calls, artifact=measure.binary(work / mode))
    for i in range(-1, data["rounds"]):
        order = MODES if i < 0 else ORDERS[i % len(ORDERS)]
        for mode in order:
            result = runner.run(["./" + mode, *workloads.ARGS["logq"]], work, env)
            samples.append(dict(pair=i, mode=mode, **result))
    require(measure.snapshot(work) == files and fixture.read_bytes() == workloads.RECORDS.encode() * BLOCKS,
            "logq runtime inputs changed")
    for mode in MODES:
        require(workloads.sha((work / mode).read_bytes()) == records["builds"][mode]["artifact"]["sha256"],
                "logq binary changed")
    require(workloads.sha(bit.read_bytes()) == data["bit_sha256"], "compiler changed")
    records["finished"] = measure.stamp()
    data["logq_runtime"] = records


def validate_runtime(data):
    batch = data["logq_runtime"]
    require(batch["input_sha256"] == workloads.sha(workloads.RECORDS.encode() * BLOCKS) and
            datetime.fromisoformat(data["finished"]) <= datetime.fromisoformat(batch["started"]) <
            datetime.fromisoformat(batch["finished"]), "invalid logq runtime inputs")
    builds = batch["builds"]
    require(set(builds) == set(MODES), "missing logq mode")
    for mode in MODES:
        build = builds[mode]
        calls = build["cc"]
        phases = ["probe", "probe"] + (["compile"] if mode == MODES[0] else []) + ["compile_link"]
        require([c["phase"] for c in calls] == phases and
                all(type(c["code"]) is int and c["code"] == 0 and measure.positive(c["ns"]) for c in calls),
                "invalid logq host trace")
        check_optimization(calls, "build-" + mode)
        require(build["argv"] == measure.command("build-" + mode, "logq") and
                measure.digest(build["artifact"]["sha256"]) and measure.positive(build["artifact"]["bytes"]) and
                build["artifact"]["dependencies"] == {}, "invalid logq build")
    require(all(builds["dev-fast"]["artifact"]["sha256"] != builds[m]["artifact"]["sha256"]
                for m in ("default", "O0")), "dev-fast repeated an optimized logq executable")
    records = batch["samples"]
    require(len(records) == (data["rounds"] + 1) * len(MODES), "missing logq run")
    for n, row in enumerate(records):
        i, j = divmod(n, len(MODES))
        mode = (MODES if i == 0 else ORDERS[(i - 1) % len(ORDERS)])[j]
        require(type(row["pair"]) is int and row["pair"] == i - 1 and row["mode"] == mode and
                type(row["code"]) is int and row["code"] == 0 and measure.positive(row["peak_bytes"]) and
                row["stdout"] == f"{2 * BLOCKS}\n" and row["stderr"] == "" and
                measure.positive(row["first_ns"]) and measure.positive(row["wall_ns"]) and
                row["first_ns"] <= row["wall_ns"], "invalid logq runtime measurement")


def times(rows):
    values = sorted(row["wall_ns"] for row in rows)
    return median(values), values[(95 * len(values) - 1) // 100]


def summary(rows):
    if not rows:
        return "—"
    return " / ".join(f"{ns/1e6:.3f}" for ns in times(rows))


def verdict(default, fast):
    if len(default) < MIN_ROUNDS:
        return "smoke"
    baseline, tail = times(default)
    trial, trial_tail = times(fast)
    if 100 * trial > (100 - MIN_GAIN) * baseline:
        return "below 15%"
    if trial_tail > tail:
        return "review P95"
    return "pass"


def render(data):
    """Recompute every comparison from the validated, interleaved triples."""
    validate(data)
    groups = {}
    for row in data["rows"]:
        mode = row["op"].split("-", 1)[1]
        key = row["app"], row["case"], mode, row["launch"]
        groups.setdefault(key, []).append(row)
    lines = [f"# Native builds · {data['target']}", "", data["version"], "",
             "Times are median / nearest-rank P95 in ms, through process exit. "
             "First and repeat run the same new executable twice. "
             "The countd run includes one request and shutdown.", "",
             "## Edit time relative to the default", "",
             "Each row compares the same edits in all three modes. "
             "The gain uses the two build medians. At least 20 rounds, "
             "a 15% reduction and a non-increasing P95 are required for a pass. "
             "Only logq and countd count toward adoption.", "",
             "| App | Edit | N | Default | -O0 | dev-fast | Gain | Result |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for app in workloads.BASE:
        for case in ("leaf", "dependency"):
            default, off, fast = [groups[app, case, mode, 0] for mode in MODES]
            gain = 100 * (1 - times(fast)[0] / times(default)[0])
            lines.append(f"| {app} | {case} | {len(default)} | {summary(default)} | {summary(off)} | "
                         f"{summary(fast)} | {gain:.1f}% | {verdict(default, fast)} |")

    if "logq_runtime" in data:
        lines.extend(["", "## logq over 100,000 records", "",
                      "Wall time in ms through exit, excluding one warm-up per mode.", "",
                      "| Mode | N | Median / P95 |", "| --- | ---: | ---: |"])
        for mode in MODES:
            rows = [r for r in data["logq_runtime"]["samples"] if r["mode"] == mode and r["pair"] >= 0]
            lines.append(f"| {mode} | {len(rows)} | {summary(rows)} |")
    lines.extend(["", "## Build and execution costs", "",
                  "Delivery is the median executable plus non-system library bytes. "
                  "Error times measure rejection. Preparation is excluded.", ""])
    for app in workloads.BASE:
        lines.extend([f"### {app}", "",
                      "| Case | Mode | N | Build | First | Repeat | Delivery (B) |",
                      "| --- | --- | ---: | ---: | ---: | ---: | ---: |"])
        for case in measure.report.CASES:
            for mode in MODES:
                build, first, repeat = [groups.get((app, case, mode, k), []) for k in range(3)]
                sizes = [r["artifact"]["bytes"] + sum(r["artifact"]["dependencies"].values()) for r in first]
                delivery = f"{median(sizes):.0f}" if sizes else "—"
                lines.append(f"| {case} | {mode} | {len(build)} | {summary(build)} | {summary(first)} | "
                             f"{summary(repeat)} | {delivery} |")
        lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="action", required=True)
    run = subs.add_parser("run", allow_abbrev=False)
    for key in ("bit", "examples", "output"):
        run.add_argument("--" + key, type=Path, required=True)
    run.add_argument("--rounds", type=int, default=24)
    extra = subs.add_parser("runtime", allow_abbrev=False)
    for key in ("input", "bit", "output"):
        extra.add_argument("--" + key, type=Path, required=True)
    replay = subs.add_parser("report", allow_abbrev=False)
    replay.add_argument("input", type=Path)
    args = parser.parse_args()
    if args.action == "run":
        require(1 <= args.rounds <= 1000, "expected 1 to 1000 rounds")
        require(not args.output.exists(), "choose a new output file")
        with tempfile.TemporaryDirectory(prefix="bit-profiles-") as tmp:
            data = collect(args, Path(tmp).resolve())
        measure.save(data, args.output, validator=validate)
    elif args.action == "runtime":
        data = measure.load(args.input)
        require("logq_runtime" not in data and not args.output.exists(), "choose fresh input and output")
        with tempfile.TemporaryDirectory(prefix="bit-runtime-") as tmp:
            runtime(data, args.bit.resolve(), Path(tmp).resolve())
        measure.save(data, args.output, validator=validate)
    else:
        data = measure.load(args.input)
        print(render(data), end="")


if __name__ == "__main__":
    main()

"""Collect and independently replay paired Sunbit edit/build observations."""
import argparse
import datetime
import json
import math
import os
from pathlib import Path
import platform
import re
import sys
import tarfile
import tempfile

if __package__:
    from . import host, report, runner, workloads
else:
    import host, report, runner, workloads

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "test"))
from release_target import check_executable

PREVIOUS = {
    "linux-x64": "5d2ba1d5cb99ec9f076bc2a3ef3d3283ec1e2d63c144f1a87a885cc5e7947d47",
    "macos-arm64": "ecabeb89cc5950d0ccd3370d58fb718a049b9e110d699c4e6b16f485124399c0",
}
CACHE = "private tool cache per app, command and version; cold once; OS cache retained"
VERSION = "snapshot-949caaa"
RSS = "wait4 ru_maxrss in bytes"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def positive(n):
    return type(n) is int and n > 0


def digest(s):
    return isinstance(s, str) and bool(re.fullmatch("[0-9a-f]{64}", s))


def load(path):
    def unique(items):
        obj = dict(items)
        require(len(obj) == len(items), "duplicate JSON key")
        return obj

    def invalid(value):
        raise ValueError(f"invalid number {value}")

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_constant=invalid)


def save(data, path, *, validator=None):
    """One complete sample per line keeps raw recordings diffable."""
    (validator or validate)(data)
    metadata = {k: v for k, v in data.items() if k != "rows"}
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(metadata, indent=2).removesuffix("\n}") + ',\n  "rows": [\n')
        for n, row in enumerate(data["rows"]):
            if n:
                stream.write(",\n")
            stream.write("    " + json.dumps(row, separators=(",", ":")))
        stream.write("\n  ]\n}\n")


def size(root):
    return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())


def stamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def target():
    return {("Darwin", "arm64"): "macos-arm64", ("Linux", "x86_64"): "linux-x64"}[
        platform.system(), platform.machine()]


def unpack(archive, expected, folder, env):
    require(digest(expected) and workloads.sha(archive.read_bytes()) == expected, f"wrong digest: {archive}")
    folder.mkdir()
    package = folder / archive.name.removesuffix(".tar.gz")
    with tarfile.open(archive, "r:gz") as src:
        for item in src:
            if not ((item.isdir() or item.isfile()) and Path(item.name).is_relative_to(package.name)
                    and ".." not in Path(item.name).parts):
                raise ValueError(f"unexpected member {item.name}")
        src.extractall(folder, filter="data")
    bit = package / "bit"
    require(bit.is_file() and bit.read_bytes() == (package / "goose").read_bytes(), "driver mismatch")
    # Rosetta can run a mislabelled x86_64 package on the arm64 host.
    with bit.open("rb") as stream:
        check_executable(stream, target(), bit)
    for name in ("gfx/gfx", "physics/physics", "gfx/audio", "gfx/ui"):
        require((package / "pkg" / (name + ".goose")).is_file(), f"missing {name}")
    identity = runner.run([bit, "version"], folder, env)
    host.collect(env)
    require(identity["code"] == 0 and not identity["stderr"], identity)
    version = identity["stdout"].strip()
    match = re.fullmatch(r"(?:bit lang|Sunbit) (\S+) \(Goose baseline ([0-9a-f]{40}), build \1, runtime ([0-9a-f]{12})\)", version)
    require(match and package.name == f"sunbit-{match[1]}-{target()}", f"unexpected toolchain: {version}")
    tools = runner.run([bit, "toolchain"], folder, env)
    host.collect(env)
    require(tools["code"] == 0 and env["GOOSE_CC"] in tools["stdout"], tools)
    return bit, dict(version=match[1], baseline=match[2], runtime=match[3],
                     compiler=tools["stdout"].splitlines()[0], bit_sha256=workloads.sha(bit.read_bytes()),
                     archive_sha256=expected, archive_bytes=archive.stat().st_size, installed_bytes=size(package))


def command(op, app):
    args = workloads.ARGS[app]
    if op.startswith("start-"):
        return ["./app", *args]
    cmd = ["bit", op.split("-")[0], "--locked", "--offline"]
    if op.startswith("build-"):
        flags = {"build-default": [], "build-dev-fast": ["--profile", "dev-fast"],
                 "build-O0": ["-O0"], "build-O2": ["-O2"]}
        cmd.extend([*flags[op], "-o", "app"])
    if op == "run" and args:
        cmd.extend(["--", *args])
    return cmd


def set_sources(project, files):
    # Rewrite only the file whose content changes. In particular a hot no-op
    # must preserve timestamps, and a dependency edit must not touch main.
    for p in project.glob("*.goose"):
        if p.name not in files:
            p.unlink()
    for name, content in files.items():
        p = project / name
        if not p.exists() or p.read_bytes() != content.encode():
            require(not p.exists() or name.endswith(".goose"), f"input drift: {name}")
            p.write_bytes(content.encode())


def snapshot(project):
    names = ["bit.project", "bit.lock", *(p.name for p in project.glob("*.goose"))]
    return {name: (project / name).read_bytes().decode() for name in names}


def binary(path):
    require(path.is_file() and os.access(path, os.X_OK) and not path.is_symlink(), "missing new binary")
    with path.open("rb") as stream:
        check_executable(stream, target(), path)
    return dict(bytes=path.stat().st_size, sha256=workloads.sha(path.read_bytes()),
                dependencies=host.dependencies(path))


def measure_one(work, env, bit, inputs, spec, previous):
    app, case, pair, tool, op = spec
    task = op.replace("start-", "build-")
    folder = work / tool / app / task
    project, cache, home = folder / "source", folder / "cache", folder / "home"
    start = op.startswith("start-")
    build = op.startswith("build-")
    if case == "cold" and not start:
        project.mkdir(parents=True)
        home.mkdir()
        cache.mkdir()
        if app == "logq":
            (project / "records.jsonl").write_text(workloads.RECORDS)
    files, expected = workloads.edit(inputs[app], app, case, pair)
    if not start:
        set_sources(project, files)
    require(snapshot(project) == files, f"input mismatch before {spec}")
    exe = project / "app"
    if build:
        exe.unlink(missing_ok=True)
    if start:
        require(workloads.sha(exe.read_bytes()) == previous["artifact"]["sha256"], "stale binary")
    args = command(op, app)
    argv = args if start else [bit, *args[1:]]
    child = dict(env, HOME=str(home), GOOSE_HOME=str(cache), SUNBIT_HOME=str(cache))
    service = app == "countd" and (start or op == "run") and case != "error"
    result = runner.run(argv, project, child, service=service)
    result["stderr"] = result["stderr"].replace(str(work) + "/", "<work>/")
    calls = host.collect(child)
    observed = snapshot(project)
    require(observed == files, f"input mismatch after {spec}")
    if app == "logq":
        require((project / "records.jsonl").read_text() == workloads.RECORDS, "logq input changed")
    row = dict(app=app, case=case, pair=pair, tool=tool, op=op, argv=args, cc=calls, **result,
               source=workloads.fingerprint(observed), lock=workloads.sha(observed["bit.lock"].encode()))
    if service:
        # The runner only returns after checking the count reply and EOF.
        row["reply"] = 16
    if build and case == "error":
        require(not exe.exists(), "rejected input produced an executable")
    if build and case != "error" and result["code"] == 0:
        row["artifact"] = binary(exe)
        if case == "cold":
            row["cache_bytes"] = size(cache)
    if start:
        require(workloads.sha(exe.read_bytes()) == previous["artifact"]["sha256"], "binary changed")
        row["artifact"] = previous["artifact"].copy()
    check_row(row, spec, files, expected, previous)
    return row


def check_row(row, spec, files, expected, previous):
    app, case, pair, tool, op = spec
    require(tuple(row[k] for k in ("app", "case", "pair", "tool", "op")) == spec and
            type(row["pair"]) is int and row["argv"] == command(op, app), f"unexpected sample {spec}")
    require(row["source"] == workloads.fingerprint(files) and
            row["lock"] == workloads.sha(files["bit.lock"].encode()), f"source or lock drift: {spec}")
    wall, first = row["wall_ns"], row["first_ns"]
    require(positive(wall) and positive(row["peak_bytes"]) and
            (first is None or (positive(first) and first <= wall)), f"invalid measurements: {spec}")
    require(type(row["code"]) is int and row["code"] == int(case == "error"), f"exit: {row}")
    calls = row["cc"]
    require(isinstance(calls, list) and all(c["phase"] in report.PHASES and positive(c["ns"])
            and type(c["code"]) is int and c["code"] == 0 for c in calls)
            and sum(c["ns"] for c in calls) <= wall, f"invalid host trace: {row}")
    # Both snapshots use the same cc driver. An incomplete host trace must
    # never appear as a faster compiler or inflate the unexplained time.
    phases = []
    if op.startswith("build-") and case != "error":
        phases = ["probe", "probe"] + (["compile"] if case == "cold" else []) + ["compile_link"]
    require([c["phase"] for c in calls] == phases, f"unexpected host calls: {spec}")
    out, err = row["stdout"], row["stderr"]
    require(isinstance(out, str) and isinstance(err, str), f"invalid captured output: {spec}")
    if case == "error":
        require(not out and first is None and "error: unknown function: edit_build_missing" in err
                and "artifact" not in row, f"expected rejection: {row}")
        return
    build = op.startswith("build-")
    start = op.startswith("start-")
    if build or start:
        artifact = row["artifact"]
        require(positive(artifact["bytes"]) and digest(artifact["sha256"])
                and isinstance(artifact["dependencies"], dict)
                and all(Path(p).is_absolute() and positive(x) for p, x in artifact["dependencies"].items()),
                f"invalid binary: {spec}")
    if build:
        require(out == "built app\n" and first and
                (re.fullmatch(r"compiling the runtime for .+\n", err) if case == "cold" else not err),
                f"build: {row}")
        if case == "cold":
            require(positive(row["cache_bytes"]), f"empty runtime cache: {spec}")
    elif op == "check":
        require(not out and not err and first is None, f"check: {row}")
    else:
        if start:
            require(artifact == previous["artifact"] and not calls, f"wrong binary: {spec}")
        if app == "countd":
            ready, sep, out = out.partition("\n")
            match = re.fullmatch(r"READY ([1-9][0-9]{0,4})", ready)
            require(match and int(match[1]) <= 65535 and sep and row["reply"] == 16, f"countd: {row}")
        require(first and out == expected and not err, f"wrong application output, expected {expected!r}: {row}")


def validate(data):
    try:
        _validate(data)
    except (KeyError, IndexError, TypeError, AttributeError, OverflowError) as error:
        raise ValueError(f"malformed record: {error}") from error


def validate_environment(data):
    rounds = data["rounds"]
    require(positive(rounds) and rounds <= 1000, "invalid rounds")
    require(data["target"] in PREVIOUS and data["revision"] == workloads.REV,
            "incorrect platform or input revision")
    cc = data["cc"]
    require(data["clock"] == "monotonic_ns" and data["rss"] == RSS and positive(data["cpu_count"])
            and data["os"] and data["python"] and cc["path"] == "/usr/bin/cc" and cc["version"].strip()
            and digest(cc["trace_sha256"]), "missing machine or compiler information")
    require(datetime.datetime.fromisoformat(data["started"]) < datetime.datetime.fromisoformat(data["finished"]),
            "invalid run timestamps")
    workloads.verify_inputs(data["inputs"])
    require(len(data["load"]) == sum(1 for _ in workloads.edits(rounds))
            and all(len(row) == 3 and all(type(x) in (int, float) and math.isfinite(x) and x >= 0 for x in row)
                    for row in data["load"]), "invalid load readings")


def _validate(data):
    validate_environment(data)
    rounds = data["rounds"]
    require(type(data["format"]) is int and data["format"] == 1 and data["cache"] == CACHE,
            "invalid experiment")
    tools = data["tools"]
    distinct = all(tools["candidate"][key] != tools["previous"][key]
                   for key in ("version", "archive_sha256", "bit_sha256"))
    require(tools["previous"]["archive_sha256"] == PREVIOUS[data["target"]] and
            tools["previous"]["version"] == VERSION and distinct, "need original previous and distinct candidate")
    for label in workloads.TOOLS:
        tool = tools[label]
        require(digest(tool["bit_sha256"]) and digest(tool["archive_sha256"]) and positive(tool["archive_bytes"])
                and positive(tool["installed_bytes"]) and re.fullmatch("[a-f0-9]{12}", tool["runtime"])
                and re.fullmatch("snapshot-[0-9a-f]{7}", tool["version"])
                and tool["baseline"] == "052dc6ff8d749decc0346ee1bb73dc2772385115"
                and tool["compiler"].startswith("C compiler:") and "GOOSE_CC" in tool["compiler"],
                f"invalid toolchain {label}")
    rows = data["rows"]
    previous = None
    seen = {}
    for n, spec in enumerate(workloads.schedule(rounds)):
        require(n < len(rows), f"missing sample: {spec}")
        app, case, pair, tool, op = spec
        files, output = workloads.edit(data["inputs"][app], app, case, pair)
        row = rows[n]
        check_row(row, spec, files, output, previous)
        if op.startswith("build-") and case != "error":
            key = tool, app, op, row["artifact"]["sha256"]
            require(seen.setdefault(key, row["source"]) == row["source"], f"reused binary after edit: {spec}")
        previous = row
    require(len(rows) == n + 1, "extra samples")


def environment(root):
    env = dict(PATH="/usr/bin:/bin:/usr/sbin:/sbin", HOME=str(root), TMPDIR=str(root),
               LC_ALL="C", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="")
    return host.prepare(root, env)


def collect(args, root):
    inputs = workloads.read_inputs(args.examples)
    env, cc = environment(root)
    tools, bits = {}, {}
    for label, archive, expected in (("previous", args.previous, PREVIOUS[target()]),
                                     ("candidate", args.candidate, args.candidate_sha256)):
        bits[label], tools[label] = unpack(archive, expected, root / label, env)
    require(tools["previous"]["version"] == VERSION and tools["candidate"]["version"] != VERSION, tools)
    rows = []
    data = dict(format=1, target=target(), os=platform.platform(), cpu_count=os.cpu_count(),
                python=platform.python_version(), clock="monotonic_ns", rss=RSS,
                started=stamp(), cc=cc, cache=CACHE, revision=workloads.REV, inputs=inputs,
                tools=tools, rounds=args.rounds, rows=rows, load=[])
    for spec in workloads.schedule(args.rounds):
        app, case, pair, tool, op = spec
        if op == "check" and tool == workloads.TOOLS[pair % 2]:
            print(stamp(), app, case, pair, flush=True)
            data["load"].append(os.getloadavg())
        rows.append(measure_one(root, env, bits[tool], inputs, spec, rows[-1] if rows else None))
    data["finished"] = stamp()
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    subs = parser.add_subparsers(dest="action", required=True)
    run = subs.add_parser("run", allow_abbrev=False)
    for key in ("previous", "candidate", "examples", "output"):
        run.add_argument("--" + key, type=Path, required=True)
    run.add_argument("--candidate-sha256", required=True)
    run.add_argument("--rounds", type=int, default=20)
    replay = subs.add_parser("report", allow_abbrev=False)
    replay.add_argument("input", type=Path)
    args = parser.parse_args()
    if args.action == "run":
        require(1 <= args.rounds <= 1000, "expected 1 to 1000 pairs")
        require(not args.output.exists(), "choose a new output file")
        with tempfile.TemporaryDirectory(prefix="edit-build-") as tmp:
            data = collect(args, Path(tmp).resolve())
        save(data, args.output)
    else:
        data = load(args.input)
        validate(data)
    print(report.render(data), end="")


if __name__ == "__main__":
    main()

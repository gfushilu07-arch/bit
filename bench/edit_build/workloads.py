"""Fixed Sunbit inputs and the reproducible sequence of isolated edits."""
import hashlib
import json

REV = "8bf32123043402adbf19bc42dc657ce60c1d0a7e"
TOOLS = ("previous", "candidate")
OPS = ("check", "run", "build-O0", "build-O2")
BASE = {
    "hello": "351c23b22cbddf206937cea63ca27e9684e1f2215dae190f9515e092482b8efb",
    "logq": "16a16af88ccfb6e1aa4149da604662d0e11bb3d0df47c5fe874b94c7c60d782d",
    "countd": "e3a6a8869704e647d9f447e7db141139810fc83b85159c63aed6d820ebae168f",
}
ARGS = {"hello": [], "logq": ["--count", "records.jsonl"], "countd": ["1"]}
RECORDS = '{"level":"info"}\n{"level":"warn"}\n'


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(files):
    return sha(json.dumps(files, sort_keys=True, ensure_ascii=False).encode())


def read_inputs(examples):
    # Exactly the output of 'bit init hello' in both snapshots.
    inputs = {"hello": {
        "bit.project": 'format = 1;\nname = "hello";\nentry = "main.goose";\n',
        "bit.lock": '{\n  "format": 1,\n  "project": {"name":"hello","entry":"main.goose"},\n'
                    '  "roots": [],\n  "packages": []\n}\n',
        "main.goose": 'fn main() {\n    print("Hello, Sunbit!");\n}\n',
    }}
    for app in ("logq", "countd"):
        files = ["bit.project", "bit.lock", "main.goose"]
        if app == "logq":
            files.extend(("query.goose", "input.goose"))
        inputs[app] = {name: (examples / app / name).read_bytes().decode() for name in files}
    verify_inputs(inputs)
    return inputs


def verify_inputs(inputs):
    if {app: fingerprint(files) for app, files in inputs.items()} != BASE:
        raise ValueError(f"expected original logq and finite countd at {REV}, plus the hello template")


def edits(rounds):
    for app in BASE:
        for case, count in (("cold", 1), ("unchanged", 3), ("leaf", rounds), ("prepare", 1),
                            ("dependency", rounds), ("error", 1), ("repair", 1)):
            for pair in range(count):
                yield app, case, pair


def schedule(rounds):
    """One cache per app × operation × tool. Each hot operation follows its own warm-up."""
    for app, case, pair in edits(rounds):
        for tool in TOOLS if pair % 2 == 0 else reversed(TOOLS):
            for op in OPS:
                yield app, case, pair, tool, op
                if op.startswith("build") and case != "error":
                    yield app, case, pair, tool, op.replace("build", "start")


def edit(base, app, case, pair):
    """Return the exact edited file set and the expected application stdout.

    The two-record log counts both records. countd must still serve a real
    request and flush READY before publishing the revision in its final line.
    """
    files = dict(base)
    if case == "error":
        files["main.goose"] += '\nfn edit_failure() { edit_build_missing(); }\n'
        return files, ""
    original = case in ("cold", "unchanged")
    dependency = case in ("prepare", "dependency")
    value = {"leaf": 10000, "prepare": 20000, "dependency": 30000, "repair": 40000}.get(case, 0) + pair
    expr = str(value)
    if dependency and app != "logq":
        # Both applications begin as a single source file. Exercise a local
        # module without changing the manifest, the resolved graph or the lock.
        files["main.goose"] = "import stamp;\n" + files["main.goose"]
        files["stamp.goose"] = "fn stamp_value() -> i64 { return " + expr + "; }\n"
        expr = "stamp_value()"
    main = files["main.goose"]
    if app == "hello":
        if not original:
            main = main.replace('"Hello, Sunbit!"', expr)
        expected = "Hello, Sunbit!" if original else str(value)
    elif app == "logq":
        if dependency:
            files["query.goose"] = files["query.goose"].replace("    return 1;\n}", f"    return {value};\n}}")
        elif not original:
            main = main.replace("var matches = 0;", f"var matches = {value};")
        expected = str(2 if original else 2 * value if dependency else value + 2)
    else:
        if not original:
            main = main.replace('print("STOP ", requests, " ", result.value);',
                                f'print("STOP ", requests, " ", result.value, " ", {expr});')
        expected = "STOP 1 0" + ("" if original else f" {value}")
    files["main.goose"] = main
    return files, expected + "\n"

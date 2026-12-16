"""Exercise the 0.1 reliability workloads with the downloaded compilers and examples."""
import json
from pathlib import Path
import shutil
import sys

from filecopy_cli import real_files
from projtest_cli import RAW_PATHS, build_replay
from release_target import check_release_target, standalone_environment

HERE = Path(__file__).resolve().parent


def check_report_json(data, expected):
    # Dict equality accepts True and 1.0 for 1. Preserve JSON scalar types
    # and reject duplicate fields before the decoder discards either value.
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("duplicate JSON field in test report")
        return obj

    actual = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
    if json.dumps(actual, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"expected report {expected!r}, received {data!r}")


def require_previous_reader(version, package):
    if not (package / "examples/projtest/bit.project").is_file():
        raise ValueError(f"{version} has no packaged projtest project. "
                         "Use snapshot-039c79b or a newer reader for --require-reliability, "
                         "or omit that flag for a historical rollback.")


def build_example(bit, name, work, env, target, run):
    work.mkdir()
    project = work / "source"
    shutil.copytree(bit.parent / "examples" / name, project)
    lock = project / "bit.lock"
    original = lock.read_bytes()
    app = work / (name + bit.suffix)
    run([bit, "build", "--locked", "--offline", "--project", project / "bit.project", "-O2", "-o", app],
        work, env)
    check_release_target(app, target)
    if lock.read_bytes() != original:
        raise ValueError(f"{bit}: changed {name} lock")
    return app


def check_reports(bit, previous, work, env, target, run):
    # Each consumer comes from its own archive. Both producers see exactly
    # the same project, initialized by the older compiler when available.
    tools = {"current": bit}
    initializer = bit
    if previous:
        version, initializer = previous
        tools[version] = initializer
    readers = {label: build_example(tool, "projtest", work / label, env, target, run)
               for label, tool in tools.items()}
    project = work / "app"
    run([initializer, "init", project], work, env)
    lock = project / "bit.lock"
    original = lock.read_bytes()
    (project / "tests").mkdir()
    path = "tests/one_test.goose"
    args = ["test", "--locked", "--offline", "--project", project / "bit.project"]

    def consume(reader, root, producer, code, report):
        result = run([reader, root, producer], work, env, 1 if report is None else code)
        expected = [dict(project="bit.project", status="exited", code=code, report=report)]
        check_report_json(result.stdout, expected)
        if (b"no complete format-1" in result.stderr) != (report is None):
            raise ValueError(f"report diagnostic mismatch: {result}")

    def check_suite(code, test):
        expected = dict(format=1, mode="run", tests=[test], passed=1 - code, failed=code)
        for label, tool in tools.items():
            result = run([tool, *args, "--json"], work, env, code)
            check_report_json(result.stdout, expected)
            for reader in readers.values():
                consume(reader, project, tool, code, expected)
            # Keep historical packages replayable. The new reader is opt-in,
            # and snapshot-039c79b predates format 2 on the producer side.
            if (bit.parent / "examples/projtest/timed.goose").is_file() and label != "snapshot-039c79b":
                timed = run([readers["current"], project, tool, "--file-timeout-ms", "30000"], work, env, code)
                check_report_json(timed.stdout, [dict(project="bit.project", status="exited", code=code,
                                                      report=dict(expected, format=2))])
            if lock.read_bytes() != original:
                raise ValueError(f"{tool}: bit test or projtest changed the original project lock")
        return expected

    (project / path).write_text("fn main() { exit(124); }\n")
    check_suite(1, dict(path=path, status="failed", exit_code=124))
    (project / path).write_text("fn main() {}\n")
    passed = dict(path=path, status="passed", exit_code=0)
    good = check_suite(0, passed)

    # The same successful run must be declined when only its format changes.
    replay = build_replay(bit, work, env, run)
    check_release_target(replay, target)
    fixture = work / "replay project"
    fixture.mkdir()
    for version, option in ((1, "--json"), (2, "--json=2")):
        data = run([bit, *args, option], work, env).stdout
        check_report_json(data, dict(good, format=version))
        (fixture / "bit.project").write_bytes(data)
        for reader in readers.values():
            consume(reader, fixture, replay, 0, good if version == 1 else None)
    # Replay the byte path on filesystems that don't allow such names, too.
    raw = dict(good, tests=[dict(passed, path=None, path_bytes=list(RAW_PATHS[0]))])
    (fixture / "bit.project").write_bytes(json.dumps(raw).encode())
    for label, reader in readers.items():
        consume(reader, fixture, replay, 0, None if label == "snapshot-039c79b" else raw)
    if lock.read_bytes() != original:
        raise ValueError("report generation changed the original project lock")
    print(f"Reports ({', '.join(tools)}): producer/consumer matrix {len(tools)} x {len(readers)}, "
          "pass and exit 124 preserved, byte paths checked, format 2 declined by format-1 readers.", flush=True)


def check_logstore(bit, previous, work, env, target, run):
    """Run the D-series checks against the downloaded package, outside the checkout."""
    work.mkdir()
    env = dict(env, SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="")
    env.pop("PYTHONOPTIMIZE", None)
    for module, symbol in (("file", "identity"), ("io", "wait_thread")):
        result = run([bit, "doc", "--std", module, symbol], work, env)
        if result.stderr or f"fn {module}::{symbol}(".encode() not in result.stdout:
            raise ValueError(f"missing installed standard API: {module}::{symbol}")
    examples = bit.parent / "examples"
    compare = ["--previous-exe", previous] if previous else []
    for script, flags in (
        ("thread_diagnostics.py", []),
        ("projtest_cli.py", ["--project", examples / "projtest", *compare]),
        ("logstored_service.py", ["--examples", examples, "--target", target]),
    ):
        result = run([sys.executable, "-B", "-u", HERE / script, "--exe", bit, *flags], work, env, timeout=480)
        print(script, result.stdout.decode().strip(), flush=True)


def check_reliability(bit, previous, work, env, target, run):
    work.mkdir()
    env = dict(env, SUNBIT_HOME=str(work / "cache"), GOOSE_HOME=str(work / "cache"))
    env.pop("PYTHONOPTIMIZE", None)  # The child suites use assertions.
    check_reports(bit, previous, work, env, target, run)
    for name in ("lifetimes/named_return_roots", "stdlib/file_read_checked", "codegen/async_bundle_handoff"):
        source = HERE / (name + ".goose")
        expected = (HERE / "expected" / (source.stem + ".out")).read_bytes().splitlines()
        app = work / (source.stem + bit.suffix)
        run([bit, "build", "--offline", "-O2", source, "-o", app], work, env)
        check_release_target(app, target)
        for result in (run([bit, "run", "--offline", "-O2", source], work, env),
                       run([app], work, standalone_environment())):
            if result.stderr or result.stdout.splitlines() != expected:
                raise ValueError(f"{name}: {result}")
    rejected = HERE / "errors_tc/from_mutual_replaced.goose"
    failure = run([bit, "check", "--offline", rejected], work, env, 1)
    if b"cannot prove the lifetime of a reference returned through recursive step" not in failure.stderr:
        raise ValueError(f"unexpected recursive borrow diagnostic: {failure}")
    app = build_example(bit, "filecopy", work / "filecopy", env, target, run)
    real_files([app], work)
    print("Named return lifetimes, checked Reader, bundle handoff and locked filecopy passed.", flush=True)
    for script in ("project_test_timeout.py", "package_lifecycle.py", "process_capture.py", "sqlite_batch_cli.py"):
        extra = ["--examples", bit.parent / "examples"] if script == "sqlite_batch_cli.py" else []
        result = run([sys.executable, HERE / script, "--exe", bit, *extra], work, env, timeout=360)
        print(script, result.stdout.decode().strip(), flush=True)

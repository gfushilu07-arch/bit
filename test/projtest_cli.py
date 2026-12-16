"""Compare the locked, offline multi-project runner with individual bit test invocations."""
import argparse
import base64
import errno
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory

PROJECT = Path(__file__).resolve().parents[1] / "examples/projtest"
RAW_PATHS = (b"tests/\xfe_test.goose", b"tests/\xff_test.goose")


def run(cmd, cwd, env, code=0):
    r = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=90)
    if r.returncode != code:
        raise AssertionError((cmd, r.returncode, r.stdout, r.stderr))
    return r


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


def check_output(result, expected):
    try:
        check_report_json(result.stdout, expected)
    except ValueError as error:
        raise AssertionError(f"{result.args!r}: {error}; stderr={result.stderr!r}") from error


def build_replay(bit, work, env, runner=run):
    # Replay each fixture through a real child even where the filesystem
    # cannot store these names. The fake bit reads its --project argument.
    replay = work / ("replay.exe" if os.name == "nt" else "replay")
    program = work / "replay.goose"
    program.write_text("""import os;
fn main() {
    let argv = args();
    var report: u8[>..] = [];
    if argv.len == 8 && argv[7] != "--list" {
        assert(read_file(str(argv[6], ".run"), report));
    } else {
        assert(read_file(argv[6], report));
    }
    write_stdout(report);
}
""")
    runner([bit, "build", program, "-o", replay], work, env)
    return replay


def check_path_reports(bit, work, env, commands):
    replay = build_replay(bit, work, env)
    check_timed_replay(work, env, commands[0][0], replay)
    root = work / "reports"

    def fixture(name, data):
        directory = root / name
        directory.mkdir(parents=True)
        (directory / "bit.project").write_text(data, encoding="utf-8")

    def report(*paths):
        tests = [dict(p, status="passed", exit_code=0) if isinstance(p, dict) else p for p in paths]
        return dict(format=1, mode="run", tests=tests, passed=len(tests), failed=0)

    good = report({"path": 'tests/空 格"\n_test.goose'},
                  *({"path": None, "path_bytes": list(p)} for p in RAW_PATHS))
    original = json.dumps(good, ensure_ascii=False)
    fixture("valid", original)
    valid = dict(project="bit.project", status="exited", code=0, report=good)
    for cmd in commands:
        result = run([*cmd, root / "valid", replay], work, env)
        if json.loads(result.stdout) != [valid] or original.encode() not in result.stdout:
            raise AssertionError(result)

    raw = list(RAW_PATHS[0])
    bad = [42, {}, {"path": ""}, {"path": None}, {"path_bytes": raw},
           {"path": "tests/x_test.goose", "path_bytes": raw}, {"path": "tests/\\x_test.goose"},
           {"path": "tests/x\0_test.goose"}, {"path": "tests/\ud800_test.goose"}]
    # Keep the rest of the name valid, including an invalid UTF-8 byte.
    for value in ([], None, "bytes", {"0": 255}, list(b"tests/x_test.goose"), [255],
                  *[raw[:6] + [x] + raw[6:] for x in (-1, 256, 1.5, 1.0, "1", True, None, 0, 47, 92)]):
        bad.append({"path": None, "path_bytes": value})
    documents = [json.dumps(report(p)) for p in bad]
    # A format-1 consumer must decline a newer version even when every
    # individual entry happens to look like an ordinary pass.
    documents.append(json.dumps(dict(good, format=2)))
    single = json.dumps(report({"path": None, "path_bytes": raw}))
    # Readers can disagree about which copy wins. Include a second tests
    # array that could otherwise bypass all path checks.
    for key in ("path", "path_bytes", "status", "exit_code"):
        documents.append(single.replace('}]', f', "{key}": null}}]'))
    for key in ("format", "mode", "passed", "failed", "tests"):
        documents.append(single[:-1] + f', "{key}": []}}')
    expected = []
    for i, data in enumerate(documents):
        name = f"bad-{i:02}"
        fixture(name, data)
        expected.append(dict(project=name + "/bit.project", status="exited", code=0, report=None))
    expected.append(dict(valid, project="valid/bit.project"))
    for cmd in commands:
        result = run([*cmd, root, replay], work, env, 1)
        if json.loads(result.stdout) != expected or result.stderr.count(b"no complete format-1") != len(documents):
            raise AssertionError(result)


def check_raw_paths(bit, work, env, commands, empty, locks):
    root = work / "raw"
    root.mkdir()
    raw = b"project-\xff"
    project = root / os.fsdecode(raw)
    try:
        project.mkdir()
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.EILSEQ):  # e.g. APFS requires UTF-8
            raise
        return
    for name in ("bit.project", "bit.lock", "main.goose"):
        shutil.copyfile(empty / name, project / name)
    lock = project / "bit.lock"
    locks[lock] = lock.read_bytes()
    (project / "tests").mkdir()
    for name in RAW_PATHS:
        (project / os.fsdecode(name)).write_text("fn main() {}\n")
    direct = [bit, "test", "--locked", "--offline", "--json", "--project", project / "bit.project"]
    for code in (0, 1):
        if code:
            (project / os.fsdecode(RAW_PATHS[1])).write_text("fn main() { exit(7); }\n")
        report = json.loads(run(direct, work, env, code).stdout)
        tests = report["tests"]
        if ([bytes(t["path_bytes"]) for t in tests] != list(RAW_PATHS)
                or [t["exit_code"] for t in tests] != [0, 7 if code else 0]):
            raise AssertionError(report)
        expected = dict(project=None, project_base64=base64.b64encode(raw + b"/bit.project").decode(),
                        status="exited", code=code, report=report)
        for cmd in commands:
            result = run([*cmd, root, bit], work, env, code)
            if json.loads(result.stdout) != [expected]:
                raise AssertionError((result, expected))
            timed = run([*cmd, root, bit, "--file-timeout-ms", "10000"], work, env, code)
            if json.loads(timed.stdout) != [dict(expected, report=dict(report, format=2))]:
                raise AssertionError((timed, expected))
    print("projtest: real non-UTF-8 project and test paths, passing and failing suites")


def check_file_timeouts(bit, work, env, commands, locks, previous):
    from project_test_timeout import MARKER, WAITER

    env = dict(env, SUNBIT_TEST_PYTHON=sys.executable)
    root = work / "logstore"
    root.mkdir()
    query, cli, service = [root / name for name in ("a_query", "b_cli", "c_service")]
    for app in (query, cli, service):
        run([bit, "init", app], work, env)
        (app / "tests").mkdir()
        locks[app / "bit.lock"] = (app / "bit.lock").read_bytes()
    slow, failure, later = "tests/a 等待_test.goose", "tests/b_exit_test.goose", "tests/z_test.goose"
    (query / slow).write_text(WAITER)
    (query / "marker.py").write_text(MARKER)
    (query / failure).write_text("fn main() { exit(124); }\n")
    (query / later).write_text("fn main() {}\n")
    (service / later).write_text("fn main() {}\n")

    def passed(path):
        return dict(path=path, status="passed", exit_code=0)

    def project(app, items, failed=0, version=2):
        return dict(project=app.name + "/bit.project", status="exited", code=int(failed > 0),
                    report=dict(format=version, mode="run", tests=items, passed=len(items)-failed, failed=failed))

    exited = dict(path=failure, status="failed", exit_code=124)
    rest = [project(cli, []), project(service, [passed(later)])]
    expected = [project(query, [passed(slow), exited, passed(later)], 1), *rest]
    for cmd in commands:
        p = run([*cmd, root, bit, "--file-timeout-ms", "10000"], work, env, 1)
        check_output(p, expected)

    native, = commands[0]
    for values in ([], ["0"], ["-1"], ["+1"], ["1ms"], ["2147483648"], ["1", "--file-timeout-ms", "2"]):
        p = run([native, root, bit, "--file-timeout-ms", *values], work, env, 2)
        assert not p.stdout and b"--file-timeout-ms" in p.stderr, p

    if previous:
        source = work / "previous projtest"
        shutil.copytree(previous.parent / "examples/projtest", source)
        files = [source / "bit.project", source / "bit.lock", *source.rglob("*.goose")]
        original = {path: path.read_bytes() for path in files}
        legacy = [dict(row, report=dict(row["report"], format=1)) for row in expected]
        for stage, compiler in (("baseline", previous), ("upgrade", bit), ("rollback", previous)):
            fresh = dict(env, SUNBIT_HOME=str(work / (stage + " home")))
            runner = work / (stage + previous.suffix)
            run([compiler, "build", "--locked", "--offline", "-o", runner], source, fresh)
            p = run([runner, root, compiler], work, fresh, 1)
            check_output(p, legacy)
            assert all(path.read_bytes() == data for path, data in original.items()), stage
            print(f"projtest: {stage} original sources, lock and format-1 output preserved")
        old = work / ("rollback" + previous.suffix)
        for producer in (bit, previous):
            for reader in (native, old):
                p = run([reader, root, producer], work, env, 1)
                check_output(p, legacy)
            p = run([native, root, producer, "--file-timeout-ms", "10000"], work, env, 1)
            check_output(p, expected)
        print("projtest: current and previous format-1 matrix, both format-2 producers passed")

    # The descendant can create 'survived' only after the supervisor returns.
    (query / "armed").touch()
    limit = 2000
    timeout = dict(path=slow, status="timeout", timeout_ms=limit, exit_code=None)
    file_first = project(query, [timeout, exited, passed(later)], 2)
    project_first = dict(project="a_query/bit.project", status="timed_out", code=0, report=None)
    for args, row in [
        (["--file-timeout-ms", str(limit), "--timeout-ms", "20000"], file_first),
        (["--timeout-ms", str(limit), "--file-timeout-ms", "10000"], project_first),
    ]:
        p = run([native, root, bit, *args], work, env, 1)
        check_output(p, [row, *rest])
        assert (query / "started").exists(), p
        (query / "release").touch()
        time.sleep(0.25)
        assert not (query / "survived").exists(), p
        (query / "started").unlink()
        (query / "release").unlink()

    # Two file budgets fit individually but not together. The second file
    # must receive the remainder, not a fresh project deadline.
    (query / failure).write_text('import os;\nfn main() { sleep_ms(10000); }\n')
    p = run([native, root, bit, "--file-timeout-ms", "1500", "--timeout-ms", "2400"], work, env, 1)
    check_output(p, [project_first, *rest])

    # A timeout must not hide mutation of a locked input.
    lock = query / "bit.lock"
    (query / slow).write_text('import os;\nfn main() { assert(append_file("bit.lock", "\\n")); sleep_ms(10000); }\n')
    try:
        p = run([native, root, bit, "--file-timeout-ms", str(limit)], work, env, 1)
        invalid, *others = json.loads(p.stdout)
        assert invalid == dict(project="a_query/bit.project", status="exited", code=1, report=None), p
        assert others == rest and b"manifest or lock changed" in p.stderr, p
    finally:
        lock.write_bytes(locks[lock])
    print("projtest: file and project deadlines, exit 124, continued suites, descendant cleanup and lock checks passed")


def check_timed_replay(work, env, native, replay):
    root = work / "format2"
    root.mkdir()
    (root / "bit.lock").write_bytes(b"original")
    manifest = root / "bit.project"
    entry = dict(path="tests/quoted 空_test.goose")
    listing = dict(format=2, mode="list", tests=[entry])
    single = dict(format=2, mode="run", tests=[dict(entry, status="passed", exit_code=0)], passed=1, failed=0)

    def consume(discovery, response, ok=False):
        manifest.write_bytes(json.dumps(discovery).encode())
        (root / "bit.project.run").write_bytes(json.dumps(response).encode())
        p = run([native, root, replay, "--file-timeout-ms", "10000"], work, env, 0 if ok else 1)
        item, = json.loads(p.stdout)
        assert item["report"] == (response if ok else None), p
        return p

    consume(listing, single, True)
    legacy = consume(dict(listing, format=1), single)
    assert b"--file-timeout-ms requires" in legacy.stderr and b"--list --json=2" in legacy.stderr, legacy
    consume(dict(single, mode="list"), single)
    consume(dict(listing, tests=[dict(entry, status="timeout")]), single)
    consume(dict(listing, passed=1, failed=0), single)
    consume(dict(listing, tests=[entry, entry]), single)
    consume(dict(listing, tests=[dict(path="tests/../bad_test.goose")]), single)
    for bad in [dict(single, format=1), dict(single, passed=0),
                dict(single, tests=[dict(single["tests"][0], path="tests/other_test.goose")]),
                dict(single, tests=[dict(single["tests"][0], timeout_ms=75)])]:
        consume(listing, bad)
    if os.name != "nt":
        raw = dict(path=None, path_bytes=list(RAW_PATHS[0]))
        consume(dict(listing, tests=[raw]), dict(single, tests=[dict(raw, status="passed", exit_code=0)]), True)


def check_snapshot_types(bit, work, env, native):
    root = work / "snapshot-types"
    root.mkdir()
    for name in ("a_bad", "b_later"):
        run([bit, "init", root / name], work, env)
    lock = root / "a_bad/bit.lock"
    lock.unlink()

    def check():
        # Bound the harness too. An open of a FIFO before run_managed would
        # otherwise block forever, even with a project deadline.
        result = subprocess.run([native, root, bit, "--file-timeout-ms", "1000", "--timeout-ms", "2000"],
                                cwd=work, env=env, capture_output=True, timeout=10)
        assert result.returncode == 1 and b"bit.lock" in result.stderr and b"upgrade bit" not in result.stderr, result
        bad, later = json.loads(result.stdout)
        assert bad == dict(project="a_bad/bit.project", status="exited", code=1, report=None), result
        assert later["project"] == "b_later/bit.project" and later["report"]["tests"] == [], result

    check()
    if os.name != "nt":
        os.mkfifo(lock)
        check()
        lock.unlink()
        lock.symlink_to(root / "b_later/bit.lock")
        check()


def main():
    if not __debug__:
        raise RuntimeError("projtest verification requires Python assertions")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--exe", type=Path, required=True)
    ap.add_argument("--previous-exe", type=Path, help="also exercise the previous package and its projtest")
    ap.add_argument("--project", type=Path, default=PROJECT)
    args = ap.parse_args()
    bit = args.exe.resolve()
    with TemporaryDirectory(prefix="sunbit projtest ") as tmp:
        work = Path(tmp)
        tool = work / "runner source"
        shutil.copytree(args.project, tool)
        lock_before = (tool / "bit.lock").read_bytes()
        env = dict(os.environ, SUNBIT_HOME=str(work / "empty-cache"), GIT_ALLOW_PROTOCOL="")
        env.pop("SUNBIT_CACHE_DIR", None)
        native = work / ("projtest.exe" if os.name == "nt" else "projtest")
        flags = ["--project", tool / "bit.project", "--locked", "--offline"]
        run([bit, "build", *flags, "-O2", "-o", native], work, env)
        debug = work / ("projtest0.exe" if os.name == "nt" else "projtest0")
        run([bit, "build", *flags, "-O0", "-o", debug], work, env)
        commands = [[native], [debug], [bit, "run", *flags, "-O0", "--"], [bit, "run", *flags, "-O2", "--"]]
        check_path_reports(bit, work, env, commands)
        check_snapshot_types(bit, work, env, native)
        root = work / "projects"
        root.mkdir()
        first = 'A 空间 & name' if os.name == "nt" else 'A 空间 & "name"\n'
        locations = [first, "b-fail", "nested/empty", "nested/invalid"]
        (root / "nested").mkdir()
        locks = {}
        check_file_timeouts(bit, work, env, commands, locks, args.previous_exe.resolve() if args.previous_exe else None)
        direct = []
        for i, name in enumerate(locations):
            project = root / name
            # Give each independent application a conventional package name,
            # then exercise it at its final (possibly non-identifier) path.
            pristine = work / f"app{i}"
            run([bit, "init", pristine], work, env)
            pristine.rename(project)
            if i < 2:
                (project / "tests").mkdir()
                (project / "tests/验收_test.goose").write_text(
                    "fn main() { exit(7); }\n" if i == 1 else "fn main() {}\n", encoding="utf-8")
            if i == 3:
                (project / "bit.lock").write_bytes(b"{}\n")
            lock = project / "bit.lock"
            locks[lock] = lock.read_bytes()
            check = run([bit, "test", "--locked", "--offline", "--json", "--project", project/"bit.project"],
                        work, env, 1 if i in (1, 3) else 0)
            direct.append(dict(project=name+"/bit.project", status="exited", code=check.returncode,
                               report=json.loads(check.stdout) if check.stdout else None))
        timed = work / "timed"
        timed.mkdir()
        for name, body in [("a", 'assert(write_file("started", "ok")); sleep_ms(10000);'), ("b", "")]:
            app = timed / name
            run([bit, "init", app], work, env)
            (app / "tests").mkdir()
            (app / "tests/one_test.goose").write_text("import os;\nfn main() { " + body + " }\n")
            locks[app / "bit.lock"] = (app / "bit.lock").read_bytes()
        for values in ([], ["0"], ["+1"], ["2147483648"], ["1", "--timeout-ms", "2"]):
            assert not run([native, timed, bit, "--timeout-ms", *values], work, env, 2).stdout
        passed = dict(path="tests/one_test.goose", status="passed", exit_code=0)
        report = dict(format=1, mode="run", tests=[passed], passed=1, failed=0)
        for cmd in commands:
            r = run([*cmd, timed, bit, "--timeout-ms", "1500"], work, env, 1)
            check_output(r, [dict(project="a/bit.project", status="timed_out", code=0, report=None),
                             dict(project="b/bit.project", status="exited", code=0, report=report)])
            started = timed / "a/started"
            assert started.read_text() == "ok", r
            started.unlink()

        link = root / "nested/back"
        if os.name == "nt":
            subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", link, root], check=True, capture_output=True)
        else:
            link.symlink_to(root, target_is_directory=True)
        try:
            for cmd in commands:
                r = run([*cmd, root.name, bit], work, env, 1)
                if json.loads(r.stdout) != direct or b"b-fail" not in r.stderr or b"nested/invalid" not in r.stderr:
                    raise AssertionError((r.stdout, r.stderr, direct))
                only = run([*cmd, root / first, bit], work, env)
                if json.loads(only.stdout) != [dict(direct[0], project="bit.project")]:
                    raise AssertionError(only)
                absent = run([*cmd, root / first, work / "absent"], work, env, 1)
                item, = json.loads(absent.stdout)
                if item["status"] != "start_error" or item["report"] is not None or item["code"] >= 0:
                    raise AssertionError(item)
                missing = run([*cmd, work / "missing", bit], work, env, 1)
                if json.loads(missing.stdout) != [] or b"enumerate" not in missing.stderr:
                    raise AssertionError(missing)
            # Exercise a real drive and mixed separators on Windows. A
            # backslash is part of a single directory name on POSIX.
            extra = root / ("中文 路径" if os.name == "nt" else "name\\with space")
            shutil.copytree(root / "nested/empty", extra)
            locks[extra / "bit.lock"] = (extra / "bit.lock").read_bytes()
            spelling = str(root.parent) + "/projects" + ("\\" if os.name == "nt" else "/")
            expected = direct[:2] + [dict(direct[2], project=extra.name + "/bit.project")] + direct[2:]
            for cmd in commands:
                r = run([*cmd, spelling, bit], work, env, 1)
                if json.loads(r.stdout) != expected:
                    raise AssertionError((r.stdout, r.stderr, expected))
        finally:
            if os.name == "nt":
                link.rmdir()
            else:
                link.unlink()
        if os.name != "nt":
            check_raw_paths(bit, work, env, commands, root / "nested/empty", locks)
        if any(lock.read_bytes() != original for lock, original in locks.items()) or (tool/"bit.lock").read_bytes() != lock_before:
            raise AssertionError("a project lock changed")
        print("projtest: native and JIT -O0/-O2 verified path reports, failures, links and original locks")


if __name__ == "__main__":
    main()

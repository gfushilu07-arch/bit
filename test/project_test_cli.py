"""Run application tests in locked projects with both compiler backends."""
import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from packidx_cli import EXE_SUFFIX, run
from project_test_levels import expect_report, optimization_levels


def check_test_template(bit, work):
    project = work / "计算 app"
    project.mkdir()
    env = {**os.environ, "SUNBIT_HOME": str(work / "template cache"), "GIT_ALLOW_PROTOCOL": ""}
    env.pop("SUNBIT_CACHE_DIR", None)
    pure = {**env, "PATH": "", "GOOSE_CC": str(work / "missing-compiler")}
    run([bit, "init", "--with-tests"], cwd=project, env=pure)
    assert {p.relative_to(project).as_posix() for p in project.rglob("*")} == {
        "bit.project", "bit.lock", "main.goose", "logic.goose", "tests", "tests/logic_test.goose"}
    lock = project / "bit.lock"
    original = lock.read_bytes()
    flags = ["--locked", "--offline"]
    passed = [b"ok tests/logic_test.goose", b"1 passed, 0 failed"]

    def exercise(expected, *, code=0):
        output = run([bit, "run", *flags], cwd=project, env=pure)
        assert (output.stdout, output.stderr) == (expected, b""), output
        result = run([bit, "test", *flags], cwd=project, env=pure, code=code)
        if code:
            expect_report(result, [b"FAIL tests/logic_test.goose (exit 1)", b"0 passed, 1 failed"],
                          b"logic_test.goose:")
        else:
            expect_report(result, passed)
        assert lock.read_bytes() == original

    run([bit, "format", "--check", "."], cwd=project, env=pure)
    run([bit, "check", *flags], cwd=project, env=pure)
    exercise(b"42\n")
    # Changing the shared function must affect both the app and its test.
    logic = project / "logic.goose"
    source = logic.read_bytes()
    assert source.count(b"return a + b;") == 1
    logic.write_bytes(source.replace(b"return a + b;", b"return a - b;"))
    exercise(b"-4\n", code=1)
    logic.write_bytes(source)
    exercise(b"42\n")

    binary = work / ("template" + EXE_SUFFIX)
    run([bit, "build", *flags, "-o", binary], cwd=project, env=env)
    output = run([binary], cwd=work, env=pure)
    assert (output.stdout, output.stderr) == (b"42\n", b""), output
    expect_report(run([bit, "test", "--native", *flags], cwd=project, env=env), passed)
    assert lock.read_bytes() == original


def check(bit, work):
    env = {**os.environ, "SUNBIT_HOME": str(work / "批次 cache"), "GIT_ALLOW_PROTOCOL": "file"}
    env.pop("SUNBIT_CACHE_DIR", None)
    project = work / "示例 app"
    run([bit, "init", project], cwd=work, env=env)
    manifest = project / "bit.project"

    def suite(*flags, code=0):
        return run([bit, "test", "--locked", "--offline", "--project", manifest, *flags],
                   cwd=work, env=env, code=code)

    def check_unwritable_report(*args):
        with manifest.open("rb") as readonly:
            result = subprocess.run([bit, "test", "--offline", *args], cwd=project, env=env,
                                    stdout=readonly, stderr=subprocess.PIPE, timeout=120)
        assert result.returncode == 1 and b"cannot write test report to stdout" in result.stderr, result

    assert suite().stdout.splitlines() == [b"0 passed, 0 failed"]
    assert suite("--list").stdout == b""
    check_unwritable_report()
    assert b"test entry not found: tests/missing_test.goose" in suite("tests/missing_test.goose", code=1).stderr
    (project / "bit.lock").unlink()
    assert b"bit.lock" in suite(code=1).stderr
    assert b"bit.lock" in suite("--list", code=1).stderr

    sources = project / "app"
    sources.mkdir()
    (project / "main.goose").unlink()
    (sources / "main.goose").write_text("import logic;\nfn main() { print(logic::value()); }\n")
    (sources / "logic.goose").write_text("namespace logic;\nimport dep;\nfn value() -> i64 { return dep::value(); }\n")
    for name in ("dep", "extra", "leaf"):
        lib = project / name
        lib.mkdir()
        (lib / (name + ".goose")).write_text(f"namespace {name};\nfn value() -> i64 {{ return 42; }}\n")
    (project / "dep" / "dep.goose").write_text(
        "namespace dep;\nimport leaf;\nfn value() -> i64 { return leaf::value(); }\n")
    manifest.write_text('format = 1;\nname = "suite";\nentry = "app/main.goose";\n'
                        'paths = [["dep", "dep"], ["extra", "extra"], ["leaf", "leaf"]];\n')
    run([bit, "lock", "--offline"], cwd=project, env=env)
    lock = project / "bit.lock"
    original = lock.read_bytes()

    tests = project / "tests"
    tests.write_text("keep")
    assert b"tests directory" in suite(code=1).stderr
    assert tests.read_bytes() == b"keep"
    tests.unlink()
    tests.mkdir()
    (tests / "nested").mkdir()
    (tests / "nested" / "unselected_test.goose").write_text("invalid")
    (tests / "helper.goose").write_text("namespace helper;\nfn expected() -> i64 { return 42; }\n")
    (tests / "simple_test.goose").write_text("fn main() { assert(true); }\n")
    (tests / "z_pass_test.goose").write_text(
        'import logic;\nimport .helper;\nimport os;\nfn main() {\n'
        '    assert(logic::value() == helper::expected());\n    assert(file_exists("bit.project"));\n}\n')
    if os.name != "nt":
        # Use the normal bit alias dispatch to interpose on the preflight worker.
        # Publish a valid, reformatted lock after check succeeds, before discovery.
        driver = work / "compiler"
        shutil.copy2(bit, driver)
        worker = work / "bit"
        worker.write_text('#!/bin/sh\n[ "$1" = check ] || exit 99\n"$REAL_BIT" "$@" || exit 1\nprintf "\\n" >> bit.lock\n')
        worker.chmod(0o755)
        result = subprocess.run([worker, "test", "--list", "--offline"], executable=driver,
                                cwd=project, env={**env, "REAL_BIT": str(bit)}, capture_output=True, timeout=120)
        assert lock.read_bytes() == original + b"\n"
        assert result.returncode == 1 and b"manifest or lock changed" in result.stderr and not result.stdout, result
        lock.write_bytes(original)

        unusual = tests / "line\nbreak_test.goose"
        unusual.write_text("fn main() { exit(7); }\n")
        assert suite("--list", "tests/" + unusual.name).stdout.splitlines() == [br'"tests/line\nbreak_test.goose"']
        result = suite("tests/" + unusual.name, code=1)
        assert result.stdout.splitlines() == [br'FAIL "tests/line\nbreak_test.goose" (exit 7)', b"0 passed, 1 failed"], result
        unusual.unlink()
        assert suite("tests/" + unusual.name, code=1).stderr.splitlines() == [
            br'bit test: test entry not found: "tests/line\nbreak_test.goose"']
        unusable = tests / r"bad\name_test.goose"
        unusable.write_text("invalid")
        denied = suite(code=1)
        assert b"literal backslash" in denied.stderr and not denied.stdout
        unusable.unlink()
        (tests / "linked_test.goose").symlink_to(tests / "nested" / "unselected_test.goose")
        assert b"test entry not found: tests/linked_test.goose" in suite("tests/linked_test.goose", code=1).stderr
    (tests / "directory_test.goose").mkdir()
    check_unwritable_report("tests/simple_test.goose")
    check_unwritable_report("--list")
    assert suite("--list").stdout.splitlines() == [b"tests/simple_test.goose", b"tests/z_pass_test.goose"]
    assert b"test entry not found: tests/directory_test.goose" in suite("tests/directory_test.goose", code=1).stderr
    for path in ("tests/nested/unselected_test.goose", "tests/helper.goose", "../tests/simple_test.goose",
                 str(tests / "simple_test.goose")):
        denied = suite(path, code=1)
        assert b"expected tests/NAME_test.goose" in denied.stderr and not denied.stdout, denied
    for backend in ("--jit", "--native"):
        ok = suite(backend)
        assert ok.stdout.splitlines() == [b"ok tests/simple_test.goose", b"ok tests/z_pass_test.goose",
                                          b"2 passed, 0 failed"], ok

    spaced_path = "tests/解析 cases_test.goose"
    spaced = project / spaced_path
    spaced.write_text("fn main() { assert(true); }\n")
    assert suite("--list", spaced_path).stdout.splitlines() == [spaced_path.encode()]
    for backend in ("--jit", "--native"):
        single = run([bit, "test", spaced_path, backend, "-O0", "--offline"], cwd=project, env=env)
        assert single.stdout.splitlines() == [f"ok {spaced_path}".encode(), b"1 passed, 0 failed"], single
    spaced.unlink()

    threaded = tests / "worker_test.goose"
    threaded.write_text("thread_fn worker() { qput(42); }\n"
                        "fn main() { let id = thread_spawn(worker); assert(qget<i64>() == 42); thread_wait(id); }\n")
    for backend in ("--jit", "--native"):
        assert suite(backend).stdout.splitlines()[-1] == b"3 passed, 0 failed"
    no_cc = {**env, "PATH": str(work / "empty-path"), "GOOSE_CC": str(work / "missing-compiler")}
    assert run([bit, "test", "--jit", "--offline", "tests/worker_test.goose"],
               cwd=project, env=no_cc).stdout.splitlines()[-1] == b"1 passed, 0 failed"
    json_run = [bit, "run", "--diagnostics", "json", threaded]
    assert run(json_run, cwd=work, env=no_cc).stdout.splitlines() == [b"[]"]
    # The exiting worker owns the final status and the driver's output trailer.
    threaded.write_text("thread_fn worker() { print(123); exit(37); }\n"
                        "fn main() { thread_wait(thread_spawn(worker)); }\n")
    assert run([bit, "run", threaded], cwd=work, env=no_cc, code=37).stdout.splitlines() == [b"123"]
    assert run(json_run, cwd=work, env=no_cc, code=37).stdout.splitlines() == [b"123", b"[]"]
    # With a live worker at main return, preserve actual compile warnings too.
    threaded.write_text("thread_fn wait_forever() { qput(true); qget<i64>(); }\n"
                        "fn main() { thread_spawn(wait_forever); print(qget<bool>()); }\n")
    diags = run([bit, "check", "--diagnostics", "json", threaded], cwd=work, env=no_cc).stdout
    assert any(d["severity"] == "warning" for d in json.loads(diags))
    assert run(json_run, cwd=work, env=no_cc).stdout.splitlines() == [b"true", *diags.splitlines()]
    # A detached worker may still be writing when the driver emits its trailer.
    threaded.write_text('thread_fn writer() { print("ready"); qput(true); '
                        'for i in 10000 { print(i); } }\n'
                        'fn main() { thread_spawn(writer); qget<bool>(); }\n')
    for _ in range(5):
        lines = run(json_run, cwd=work, env=no_cc).stdout.splitlines()
        assert lines[0] == b"ready" and lines[-1] == b"[]" and lines.count(b"[]") == 1
    threaded.unlink()

    # An inline declaration in the application is still a locked direct import
    # for tests whose entry point lives in another directory.
    config = manifest.read_bytes()
    entry = sources / "main.goose"
    app = entry.read_bytes()
    entry.write_text('import dep from "../dep";\nimport logic;\nfn main() { print(logic::value()); }\n')
    manifest.write_bytes(config.replace(b'["dep", "dep"], ', b''))
    run([bit, "lock", "--offline"], cwd=project, env=env)
    assert lock.read_bytes() == original
    direct = tests / "inline_test.goose"
    for declaration in ('import dep;', 'import dep from "../dep";'):
        direct.write_text(declaration + "\nfn main() { assert(dep::value() == 42); }\n")
        assert suite().stdout.splitlines()[-1] == b"3 passed, 0 failed"
    direct.write_text('import dep from "../extra";\nfn main() {}\n')
    assert b"bit.lock" in suite(code=1).stderr
    assert lock.read_bytes() == original
    direct.unlink()
    manifest.write_bytes(config)
    entry.write_bytes(app)

    # A concurrent lock publication can happen after preflight. Even a
    # byte-compatible reformat is another snapshot of the project's inputs.
    changer = tests / "zz_change_test.goose"
    changer.write_text('import os;\nfn main() { assert(append_file("bit.lock", "\\n")); }\n')
    listed = suite("tests/zz_change_test.goose", "--list", "--native", "tests/simple_test.goose",
                   "tests/zz_change_test.goose")
    assert listed.stdout.splitlines() == [b"tests/simple_test.goose", b"tests/zz_change_test.goose"], listed
    assert lock.read_bytes() == original
    denied = suite("--list", "tests/zz_change_test.goose", "tests/zzz_missing_test.goose", code=1)
    assert b"test entry not found" in denied.stderr and not denied.stdout, denied
    denied = suite("tests/zz_change_test.goose", "tests/zzz_missing_test.goose", code=1)
    assert b"tests/zzz_missing_test.goose" in denied.stderr and not denied.stdout, denied
    assert lock.read_bytes() == original
    for selection in ([], ["tests/zz_change_test.goose"]):
        changed = suite(*selection, code=1)
        assert b"manifest or lock changed" in changed.stderr and b"passed," not in changed.stdout, changed
        assert lock.read_bytes() == original + b"\n"
        lock.write_bytes(original)
    changer.unlink()

    (tests / "a_assert_test.goose").write_text("import dep;\nfn main() {\n    assert(dep::value() == 0);\n}\n")
    (tests / "b_compile_test.goose").write_text("fn main() {\n    missing_symbol();\n}\n")
    assert suite("--list", "tests/b_compile_test.goose").stdout.splitlines() == [b"tests/b_compile_test.goose"]
    (tests / "c_exit_test.goose").write_text("fn main() { exit(7); }\n")
    (tests / "d_unlocked_test.goose").write_text("import extra;\nfn main() { print(extra::value()); }\n")
    (tests / "e_transitive_test.goose").write_text("import leaf;\nfn main() { print(leaf::value()); }\n")
    for flags in ([], ["--native"]):
        selected = suite("./tests/z_pass_test.goose", *flags, r"tests\simple_test.goose", "tests/z_pass_test.goose")
        assert selected.stdout.splitlines() == [b"ok tests/simple_test.goose", b"ok tests/z_pass_test.goose",
                                                b"2 passed, 0 failed"], selected
        single = suite("tests/c_exit_test.goose", *flags, code=1)
        assert single.stdout.splitlines() == [b"FAIL tests/c_exit_test.goose (exit 7)", b"0 passed, 1 failed"], single
        failed = suite(*flags, code=1)
        lines = failed.stdout.splitlines()
        assert [line.split()[1] for line in lines[:-1]] == [
            b"tests/a_assert_test.goose", b"tests/b_compile_test.goose", b"tests/c_exit_test.goose",
            b"tests/d_unlocked_test.goose", b"tests/e_transitive_test.goose", b"tests/simple_test.goose", b"tests/z_pass_test.goose"], failed
        assert b"(exit 7)" in lines[2] and lines[-1] == b"2 passed, 5 failed", failed
        for expected in (b"a_assert_test.goose:3", b"b_compile_test.goose:2", b"missing_symbol",
                         b"test dependency outside the application lock: extra", b"direct import leaf"):
            assert expected in failed.stderr, (expected, failed)
        assert lock.read_bytes() == original
    assert b"conflicting" in suite("--native", "--jit", code=1).stderr
    assert b"invalid" in suite("--unknown", code=1).stderr
    # extra is a fixture used only by tests. Its absence on a production
    # machine must not prevent a locked build.
    oracle = project / "oracle"
    oracle.mkdir()
    (oracle / "oracle.goose").write_text("namespace oracle;\nfn value() -> i64 { return 42; }\n")
    (project / "dep/probe.goose").write_text("import oracle;\nnamespace probe;\nfn value() -> i64 { return oracle::value(); }\n")
    (project / "extra/extra.goose").write_text("import dep.probe;\nnamespace extra;\nfn value() -> i64 { return probe::value(); }\n")
    scoped_config = config.replace(b"format = 1", b"format = 3").replace(b'["leaf", "leaf"]', b'["leaf", "leaf"], ["oracle", "oracle"]')
    manifest.write_bytes(scoped_config + b'test_packages = ["extra"];\n')
    run([bit, "lock", "--offline"], cwd=project, env=env)
    scoped = lock.read_bytes()
    graphs = json.loads(scoped)
    assert graphs["format"] == 3 and graphs["tests"]["roots"] == ["extra"]
    assert not any(p["name"] == "extra" for p in graphs["application"]["packages"])
    for scope, children in (("application", ["leaf"]), ("tests", ["oracle"])):
        node = next(p for p in graphs[scope]["packages"] if p["name"] == "dep")
        assert node["requires"] == children, graphs
    for backend in ("--jit", "--native"):
        assert suite(backend, "tests/d_unlocked_test.goose").stdout.splitlines()[-1] == b"1 passed, 0 failed"
    report = run([bit, "deps", "--tests", "--why", "extra"], cwd=project, env=env).stdout
    assert b'test-direct "extra"' in report and b'tests -> "extra"' in report, report
    assert b"extra" not in run([bit, "deps"], cwd=project, env=env).stdout
    deps = json.loads(run([bit, "deps", "--tests", "--json"], cwd=project, env=env).stdout)
    assert {p["name"]: p["scopes"] for p in deps["packages"]} == {
        "dep": {"application": "direct", "tests": "transitive"},
        "leaf": {"application": "transitive"}, "extra": {"tests": "direct"},
        "oracle": {"tests": "transitive"}}, deps
    assert lock.read_bytes() == scoped
    for target, present, absent in (("oracle", b'tests -> "extra"', b"project ->"),
                                    ("leaf", b'project -> "dep"', b"tests ->")):
        why = run([bit, "deps", "--tests", "--why", target], cwd=project, env=env).stdout
        assert present in why and absent not in why, why
    manifest.write_bytes(scoped_config)
    assert run([bit, "deps", "--tests", "--why", "extra"], cwd=project, env=env).stdout == report
    assert b"test_packages changed" in suite("--list", code=1).stderr
    manifest.write_bytes(scoped_config + b'test_packages = ["extra"];\n')
    (tests / "oracle_test.goose").write_text("import oracle;\nfn main() {}\n")
    assert b"direct import oracle" in suite("tests/oracle_test.goose", code=1).stderr
    # A stray root from an edited lock must not grant a test a direct import.
    graphs["tests"]["roots"].append("oracle")
    lock.write_text(json.dumps(graphs))
    assert b"direct import oracle" in suite("tests/oracle_test.goose", code=1).stderr
    lock.write_bytes(scoped)
    run([bit, "lock", "--offline"], cwd=project, env=env)
    assert lock.read_bytes() == scoped
    (project / "extra").rename(project / "unavailable")
    run([bit, "build", "--locked", "--offline", "-o", work / "production"], cwd=project, env=env)
    assert suite("tests/d_unlocked_test.goose", code=1).stdout.splitlines()[-1] == b"0 passed, 1 failed"
    (project / "unavailable").rename(project / "extra")
    entry.write_bytes(b"import extra;\n" + app)
    assert b"test-only package extra" in run([bit, "lock", "--offline"], cwd=project, env=env, code=1).stderr
    assert lock.read_bytes() == scoped
    entry.write_bytes(app)
    manifest.write_bytes(config)
    run([bit, "lock", "--offline"], cwd=project, env=env)
    assert lock.read_bytes() == original
    (sources / "main.goose").write_text("fn main() {}\n")
    stale = suite(code=1)
    assert b"stale" in stale.stderr and b"passed" not in stale.stdout, stale
    stale = suite("tests/simple_test.goose", code=1)
    assert b"stale" in stale.stderr and not stale.stdout, stale
    stale = suite("--list", code=1)
    assert b"stale" in stale.stderr and not stale.stdout, stale
    assert lock.read_bytes() == original


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check_test_template(args.exe.resolve(), Path(tmp).resolve())
        optimization_levels(args.exe.resolve(), Path(tmp).resolve())
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit application test CLI checks passed")

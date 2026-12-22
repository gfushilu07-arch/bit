"""Distinct failures in the AI debugging design have identical ordinary test reports."""
import json
import os
from pathlib import Path

from release_project import run


PROGRAM = """fn area(w: i64, h: i64) -> i64 {
    let a = w * h;
    return a;
}
fn main() {
    let answer = area(6, 7);
    assert(answer == 42);
}
"""


def check_legacy(bit: Path, work: Path):
    env = dict(os.environ, SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="")
    env.pop("SUNBIT_CACHE_DIR", None)
    missing = run([bit, "debug"], work, env, expected_code=2)
    if missing.stdout or missing.stderr.strip() != b"debug requires --json=1":
        raise AssertionError(missing)

    project = work / "观察 样例"
    run([bit, "init", project], work, env)
    lock = project / "bit.lock"
    original = lock.read_bytes()
    path = "tests/area_test.goose"
    source = project / path
    source.parent.mkdir()

    def test(program, option, version, code):
        source.write_text(program, encoding="utf-8")
        result = run([bit, "test", "--native", "-g", "--locked", "--offline", option, path],
                     project, env, expected_code=code)
        item = dict(path=path, status="failed" if code else "passed", exit_code=code)
        expected = dict(format=version, mode="run", tests=[item], passed=1 - code, failed=code)
        if json.loads(result.stdout) != expected or lock.read_bytes() != original:
            raise AssertionError(result)
        return result

    wrong = PROGRAM.replace("w * h", "w * (h + 1)")
    wrong_input = PROGRAM.replace("area(6, 7)", "area(6, 8)")
    moved = wrong.replace("    assert(", "    let marker = answer;\n    assert(")
    missing = wrong.replace("assert(answer == 42)", "missing()")
    outputs = set()
    for program, line in [(wrong, 7), (wrong_input, 7), (moved, 8), (missing, None)]:
        result = test(program, "--json=2", 2, 1)
        outputs.add(result.stdout)
        if line is None:
            if (b"area_test.goose:7: error: unknown function: missing" not in result.stderr
                    or b"runtime error:" in result.stderr):
                raise AssertionError(result)
        elif (b"runtime error: assert failed" not in result.stderr
              or f"area_test.goose:{line})".encode() not in result.stderr):
            raise AssertionError(result)
    if len(outputs) != 1:
        raise AssertionError(outputs)
    test(wrong, "--json", 1, 1)
    test(PROGRAM, "--json=2", 2, 0)
    test(PROGRAM, "--json", 1, 0)

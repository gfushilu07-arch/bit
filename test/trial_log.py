"""Build the bilingual logfilter trial offline or verify its delivery without a bit SDK."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter_ns

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import package_app
from release_target import RELEASE_TARGETS, check_executable, check_release_target, standalone_environment

SOURCES = ROOT / "docs/trials/logfilter"
LOCKED = ("--locked", "--offline")
LIB_TEST = "tests/levels_test.goose"
APP_TEST = "tests/logic_test.goose"
SAMPLE = "INFO ready\nERROR disk\nERRORISH retry\nERROR 中文\r\n".encode()
EXPECTED = "ERROR disk\nERROR 中文\n".encode()
LONG = b"ERROR " + b"x" * 65536
CASES = [
    ("mixed", SAMPLE, EXPECTED),
    ("empty", b"", b""),
    ("near_miss", b"\nERR\nERROR\nerror lower\nINFO ERROR message\n", b""),
    ("no_final_lf", b"ERROR last", b"ERROR last\n"),
    ("long", LONG + b"\nINFO reset\nERROR tail\n", LONG + b"\nERROR tail\n"),
]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save(path, report):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def run(log, name, argv, cwd, env, *, code=0, data=b"", expected=None):
    start = perf_counter_ns()
    result = subprocess.run(argv, cwd=cwd, env=env, input=data, capture_output=True, timeout=600)
    ms = round((perf_counter_ns() - start) / 1e6, 3)
    out = result.stdout.replace(b"\r\n", b"\n") if os.name == "nt" else result.stdout
    if result.returncode != code or (expected is not None and (out != expected or result.stderr)):
        raise ValueError((name, result.returncode, result.stdout[:500], result.stderr[-1500:]))
    step = dict(step=name, elapsed_ms=ms, exit_code=result.returncode, stdout_sha256=sha(result.stdout))
    log.append(step)
    return out, result.stderr


def test(log, name, bit, cwd, env, entry, *, native=False, broken=False):
    args = [bit, "test", *LOCKED, "--json=2"]
    if native:
        args.append("--native")
    code = int(broken)
    out, err = run(log, name, args, cwd, env, code=code)
    report = json.loads(out)
    status = "failed" if broken else "passed"
    require(report == dict(format=2, mode="run", tests=[dict(path=entry, status=status, exit_code=code)],
                           passed=1-code, failed=code), (name, report))
    if broken:
        require(b"assert failed" in err and b"logic_test.goose:5" in err, err[:500])
        log[-1]["assertion"] = entry + ":5"
    log[-1]["tests"] = report["tests"]


def exercise(log, name, binary, cwd, target):
    with binary.open("rb") as stream:
        check_executable(stream, target, binary.name)
    for case, data, expected in CASES:
        run(log, name + "/" + case, [binary], cwd, standalone_environment(), data=data, expected=expected)


def env_for(home):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_", "GIT_"))}
    env.update(SUNBIT_HOME=str(home), GOOSE_HOME=str(home), GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    if os.name == "nt":
        env["GOOSE_CC"] = "msvc"
    return env


def build(args, work, report):
    current, old = args.exe.resolve(strict=True), args.previous.resolve(strict=True)
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    require(not any(out.iterdir()), "use a new or empty output directory")
    log = report["steps"]
    env = env_for(work / "first")
    for name, bit in (("current", current), ("previous", old)):
        check_release_target(bit, args.target)
        version, _ = run(log, name + "/version", [bit, "version"], work, env)
        report[name] = dict(version=version.decode().strip(), sha256=sha(bit.read_bytes()))
    require("snapshot-949caaa" in report["previous"]["version"], "expected snapshot-949caaa for rollback")
    require(report["current"]["sha256"] != report["previous"]["sha256"], "expected two different builds")
    library, app = work / "levels", work / "logfilter"
    run(log, "init/library", [current, "init", "--lib", "levels"], work, env)
    test(log, "template/library", current, library, env, LIB_TEST)
    run(log, "init/app", [current, "init", "--with-tests", "logfilter"], work, env)
    test(log, "template/app", current, app, env, APP_TEST)
    run(log, "add", [current, "add", "levels", "--path", "../levels", "--offline"], app, env)
    for dest, files in ((library, ("levels.goose", LIB_TEST)), (app, ("main.goose", "logic.goose", APP_TEST))):
        for filename in files:
            source = SOURCES / dest.name / filename
            (dest / filename).write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
        run(log, "format/" + dest.name, [current, "format", "--check", "."], dest, env)
    test(log, "library", current, library, env, LIB_TEST)
    run(log, "lock", [current, "lock", "--offline"], app, env)
    locks = [p / "bit.lock" for p in (library, app)]
    originals = [(p.read_bytes(), p.stat().st_mtime_ns) for p in locks]
    lock = json.loads(originals[1][0])
    require(lock["roots"] == ["levels"] and lock["packages"] == [
        dict(name="levels", kind="path", path="../levels", requires=[])], lock)
    report["lock_sha256"] = {p.parent.name: sha(data) for p, (data, _) in zip(locks, originals)}

    def unchanged():
        require(originals == [(p.read_bytes(), p.stat().st_mtime_ns) for p in locks],
                "the original lock files must remain untouched")

    logic = app / "logic.goose"
    correct = logic.read_bytes()
    require(correct.count(b'"ERROR "') == 1, "expected a single level delimiter")
    logic.write_bytes(correct.replace(b'"ERROR "', b'"ERROR"'))
    test(log, "broken", current, app, env, APP_TEST, broken=True)
    log[-1]["logic_sha256"] = sha(logic.read_bytes())
    logic.write_bytes(correct)
    test(log, "fixed", current, app, env, APP_TEST)
    log[-1]["logic_sha256"] = sha(logic.read_bytes())
    unchanged()

    # Probe only the previous version's documented limits, in spare locations.
    for key, cmd, cwd, text in (
        ("template", ["init", "--with-tests", "unused"], work, b"usage:"),
        ("profile", ["build", *LOCKED, "--profile", "small", "-o", "unused"], app, b"--profile"),
    ):
        _, err = run(log, "previous/reject-" + key, [old, *cmd], cwd, env, code=1)
        require(text in err and not (cwd / "unused").exists()
                and not (cwd / ("unused" + old.suffix)).exists(), (key, err[:500]))
    unchanged()
    for phase, bit in (("candidate", current), ("rollback", old), ("restored", current)):
        native = env_for(work / phase)
        jit = dict(native, PATH="", GOOSE_CC=str(work / "absent-cc"))
        run(log, phase + "/check", [bit, "check", *LOCKED], app, jit)
        test(log, phase + "/jit", bit, app, jit, APP_TEST)
        run(log, phase + "/run", [bit, "run", *LOCKED], app, jit, data=SAMPLE, expected=EXPECTED)
        test(log, phase + "/native", bit, app, native, APP_TEST, native=True)
        binary = work / phase / ("logfilter" + bit.suffix)
        flags = [] if phase == "rollback" else ["--profile", "small"]
        run(log, phase + "/build", [bit, "build", *LOCKED, *flags, "-o", binary], app, native)
        exercise(log, phase, binary, work, args.target)
        unchanged()
    from app_imports import imports
    system = imports(binary)
    require(system, "missing system dependencies")
    report["archive"] = package_app.pack(binary, args.target, out / "logfilter.zip", system=system)
    save(out / "build.json", report)


def verify(args, work, report):
    src = args.input.resolve(strict=True)
    raw = (src / "build.json").read_bytes()
    built = json.loads(raw)
    require(built["format"] == 1 and built["target"] == args.target
            and built["mode"] == "build", "wrong target or report")
    archive = built["archive"]
    app = work / "relocated"
    manifest = package_app.unpack(src / "logfilter.zip", archive["sha256"], app)
    program = "logfilter.exe" if args.target == "windows-x64" else "logfilter"
    require(manifest == archive["manifest"] and manifest["target"] == args.target
            and manifest["program"] == program and len(manifest["files"]) == 1, "unexpected application payload")
    report["archive_sha256"] = archive["sha256"]
    report["build_sha256"] = sha(raw)
    exercise(report["steps"], "relocated", app / program, work, args.target)
    save(args.out, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    build_cli = modes.add_parser("build")
    build_cli.add_argument("--exe", type=Path, required=True)
    build_cli.add_argument("--previous", type=Path, required=True)
    verify_cli = modes.add_parser("verify")
    verify_cli.add_argument("--input", type=Path, required=True)
    for cmd in (build_cli, verify_cli):
        cmd.add_argument("--target", choices=RELEASE_TARGETS, required=True)
        cmd.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = dict(format=1, mode=args.mode, target=args.target, os=platform.system(),
                  machine=platform.machine(), automated=True, steps=[])
    with TemporaryDirectory(prefix="bit trial ") as tmp:
        work = Path(tmp).resolve()
        if args.mode == "build":
            build(args, work, report)
        else:
            verify(args, work, report)
    print(f"{args.target} {args.mode} passed, {len(report['steps'])} checks")


if __name__ == "__main__":
    main()

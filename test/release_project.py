"""Use the downloaded candidate as a project author on its target OS and CPU."""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import zipfile

from release_target import RELEASE_TARGETS, check_executable, check_release_target, standalone_environment


def release_language(version):
    # These pre-rename downloads retain their original banner and init template.
    # New candidates, even when later promoted to rollback, must use the current name.
    legacy = {
        "snapshot-039c79b", "snapshot-10d9ee0", "snapshot-54c07c9", "snapshot-6196c60",
        "snapshot-69be123", "snapshot-765ef8d", "snapshot-80ce965", "snapshot-949caaa",
        "snapshot-97d00b2", "snapshot-9e1eecd", "snapshot-a301346", "snapshot-a697ef0",
        "snapshot-b1050d5", "snapshot-bf7427e", "snapshot-c234588", "snapshot-cad2e06",
        "snapshot-ce39be6", "snapshot-da4dbf1", "snapshot-ea3d704", "snapshot-f88c51a",
    }
    return "Sunbit" if version in legacy else "bit lang"


def archive_name(version, target):
    ext = ".zip" if target == "windows-x64" else ".tar.gz"
    return f"sunbit-{version}-{target}{ext}"


def standalone_name(version, target):
    return f"logq-{version}-{target}" + (".exe" if target == "windows-x64" else "")


def manifest_targets(local_target):
    # A two-file rehearsal must be explicitly requested. Never infer the
    # expected platforms from a downloaded (possibly incomplete) manifest.
    if local_target is None:
        return RELEASE_TARGETS
    if local_target not in RELEASE_TARGETS:
        raise ValueError(f"unknown local target: {local_target}")
    return (local_target,)


def check_assets(assets, version, *, local_target=None):
    targets = manifest_targets(local_target)
    names = {archive_name(version, target) for target in targets}
    names.update(standalone_name(version, target) for target in targets)
    checked = {}
    for row in (assets / "SHA256SUMS").read_text(encoding="ascii").splitlines():
        match = re.fullmatch(r"([a-f0-9]{64})  (.+)", row)
        if not match or match[2] not in names:
            raise ValueError(f"unexpected or duplicate candidate record: {row!r}")
        name = match[2]
        with (assets / name).open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != match[1]:
            raise ValueError(f"{name}: checksum differs from SHA256SUMS")
        names.remove(name)
        checked[name] = actual
    if names:
        raise ValueError(f"assets missing from SHA256SUMS: {sorted(names)}")
    return checked


def check_archive_programs(src, version, target, logq_digest, *, inspect_extra=None):
    """Use the same preflight in the sparse project and inventory jobs."""
    suffix = ".exe" if target == "windows-x64" else ""
    folder = PurePosixPath(f"sunbit-{version}-{target}")
    required = {folder / (name + suffix): name for name in ("bit", "goose", "logq", "packidx")}
    found = {}

    def inspect(path, regular, open_member, entry, *, executable=True):
        member = PurePosixPath(path)
        name = required.get(member)
        if name is None:
            if inspect_extra is not None:
                inspect_extra(member, regular, open_member, entry)
            return
        if name in found or not regular:
            raise ValueError(f"{path}: duplicate or non-regular program")
        if not executable:
            raise ValueError(f"{path}: missing owner execute permission")
        with open_member(entry) as stream:
            check_executable(stream, target, path)
            stream.seek(0)
            found[name] = hashlib.file_digest(stream, "sha256").hexdigest()

    if suffix:
        for item in src.infolist():
            kind = stat.S_IFMT(item.external_attr >> 16)
            inspect(item.filename, not item.is_dir() and kind in (0, stat.S_IFREG), src.open, item)
    else:
        for item in src:
            inspect(item.name, item.isfile(), src.extractfile, item, executable=item.mode & stat.S_IXUSR)
    archive = Path(src.filename if suffix else src.name)
    missing = set(required.values()) - found.keys()
    if missing:
        raise ValueError(f"{archive.name}: missing programs: {sorted(missing)}")
    if found["bit"] != found["goose"]:
        raise ValueError(f"{archive.name}: bit and goose differ")
    if found["logq"] != logq_digest:
        raise ValueError(f"{archive.name}: logq differs from the standalone download")


def run(argv, cwd, env, expected_code=0, timeout=180):
    # bit test launches another bit. Kill the whole invocation on timeout so
    # a blocked test worker cannot outlive the temporary package.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        with subprocess.Popen(argv, cwd=cwd, env=env, stdout=out, stderr=err,
                              start_new_session=os.name != "nt") as process:
            try:
                process.wait(timeout)
            except subprocess.TimeoutExpired as expired:
                # Python 3.10 (Ubuntu 22.04) has no exception notes. Keep the
                # TimeoutExpired and make the worker's last output visible there too.
                def note(message):
                    if hasattr(expired, "add_note"):
                        expired.add_note(message)
                    else:
                        print(message, file=sys.stderr)

                try:
                    if os.name == "nt":
                        taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
                        subprocess.run([taskkill, "/F", "/T", "/PID", str(process.pid)],
                                       capture_output=True, timeout=10, check=True)
                    else:
                        os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                except (OSError, subprocess.SubprocessError) as error:
                    note(f"could not terminate the process tree: {error}")
                finally:
                    process.kill()
                    process.wait()
                for name, stream in (("stdout", out), ("stderr", err)):
                    stream.seek(max(0, stream.seek(0, os.SEEK_END) - 4096))
                    note(f"{name} tail: {stream.read()!r}")
                raise
        out.seek(0)
        err.seek(0)
        result = subprocess.CompletedProcess(argv, process.returncode, out.read(), err.read())
    if expected_code is not None and result.returncode != expected_code:
        raise RuntimeError(f"{argv}: exit {result.returncode}\n{result.stdout!r}\n{result.stderr!r}")
    return result


def check_selected_archive(app, assets, work, name, env):
    directory = work / "one download"
    directory.mkdir()
    shutil.copyfile(assets / "SHA256SUMS", directory / "SHA256SUMS")
    archive = directory / name
    shutil.copyfile(assets / name, archive)
    args = [app, "--only", name, "SHA256SUMS"]
    original = run(args, directory, env)
    if original.stdout.splitlines() != [f"{name}: OK".encode()] or original.stderr:
        raise ValueError(f"selected original: {original}")
    with archive.open("r+b") as stream:
        first = stream.read(1)[0]
        stream.seek(0)
        stream.write(bytes([first ^ 1]))
    damaged = run(args, directory, env, expected_code=1)
    if damaged.stdout.splitlines() != [f"{name}: FAILED".encode()] or damaged.stderr:
        raise ValueError(f"selected damaged copy: {damaged}")
    print(f"sumcheck --only: {name} OK; damaged copy FAILED (exit 1)", flush=True)


def check_jit_resources(package, target, modules):
    # Developer builds can also resolve these files in their original build
    # tree. An incomplete download must fail even on the machine that built it.
    support = "tcclib/lib/libtcc1.a" if target == "windows-x64" else "tcclib/libtcc1.a"
    for member in (*modules, "tcclib/include/tccdefs.h", support):
        if not (package / member).is_file():
            raise ValueError(f"missing packaged file {member}")


def check_threaded_project(bit, work, env, target):
    project = work / "workers"
    empty_path = work / "empty tool path"
    empty_path.mkdir()
    cache = work / "thread cache"
    cache.mkdir()
    jit_env = {**env, "SUNBIT_HOME": str(cache), "GOOSE_HOME": str(cache),
               "PATH": str(empty_path), "GOOSE_CC": str(empty_path / "missing-cc")}
    run([bit, "init", project], work, jit_env)
    lock = project / "bit.lock"
    original = lock.read_bytes()
    handshake = """\
struct Reply { value: i64 }
thread_fn worker() {
    qput(Reply { value: qget<i64>() + 1 });
    qget<i64>();
}
fn answer() -> i64 {
    thread_spawn(worker);
    qput(41);
    return qget<Reply>().value;
}
"""
    stop = "thread_fn stop() { print(37); exit(37); }\n"
    (project / "main.goose").write_text("import os;\n" + handshake + stop + """\
fn main() {
    if args().len > 1 { thread_wait(thread_spawn(stop)); } else { print(answer()); }
}
""", encoding="utf-8")
    tests = project / "tests"
    tests.mkdir()
    passing = "tests/queue_test.goose"
    failing = "tests/exit_test.goose"
    (project / passing).write_text(handshake + "fn main() { assert(answer() == 42); }\n", encoding="utf-8")
    (project / failing).write_text("thread_fn stop() { exit(37); }\n"
                                   "fn main() { thread_wait(thread_spawn(stop)); }\n", encoding="utf-8")
    flags = ["--locked", "--offline"]
    def expect(command, environment, code, lines):
        result = run(command, project, environment, expected_code=code, timeout=30)
        if result.stdout.splitlines() != lines or result.stderr:
            raise ValueError(f"threaded project: {result}")

    command = [bit, "run", *flags]
    expect(command, jit_env, 0, [b"42"])
    expect([*command, "--", "worker-exit"], jit_env, 37, [b"37"])
    suite = [bit, "test", *flags, "--jit"]
    expect([*suite, passing], jit_env, 0, [f"ok {passing}".encode(), b"1 passed, 0 failed"])
    expect([*suite, failing], jit_env, 1, [f"FAIL {failing} (exit 37)".encode(), b"0 passed, 1 failed"])
    # Run the negative control after the cold-cache JIT invocations.
    refused = run([bit, "build", *flags], project, jit_env, expected_code=1)
    if b"missing-cc" not in refused.stderr:
        raise ValueError(f"expected a missing C compiler diagnostic: {refused}")

    binary = work / ("workers-native" + bit.suffix)
    run([bit, "build", *flags, "-o", binary], project, env)
    check_release_target(binary, target)
    native_env = standalone_environment()
    expect([binary], native_env, 0, [b"42"])
    expect([binary, "worker-exit"], native_env, 37, [b"37"])
    if lock.read_bytes() != original:
        raise ValueError("threaded project lock changed during offline acceptance")
    print("Threaded project: no-CC JIT and native printed 42 (exit 0) and 37 (exit 37); "
          "selected JIT tests reported pass and exit 37", flush=True)


def check_upgrade(bit, work, examples, target, env, *, previous_bit=None, source_version="snapshot-80ce965"):
    from packidx_cli import make_index
    work.mkdir()
    # Original locks shipped in snapshot-80ce965, independently of the candidate under test.
    locks = {"logq": "5f1ab633055d2d6f990d4fbc4ef95cec1e3d4a2aecbc962341c7c22d617a4340",
             "packidx": "df7d3fcfcce3e0838208a0f7a74f00522374d77f560f401c4389b0f783808d62"}
    env = {k: v for k, v in env.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="")
    sample = work / "sample.jsonl"
    sample.write_bytes(b'{"level":"error"}\n{"level":"info"}\n')
    index, offsets = make_index(work, "sha1", env)
    first, *_, last = sorted(offsets, key=lambda key: int(offsets[key]))
    cases = {
        "logq": [(["--level", level, "--count", sample], [count])
                 for level, count in (("error", b"1"), ("debug", b"0"))],
        "packidx": [([index, first, last], [offsets[first], offsets[last]])],
    }
    for name, queries in cases.items():
        project = work / name
        shutil.copytree(examples / name, project)
        lock = project / "bit.lock"
        original = lock.read_bytes()
        if hashlib.sha256(original).hexdigest() != locks[name]:
            raise ValueError(f"{name}: unexpected original lock in {source_version}")
        stages = [("upgrade", bit)]
        if previous_bit:
            stages = [("baseline", previous_bit), *stages, ("rollback", previous_bit)]
        sources = [project / "bit.project", *project.rglob("*.goose")]
        originals = {p: p.read_bytes() for p in sources}
        for stage, compiler in stages:
            cache = str(work / f"{name}-{stage}-cache")
            binary = work / (f"{stage}-{name}" + bit.suffix)
            run([compiler, "build", "--locked", "--offline", "-O2", "-o", binary], project,
                dict(env, SUNBIT_HOME=cache, GOOSE_HOME=cache))
            check_release_target(binary, target)
            if lock.read_bytes() != original or any(p.read_bytes() != data for p, data in originals.items()):
                raise ValueError(f"{stage} changed the original {name} source, manifest or lock")
            observed = []
            for args, expected in queries:
                result = run([binary, *args], work, standalone_environment())
                if result.stdout.splitlines() != expected or result.stderr:
                    raise ValueError(f"{name}: expected {expected!r} for {args}, got {result}")
                observed.extend(result.stdout.decode("ascii").splitlines())
            print(f"{stage.capitalize()} from {source_version}: {name} = {', '.join(observed)}, "
                  f"lock SHA-256 {locks[name]}", flush=True)


def check_registry_report(output, compare_previous):
    stages = ("baseline", "candidate", "rollback") if compare_previous else ("candidate",)
    kinds = ("path", "direct", "private", "public", "vendored")
    lines = output.splitlines()
    rows = [m.groups() for line in lines if (m := re.fullmatch(r"(\w+) (\w+) lock ([0-9a-f]{64}) offline OK", line))]
    if ([(stage, kind) for stage, kind, _ in rows] != [(s, k) for s in stages for k in kinds]
            or lines[-1:] != ["registry drill passed, original mirror settings restored"]):
        raise ValueError(f"incomplete Git registry drill for {stages}: {output}")
    for kind in kinds:
        if len({digest for _, case, digest in rows if case == kind}) != 1:
            raise ValueError(f"Git registry drill changed the {kind} lock")


def exercise(package, work, assets, target, version, digests, require_threaded_jit, require_package_scopes,
             upgrade_from, require_preview=False, previous_archive=None, require_countd=False, require_stop=False,
             require_concurrency=False, countd_baseline=None, vendor_sha256=None, require_reliability=False,
             stdlib_report=None, require_applications=False, require_registry=False, require_logstore=False,
             require_rest=False):
    suffix = ".exe" if target == "windows-x64" else ""
    bit = package / ("bit" + suffix)
    check_release_target(bit, target)
    logq_name = standalone_name(version, target)
    with (package / ("logq" + suffix)).open("rb") as packed:
        if hashlib.file_digest(packed, "sha256").hexdigest() != digests[logq_name]:
            raise ValueError(f"{logq_name}: downloaded executable differs from the copy in the archive")
    cache = work / "empty cache"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(SUNBIT_HOME=str(cache), GOOSE_HOME=str(cache), GIT_ALLOW_PROTOCOL="file")
    if target == "windows-x64":
        env["GOOSE_CC"] = "msvc"
    identity = run([bit, "version"], work, env).stdout.decode().strip()
    language = release_language(version)
    if not identity.startswith(f"{language} {version} ("):
        raise ValueError(f"expected {language} {version}, got {identity}")
    print(identity, flush=True)
    previous_bit = None
    previous_version = None
    if previous_archive:
        from release_preview import previous_package
        previous_version, old = previous_package(previous_archive, work / "rollback-toolchain", target)
        if require_reliability:
            from release_reliability import require_previous_reader
            require_previous_reader(previous_version, old)
        previous_bit = old / bit.name
        check_release_target(previous_bit, target)
        previous_id = run([previous_bit, "version"], work, env)
        prefix = f"{release_language(previous_version)} {previous_version} (".encode("ascii")
        if not previous_id.stdout.startswith(prefix) or previous_id.stderr:
            raise ValueError(f"unexpected rollback compiler: {previous_id}")
        check_upgrade(bit, work / "roundtrip", old / "examples", target, env,
                      previous_bit=previous_bit, source_version=previous_version)
        if countd_baseline:
            from release_preview import check_countd_rollback
            check_countd_rollback(previous_bit, bit, countd_baseline, package / "examples/countd",
                                 work / "countd rollback", env, target, previous_version, run)
    if stdlib_report is not None:
        from stdlib_contract import check_contract
        check_contract(bit, package / "stdlib", work / "standard library", previous_bit, stdlib_report)
    if require_applications:
        from release_applications import check_applications
        check_applications(bit, previous_bit, work / "applications", env, target, run)
    if require_logstore or require_rest:
        from release_preview import requires_workpool_copy
        workpool_copy = requires_workpool_copy(version, target, digests[archive_name(version, target)])
    if require_logstore:
        from release_reliability import check_logstore
        check_logstore(bit, previous_bit, work / "logstore", env, target, run, workpool_copy=workpool_copy)
    if require_rest:
        from release_rest import check_rest
        check_rest(bit, previous_bit, work / "rest", env, target, version, identity, run,
                   workpool_copy=workpool_copy, previous_version=previous_version)
    if require_registry:
        drill = package / "test/registry_release.py"
        if not drill.is_file():
            raise ValueError(f"missing packaged Git registry drill: {drill}")
        extra = ["--previous", previous_bit] if previous_bit else []
        result = run([sys.executable, "-I", "-B", "-u", drill, *extra], work, env, timeout=600)
        output = result.stdout.decode().strip()
        check_registry_report(output, previous_bit is not None)
        print(output, flush=True)
    if vendor_sha256 is not None:
        from release_vendor import check_dependencies
        for member in ("docs/design/sunbit-vendor.md", "bench/vendor_delivery_results.json"):
            if not (package / member).is_file():
                raise ValueError(f"missing offline vendor documentation: {member}")
        check_dependencies(bit, previous_bit, assets, vendor_sha256, work / "dependencies", target, env, run)
    if require_countd or require_stop or require_concurrency:
        here = Path(__file__).resolve().parent
        result = run([sys.executable, here / "countd_service.py", *(["--check-stop"] if require_stop else []),
                      *(["--check-concurrency"] if require_concurrency else []), "--exe", bit, "--target", target,
                      "--project", package / "examples/countd"], work, env, timeout=360)
        print(result.stdout.decode("utf-8", errors="replace"), end="", flush=True)
    if require_preview:
        for member in ("docs/design/sunbit-v1-review.md", "bench/sumcheck/README.md",
                       "bench/sumcheck/macos-arm64.json", "bench/sumcheck/windows-x64.json"):
            if not (package / member).is_file():
                raise ValueError(f"missing offline preview documentation: {member}")
        from release_preview import check_preview
        check_preview(bit, work, env, target, run)
    if upgrade_from:
        check_upgrade(bit, work / "upgrade", upgrade_from, target, env)
    require_package_scopes = require_package_scopes or require_reliability
    if require_threaded_jit or require_package_scopes:
        modules = ["stdlib/std.goose", "stdlib/os.goose"]
        if require_package_scopes:
            modules.append("stdlib/file.goose")
        check_jit_resources(package, target, modules)
    if require_threaded_jit:
        check_threaded_project(bit, work, env, target)
    if require_package_scopes:
        from release_package_scopes import check_package_scopes
        check_package_scopes(bit, work / "format 3", env, target, run, recovery=require_reliability)
    if require_reliability:
        from release_reliability import check_reliability
        previous = (previous_version, previous_bit) if previous_bit else None
        check_reliability(bit, previous, work / "reliability", env, target, run)
    project = work / "hello"
    run([bit, "init", project], work, env)
    lock = project / "bit.lock"
    original = lock.read_bytes()
    flags = ["--locked", "--offline"]
    run([bit, "check", *flags], project, env)
    hello = run([bit, "run", *flags], project, env)
    greeting = f"Hello, {language}!"
    if hello.stdout.splitlines() != [greeting.encode("ascii")]:
        raise ValueError(f"unexpected new project output: {hello.stdout!r}")

    tests = project / "tests"
    tests.mkdir()
    # Exercise the example in the documentation that came in this archive.
    guide = (package / "docs/packages.md").read_text(encoding="utf-8")
    section = guide.partition("\n### Testing an application\n")[2]
    section = re.split(r"^#{1,3} ", section, maxsplit=1, flags=re.MULTILINE)[0]
    example = re.search(r"^```goose\n(.+?)^```[ \t]*$", section, re.MULTILINE | re.DOTALL)
    if not example:
        raise ValueError("docs/packages.md: missing code example under 'Testing an application'")
    # The last candidate before file selection remains replayable with its original contract.
    selection = version != "snapshot-b1050d5"
    paths = ["tests/arithmetic_test.goose"]
    if selection:
        paths.append("tests/second_test.goose")
        (project / paths[1]).write_text("fn main() { assert(3 * 3 == 9); }\n", encoding="utf-8")
    (project / paths[0]).write_text(example[1], encoding="utf-8")
    if selection:
        listed = run([bit, "test", *flags, "--list"], project, env)
        if listed.stdout.splitlines() != [p.encode() for p in paths] or listed.stderr:
            raise ValueError(f"unexpected test list: {listed}")
        missing = "tests/missing_test.goose"
        denied = run([bit, "test", *flags, paths[0], missing], project, env, expected_code=1)
        if denied.stdout or f"test entry not found: {missing}".encode() not in denied.stderr:
            raise ValueError(f"missing test selection: {denied}")
    for backend in ("--jit", "--native"):
        result = run([bit, "test", *flags, backend], project, env)
        expected = [f"ok {p}".encode() for p in paths] + [f"{len(paths)} passed, 0 failed".encode()]
        if result.stdout.splitlines() != expected:
            raise ValueError(f"{backend}: {result.stdout!r}")
        if selection:
            single = run([bit, "test", *flags, backend, paths[1]], project, env)
            if single.stdout.splitlines() != [f"ok {paths[1]}".encode(), b"1 passed, 0 failed"]:
                raise ValueError(f"{backend} single test: {single}")
    if selection:
        print("bit test: --list in order; suite 2 passed and selection 1 passed on JIT and native; missing exit 1",
              flush=True)
    standalone = work / "standalone"
    standalone.mkdir()
    hello_app = project / ("hello" + suffix)
    run([bit, "build", *flags, "-o", hello_app], project, env)
    hello_app = hello_app.rename(standalone / hello_app.name)
    check_release_target(hello_app, target)
    if lock.read_bytes() != original:
        raise ValueError("project lock changed during check, run, test or build")
    print(f"New project: {greeting}; documented test passed on JIT and native", flush=True)

    source = package / "examples/sumcheck"
    original_lock = (source / "bit.lock").read_bytes()
    built = work / ("sumcheck" + suffix)
    run([bit, "build", *flags, "-O2", "-o", built], source, env)
    if (source / "bit.lock").read_bytes() != original_lock:
        raise ValueError("sumcheck lock changed during the offline build")
    app = built.rename(standalone / built.name)
    check_release_target(app, target)
    shutil.rmtree(cache)
    shutil.rmtree(package)
    shutil.rmtree(project)
    runtime_env = standalone_environment()
    native = run([hello_app], standalone, runtime_env)
    if native.stdout != hello.stdout or native.stderr:
        raise ValueError(f"relocated new project: {native.stdout!r}, {native.stderr!r}")
    result = run([app, assets / "SHA256SUMS"], standalone, runtime_env)
    expected = [f"{name}: OK".encode() for name in digests]
    if result.stdout.splitlines() != expected or result.stderr:
        raise ValueError(f"standalone sumcheck: {result.stdout!r}, {result.stderr!r}")
    print(result.stdout.decode().strip(), flush=True)
    if require_preview:
        from release_preview import check_parallel_sumcheck
        check_parallel_sumcheck(app, assets, work, runtime_env, expected, run)
    if selection:
        check_selected_archive(app, assets, work, archive_name(version, target), runtime_env)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--assets", required=True, type=Path)
    parser.add_argument("--platform", required=True, choices=RELEASE_TARGETS)
    parser.add_argument("--local-pair", action="store_true",
                        help="rehearse with only this platform's archive and logq in SHA256SUMS")
    parser.add_argument("--version", required=True)
    parser.add_argument("--require-threaded-jit", action="store_true",
                        help="require the compiler-free threaded project contract in this candidate")
    parser.add_argument("--require-package-scopes", action="store_true",
                        help="require format 3 locks, signed registry selection and linear handle bundles")
    parser.add_argument("--stdlib-report", type=Path,
                        help="require the public standard library contract and write its migration report")
    parser.add_argument("--require-reliability", action="store_true",
                        help="require package scopes, restore, lifecycle, report, Reader and SQLite checks")
    parser.add_argument("--require-applications", action="store_true",
                        help="test library creation, offline docs, SQLite upgrades and clients without TLS")
    parser.add_argument("--require-registry", action="store_true",
                        help="run the packaged Git registry drill, including rollback with --previous-archive")
    parser.add_argument("--require-logstore", action="store_true",
                        help="verify thread diagnostics, projtest deadlines and the locked SQLite HTTP service")
    parser.add_argument("--require-rest", action="store_true",
                        help="check REST ABI, workpool, CRUD and Git consumers, plus rollback with --previous-archive")
    parser.add_argument("--upgrade-from", type=Path, metavar="EXAMPLES",
                        help="rebuild logq and packidx from the original snapshot-80ce965 examples directory")
    parser.add_argument("--require-preview", action="store_true",
                        help="require ordered parallel checksums, pre-await bundle unpacking and CLI/LSP parity")
    parser.add_argument("--require-concurrency", action="store_true", help="verify bounded concurrent connections in countd")
    parser.add_argument("--require-stop", action="store_true", help="verify OS stop handling in the packaged countd")
    parser.add_argument("--require-countd", action="store_true", help="exercise the packaged TCP service project")
    parser.add_argument("--previous-archive", type=Path, help="pinned accepted toolchain archive for upgrade and rollback")
    parser.add_argument("--vendor-sha256", help="require a verified vendor handoff and packaged dependency checks")
    parser.add_argument("--countd-baseline", type=Path, help="original finite countd project for a three-stage rollback check")
    args = parser.parse_args()
    if args.vendor_sha256 is not None and not re.fullmatch("[a-f0-9]{64}", args.vendor_sha256):
        parser.error("--vendor-sha256 requires the SHA-256 of the cross-runner test archive")
    if args.countd_baseline and not args.previous_archive:
        parser.error("--countd-baseline requires --previous-archive")
    # Accepted archives have canonical names verified by previous_package.
    # A second copy of the candidate is not an upgrade or a rollback.
    candidate = archive_name(args.version, args.platform)
    if args.previous_archive and args.previous_archive.name == candidate:
        parser.error("--previous-archive requires a different toolchain version")
    assets = args.assets.resolve()
    digests = check_assets(assets, args.version, local_target=args.platform if args.local_pair else None)
    if args.local_pair:
        print(f"Local rehearsal for {args.platform} only (two files)", flush=True)
    archive = assets / candidate
    logq_digest = digests[standalone_name(args.version, args.platform)]
    with tempfile.TemporaryDirectory(prefix="sunbit consumer ") as tmp:
        work = Path(tmp)
        if archive.suffix == ".zip":
            with zipfile.ZipFile(archive) as src:
                check_archive_programs(src, args.version, args.platform, logq_digest)
                src.extractall(work)
        else:
            with tarfile.open(archive) as src:
                check_archive_programs(src, args.version, args.platform, logq_digest)
                src.extractall(work, filter="data")
        package = work / f"sunbit-{args.version}-{args.platform}"
        exercise(package, work, assets, args.platform, args.version, digests,
                 args.require_threaded_jit, args.require_package_scopes, args.upgrade_from, args.require_preview,
                 args.previous_archive, args.require_countd, args.require_stop, args.require_concurrency,
                 args.countd_baseline, args.vendor_sha256, require_reliability=args.require_reliability,
                 stdlib_report=args.stdlib_report, require_applications=args.require_applications,
                 require_registry=args.require_registry, require_logstore=args.require_logstore,
                 require_rest=args.require_rest)


if __name__ == "__main__":
    main()

"""Exercise Sunbit project selection from outside the example source trees."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from packidx_cli import EXE_SUFFIX, make_index, run as run_process

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def check_execution(bit, work, manifest, cases, env):
    project = manifest.parent
    commands = [
        (work, [bit, "run", project / "main.goose", "--"]),
        (work, [bit, "run", "--project", manifest, "--"]),
        (project, [bit, "run", "--"]),
    ]
    for label, cwd, args in (("file", work, [project / "main.goose"]),
                             ("explicit", work, ["--project", manifest]),
                             ("implicit", project, [])):
        binary = f"{project.name}-{label}{EXE_SUFFIX}"
        run_process([bit, "build", *args, "-o", binary], cwd=cwd, env=env)
        commands.append((work, [cwd / binary]))
    for cwd, command in commands:
        for args, status, expected in cases:
            # Both source selection and the application's data path are relative
            # to real directories, and only the second one follows the caller.
            relative = [os.path.relpath(arg, cwd) if isinstance(arg, Path) else arg for arg in args]
            result = run_process([*command, *relative], cwd=cwd, env=env, code=status)
            assert (result.stdout, result.stderr) == (expected, b""), (command, result)


def check_init_with_tests(bit, work, env):
    def init(*args, cwd=work, code=0):
        return run_process([bit, "init", *args], cwd=cwd, env=env, code=code)

    def snapshot(folder):
        def read(path):
            if path.is_symlink():
                return path.readlink()
            return None if path.is_dir() else path.read_bytes()

        return {p.relative_to(folder).as_posix(): read(p) for p in folder.rglob("*")}

    # Identical basenames let us compare the entire winning template after
    # a race, including the manifest, lock bytes, and directory layout.
    app = {"main.goose", "bit.project", "bit.lock"}
    library = {"calc.goose", "bit.project", "bit.lock", "tests", "tests/calc_test.goose"}
    tested = app | {"logic.goose", "tests", "tests/logic_test.goose"}
    with_tests = ("--with-tests",)
    lib = ("--lib", "--name", "calc")
    # This library competes for the same module and test as the application.
    shared_lib = ("--lib", "--name", "logic")
    templates = {}
    for parent, options, expected in (("plain", (), app), ("lib", lib, library),
                                      ("shared", shared_lib, tested - {"main.goose"}), ("tested", with_tests, tested)):
        root = work / parent / "中文 app"
        root.parent.mkdir()
        init(*options, root)
        templates[options] = snapshot(root)
        assert set(templates[options]) == expected, templates[options].keys()
    for name in ("bit.lock", "bit.project"):
        assert templates[with_tests][name] == templates[()][name]
    if os.name == "posix":
        # The kernel follows the symlink before '..', whereas --project
        # normalizes both components away. Never create a different project
        # from the one a subsequent command would find by this spelling.
        paths = work / "paths"
        child = paths / "inner" / "child"
        child.mkdir(parents=True)
        (paths / "alias").symlink_to(child, target_is_directory=True)
        init(*with_tests, paths / "app")
        for base in ("app", "new"):
            for options in ((), with_tests, lib):
                before = snapshot(paths)
                error = init(*options, "alias/../" + base, cwd=paths, code=1)
                assert b"--project" in error.stderr, error
                assert snapshot(paths) == before
        for target in ("alias/linked", "inner/child/../sibling"):
            init(*with_tests, target, cwd=paths)
            result = run_process([bit, "run", "--project", target + "/bit.project",
                                  "--locked", "--offline"], cwd=paths, env=env)
            assert result.stdout == b"42\n", result
    assert b"--with-tests" in init("--help").stdout
    for shell in ("bash", "zsh", "fish", "powershell"):
        script = run_process([bit, "completion", shell], cwd=work, env=env).stdout
        assert any(b"init" in line and b"with-tests" in line for line in script.splitlines()), shell

    for args in (("--lib",), ("--name", "calc"), lib, with_tests, ("--other",), ("extra",)):
        for options in ((*with_tests, *args), (*args, *with_tests)):
            assert b"usage:" in init("unused", *options, code=1).stderr
            assert not (work / "unused").exists()

    root = work / "occupied" / "中文 app"
    root.mkdir(parents=True)
    data = b"keep\0\xff\r\n"
    (root / "README.md").write_bytes(data)
    tests = root / "tests"

    def reject():
        before = snapshot(root)
        init(*with_tests, cwd=root, code=1)
        assert snapshot(root) == before, before.keys()

    tests.write_bytes(data)
    reject()
    tests.unlink()
    if os.name == "posix":
        outside = work / "outside"
        outside.mkdir()
        tests.symlink_to(outside, target_is_directory=True)
        reject()
        assert not list(outside.iterdir())
        tests.unlink()
    tests.mkdir()
    (tests / "notes.txt").write_bytes(data)
    conflicts = (tested - {"tests"}) | {"main.build", "logic.build", "tests/logic_test.build", ".bit.edit.pending"}
    for name in sorted(conflicts):
        path = root / name
        path.write_bytes(data)
        reject()
        path.unlink()
        path.mkdir()
        reject()
        path.rmdir()
        if os.name == "posix":
            path.symlink_to(outside / "missing")
            reject()
            assert not list(outside.iterdir())
            path.unlink()

    if os.name == "posix":
        import resource
        import signal

        # Also force a late failure when opening the nested test file.
        if os.geteuid() != 0:
            tests.chmod(0o555)
            try:
                reject()
            finally:
                tests.chmod(0o755)

        def short_write(limit, action):
            def configure():
                resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
                signal.signal(signal.SIGXFSZ, action)
            return configure

        # Fail in the first file and then in the lock. With the default signal
        # disposition the OS can kill the writer before it gets to roll back.
        before = snapshot(root)
        for limit, action in ((8, signal.SIG_IGN), (80, signal.SIG_IGN), (80, signal.SIG_DFL)):
            for target in (root, work / "partial"):
                result = subprocess.run([bit, "init", *with_tests, target], cwd=work, env=env, capture_output=True,
                                        preexec_fn=short_write(limit, action), timeout=30)
                codes = (1, -signal.SIGXFSZ) if action == signal.SIG_DFL else (1,)
                assert result.returncode in codes and b"could not write" in result.stderr, result
                assert snapshot(root) == before and not (work / "partial").exists()

        # An early-exiting reader must not interrupt cleanup of a failed write.
        reader, writer = os.pipe()
        os.close(reader)
        with os.fdopen(writer, "wb") as closed_pipe:
            result = subprocess.run([bit, "init", *with_tests, "partial"], cwd=work, env=env,
                                    stderr=closed_pipe, preexec_fn=short_write(80, signal.SIG_IGN), timeout=30)
        assert result.returncode in (1, -signal.SIGPIPE), result
        assert not (work / "partial").exists()

    saved = snapshot(root)
    init(root, *with_tests)
    assert snapshot(root) == saved | templates[with_tests]
    reject()

    for i, other in enumerate((with_tests, (), lib, shared_lib)):
        race = work / f"race-{i}" / "中文 app"
        race.mkdir(parents=True)
        (race / "README.md").write_bytes(data)
        procs = []
        try:
            for flags in (with_tests, other):
                procs.append(subprocess.Popen([bit, "init", *flags], cwd=race, env=env,
                                              stdout=subprocess.PIPE, stderr=subprocess.PIPE))
            results = [p.communicate(timeout=30) for p in procs]
            codes = [p.returncode for p in procs]
            assert sorted(codes) == [0, 1], results
            winner = (with_tests, other)[codes.index(0)]
            assert snapshot(race) == templates[winner] | {"README.md": data}, results
        finally:
            for p in procs:
                if p.poll() is None:
                    p.kill()
                p.communicate()


def check_init(bit, work, env):
    help_text = run_process([bit, "init", "--help"], cwd=work, env=env).stdout
    assert b"usage: bit init [DIRECTORY]" in help_text
    assert run_process([bit, "help", "init"], cwd=work, env=env).stdout == help_text
    project = work / "示例 app"
    run_process([bit, "init", project.name], cwd=work, env=env)
    files = {p.name: p.read_bytes() for p in project.iterdir()}
    assert set(files) == {"bit.project", "bit.lock", "main.goose"}, files.keys()
    assert json.loads(files["bit.lock"]) == {
        "format": 1, "project": {"name": project.name, "entry": "main.goose"},
        "roots": [], "packages": [],
    }
    assert not Path(env["SUNBIT_HOME"]).exists()
    denied = run_process([bit, "init"], cwd=project, env=env, code=1)
    assert b"main.goose" in denied.stderr, denied
    assert {p.name: p.read_bytes() for p in project.iterdir()} == files

    flags = ["--locked", "--offline"]
    run_process([bit, "check", *flags], cwd=project, env=env)
    output = run_process([bit, "run", *flags], cwd=project, env=env).stdout
    binary = work / ("hello" + EXE_SUFFIX)
    run_process([bit, "build", *flags, "-o", binary], cwd=project, env=env)
    assert run_process([binary], cwd=work, env=env).stdout == output == b"Hello, bit lang!\n"
    (project / "bit.lock").unlink()
    run_process([bit, "lock", "--offline"], cwd=project, env=env)
    assert (project / "bit.lock").read_bytes() == files["bit.lock"]

    target = work / "existing"
    target.mkdir()
    data = b"keep\0\xff\r\n"
    (target / "README.md").write_bytes(data)
    for name in (*files, ".bit.edit.pending"):
        occupied = target / name
        occupied.write_bytes(data)
        denied = run_process([bit, "init"], cwd=target, env=env, code=1)
        assert name.encode() in denied.stderr, denied
        assert {p.name: p.read_bytes() for p in target.iterdir()} == {"README.md": data, name: data}
        occupied.unlink()
    occupied_dir = target / "bit.project"
    occupied_dir.mkdir()
    run_process([bit, "init"], cwd=target, env=env, code=1)
    assert occupied_dir.is_dir() and {p.name for p in target.iterdir()} == {"bit.project", "README.md"}
    occupied_dir.rmdir()
    if os.name != "nt":
        import resource
        import signal

        unsupported = r"literal\backslash"
        denied = run_process([bit, "init", unsupported], cwd=work, env=env, code=1)
        assert b"literal backslash" in denied.stderr and not (work / unsupported).exists()

        alias = work / unsupported
        alias.symlink_to(target, target_is_directory=True)
        denied = run_process([bit, "init", alias / "child"], cwd=work, env=env, code=1)
        assert b"literal backslash" in denied.stderr and not (target / "child").exists()
        alias.unlink()

        def limit_writes():
            resource.setrlimit(resource.RLIMIT_FSIZE, (8, 8))
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)

        short = subprocess.run([bit, "init", "short-write"], cwd=work, env=env, capture_output=True,
                               timeout=30, preexec_fn=limit_writes)
        assert short.returncode == 1 and b"could not write main.goose" in short.stderr, short
        assert not (work / "short-write").exists()
        link = target / "bit.lock"
        link.symlink_to(target / "missing")
        run_process([bit, "init"], cwd=target, env=env, code=1)
        assert link.is_symlink() and not link.exists()
        assert {p.name for p in target.iterdir()} == {"bit.lock", "README.md"}
        link.unlink()
    commands = [subprocess.Popen([bit, "init"], cwd=target, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
    for proc in commands:
        proc.communicate(timeout=30)
    assert sorted(proc.returncode for proc in commands) == [0, 1]
    run_process([bit, "check", *flags], cwd=target, env=env)
    assert (target / "README.md").read_bytes() == data
    for args in (["unused", "extra"], ["--offline"], ["missing/child"]):
        run_process([bit, "init", *args], cwd=work, env=env, code=1)
    assert not (work / "unused").exists() and not (work / "missing").exists()


def check(bit, work):
    env = {**os.environ, "SUNBIT_HOME": str(work / "cache")}
    env.pop("SUNBIT_CACHE_DIR", None)

    def run(*args, status=0):
        proc = subprocess.run([bit, *args], cwd=work, capture_output=True, text=True,
                              encoding="utf-8", env=env)
        assert proc.returncode == status, (args, proc.returncode, proc.stdout, proc.stderr)
        return proc

    def manifest(name):
        return f'format = 1;\nname = "{name}";\nentry = "main.goose";\n'

    def example(name, paths=""):
        root = work / f"{name} project"
        shutil.copytree(EXAMPLES / name, root, ignore=shutil.ignore_patterns("bit.lock", ".bit.lock.guard"))
        path = root / "bit.project"
        config = manifest(name) + paths
        path.write_text(config, encoding="utf-8")
        missing = run("check", "--project", path, status=1)
        assert "bit.lock" in missing.stderr and "run bit lock" in missing.stderr, missing
        run("lock", "--offline", "--project", path)
        run("check", "--offline", "--project", path.relative_to(work))
        run_process([bit, "check", "--offline"], cwd=root, env=env)
        run("check", "--offline", root / "main.goose")
        return root, path, config

    check_init(bit, work, env)
    check_init_with_tests(bit, work, env)
    # The directory is a host path. The manifest entry is a portable
    # project path. Both spellings of the entry must reuse the same lock.
    host = work / ("mixed paths" if os.name == "nt" else r"host\directory")
    (host / "app").mkdir(parents=True)
    (host / "app/main.goose").write_text("fn main() {}\n")
    portable = host / "bit.project"
    body = manifest("portable").replace("main.goose", "app/main.goose")
    portable.write_text(body)
    run("lock", "--offline", "--project", portable)
    locked = (host / "bit.lock").read_bytes()
    assert json.loads(locked)["project"]["entry"] == "app/main.goose"
    portable.write_text(body.replace("app/main.goose", r"app\\main.goose"))
    run("check", "--locked", "--offline", "--project", portable)
    assert (host / "bit.lock").read_bytes() == locked
    _, logq, _ = example("logq")
    records = work / "input.jsonl"
    records.write_bytes(b'{"level":"ok"}\n{"level":"ok"}\n')
    check_execution(bit, work, logq, [(["--count", records], 0, b"2\n")], env)
    root, path, config = example("packidx", 'paths = [["packindex", "packindex"], ["unused", "missing"]];\n')
    index, offsets = make_index(work, "sha1", env)
    oid, offset = next(iter(offsets.items()))
    check_execution(bit, work, path, [([index, oid], 0, offset + b"\n"),
                                     ([index, "0" * 40], 1, b"-\n")], env)

    child = root / "subdirectory"
    child.mkdir()
    missing = run_process([bit, "check"], cwd=child, env=env, code=1)
    assert b"bit.project" in missing.stderr, missing
    # Supplying a file always selects file mode, even beside a broken manifest.
    path.write_text("malformed!", encoding="utf-8")
    run_process([bit, "check", "main.goose"], cwd=root, env=env)

    # The example originally declared the same path in its entry file. Now
    # only the manifest knows that its package lives outside the source tree.
    entry = root / "main.goose"
    original = entry.read_text(encoding="utf-8")
    assert 'import packindex from "./packindex";' in original
    entry.write_text(original.replace(' from "./packindex"', ''), encoding="utf-8")
    (root / "packindex").rename(work / "package source")
    config = config.replace('"packindex", "packindex"', '"packindex", "../package source"')
    path.write_text(config, encoding="utf-8")
    stale = run("check", "--project", path, status=1)
    assert "stale" in stale.stderr and "packindex" in stale.stderr, stale
    run("lock", "--project", path)
    run("check", "--roundtrip", "--project", path)
    mixed = run("check", "--project", path, entry, status=1)
    assert "--project" in mixed.stderr and "input files" in mixed.stderr, mixed

    def invalid(contents, message, file, line=None):
        path.write_text(contents, encoding="utf-8")
        result = run("check", "--project", path, "--diagnostics", "json", status=1)
        diagnostics = json.loads(result.stdout)
        assert any(message in d["message"] and Path(d["file"]).resolve() == file.resolve()
                   and (line is None or d.get("line") == line) for d in diagnostics), diagnostics

    entry.write_text(original, encoding="utf-8")
    invalid(config, path.as_posix() + ":4", entry, 2)
    invalid(config.replace("main.goose", "absent.goose"), "absent.goose", path, 3)
    invalid(config.replace('["unused", "missing"]', '\n["packindex", "missing"]'),
            "duplicate package", path, 5)
    invalid(config.replace('"unused"', '"if"'), "invalid import name", path, 4)
    invalid(config.replace('format = 1', 'format = 99'), "format", path, 1)
    invalid(config.replace('name = "packidx";', ''), "missing project key name", path)
    invalid(config + 'entry = "extra";\n', "given twice", path, 5)
    invalid(config + '\0ignored = 0;', "NUL", path, 5)

    # Verify a transitive requirement relative to its own directory, including
    # its diagnostic when only the manifest (not the root source) declares it.
    (root / "modules").mkdir()
    entry.write_text("import .modules.reader;\nfn main() {}\n", encoding="utf-8")
    module = root / "modules/reader.goose"
    module.write_text('import packindex from "../../package source";\n', encoding="utf-8")
    path.write_text(config, encoding="utf-8")
    run("check", "--project", path)
    module.write_text('import packindex from "./other";\n', encoding="utf-8")
    invalid(config, path.as_posix() + ":4", module, 1)

    git_source = work / "git package"
    git_source.mkdir()
    (git_source / "greet.goose").write_text("namespace greet;\nfn value() -> i64 { return 19; }\n",
                                            encoding="utf-8")
    for args in (["init", "-q"], ["add", "greet.goose"],
                 ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "library"],
                 ["tag", "edition@1"]):
        run_process(["git", *args], cwd=git_source, env=env)
    url = git_source.as_uri()
    entry.write_text("import greet;\nfn main() { print(greet::value()); }\n", encoding="utf-8")
    git_config = manifest("gitapp") + f'git = [["greet", "{url}", "edition@1"]];\n'
    path.write_text(git_config, encoding="utf-8")
    missing = run("check", "--project", path, "--offline", status=1)
    assert "stale" in missing.stderr, missing
    run("lock", "--project", path)
    assert run("run", "--project", path).stdout == "19\n"
    assert run("run", "--project", path, "--offline").stdout == "19\n"
    invalid(git_config + 'paths = [["greet", "dep"]];', "duplicate package", path, 5)
    invalid(git_config.replace(url, "https://user:sample@example.invalid/lib"),
            "credential helper", path, 4)
    invalid(git_config.replace(', "edition@1"', ''), "git entries", path, 4)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit project CLI checks passed")

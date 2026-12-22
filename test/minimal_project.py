"""Exercise verified full and minimal installations on the target host."""
from contextlib import closing
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory

from countd_service import request, server
from release_project import run
from release_target import check_release_target

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from lsp_protocol import Client, uri_of


FLAGS = ["--locked", "--offline"]
HELLO = [b"Hello, Sunbit!"]


def environment(home, *, native=False):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("SUNBIT_", "GOOSE_", "GIT_", "LD_", "DYLD_", "XDG_"))}
    env.update(HOME=str(home), USERPROFILE=str(home), SUNBIT_HOME=str(home), GOOSE_HOME=str(home),
               GIT_ALLOW_PROTOCOL="", GIT_CONFIG_NOSYSTEM="1", GIT_TERMINAL_PROMPT="0")
    if not native:
        env.update(PATH="", GOOSE_CC=str(home / "missing-cc"))
    return env


def expect(command, cwd, env, lines):
    result = run(command, cwd, env)
    if result.stdout.splitlines() != lines or result.stderr:
        raise ValueError(f"unexpected output: {result}")


def snapshot(folder):
    return {p.relative_to(folder): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def growth(before, folder):
    # The first run may create files but must never edit the initialized project.
    after = snapshot(folder)
    if any(after.get(name) != data for name, data in before.items()):
        raise ValueError(f"first run changed an existing file under {folder}")
    return sum(len(data) for name, data in after.items() if name not in before)


def first_run(bit, work):
    work.mkdir()
    cache, project = work / "cache", work / "hello"
    cache.mkdir()
    env = environment(cache)
    run([bit, "init", project], work, env)
    initial, inputs = snapshot(cache), snapshot(project)
    expect([bit, "run", *FLAGS], project, env, HELLO)
    return {"cache_bytes": growth(initial, cache), "project_bytes": growth(inputs, project)}


def check_lsp(bit, project, env):
    uri = uri_of(project / "main.goose")
    with closing(Client(bit, project, env=env)) as client:
        client.request("initialize", {"processId": None, "rootUri": uri_of(project), "capabilities": {}})
        client.send("initialized", {}, request=False)
        client.send("textDocument/didOpen", {"textDocument": {
            "uri": uri, "languageId": "goose", "version": 1,
            "text": "fn main() { print(missing_name); }\n"}}, request=False)
        client.diagnostics_for(uri, lambda errors: any("missing_name" in e["message"] for e in errors))
        client.send("textDocument/didChange", {
            "textDocument": {"uri": uri, "version": 2},
            "contentChanges": [{"text": (project / "main.goose").read_text(encoding="utf-8")}]}, request=False)
        client.diagnostics_for(uri, lambda errors: not errors)
        client.shutdown()


def check_install(bit, project, target, jit, native):
    run([bit, "check", *FLAGS], project, jit)
    tests = project / "tests"
    tests.mkdir()
    (tests / "smoke_test.goose").write_bytes(b"fn main() {\n    assert(1 + 1 == 2);\n}\n")
    expect([bit, "format", "--check", "."], project, jit, [])
    expect([bit, "test", *FLAGS, "--jit"], project, jit, [b"ok tests/smoke_test.goose", b"1 passed, 0 failed"])
    check_lsp(bit, project, jit)
    denied = run([bit, "build", *FLAGS], project, jit, expected_code=1)
    if b"missing-cc" not in denied.stderr:
        raise ValueError(f"expected unavailable C toolchain: {denied}")
    app = project.parent / ("hello-native" + bit.suffix)
    run([bit, "build", *FLAGS, "-o", app], project, native)
    check_release_target(app, target)
    expect([app], project, jit, HELLO)


def check_loopback(bit, project, target, jit, native):
    app = project.parent / ("countd-native" + bit.suffix)
    run([bit, "build", *FLAGS, "-o", app], project, native)
    check_release_target(app, target)
    for command in ([bit, "run", *FLAGS, "--", "1"], [app, "1"]):
        with server(command, project, jit) as (child, address):
            request(address, [bytes(range(16))], 16)
            out, err = child.communicate(timeout=15)
            if child.returncode or out.splitlines() != [b"STOP 1 0"] or err:
                raise ValueError(f"loopback: {command}, {child.returncode}, {out!r}, {err!r}")


def check_optional(bit, full_bit, work, env):
    source = work / "optional.goose"
    for name in ("gfx", "physics"):
        source.write_text(f"import {name}; fn main() {{}}\n", encoding="utf-8")
        for driver in (bit, full_bit, bit):
            args = [driver, "check", "--offline", source]
            if driver == full_bit:
                expect(args, work, env, [])
            else:
                denied = run(args, work, env, expected_code=1)
                if f"package {name} ".encode() not in denied.stderr or b"--offline fetches nothing" not in denied.stderr:
                    raise ValueError(f"unexpected optional package diagnostic: {denied}")


def exercise(full: Path, minimal: Path, target: str, version: str, root: Path) -> dict:
    """The caller supplies two verified temporary installations and a fresh work directory."""
    full, minimal, root = full.resolve(), minimal.resolve(), root.resolve()
    exe = "bit.exe" if target == "windows-x64" else "bit"
    result = {}
    for label, package in (("full", full), ("minimal", minimal)):
        bit = package / exe
        check_release_target(bit, target)
        result[label] = first_run(bit, root / label)
        banner = run([bit, "version"], root, environment(root / label / "cache")).stdout
        if not banner.startswith(f"Sunbit {version} ".encode()):
            raise ValueError(f"unexpected {label} version: {banner!r}")

    project = root / "minimal" / "hello"
    service = root / "countd"
    shutil.copytree(full / "examples/countd", service)
    locks = {p / "bit.lock": (p / "bit.lock").read_bytes() for p in (project, service)}
    jit = environment(root / "minimal" / "cache")
    native = environment(root / "native-cache", native=True)
    # Keep the old installation path absent while exercising the relocated driver.
    with TemporaryDirectory(dir=minimal.parent) as temp:
        moved = minimal.rename(Path(temp) / "moved sdk")
        try:
            bit = moved / exe
            expect([bit, "run", *FLAGS], project, jit, HELLO)
            check_install(bit, project, target, jit, native)
            check_optional(bit, full / exe, root, jit)
            check_loopback(bit, service, target, jit, native)
        finally:
            moved.rename(minimal)

    for driver in (full / exe, minimal / exe):
        expect([driver, "run", *FLAGS], project, jit, HELLO)
        run([driver, "check", *FLAGS], service, jit)
        if any(lock.read_bytes() != data for lock, data in locks.items()):
            raise ValueError("installation switch changed the project lock")
    return result

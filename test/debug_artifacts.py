"""Verify the private handoff from a real native test build. No debugger is needed."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from threading import Timer

from release_project import run

WINDOWS = os.name == "nt"
BINARY = "test-program.exe" if WINDOWS else "test-program"
ENTRY = "tests/area_test.goose"
TEST = """import os;
import calc;
import other.calc;
fn main() {
    assert(write_file("executed", "yes"));
    assert(calc::area(6, 7) == other::area(6, 7));
}
"""
LIB = """namespace calc;
fn area(w: i64, h: i64) -> i64 {
    let a = w * h;
    return a;
}
"""


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def setup(bit, work, env):
    project = work / "调试 工程"
    run([bit, "init", project.name], work, env)
    libs = []
    for name, folder in [("calc", "计算 库"), ("other", "同名 库")]:
        run([bit, "init", "--lib", "--name", name, folder], work, env)
        package = work / folder
        lib = package / "calc.goose"
        lib.write_text(LIB.replace("namespace calc;", f"namespace {name};"))
        libs.append(lib)
        run([bit, "add", name, "--test", "--path", "../" + folder, "--offline"], project, env)
    test = project / ENTRY
    test.parent.mkdir()
    test.write_text(TEST)
    if not WINDOWS:
        (test.parent / "中文:空 格_test.goose").write_text(TEST)
    run([bit, "lock", "--offline"], project, env)
    return project, *libs


def command(bit, location="@calc/calc.goose:3", test=ENTRY):
    return [bit, "--sunbit-debug-artifacts", "--json=1", "--test", test,
            "--break", location, "--watch", "w,h,a", "--timeout-ms", "120000"]


def failure(raw, code, outcome):
    require(raw.endswith(b"\n") and raw.count(b"\n") == 1 and len(raw) <= 16384, raw[:256])
    report = json.loads(raw.decode())
    require(code == (2 if outcome in ("invalid_request", "unsupported_source_path") else 1), (code, report))
    require(report["format"] == 1 and report["outcome"] == outcome and report["observation"] == "none"
            and report["stops"] == [] and not report.get("changes")
            and report["program"] == {"state": "not_started"}
            and report["cleanup"] in ("confirmed", "not_needed"), report)


@contextmanager
def session(args, cwd, env):
    # Start multiple builds before reading the first result. Bound even a
    # blocked readline, e.g. if a driver incorrectly holds test.lock at ready.
    with TemporaryFile() as log, subprocess.Popen(args, cwd=cwd, env=env, stderr=log,
                                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE) as p:
        deadline = Timer(150, p.kill)
        deadline.start()
        try:
            yield p
        except BaseException:
            p.kill()
            p.wait()
            log.seek(0)
            print(args, log.read()[-2048:], file=sys.stderr)
            raise
        finally:
            deadline.cancel()
            if p.poll() is None:
                p.kill()


def ready(p, app, cache, expected, inputs, entry=ENTRY, embedded=None):
    raw = p.stdout.readline()
    require(raw, "build exited without a handoff")
    msg = json.loads(raw)
    require(msg.get("stage") == "ready" and Path(msg["source"]) == expected, msg)
    directory = Path(msg["directory"])
    require(msg["id"] and directory.name == "debug-" + msg["id"]
            and directory.resolve().parent.parent == cache / "build/prog", msg)
    manifest = json.loads((directory / "manifest.json").read_bytes())
    require(manifest["id"] == msg["id"] and manifest["test"] == entry and manifest["flags"] == ["-g", "-O0"]
            and Path(manifest["cache"]) == cache and Path(manifest["project"]) == app / "bit.project"
            and all(manifest[k] for k in ("compiler", "runtime", "platform")), manifest)
    require(("SunbitDebugBuildId:" + msg["id"] + ":").encode() in (directory / BINARY).read_bytes(), msg)
    require(manifest["locked"] and manifest["offline"] and manifest["watch"] == ["w", "h", "a"]
            and manifest["link"] and len(manifest["graph_sha256"]) == 64, msg)
    named = [s for s in manifest["sources"] if s["name"]]
    sources = {s["name"]: Path(s["path"]) for s in named}
    require(len(sources) == len(named), named)
    for name, path in inputs.items():
        require(sources.get(name) == path, (name, sources))
    for key in ("inputs", "outputs"):
        files = {Path(item["path"]): item["sha256"] for item in manifest[key]}
        require(len(files) == len(manifest[key]), key)
        for path, sha in files.items():
            require(path.is_absolute() and (digest(path) == sha if sha else not path.exists()), (path, sha))
        if key == "inputs":
            required = {*inputs.values(), app / "main.goose", app / "bit.project", app / "bit.lock"}
            if embedded:
                require(any(path.resolve() == embedded for path in files), embedded)
        else:
            required = {directory / BINARY, directory / "obj/test.c", directory / "obj/test.debug.json",
                        symbol(directory)}
            require(all(sha and path.resolve().is_relative_to(directory) for path, sha in files.items()), files)
        require(required <= files.keys(), (key, required - files.keys()))
    return directory


def symbol(directory):
    if WINDOWS:
        return directory / "test-program.pdb"
    if sys.platform == "darwin":
        return directory / "test-program.dSYM/Contents/Resources/DWARF/test-program"
    return directory / BINARY  # Linux embeds DWARF.


def finish(p, directory, at=None, change=None):
    for stage in ("launch", "stop", "report"):
        if at in ("eof", "partial"):
            if at == "partial":
                p.stdin.write(b"lau")
            p.stdin.close()
        else:
            if at == stage:
                change(directory)
            p.stdin.write((stage + "\n").encode())
            p.stdin.flush()
        raw = p.stdout.readline()
        if at in (stage, "eof", "partial"):
            failure(raw, p.wait(timeout=15), "stale_source" if at == stage else "cancelled")
            break
        ack = json.loads(raw)
        require(ack["stage"] == stage and directory.name == "debug-" + ack["id"], ack)
    else:
        require(p.wait(timeout=15) == 0, p.returncode)
    require(not p.stdout.read() and not directory.exists(), directory)


def edit(path, data):
    stamp = path.stat()
    path.write_bytes(data)
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    require(path.stat().st_mtime_ns == stamp.st_mtime_ns, path)


def check(bit, work, env):
    app, calc, other = setup(bit, work, env)
    cache = Path(env["SUNBIT_HOME"])
    lock = (app / "bit.lock").read_bytes()
    inputs = {ENTRY: app / ENTRY, "@calc/calc.goose": calc, "@other/calc.goose": other}
    args = command(bit)
    explicit = [*command(bit, "@other/calc.goose:3"), "--project", app / "bit.project"]

    # First leave a real successful ordinary test program at the shared path.
    run([bit, "test", "--native", "-g", "--locked", "--offline", ENTRY], app, env)
    (app / "executed").unlink()
    old, = cache.glob("build/prog/*/" + BINARY)
    original = {file: digest(file) for file in [old, old.parent / "area_test.debug.json"]}
    with session(args, app, env) as a, session(explicit, work, env) as b:
        first = ready(a, app, cache, calc, inputs)
        second = ready(b, app, cache, other, inputs)
        require(first != second, (first, second))
        finish(b, second, "launch", lambda d: (d / "manifest.json").unlink())
        finish(a, first)

    # An unrelated directory at the old pathname is not ours to remove.
    with session(args, app, env) as p:
        d = ready(p, app, cache, calc, inputs)
        moved = d.rename(work / "moved")
        d.mkdir()
        replacement = d / "unrelated"
        replacement.touch()
        raw, _ = p.communicate(b"launch\n", timeout=15)
        report = json.loads(raw)
        require(p.returncode == 1 and report["outcome"] == "stale_source"
                and report["cleanup"] == "unconfirmed" and replacement.exists(), report)
        shutil.rmtree(moved)
        shutil.rmtree(d)

    def check_one(stage, change=None, embedded=None, options=()):
        with session([*command(bit, ENTRY + ":6"), *options], app, env) as p:
            directory = ready(p, app, cache, app / ENTRY, inputs, embedded=embedded)
            finish(p, directory, stage, change)

    check_one("eof")
    check_one("partial")
    if not WINDOWS:
        check_one("launch", lambda d: (d / BINARY).chmod(0o600))
        entry = "tests/中文:空 格_test.goose"
        files = {name: path for name, path in inputs.items() if name != ENTRY}
        files[entry] = app / entry
        with session(command(bit, entry + ":6", entry), app, env) as p:
            finish(p, ready(p, app, cache, app / entry, files, entry))
    check_one("launch", lambda d: (d / "manifest.json").write_bytes(b'{"id":'))
    check_one("stop", lambda d: symbol(d).unlink())
    check_one("report", lambda d: (d / "obj/test.debug.json").write_bytes(b"{}"))
    check_one("launch", lambda d: (d / BINARY).write_bytes(b"bad image"))
    source = calc.read_bytes()
    check_one("report", lambda _: edit(calc, source.replace(b"w * h", b"w + h")))
    calc.write_bytes(source)
    check_one("stop", lambda _: (app / "bit.lock").write_bytes(lock + b"\n"))
    (app / "bit.lock").write_bytes(lock)
    check_one("launch", lambda _: run([bit, "cache", "dir", "--set", work / "new"], app, env))
    run([bit, "cache", "dir", "--reset"], app, env)

    def reject(cmd, outcome, settings=env):
        with session(cmd, app, settings) as p:
            out, _ = p.communicate(timeout=150)
            failure(out, p.returncode, outcome)
        require(not list(old.parent.glob("debug-*")), old.parent)

    @contextmanager
    def held_lock(path):
        with path.open("r+b") as stream:
            if WINDOWS:
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            yield

    for name in ("test.lock", "program.lock"):
        with held_lock(old.parent / name):
            with session([*args[:-1], "200"], app, env) as p:
                out, _ = p.communicate(timeout=8)
                failure(out, p.returncode, "timeout")
            require(not list(old.parent.glob("debug-*")), old.parent)

    # Force a cold runtime build after the private source map is written.
    # Keep the lock held until the waiter has exited and cleaned up.
    runtime, = (path for path in cache.glob("build/runtime/*/*-debug/goose_runtime.*")
                if path.suffix in (".o", ".obj"))
    with held_lock(runtime.parent / "build.lock"):
        saved = runtime.rename(runtime.with_suffix(".saved"))
        try:
            with session([*args[:-1], "1000"], app, env) as p:
                out, _ = p.communicate(timeout=8)
                failure(out, p.returncode, "timeout")
            require(not list(old.parent.glob("debug-*")), old.parent)
            if not WINDOWS:
                import signal
                import time
                with session(args, app, env) as p:
                    end = time.monotonic() + 10
                    while not any(old.parent.glob("debug-*/obj/test.debug.json")):
                        require(p.poll() is None and time.monotonic() < end, "missing private map")
                        time.sleep(0.01)
                    p.send_signal(signal.SIGINT)
                    out, _ = p.communicate(timeout=8)
                    failure(out, p.returncode, "cancelled")
                require(not list(old.parent.glob("debug-*")), old.parent)
            require(not runtime.exists(), "waiter rebuilt a locked runtime")
        finally:
            saved.rename(runtime)

    edit(calc, b"namespace calc; fn broken(\n")
    reject(args, "build_failed")
    calc.write_bytes(source)
    reject(command(bit, test="tests/missing_test.goose"), "invalid_request")
    for loc in ("calc.goose:3", "@calc/calc.goose:9999"):
        reject(command(bit, loc), "breakpoint_unresolved")
    if not WINDOWS:
        reject(command(bit, os.fsdecode(b"bad-\xff.goose:3")), "unsupported_source_path")
        link_checks(work, calc, args, env, reject, old)
    # The frontend and native sidecar must describe the same snapshot.
    # A new local module would shadow a previously resolved stdlib import.
    check_one("launch", lambda _: (app / "os.goose").write_bytes(b"namespace os;\n"))
    (app / "os.goose").unlink()
    embedded = app / "tests/data.bin"
    embedded.write_bytes(b"ab")
    (app / ENTRY).write_bytes(b"\xef\xbb\xbf" + TEST.replace("fn main() {", 'fn main() {\n    print(embed_file("data.bin").len);').encode())
    check_one("report", lambda _: edit(embedded, b"ac"))
    (app / ENTRY).write_bytes(TEST.encode())
    if not WINDOWS:
        path_checks(app, work, args, reject, check_one)
    sidecar = app / "main.build"
    sidecar.write_bytes(b'c_sources = ["part.c"];\nc_headers = ["part.h"];\n')
    (app / "part.c").write_bytes(b'#include "part.h"\nint native_value(void) { return VALUE; }\n')
    header = app / "part.h"
    header.write_bytes(b"#define VALUE 1\n")
    def change_header(directory):
        require(list((directory / "obj").glob("native-*/*.rsp")), "native outputs not private")
        edit(header, b"#define VALUE 2\n")
    check_one("launch", change_header)
    require(all(digest(file) == sha for file, sha in original.items()), original)
    require(not list(work.rglob("executed")), "debug handoff ran the test")
    require((app / "bit.lock").read_bytes() == lock, "lock changed")
    require(not list(old.parent.glob("debug-*")), old.parent)


def path_checks(app, work, args, reject, check_one):
    # Removing a symlink followed by ".." would silently select another project.
    sibling = work / "sibling"
    shutil.copytree(app, sibling)
    (sibling / "dir").mkdir()
    (app / "alias").symlink_to(sibling / "dir")
    options = ["--project", app / "alias/../bit.project"]
    reject([*args, *options], "unsupported_source_path")
    # Identical manifest inodes do not imply identical test roots.
    (sibling / "bit.project").unlink()
    os.link(app / "bit.project", sibling / "bit.project")
    reject([*args, *options], "unsupported_source_path")

    def redirect(target):
        (app / "alias").unlink()
        (app / "alias").symlink_to(target)

    # An initially unambiguous spelling must still identify this project
    # at handoff, after a stop, and when publishing the observation.
    redirect(app / "tests")
    check_one(None, options=options)
    check_one("report", lambda _: redirect(sibling / "dir"), options=options)
    (app / "alias").unlink()

    main = app / "main.goose"
    first = main.rename(app / "original.goose")
    main.symlink_to(first)

    def retarget(_):
        main.unlink()
        main.symlink_to(sibling / "main.goose")

    check_one("launch", retarget)
    main.unlink()
    first.rename(main)

    # ready checks both the digest of the actual file and unique input paths.
    test = app / ENTRY
    (test.parent / "alias").symlink_to(sibling / "dir")
    (test.parent / "value").write_bytes(b"shadow")
    value = sibling / "value"
    value.write_bytes(b"actual")
    for path, expected in (("alias/../value", value), ("./area_test.goose", test)):
        test.write_text(TEST.replace("fn main() {", 'fn main() {\n    print(embed_file("' + path + '").len);'))
        check_one(None, embedded=expected)
    test.write_text(TEST)


def link_checks(work, calc, args, env, reject, old):
    wrapper = work / "cc"
    trace = work / "links"
    wrapper.write_text("""#!/bin/sh
set -eu
for arg do
  case "$arg" in
    */test-program)
      dir=${arg%/*}
      test ! -e "$dir/manifest.json"
      cat "$dir/obj/test.debug.json" > "$COPY"
      if [ "$ACTION" = fail ]; then
        echo fail >> "$TRACE"
        exit 17
      fi
      if [ "$ACTION" = replay ]; then
        cp "$OLD" "$arg"
        if [ -d "$OLD.dSYM" ]; then cp -R "$OLD.dSYM" "$arg.dSYM"; fi
        echo replay >> "$TRACE"
        exit 0
      fi
      if [ "$ACTION" = strip ]; then
        "$CC_REAL" "$@"
        if [ -d "$arg.dSYM" ]; then
          : > "$arg.dSYM/Contents/Resources/DWARF/test-program"
        else
          strip --strip-debug "$arg"
        fi
        echo strip >> "$TRACE"
        exit 0
      fi
      if [ "$ACTION" = lines ]; then
        "$CC_REAL" "$@" -gline-tables-only
        echo lines >> "$TRACE"
        exit 0
      fi
      echo '// changed during link' >> "$SOURCE"
      echo edit >> "$TRACE"
      ;;
  esac
done
exec "$CC_REAL" "$@"
""")
    wrapper.chmod(0o700)
    copied = work / "new.map"
    local = dict(env, GOOSE_CC=str(wrapper), CC_REAL=shutil.which("cc"), SOURCE=str(calc),
                 COPY=str(copied), TRACE=str(trace))
    source = calc.read_bytes()
    edit(calc, source.replace(b"    let a", b"    // moved\n    let a"))
    reject(args, "build_failed", dict(local, ACTION="fail"))
    fn, = [f for f in json.loads(copied.read_bytes())["functions"] if f["name"] == "calc::area"]
    require(any(v["name"] == "a" and v["line"] == 4 for v in fn["locals"]), fn)
    reject(args, "build_failed", dict(local, ACTION="strip"))
    reject(args, "build_failed", dict(local, ACTION="replay", OLD=str(old)))
    reject(args, "stale_source", dict(local, ACTION="edit"))
    actions = ["fail", "strip", "replay", "edit"]
    if sys.platform == "darwin":
        reject(args, "build_failed", dict(local, ACTION="lines"))
        actions.append("lines")
    require(trace.read_text().splitlines() == actions, "unexpected relink")
    calc.write_bytes(source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    bit = parser.parse_args().exe.resolve()
    with TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SUNBIT_", "GOOSE_"))}
        env.update(SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="")
        if WINDOWS:
            env["GOOSE_CC"] = "msvc"
        check(bit, work, env)
    print("Sunbit debug artifact checks passed")

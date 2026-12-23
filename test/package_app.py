"""Two-host native application delivery rehearsal. Only run trusted builds."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns
import zipfile

from getjson_cli import EXPECTED, TARGET, fixed, make_certificates, peer
from release_target import RELEASE_TARGETS, check_release_target, standalone_environment

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import package_app as app

APPS = ("dbtables", "getjson")
MODES = ("default", "small")
WIN = sys.platform == "win32"
EXE = ".exe" if WIN else ""
TLS = {"win32": "sunbit_tls.dll", "linux": "libsunbit_tls.so", "darwin": "libsunbit_tls.dylib"}[sys.platform]
SQLITE = {"win32": "winsqlite3.dll", "linux": "libsqlite3.so.0", "darwin": "libsqlite3.dylib"}[sys.platform]
HELP = {"dbtables": b"usage: dbtables FILE | --sqlite-version\n",
        "getjson": b"usage: getjson HOST PORT CA.pem /PATH[?QUERY] FIELD [DEADLINE_MS]\n"}
CONFIG = {"dbtables": {"tables": 200}, "getjson": {"field": "id", "timeout_ms": 10000}}
RESOURCE = {"dbtables": ("sample.sql", b"CREATE TABLE t{} (id INTEGER PRIMARY KEY);"),
            "getjson": ("sample.json", b'{"id":9007199254740993,"msg":"bit"}')}
SOURCES = {"dbtables": ["dbtables/main.goose", "dbtables/main.build"],
           "getjson": ["getjson/main.goose", "getjson/getjson.goose", "http1/http1.goose",
                       "tlsecho/tls/tls.goose", "tlsecho/tls/tls.build", "url/url.goose"]}
CONFIG_NAME = "app.example.json"


def regular(path):
    return app.digest(path.read_bytes())


def imports(path):
    # Inspect locally built images on the builder only.
    sys.path.insert(0, str(ROOT / "bench/app_size"))
    from inspect_binary import pe, tool
    if WIN:
        info = pe(path)
        app.require(not info["external"], "unlisted DLL")
        return set(info["imports"])
    if sys.platform == "linux":
        import re
        return set(re.findall(r"\(NEEDED\).*?\[(.*?)\]", tool("readelf", "-Wd", path)))
    libs = set()
    for line in tool("otool", "-L", path).splitlines()[1:]:
        key = line.strip().split(" (", 1)[0]
        if key == "@rpath/" + path.name:
            continue
        app.require(key.startswith(("/usr/lib/", "/System/Library/")), "unexpected macOS dependency")
        libs.add(Path(key).name)
    return libs


def rejected(operation):
    try:
        operation()
    except (ValueError, FileExistsError):
        return
    raise AssertionError("unexpected package acceptance")


def negative_tests(exe, target, work):
    config = work / CONFIG_NAME
    original = config.read_bytes()
    bad = work / "rejected.zip"
    for payload in ({"token": "private"}, {"nested": {"password": "private"}}, {"root": "/tmp/sdk"}):
        config.write_bytes(app.encode(payload))
        rejected(lambda: app.pack(exe, target, bad, config=[config]))
    config.write_bytes(original)
    rejected(lambda: app.pack(exe, target, bad, resource=[work / ".env"]))
    rejected(lambda: app.pack(exe, target, bad, resource=[exe.parent / "prod.json"]))
    wrong = "macos-x64" if target == "macos-arm64" else "macos-arm64"
    rejected(lambda: app.pack(exe, wrong, bad))
    source = work / "public.txt"
    source.write_bytes(b"hello")
    rejected(lambda: app.pack(exe, target, bad, resource=[source, source]))
    one, two = work / "one.zip", work / "two.zip"
    result = app.pack(exe, target, one, resource=[source])
    app.require(result == app.pack(exe, target, two, resource=[source]), "pack should be repeatable")
    rejected(lambda: app.pack(exe, target, one))
    dest = work / "copy"
    rejected(lambda: app.unpack(one, "0" * 64, dest))
    for name in ("../escape", "resources/other.txt", "resources/public.txt"):
        with zipfile.ZipFile(one) as z, zipfile.ZipFile(bad, "w") as forged:
            for item in z.infolist():
                if item.filename != "resources/public.txt":
                    forged.writestr(item, z.read(item))
            item = zipfile.ZipInfo(name)
            item.external_attr = (stat.S_IFREG | 0o644) << 16
            forged.writestr(item, b"changed")
        rejected(lambda: app.unpack(bad, regular(bad), dest))
        app.require(not dest.exists() and not (work / "escape").exists(), "partial extraction")
        bad.unlink()


def build_one(args, name, mode, work):
    # Check the actual locked graph before preparing this known, flat set
    # of modules. This fixture does not resolve arbitrary package graphs.
    project = work / "project"
    private = work / "private"
    private.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_", "DYLD_", "LD_"))}
    env.update(SUNBIT_HOME=str(private), GIT_ALLOW_PROTOCOL="", CCACHE_DISABLE="1")
    files = SOURCES[name]
    dirs = {Path(f).parent.as_posix() for f in files}
    for folder in dirs:
        (project / folder).mkdir(parents=True)
        for filename in ("bit.project", "bit.lock"):
            shutil.copyfile(args.examples / folder / filename, project / folder / filename)
    for filename in files:
        shutil.copyfile(args.examples / filename, project / filename)
    locks = {f: regular(f) for f in project.rglob("bit.lock")}
    lock = json.loads((project / name / "bit.lock").read_bytes())
    dependencies = [dict(name=Path(d).name, kind="path", path="../" + d, requires=[])
                    for d in sorted(dirs - {name})]
    app.require(lock == dict(format=1, project=dict(name=name, entry="main.goose"),
                             roots=[d["name"] for d in dependencies], packages=dependencies),
                "review the flat module selection after a dependency change")
    subprocess.run([args.exe, "check", "--locked", "--offline"], cwd=project / name, env=env,
                   check=True, timeout=120)
    app.require(locks == {f: regular(f) for f in project.rglob("bit.lock")}, "changed lock")
    flat = work / "src"
    flat.mkdir()
    for filename in files:
        target = flat / ("main.build" if filename.endswith(".build") else Path(filename).name)
        app.require(not target.exists(), "duplicate flat module")
        shutil.copyfile(project / filename, target)
        app.require(regular(target) == regular(args.examples / filename), "source changed")
    exe = flat / (name + EXE)
    cmd = [args.exe, "build", "--offline", "main.goose", "-o", exe.name]
    if WIN:
        cmd.extend(["--cc", "msvc"])
    if mode == "small":
        cmd.extend(["--profile", "small"])
    begin = monotonic_ns()
    subprocess.run(cmd, cwd=flat, env=env, check=True, timeout=180)
    elapsed = monotonic_ns() - begin
    check_release_target(exe, args.target)
    system = imports(exe)
    if name == "getjson":
        libs = [args.backend]
        system.update(imports(args.backend))
    else:
        libs = []
        system.add(SQLITE)
    config = work / CONFIG_NAME
    config.write_bytes(app.encode(CONFIG[name]))
    resource = work / RESOURCE[name][0]
    resource.write_bytes(RESOURCE[name][1])
    (work / ".env").write_text("token=bit_private_fixture")
    (exe.parent / "prod.json").write_text('{"secret":"bit_private_fixture"}')
    if name == "dbtables" and mode == "default":
        negative_tests(exe, args.target, work)
    archive = args.out / f"{name}-{mode}.zip"
    out = app.pack(exe, args.target, archive, library=libs, resource=[resource], config=[config], system=system)
    with zipfile.ZipFile(archive) as z:
        for path in z.namelist():
            value = z.read(path)
            for token in ("bit_private_fixture", str(work), str(args.exe.parent), str(args.backend.parent)):
                for spelling in (token, token.replace("\\", "/")):
                    app.require(spelling.encode() not in value and spelling.encode("utf-16le") not in value,
                                f"build path or private data in {path}")
    out["build_ns"] = elapsed
    out["lock_sha256"] = locks[project / name / "bit.lock"]
    return out


def build(args):
    args.out.mkdir(parents=True, exist_ok=True)
    app.require(not any(args.out.iterdir()), "expected empty output directory")
    app.require(args.backend.name == TLS, f"expected {TLS}")
    check_release_target(args.exe, args.target)
    report = dict(format=1, target=args.target, bit_sha256=regular(args.exe),
                  bit_version=subprocess.check_output([args.exe, "version"], text=True, timeout=15).strip(),
                  host=platform.platform(), packages={})
    for name in APPS:
        for mode in MODES:
            with TemporaryDirectory(prefix="bit build ") as temp:
                row = build_one(args, name, mode, Path(temp).resolve())
            report["packages"][f"{name}-{mode}"] = row
            print(name, mode, row["size"], "archive bytes", flush=True)
    (args.out / "build.json").write_bytes(app.encode(report))


def run(program, cwd, args, expect):
    env = standalone_environment()
    env = {k: v for k, v in env.items() if not k.startswith(("LD_", "XDG_"))}
    env.update(HOME=str(cwd), USERPROFILE=str(cwd), LOCALAPPDATA=str(cwd), APPDATA=str(cwd))
    start = monotonic_ns()
    result = subprocess.run([program, *args], cwd=cwd, env=env, capture_output=True,
                            stdin=subprocess.DEVNULL, timeout=30)
    duration = monotonic_ns() - start
    if expect is None:
        app.require(result.returncode == 1 and not result.stdout and b"cannot load tls" in result.stderr
                    and TLS.encode() in result.stderr, "missing TLS backend diagnostic")
    elif result.returncode or result.stdout.replace(b"\r\n", b"\n") != expect or result.stderr:
        raise AssertionError((program.name, result.returncode, result.stdout[:128], result.stderr[:512]))
    return duration


def verify_one(args, name, mode, row, work):
    archive = args.input / f"{name}-{mode}.zip"
    dest = work / "relocated app"
    manifest = app.unpack(archive, row["sha256"], dest)
    app.require(manifest == row["manifest"] and manifest["target"] == args.target
                and manifest["program"] == name + EXE and archive.stat().st_size == row["size"],
                "wrong application or target")
    expected = {name + EXE, "config/" + CONFIG_NAME, "resources/" + RESOURCE[name][0]}
    if name == "getjson":
        expected.add("lib/" + TLS)
    else:
        app.require(SQLITE in manifest["system"], "missing host SQLite dependency")
    files = {item["path"]: item for item in manifest["files"]}
    app.require(set(files) == expected, "unexpected archive contents")
    config = json.loads((dest / "config" / CONFIG_NAME).read_bytes())
    resource = (dest / "resources" / RESOURCE[name][0]).read_bytes()
    app.require(config == CONFIG[name] and resource == RESOURCE[name][1], "changed example inputs")
    program = dest / manifest["program"]
    caller = work / "empty"
    caller.mkdir()
    first = run(program, caller, ["--help"], HELP[name])
    metrics = dict(start_ns=first, archive_bytes=row["size"], build_ns=row["build_ns"],
                   installed_bytes=sum(p.stat().st_size for p in dest.rglob("*") if p.is_file()),
                   system=manifest["system"], sha256=row["sha256"])
    metrics.update({kind + "_bytes": sum(i["size"] for i in files.values() if i["kind"] == kind)
                    for kind in app.PREFIX})
    samples = []
    if name == "dbtables":
        db = caller / "sample.sqlite"
        with closing(sqlite3.connect(db)) as connection:
            connection.executescript("".join(resource.decode().format(i) for i in range(config["tables"])))
        before = regular(db)
        for _ in range(5):
            samples.append(run(program, caller, [db], b"200\n"))
        app.require(regular(db) == before, "SQLite input changed")
        metrics["result"] = "200 tables"
    else:
        make_certificates(caller)
        def request():
            with peer(caller, fixed(resource)) as port:
                return run(program, caller, ["localhost", port, "ca.pem", TARGET, config["field"],
                                             str(config["timeout_ms"])], EXPECTED)
        for _ in range(5):
            samples.append(request())
        library = dest / "lib" / TLS
        library.unlink()
        run(program, caller, ["--help"], None)
        with zipfile.ZipFile(archive) as z:
            saved = z.read("lib/" + TLS)
        app.require(app.digest(saved) == files["lib/" + TLS]["sha256"], "wrong library for restore")
        library.write_bytes(saved)
        request()
        metrics["result"] = "9007199254740993"
        metrics["missing_library"] = "cannot load tls"
        metrics["recovered"] = True
    metrics.update(run_ns=samples, operations_per_second=len(samples) * 1e9 / sum(samples))
    return metrics


def verify(args):
    report = json.loads((args.input / "build.json").read_bytes())
    packages = report["packages"]
    app.require(report["format"] == 1 and report["target"] == args.target
                and set(packages) == {f"{n}-{m}" for n in APPS for m in MODES}, "unexpected builder report")
    results = dict(format=1, target=args.target, bit_sha256=report["bit_sha256"], bit_version=report["bit_version"],
                   builder=report["host"], host=platform.platform(), tests={}, savings={})
    for name in APPS:
        for mode in MODES:
            key = f"{name}-{mode}"
            with TemporaryDirectory(prefix="bit deliver ") as temp:
                row = verify_one(args, name, mode, packages[key], Path(temp).resolve())
            results["tests"][key] = row
            print(key, row["result"], row["archive_bytes"], "archive bytes", flush=True)
        a, b = (results["tests"][f"{name}-{m}"] for m in MODES)
        results["savings"][name] = {k: a[k] - b[k] for k in ("program_bytes", "archive_bytes", "installed_bytes")}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("xb") as f:
        f.write(app.encode(results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    phases = parser.add_subparsers(required=True, dest="phase")
    first = phases.add_parser("build")
    first.add_argument("--exe", type=Path, required=True)
    first.add_argument("--backend", type=Path, required=True)
    first.add_argument("--examples", type=Path, default=ROOT / "examples")
    second = phases.add_parser("verify")
    second.add_argument("--input", type=Path, required=True)
    for p in (first, second):
        p.add_argument("--out", type=Path, required=True)
        p.add_argument("--target", choices=RELEASE_TARGETS, required=True)
    args = parser.parse_args()
    host = {"linux": "linux", "darwin": "macos", "win32": "windows"}[sys.platform]
    cpu = {"amd64": "x64", "x86_64": "x64", "arm64": "arm64"}.get(platform.machine().lower())
    app.require(args.target == f"{host}-{cpu}", "run on the requested native host")
    if args.phase == "build":
        args.exe = args.exe.resolve(strict=True)
        args.backend = args.backend.resolve(strict=True)
        args.examples = args.examples.resolve(strict=True)
        build(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()

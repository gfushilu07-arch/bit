"""Exercise installed developer tools and offline applications outside the checkout."""
from pathlib import Path
import shutil
import sys

from release_target import check_release_target, standalone_environment

HERE = Path(__file__).resolve().parent


def check_missing_tls(result, target):
    library = {"windows": b"sunbit_tls.dll", "linux": b"libsunbit_tls.so",
               "macos": b"libsunbit_tls.dylib"}[target.split("-")[0]]
    # A failed connection, invalid arguments or a different missing library
    # must not count as a successful test of the optional backend.
    message = result.stderr.replace(b"\\", b"/")
    _, prefix, detail = message.partition(b"cannot load tls (")
    path, hint, _ = detail.partition(b"): check the library location")
    if (result.returncode != 1 or result.stdout or not prefix or not hint
            or b"\n" in path or b"\r" in path or not path.endswith(b"/lib/" + library)):
        raise ValueError(f"expected a missing TLS backend for {target}: {result}")


def check_offline_clients(examples, stages, work, env, target, run):
    # Keep the old source, relative path packages and locks together. A fresh
    # home and distinct native output per stage prevent reuse of an old build.
    source = work / "projects"
    for name in ("url", "urlresolve", "getjson", "http1", "tlsecho/tls"):
        if not (examples / name / "bit.lock").is_file():
            raise ValueError(f"missing original lock for {name} in {examples}")
        shutil.copytree(examples / name, source / name, ignore=shutil.ignore_patterns(".bit.lock.guard"))
    if (source / "getjson/lib").exists():
        raise ValueError("getjson unexpectedly bundles a TLS backend")
    inputs = {p: p.read_bytes() for p in source.rglob("*") if p.is_file()}
    for stage, tool in stages:
        dest = work / stage
        dest.mkdir()
        home = str(dest / "home")
        offline = dict(env, SUNBIT_HOME=home, GOOSE_HOME=home, GIT_ALLOW_PROTOCOL="")
        for name in ("urlresolve", "getjson"):
            flags = ["--locked", "--offline", "--project", source / name / "bit.project"]
            app = dest / (name + tool.suffix)
            run([tool, "check", *flags], dest, offline)
            run([tool, "build", "-O2", *flags, "-o", app], dest, offline)
            check_release_target(app, target)
            for cmd, settings in (([tool, "run", "-O0", *flags, "--"], offline),
                                  ([app], standalone_environment())):
                if name == "urlresolve":
                    result = run([*cmd, "https://a/b/", "../x?k&%6B=&k=a%26b+c#f"], dest, settings)
                    if result.stdout.splitlines() != [b"https://a/x?k&%6B=&k=a%26b+c#f"] or result.stderr:
                        raise ValueError(f"{stage} URL resolution: {result}")
                else:
                    result = run([*cmd, "localhost", "1", "ca.pem", "/", "id"], dest, settings, 1)
                    check_missing_tls(result, target)
        for path, data in inputs.items():
            if path.read_bytes() != data:
                raise ValueError(f"{stage} changed {path.relative_to(source)}")
        print(f"{stage}: offline URL resolution, missing TLS diagnostic and original inputs passed "
              "on JIT -O0 and native -O2", flush=True)


def check_applications(bit, previous, work, env, target, run):
    work.mkdir()
    env = dict(env)
    env.pop("PYTHONOPTIMIZE", None)
    compare = ["--previous-exe", previous] if previous else []
    for script, extra in (("project_library.py", []), ("project_doc.py", ["--unpacked"]),
                          ("sqlite_package.py", ["--unpacked", *compare])):
        result = run([sys.executable, HERE / script, "--exe", bit, *extra], work, env, timeout=480)
        print(script, result.stdout.decode(errors="replace").strip(), flush=True)
    check_offline_clients(bit.parent / "examples", [("candidate", bit)], work / "new", env, target, run)
    if previous:
        stages = [("baseline", previous), ("upgrade", bit), ("rollback", previous)]
        check_offline_clients(previous.parent / "examples", stages, work / "old", env, target, run)

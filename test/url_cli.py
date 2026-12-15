"""Exercise URL examples from a checkout or unpacked toolchain and two isolated Git consumers."""
import argparse
from itertools import product
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from urllib.parse import quote_from_bytes, urljoin

from release_target import standalone_environment

ROOT = Path(__file__).resolve().parents[1]
LOCKED = ["--locked", "--offline"]


def run(cmd, cwd, env, *, code=0):
    p = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=120)
    if p.returncode != code:
        raise RuntimeError((cmd, cwd, p.returncode, p.stdout[:300], p.stderr[:600]))
    return p.stdout.replace(b"\r\n", b"\n"), p.stderr.replace(b"\r\n", b"\n")


def run_suite(bit, project, env, mode, opt, extra):
    required = {"url": {"errors", "parts", "resolve"}, "urlresolve": {"resolve"},
                "getjson": {"request", "selection"}}[project.name]
    out, _ = run([bit, "test", "--json", mode, opt, *LOCKED], project, env)
    report = json.loads(out)
    passed = {t["path"] for t in report["tests"] if t["status"] == "passed" and t["exit_code"] == 0}
    missing = {f"tests/{name}_test.goose" for name in required | extra} - passed
    if missing:
        raise AssertionError(f"{project.name} {mode} {opt} missing passing tests: {sorted(missing)}")


def check_examples(bit, work, env):
    lib, cli = work / "url", work / "urlresolve"
    # Only compare the common subset. Empty delimiters, repeated slashes and
    # invalid input have separate expectations in the package's own tests.
    base = "https://example.org/a/b/c?old#fragment"
    # urljoin(base, "") keeps the old fragment. RFC 3986 section 5.2.2
    # always takes the reference fragment, tested in resolve_test.goose.
    refs = ["x", ".", "./", "..", "../../x", "/z/./a", "p/../x?y#frag",
            "//[::1]:8080/a", "../%2E%2E/%2F", "?v=a%26b&v=2", "#more", "?a/b?c"]
    for size in range(1, 5):
        for parts in product(("g", "..", ".", "%2E", "%2F", "x;y"), repeat=size):
            refs.extend("/".join(parts) + suffix for suffix in ("", "/", "?v=%26#foo"))
    # Keep the compiler input small. Generate a table of expected bytes in
    # this temporary copy only, with LF separators even on Windows.
    table = lib / "tests/urls.txt"
    table.write_bytes("\n".join(f"{ref} {urljoin(base, ref)}" for ref in refs).encode("ascii"))
    encoded = quote_from_bytes(bytes(range(256)), safe="")
    oracle = lib / "tests/oracle_test.goose"
    oracle.write_text('''import url;
import std;
fn main() {
    let b, ok = url::parse("''' + base + '''");
    assert(ok.kind == url::Kind.Ok);
    var data: u8[256] = [0; 256];
    for i in 256 { data[i] = i as u8; }
    assert(url::encode_component(data) == "''' + encoded + '''");
    each_split(embed_file("urls.txt"), '\\n') { row =>
        let r, expected, found = split_once(row, ' ');
        let s, err = url::resolve(b, r);
        assert(found && err.kind == url::Kind.Ok);
        if s != expected { print(r, " -> ", s, " expected ", expected); abort("urljoin mismatch"); }
    };
}
''', encoding="ascii")
    locks = {app: (app / "bit.lock").read_bytes() for app in (lib, cli)}
    for opt in ("-O0", "-O2"):
        for mode in ("--jit", "--native"):
            for project in (lib, cli):
                run_suite(bit, project, env, mode, opt, {"oracle"} if project == lib else set())
                if (project / "bit.lock").read_bytes() != locks[project]:
                    raise AssertionError(f"{project.name} changed its lock")
    oracle.unlink()
    table.unlink()
    source = cli / "main.goose"
    saved = source.read_bytes()
    source.write_text("""import url;
fn leak() -> url::View {
    let local = str("https://example.org/", 1);
    let view, err = url::parse(local);
    return view;
}
fn main() { print(leak().path); }
""", encoding="ascii")
    _, errors = run([bit, "check", *LOCKED], cli, env, code=1)
    if b"returning a reference rooted in local" not in errors:
        raise AssertionError(errors)
    source.write_bytes(saved)
    print(f"{len(refs)} references and 256 bytes passed with JIT and native at -O0/-O2", flush=True)


def git_consumers(bit, work, env):
    origin = work / "URL package"
    (work / "url").rename(origin)  # No path source left to mask a broken lock.
    clients = [work / "urlresolve", work / "getjson"]
    envs = {app: dict(env, SUNBIT_HOME=str(work / (app.name + " cache"))) for app in clients}

    def git(*args):
        cmd = ["git", "-c", "user.name=URL fixture", "-c", "user.email=fixture@example.org", *args]
        return run(cmd, origin, env)[0].decode().strip()

    git("init", "-q", "--object-format=sha1")
    git("add", "url.goose", "bit.project", "bit.lock")

    def commit(version):
        # Vary a test-only module to observe the code loaded from the locked
        # revision, with identical production URL behavior in both revisions.
        (origin / "probe.goose").write_text(
            f"namespace probe;\nfn revision() -> i64 {{ return {version}; }}\n", encoding="ascii")
        git("add", "probe.goose")
        git("commit", "-qm", f"fixture {version}")
        return git("rev-parse", "HEAD")

    first, second = commit(1), commit(2)
    saved_inputs = {}
    for version, revision, rollback in ((1, first, False), (2, second, False), (1, first, True)):
        for app in clients:
            manifest, lock = app / "bit.project", app / "bit.lock"
            if rollback:
                saved, pinned = saved_inputs[app]
                manifest.write_bytes(saved)
                lock.write_bytes(pinned)
            else:
                paths = [[p["name"], p["path"]] for p in json.loads(lock.read_bytes())["packages"]
                         if p["name"] != "url"]
                text = f'format = 1;\nname = "{app.name}";\nentry = "main.goose";\n'
                if paths:
                    text += f'paths = {json.dumps(paths)};\n'
                text += f'git = {json.dumps([["url", origin.as_uri(), revision]])};\n'
                manifest.write_text(text, encoding="ascii")
                run([bit, "lock"], app, envs[app])
                run([bit, "fetch", "--locked"], app, envs[app])
                if version == 1:
                    saved_inputs[app] = manifest.read_bytes(), lock.read_bytes()
            (app / "tests/revision_test.goose").write_text(
                f"import url.probe;\nfn main() {{ assert(probe::revision() == {version}); }}\n", encoding="ascii")

        hidden = work / "unavailable"
        if origin.exists():
            origin.rename(hidden)
        for app in clients:
            env_offline = dict(envs[app], GIT_ALLOW_PROTOCOL="")
            lock = app / "bit.lock"
            original = lock.read_bytes()
            pkg, = [p for p in json.loads(original)["packages"] if p["name"] == "url"]
            if (pkg["kind"], pkg["url"], pkg["commit"], pkg["ref"]) != ("git", origin.as_uri(), revision, revision):
                raise AssertionError(pkg)
            run([bit, "check", *LOCKED], app, env_offline)
            run_suite(bit, app, env_offline, "--jit", "-O2", {"revision"})
            exe = app / ("client" + bit.suffix)
            exe.unlink(missing_ok=True)
            run([bit, "build", "-O2", *LOCKED, "-o", exe], app, env_offline)
            if app.name == "getjson":
                out, err = run([exe, "--help"], app, standalone_environment())
                if not out.startswith(b"usage: getjson ") or err:
                    raise AssertionError((out, err))
                invalid = [exe, "localhost", "1", "absent.pem", "/bad%2", "id"]
                if run(invalid, app, standalone_environment(), code=2) != (b"", out):
                    raise AssertionError("getjson accepted a malformed request target")
            else:
                argv = [exe, "https://a/b/", "../x?k&%6B=&k=a%26b+c#f"]
                if run(argv, app, standalone_environment()) != (b"https://a/x?k&%6B=&k=a%26b+c#f\n", b""):
                    raise AssertionError("lost resolved URL or fragment")
                if run(argv + ["k"], app, standalone_environment()) != (b"k\n%6B=\nk=a%26b+c\n", b""):
                    raise AssertionError("lost raw query spelling or order")
                if run([exe, "https://a", "/%2"], app, standalone_environment(), code=1) != (
                        b"", b"urlresolve: reference Kind.Escape at byte 1\n"):
                    raise AssertionError("missing escape offset")
            if lock.read_bytes() != original:
                raise AssertionError(f"{app.name} changed its lock")
        if version == 1 and not rollback:
            hidden.rename(origin)
        print("Both offline consumers passed", "rollback" if rollback else "revision", revision, flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--examples", type=Path, default=ROOT / "examples")
    parser.add_argument("--backend", type=Path, required=True, help="TLS library for getjson only")
    args = parser.parse_args()
    bit = args.exe.resolve(strict=True)
    with TemporaryDirectory(prefix="sunbit url ") as tmp:
        work = Path(tmp).resolve()
        for name in ("url", "urlresolve", "getjson", "http1", "tlsecho/tls"):
            shutil.copytree(args.examples / name, work / name, ignore=shutil.ignore_patterns(".bit.lock.guard", "lib"))
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_", "GIT_"))}
        env.update(SUNBIT_HOME=str(work / "home"), GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM="1")
        check_examples(bit, work, env)
        (work / "getjson/lib").mkdir()
        shutil.copy2(args.backend, work / "getjson/lib")
        git_consumers(bit, work, env)


if __name__ == "__main__":
    main()

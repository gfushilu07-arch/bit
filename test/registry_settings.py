"""User-level registry mirror settings and transport isolation, entirely local."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

if not __debug__:
    raise RuntimeError("mirror checks require Python assertions")

SOURCE = "https://primary.example.invalid/org/dep.git"
COPY = "https://copy.example.invalid/org/dep.git"
OTHER = "https://other.example.invalid/org/dep.git"
SECRET = "never-print-this"


def git_options(env, *options):
    extra = {"GIT_CONFIG_COUNT": str(len(options))}
    for i, (key, value) in enumerate(options):
        extra[f"GIT_CONFIG_KEY_{i}"] = key
        extra[f"GIT_CONFIG_VALUE_{i}"] = value
    return dict(env, **extra)


def check(bit, work, disk):
    home = work / "用户 home"
    settings = home / "registry-mirrors.json"
    lock = home / "registry-mirrors.json.lock"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GIT_", "GOOSE_", "SUNBIT_"))}
    env.update(SUNBIT_HOME=str(home), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL="file")

    def run(*args, cwd=work, scope=env, error=None, **kwargs):
        r = subprocess.run(args, cwd=cwd, env=scope, capture_output=True, timeout=60, **kwargs)
        assert SECRET.encode() not in r.stderr + r.stdout
        assert r.returncode == (1 if error else 0), (args, r)
        if error:
            assert error in r.stderr, (args, r)
        return r.stdout

    def mirror(*args, **kw):
        return run(bit, "registry", "mirror", *args, **kw)

    def put(kind, url, *urls, origin=False, **kw):
        dest = [arg for u in urls for arg in ("--to", u)]
        return mirror("set", "--kind", kind, "--from", url, *dest, *(["--allow-origin"] if origin else []), **kw)

    def remove(kind, url, **kw):
        return mirror("remove", "--kind", kind, "--from", url, **kw)

    def rules():
        return json.loads(mirror("list", "--json"))["mirrors"]

    assert b"registry" in run(bit, "help")
    assert b"--allow-origin" in run(bit, "help", "registry")
    for shell in ("bash", "zsh", "fish", "powershell"):
        text = run(bit, "completion", shell)
        assert all(word in text for word in (b"registry", b"mirror", b"allow-origin", b"source")), shell
    assert json.loads(mirror("list", "--json")) == {"format": 1, "mirrors": []}
    assert not home.exists()
    if os.name != "nt":
        # A project cannot provide the implicit policy if the user has no profile.
        local = work / ".sunbit"
        local.mkdir()
        (local / settings.name).write_bytes(b"broken project policy")
        no_home = {k: v for k, v in env.items() if k not in ("SUNBIT_HOME", "HOME")}
        assert not json.loads(mirror("list", "--json", scope=no_home))["mirrors"]
        put("source", SOURCE, COPY, scope=no_home, error=b"SUNBIT_HOME")
        assert (local / settings.name).read_bytes() == b"broken project policy"
    home.mkdir()
    config = home / "config"
    config.write_bytes(b"// keep this toolchain setting\n")
    for reserved in (settings, lock):
        run(bit, "cache", "dir", "--set", reserved, error=b"conflicts")
        run(bit, "cache", "dir", scope=dict(env, SUNBIT_CACHE_DIR=str(reserved / "nested")), error=b"conflicts")
        assert not reserved.exists()
    run(bit, "cache", "dir", "--set", disk / "缓存 disk")
    # Concurrent writers must merge changes even for the same origin in different roles.
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda kind: put(kind, SOURCE, OTHER, COPY, origin=kind == "source"), ("source", "index")))
    expected = [dict(kind=k, **{"from": SOURCE}, to=[OTHER, COPY], allowOrigin=k == "source")
                for k in ("index", "source")]
    assert sorted(rules(), key=lambda m: m["kind"]) == expected
    assert json.loads(settings.read_bytes())["mirrors"] == rules()
    lines = mirror("list").decode()
    assert lines.count(SOURCE) == 2 and lines.index(OTHER) < lines.index(COPY)
    assert "mirrors only" in lines and "allow origin last" in lines
    assert config.read_bytes() == b"// keep this toolchain setting\n"
    saved = settings.read_bytes()
    for url in ("https://user:" + SECRET + "@example.invalid/r", COPY + "?token=" + SECRET,
                COPY + "#ref", COPY + "/", COPY + "/../x", COPY + "%2Fbad", COPY + ";x",
                "https://*.example.invalid/r", "https://host.invalid//r", "https://host.invalid:99999/r",
                "file:///src", "ssh://git@host/r", "http://host/r", "https://UPPER.invalid/a"):
        put("source", SOURCE, url, error=b"HTTPS")
        put("index", url, COPY, error=b"HTTPS")
    put("source", SOURCE, COPY, COPY, error=b"duplicate")
    put("source", SOURCE, SOURCE, error=b"cycles")
    put("source", COPY, SOURCE, error=b"cycles")
    put("source", COPY, OTHER, error=b"chains")
    put("index", SOURCE + "-other", SOURCE, error=b"chains")
    put("bad", SOURCE, COPY, error=b"kind")
    put("index", SOURCE, error=b"--to")
    remove("source", SOURCE + "-other", error=b"no matching")
    mirror("list", "--json", SECRET, error=b"usage")
    mirror("set", "--kind", "source", "--from", SOURCE, "--to", COPY, "--kind", "index", error=b"duplicate")
    assert settings.read_bytes() == saved
    # Simulate a failed write lock. No old data or temporary files may be lost.
    lock.unlink()
    lock.mkdir()
    remove("index", SOURCE, error=b"regular file")
    assert settings.read_bytes() == saved
    lock.rmdir()

    if os.name != "nt":
        import resource
        import signal

        def limit_write():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (32, 32))

        remove("index", SOURCE, error=b"cannot save", preexec_fn=limit_write)
        assert settings.read_bytes() == saved and not list(home.glob("*.tmp"))

    def document(entries):
        return json.dumps({"format": 1, "mirrors": entries}).encode()

    for invalid in (b"{}", saved + b"\0junk", saved.replace(b'"format":1', b'"format":1,"format":1'),
                    saved.replace(b'"format":1', b'"format":2'), document(expected * 2),
                    document([dict(expected[0], allowOrigin=1)]), document([dict(expected[0], to=[])]),
                    document([dict(expected[0], to=[SECRET])]), document([dict(expected[0], token=SECRET)])):
        settings.write_bytes(invalid)
        mirror("list", "--json", error=b"invalid")
        put("source", SOURCE, COPY, error=b"invalid")
        assert settings.read_bytes() == invalid
    settings.write_bytes(saved)
    put("source", SOURCE, COPY)
    assert next(r for r in rules() if r["kind"] == "source") == dict(expected[1], to=[COPY], allowOrigin=False)
    remove("source", SOURCE)
    assert rules() == expected[:1]
    print("Settings: exact keys, ordered routes, two writers, cache isolation and invalid input passed")

    repo = work / "dep"
    repo.mkdir()

    def git(*args):
        return run("git", "-c", "user.name=Tests", "-c", "user.email=test@example.invalid",
                   *args, cwd=repo).decode().strip()

    git("init", "-q", "--template=", "--object-format=sha1")
    (repo / "dep.goose").write_bytes(b"namespace dep;\nfn answer() -> i32 { return 42; }\n")
    git("add", ".")
    git("commit", "-qm", "dep")
    oid = git("rev-parse", "HEAD")
    project = work / "app"
    project.mkdir()
    manifest = project / "bit.project"
    pinned = project / "bit.lock"
    (project / "main.goose").write_bytes(b"import dep;\nfn main() { assert(dep::answer() == 42); }\n")
    (project / settings.name).write_bytes(b"broken project override")

    def write(url, rev=oid):
        manifest.write_text('format = 1; name = "app"; entry = "main.goose";\n'
                            f'git = [["dep", "{url}", "{rev}"]];\n', encoding="utf-8")

    def app(*args, **kw):
        return run(bit, *args, cwd=project, **kw)

    # An index rule must not rewrite even an identical URL used as source.
    private = "ssh://git@private.invalid/org/dep.git"
    near = SOURCE + "-other"
    scope = git_options(env, *((f"url.{repo.as_uri()}.insteadOf", u) for u in (SOURCE, private)))
    write(SOURCE)
    app("lock", scope=scope)
    original = pinned.read_bytes()
    put("source", SOURCE, COPY, origin=True)
    app("check", "--locked", "--offline")
    cold = dict(env, SUNBIT_CACHE_DIR=str(disk / "冷 cache"))
    redirect = git_options(cold, (f"url.https://{SECRET}@wrong.invalid/.insteadOf", COPY))
    app("fetch", "--locked", scope=redirect, error=b"insteadOf")
    app("fetch", "--locked", scope=cold, error=b"No retry")
    assert pinned.read_bytes() == original
    put("source", SOURCE, COPY)
    write(SOURCE, "main")
    app("lock", error=b"full commit")
    manifest.write_text('format = 2; name = "app"; entry = "main.goose";\n'
                        f'registries = [["public", "{SOURCE}"]];\n'
                        'releases = [["dep", "public", "1.0.0"]];\n', encoding="utf-8")
    app("lock", scope=scope, error=b"confirmed snapshot")
    assert pinned.read_bytes() == original
    for url in (private, repo.as_uri(), near):
        write(url)
        app("lock", scope=git_options(env, (f"url.{repo.as_uri()}.insteadOf", url)))
        assert json.loads(pinned.read_bytes())["packages"][0]["url"] == url
    manifest.write_text('format = 1; name = "app"; entry = "main.goose";\n'
                        'paths = [["dep", "../dep"]];\n', encoding="utf-8")
    app("lock", "--offline")
    app("check", "--locked", "--offline")
    write(SOURCE)
    pinned.write_bytes(original)
    remove("index", SOURCE)
    remove("source", SOURCE)
    assert not rules()
    app("check", "--locked", "--offline")
    assert pinned.read_bytes() == original and config.read_bytes() == b"// keep this toolchain setting\n"
    print("Routing: unchanged private and similar URLs, Git overrides refused, original lock and cache reused")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    parser.add_argument("--disk", type=Path, help="existing parent for the temporary cache")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="sb mirror ") as work, TemporaryDirectory(dir=args.disk) as disk:
        check(args.exe.resolve(strict=True), Path(work).resolve(), Path(disk).resolve())

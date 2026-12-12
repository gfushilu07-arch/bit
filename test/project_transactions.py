"""Exercise independent lock writers, cold readers and interrupted publication."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import threading


if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import msvcrt

    create_file = ctypes.WinDLL("kernel32", use_last_error=True).CreateFileW
    create_file.restype = wintypes.HANDLE
    create_file.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]


def open_snapshot(path, *, share_delete=True, delete_access=False):
    if os.name != "nt":
        return path.open("rb")
    # Python's ordinary open denies delete sharing, even for a read handle.
    # Request DELETE access to simulate the access a renamer already holds.
    access = 0x80000000 | (0x00010000 if delete_access else 0)
    share = 3 | (4 if share_delete else 0)
    handle = create_file(str(path), access, share, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")


def check(bit, work):
    env = {**os.environ, "SUNBIT_HOME": str(work / "cache"), "GIT_ALLOW_PROTOCOL": "file"}
    env.pop("SUNBIT_CACHE_DIR", None)
    app = work / "app"
    app.mkdir()

    def run(command, cwd=app, environ=env, **kwargs):
        return subprocess.run(command, cwd=cwd, env=environ, capture_output=True, timeout=90, **kwargs)

    repos = []
    for name in ("left", "right"):
        repo = work / name
        repo.mkdir()
        run(["git", "init", "-q"], repo, check=True)
        repos.append(repo)

    def versions(n):
        for repo in repos:
            name = repo.name
            (repo / f"{name}.goose").write_text(f"namespace {name};\nfn value() -> i64 {{ return {n}; }}\n",
                                                encoding="utf-8")
            for args in (["add", "."], ["-c", "user.name=Test", "-c", "user.email=test@example.org",
                                      "commit", "-qm", str(n)], ["tag", "-f", "v1"]):
                run(["git", *args], repo, check=True)

    versions(1)
    manifest = app / "bit.project"
    lock = app / "bit.lock"
    declared = json.dumps([[repo.name, repo.as_uri(), "v1"] for repo in repos])
    config = f'format = 1; name = "app"; entry = "main.goose"; git = {declared};\n'
    manifest.write_text(config, encoding="utf-8")
    (app / "main.goose").write_text("import left;\nimport right;\n"
                                    "fn main() { print(10 * left::value() + right::value()); }\n", encoding="utf-8")
    run([bit, "lock"], check=True)
    assert run([bit, "run", "--offline"], check=True).stdout == b"11\n"
    versions(2)

    def together(commands):
        gate = threading.Barrier(len(commands))
        def launch(item):
            cmd, environ = item
            gate.wait(timeout=30)
            return run(cmd, environ=environ, check=True)
        with ThreadPoolExecutor(max_workers=len(commands)) as pool:
            jobs = [pool.submit(launch, command) for command in commands]
            while not all(job.done() for job in jobs):
                # A concurrent reader always sees a complete generation.
                with open_snapshot(lock) as reader:
                    assert len(json.load(reader)["packages"]) == 2
                threading.Event().wait(0.02)
            for job in jobs:
                job.result()

    together([([bit, "lock", "--update", repo.name], {**env, "SUNBIT_HOME": str(work / f"writer-{repo.name}")})
              for repo in repos])
    snapshot = lock.read_bytes()
    cold = {**env, "SUNBIT_HOME": str(work / "shared-cold")}
    together([([bit, "fetch"], cold)] * 4)
    assert run([bit, "run", "--offline"], environ=cold, check=True).stdout == b"22\n"
    assert lock.read_bytes() == snapshot
    with open_snapshot(lock, delete_access=True) as reader:
        run([bit, "check", "--locked", "--offline"], environ=cold, check=True)
        assert reader.read() == snapshot

    # Racing writers must recheck the winning repair under the cache lock.
    # No writer can replace the checkout that an earlier reader selected.
    left = next(p for p in json.loads(snapshot)["packages"] if p["name"] == "left")
    oid = left["commit"]
    checkout, = Path(cold["SUNBIT_HOME"]).glob(f"pkg/locked/*/*/{left['objectFormat']}/{oid}")
    extra = checkout / "unexpected"
    extra.write_bytes(b"untracked")
    assert run([bit, "check", "--locked", "--offline"], environ=cold).returncode == 1
    together([([bit, "fetch", "--locked"], cold)] * 4)
    repaired, = checkout.parent.glob(oid + ".repair*")
    assert repaired.name == oid + ".repair1" and not (repaired / extra.name).exists()
    assert extra.read_bytes() == b"untracked" and lock.read_bytes() == snapshot
    assert run([bit, "run", "--locked", "--offline"], environ=cold, check=True).stdout == b"22\n"

    # Stop the writer while its actual Git child is waiting for a response.
    entered, release = threading.Event(), threading.Event()
    class Hold(BaseHTTPRequestHandler):
        def do_GET(self):
            entered.set()
            release.wait(timeout=30)
            self.send_response(503)
            self.end_headers()
        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Hold) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        manifest.write_text(config.replace(repos[0].as_uri(), f"http://127.0.0.1:{server.server_port}/repo"),
                            encoding="utf-8")
        transport = {**env, "GIT_ALLOW_PROTOCOL": "file:http", "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
        proc = subprocess.Popen([bit, "lock"], cwd=app, env=transport, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            assert entered.wait(timeout=20), "Git never reached the waiting remote"
            proc.kill()
            proc.wait(timeout=10)
        finally:
            release.set()
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=10)
            server.shutdown()
            thread.join()
    assert lock.read_bytes() == snapshot
    manifest.write_text(config, encoding="utf-8")
    run([bit, "lock", "--offline"], environ=cold, check=True)
    assert lock.read_bytes() == snapshot

    # Force an actual publication failure after resolution has succeeded.
    # POSIX limits writes to 24 bytes; Windows keeps the destination open
    # without delete sharing so the atomic replace fails.
    (app / "main.goose").write_text("fn main() {}\n", encoding="utf-8")
    if os.name == "nt":
        with open_snapshot(lock, share_delete=False):
            failed = run([bit, "lock"])
    else:
        import resource
        import signal
        def limit():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (24, 24))
        failed = run([bit, "lock"], preexec_fn=limit)
    assert failed.returncode != 0 and b"atomically write" in failed.stderr, failed
    assert lock.read_bytes() == snapshot and not list(app.glob("bit.lock.*.tmp"))
    run([bit, "lock"], check=True)
    assert json.loads(lock.read_bytes())["packages"] == []


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit concurrent and interrupted transaction checks passed")

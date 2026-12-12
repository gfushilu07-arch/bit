"""Exercise the real exporter's input, publication and recovery boundaries."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time

from project_vendor_format import discard, git, inventory, isolated, locked_sources, package, run, verify


def exercise(bit, work):
    app = work / "consumer"
    app.mkdir()
    env = isolated(work)
    for shell in ("bash", "zsh", "fish", "powershell"):
        lines = run(env, work, bit, "completion", shell).splitlines()
        assert any(b"vendor" in line and b"output" in line for line in lines), shell
    assert b"bit vendor --locked" in run(env, work, bit, "help", "vendor")
    assert b"vendor" in run(env, work, bit, "--help")
    run(env, work, bit, "vendor", error=b"--locked")
    for bad in (["--output"], ["--project", "--offline"], ["--project", "x", "--project", "y"],
                ["--update", "foo"], ["--locked"], ["--output", "a", "--output", "b"]):
        run(env, app, bit, "vendor", "--locked", *bad, error=b"bit help vendor")

    project, entry, lock = (app / name for name in ("bit.project", "main.goose", "bit.lock"))
    project.write_bytes(b'format = 1; name = "consumer"; entry = "main.goose";\n')
    entry.write_bytes(b'fn main() {}\n')
    cmd = [bit, "vendor", "--locked", "--project", project]
    run(env, work, *cmd, error=b"run bit lock")
    assert not lock.exists() and not (app / "vendor").exists()
    # With only a path dependency even the exporting computer needs no Git.
    local = work / "local"
    local.mkdir()
    (local / "local.goose").write_bytes(b'namespace local;\nfn answer() -> i32 { return 1; }\n')
    project.write_bytes(project.read_bytes() + b'paths = [["local", "../local"]];\n')
    entry.write_bytes(b'import local;\nfn main() { print(local::answer()); }\n')
    run(env, app, bit, "lock")
    path_export = work / "paths"
    run(dict(env, PATH=str(work / "empty")), work, *cmd, "--offline", "--output", path_export)
    assert verify(path_export, *locked_sources(bit, project, env)) == (0, 0)

    repo = work / "dep"
    package(env, work, "dep")
    data = bytes(range(256)) * 1100 + b"\0\r\nend"
    (repo / "资料 数据.bin").write_bytes(data)
    (repo / "empty").write_bytes(b"")
    git(env, repo, "add", ".")
    message = work / "long-message"
    message.write_bytes(b"large commit message\n" * 8192)
    git(env, repo, "commit", "-qF", message)
    oid = git(env, repo, "rev-parse", "HEAD")
    missing = (work / "never-fetched").as_uri()
    deps = [["dep", repo.as_uri(), "HEAD"], ["unused", missing, "HEAD"]]
    manifest = ('format = 1; name = "consumer"; entry = "main.goose";\n'
                f'git = {json.dumps(deps)};\n').encode()
    project.write_bytes(manifest)
    source = b'import dep;\nfn main() { print(dep::value()); }\n'
    entry.write_bytes(source)
    run(env, app, bit, "lock")
    original, nodes = locked_sources(bit, project, env)
    assert len(nodes) == 1 and nodes[0]["commit"] == oid
    old = inventory(path_export, original)
    run(env, work, *cmd, "--output", path_export, error=b"bit.lock mismatch")
    assert inventory(path_export, original) == old

    entry.write_bytes(b"fn main() {}\n")
    run(env, work, *cmd, error=b"stale")
    entry.write_bytes(source)
    journal = app / ".bit.edit.pending"
    journal.write_bytes(b"unrelated edit")
    run(env, work, *cmd, error=b"bit lock --recover")
    assert journal.read_bytes() == b"unrelated edit"
    journal.unlink()

    # The remote's HEAD moves. Even a fresh cache must use the old commit.
    (repo / "empty").write_bytes(b"new content")
    git(env, repo, "commit", "-qam", "newer")
    cold = dict(env, SUNBIT_CACHE_DIR=str(work / "cold"))
    run(cold, work, *cmd, "--offline", error=b"run bit fetch")
    out = app / "vendor"
    assert not out.exists()
    trace = work / "git.trace"
    run(dict(cold, GIT_TRACE2_EVENT=trace.as_posix()), work, *cmd)
    events = [json.loads(line) for line in trace.read_bytes().splitlines()]
    assert sum(ev.get("event") == "start" and ev.get("argv", [])[-2:] == ["cat-file", "--batch"]
               for ev in events) == 1
    assert verify(out, original, nodes) == (1, 2)
    assert (out / "src" / oid / "empty").read_bytes() == b""
    assert (out / "src" / oid / "资料 数据.bin").read_bytes() == data
    baseline = inventory(out, original)
    stamp = (out / "FORMAT").stat().st_mtime_ns
    run(env, app, bit, "vendor", "--locked", "--offline")
    assert (out / "FORMAT").stat().st_mtime_ns == stamp
    assert inventory(out, original) == baseline
    run(env, app, *cmd, "--output", "vendor/src/nested", error=b"cannot export inside")
    for name in (".bit.edit.pending/new", ".BIT.EDIT.PENDING", ".BIT.LOCK.Guard", ".Bit.Edit.Pending/new"):
        run(env, app, *cmd, "--output", name, error=b"cannot export inside")
    assert not journal.exists()
    run(env, app, bit, "check", "--locked", "--offline")
    if os.name != "nt":
        private = work / "private"
        subprocess.run([*cmd, "--output", private, "--offline"], cwd=app, env=env, umask=0o077,
                       capture_output=True, check=True, timeout=60)
        assert not (private / "src" / oid / "empty").stat().st_mode & 0o077
    # Only the tree line is needed by the reader, but all message bytes
    # contribute to the commit identity, even beyond the first I/O block.
    commit = out / "objects" / oid
    body = commit.read_bytes()
    assert len(body) > 65536
    commit.write_bytes(body[:-1] + b"!")
    run(env, app, *cmd, error=b"commit does not match")
    commit.write_bytes(body)
    user_file = out / "notes"
    user_file.write_bytes(b"preserve this")
    run(env, work, *cmd, error=b"--output")
    assert user_file.read_bytes() == b"preserve this"
    user_file.unlink()
    wrong = out / "src" / oid / "empty"
    wrong.write_bytes(b"modified")
    run(env, work, *cmd, error=b"blob does not match")
    assert wrong.read_bytes() == b"modified"
    wrong.write_bytes(b"")
    if os.name != "nt":
        link = app / "linked"
        link.symlink_to(out, target_is_directory=True)
        run(env, work, *cmd, "--output", "linked", error=b"will not overwrite")
        assert link.is_symlink()
    assert not list(app.glob(".bit-vendor-*"))

    # The same directory has a single publisher. Both callers can use it.
    shared = work / "共享 路径" / "second"
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(run, env, work, *cmd, "--offline", "--output", shared) for _ in range(2)]
        for job in jobs:
            job.result()
    assert inventory(shared, original) == baseline
    assert not list(shared.parent.glob(".bit-vendor-*"))

    # Stop the process at publication, after it has read the lock and staged
    # data. Changing an input or creating the target cannot replace user data.
    for scenario in ("lock", "manifest", "source", "stage", "occupied", "kill"):
        parent = work / scenario
        parent.mkdir()
        dest = parent / "new"
        changed = {"lock": lock, "source": entry, "manifest": project}.get(scenario)
        with (app / ".bit.lock.guard").open("a+b") as guard:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(guard, fcntl.LOCK_EX)
            proc = subprocess.Popen([*cmd, "--offline", "--output", dest], env=env, cwd=work,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            deadline = time.monotonic() + 60
            while not any(p.is_file() and p.stat().st_size == len(data)
                          for p in parent.glob(".bit-vendor-*/src/*/*.bin")):
                if time.monotonic() > deadline or proc.poll() is not None:
                    if proc.poll() is None:
                        proc.kill()
                    raise AssertionError((scenario, proc.communicate(timeout=10)))
                time.sleep(0.02)
            assert not dest.exists()
            if scenario == "kill":
                proc.kill()
            elif scenario == "stage":
                next(parent.glob(".bit-vendor-*/FORMAT")).write_bytes(b"wrong")
            elif scenario == "occupied":
                dest.mkdir()
                (dest / "user").write_bytes(b"unrelated")
            else:
                prior = changed.read_bytes()
                changed.write_bytes(prior + b"\n")
        stdout, stderr = proc.communicate(timeout=60)
        assert proc.returncode != 0, (scenario, stdout, stderr)
        if scenario == "stage":
            assert b"bit.lock mismatch" in stderr, stderr
        if changed:
            assert b"changed" in stderr, (scenario, stderr)
            assert changed.read_bytes() == prior + b"\n"
            changed.write_bytes(prior)
        if scenario == "occupied":
            assert (dest / "user").read_bytes() == b"unrelated"
        else:
            assert not dest.exists()
        if scenario == "kill":
            run(env, work, *cmd, "--offline", "--output", dest)
            assert inventory(dest, original) == baseline
        else:
            assert not list(parent.glob(".bit-vendor-*"))
        assert inventory(out, original) == baseline
    if os.name != "nt":
        # Impose a file-size cap just on the child. Ignore SIGXFSZ so fwrite
        # receives a real I/O error halfway through the large binary.
        import resource
        import signal

        def limit():
            signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
            resource.setrlimit(resource.RLIMIT_FSIZE, (96 * 1024, 96 * 1024))

        failed = subprocess.run([*cmd, "--offline", "--output", "limited"], env=env, cwd=work,
                                preexec_fn=limit, capture_output=True, timeout=60)
        assert failed.returncode == 1 and b"cannot write" in failed.stderr, failed
        assert not (app / "limited").exists() and not list(app.glob(".bit-vendor-*"))
    assert lock.read_bytes() == original and project.read_bytes() == manifest
    assert inventory(out, original) == baseline
    # Use real tree entries to exercise the C++ parser independently of
    # Python's validation of synthetic trees.
    def next_revision(reason=None):
        git(env, repo, "add", "-A")
        git(env, repo, "commit", "-qm", "portability")
        run(env, app, bit, "lock", "--update", "dep")
        run(env, work, *cmd, "--offline", "--output", "trial", error=reason)
        assert not list(app.glob(".bit-vendor-*"))
        assert inventory(out, original) == baseline
        if reason:
            assert not (app / "trial").exists()
        else:
            verify(app / "trial", *locked_sources(bit, project, env))
            discard(app / "trial")

    sidecar = repo / "other.build"
    sidecar.write_bytes(b"")
    next_revision(b"native package")
    sidecar.unlink()
    attrs = repo / ".gitattributes"
    attrs.write_bytes(b"# checkout settings\n")
    next_revision(b"nonportable")
    attrs.unlink()
    if os.name != "nt":
        link = repo / "alias"
        link.symlink_to("dep.goose")
        next_revision(b"120000")
        link.unlink()
        script = repo / "executable"
        script.write_bytes(b"run")
        script.chmod(0o755)
        next_revision()
        # Filesystems may already treat these two names as the same file.
        (repo / "Straße").write_bytes(b"1")
        if not (repo / "STRASSE").exists():
            (repo / "STRASSE").write_bytes(b"2")
            next_revision(b"case-colliding")
    print("Vendor inputs, cache selection, repeat export, concurrent publication and recovery passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, type=Path)
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix="sb52-")).resolve()
    try:
        exercise(args.exe.resolve(), work)
    finally:
        discard(work)

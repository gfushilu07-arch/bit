"""Audit ordinary and recursive Git package checkouts with real repositories."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch


def check(bit, work):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.pop("SUNBIT_CACHE_DIR", None)
    env.update(SUNBIT_HOME=str(work / "cache"), GIT_ALLOW_PROTOCOL="file",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    def run(cmd, cwd, code=0):
        proc = subprocess.run(cmd, cwd=cwd, env=env, capture_output=True, timeout=90)
        assert proc.returncode == code, (cmd, proc.returncode, proc.stdout, proc.stderr)
        return proc

    def git(cwd, *args):
        return run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args],
                   cwd).stdout.decode().strip()

    def repository(name):
        repo = work / name
        repo.mkdir()
        git(repo, "init", "-q", "--object-format=sha1")
        return repo

    def commit(repo):
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "package")
        return git(repo, "rev-parse", "HEAD")

    def traced_check(project):
        # Count only processes started directly by bit, not Git's own children.
        trace = work / "trace.jsonl"
        trace.unlink(missing_ok=True)
        with patch.dict(env, GIT_TRACE2_EVENT=trace.as_posix()):
            run([bit, "check", "--locked", "--offline"], project)
        events = map(json.loads, trace.read_bytes().splitlines())
        return [e["argv"] for e in events if e["event"] == "start" and "/" not in e["sid"]]

    plain = repository("plain")
    (plain / "plain.goose").write_text("namespace plain;\nfn value() -> i64 { return 7; }\n")
    (plain / ".gitignore").write_text("*.generated\n")
    (plain / "file with spaces").write_bytes(b"data")
    if os.name != "nt":
        (plain / "tab\tand\nnewline").write_bytes(b"data")
    revision = commit(plain)
    app = work / "ordinary"
    app.mkdir()
    (app / "bit.project").write_text('format = 1; name = "app"; entry = "app.goose";\n'
                                     f'git = [["plain", "{plain.as_uri()}", "{revision}"]];\n')
    (app / "app.goose").write_text("import plain;\nfn main() { print(plain::value()); }\n")
    run([bit, "lock"], app)
    lock = (app / "bit.lock").read_bytes()
    cached, = (work / "cache/pkg/locked").glob(f"*/*/sha1/{revision}")
    calls = traced_check(app)
    assert calls and not any("submodule" in args for args in calls), calls
    probe = subprocess.run(["git", "rev-parse", "--show-object-format", "--verify", "HEAD^{commit}"],
                           cwd=cached, env=env, capture_output=True, text=True, timeout=30)
    if probe.returncode == 0 and probe.stdout.splitlines() == ["sha1", revision]:
        assert len(calls) <= 4, calls

    def reject():
        err = run([bit, "check", "--locked", "--offline"], app, code=1).stderr
        assert revision.encode() in err and b"bit fetch" in err, err
        assert (app / "bit.lock").read_bytes() == lock

    if os.name != "nt":
        # Simulate a Git that only supports separate identity queries, then
        # a successful but truncated index read. Neither may skip validation.
        wrapper = work / "git"
        wrapper.write_text("""#!/bin/sh
case " $* " in
  *" rev-parse --show-object-format --verify "*) exit 1 ;;
  *" ls-files "*) if test -n "$TRUNCATE_INDEX"; then printf 'H 100644 '; exit 0; fi ;;
esac
exec "$REAL_GIT" "$@"
""")
        wrapper.chmod(0o755)
        with patch.dict(env, REAL_GIT=shutil.which("git"), PATH=str(work) + os.pathsep + env["PATH"]):
            fallback = traced_check(app)
            assert sum("rev-parse" in args for args in fallback) == 2, fallback
            env["TRUNCATE_INDEX"] = "1"
            reject()

    for flag in ("skip-worktree", "assume-unchanged"):
        git(cached, "update-index", "--" + flag, "plain.goose")
        reject()
        git(cached, "update-index", "--no-" + flag, "plain.goose")
    ignored = cached / "extra.generated"
    ignored.write_bytes(b"extra")
    reject()
    ignored.unlink()
    git(cached, "remote", "set-url", "origin", work.as_uri())
    reject()
    git(cached, "remote", "set-url", "origin", plain.as_uri())
    # A clean checkout of the identical tree at a different commit is invalid.
    git(cached, "commit", "--allow-empty", "-qm", "same tree")
    reject()
    git(cached, "checkout", "-q", "--detach", revision)
    run([bit, "check", "--locked", "--offline"], app)
    source = cached / "plain.goose"
    source.write_bytes(source.read_bytes().replace(b"7", b"9"))
    reject()
    run([bit, "fetch", "--locked"], app)
    assert run([bit, "run", "--locked", "--offline"], app).stdout == b"7\n"
    assert (app / "bit.lock").read_bytes() == lock

    leaf = repository("code")
    (leaf / ".gitignore").write_text("*.generated\n", encoding="utf-8")
    code = leaf / "code.goose"
    code.write_text("namespace helpers;\nfn answer() -> i64 { return 7; }\n", encoding="utf-8")
    commit(leaf)
    nested = repository("middle")
    git(nested, "submodule", "add", "-q", leaf.as_uri(), "nested")
    commit(nested)
    top = repository("top")
    git(top, "submodule", "add", "-q", nested.as_uri(), "sub")
    (top / "lib.goose").write_text("namespace lib;\nimport .sub.nested.code;\n"
                                   "fn answer() -> i64 { return helpers::answer(); }\n", encoding="utf-8")
    oid = commit(top)
    project = work / "app"
    project.mkdir()
    (project / "bit.project").write_text('format = 1; name = "app"; entry = "app.goose";\n'
                                          f'git = [["lib", "{top.as_uri()}", "{oid}"]];\n', encoding="utf-8")
    (project / "app.goose").write_text("import lib;\nfn main() { print(lib::answer()); }\n", encoding="utf-8")
    run([bit, "lock"], project)
    snapshot = (project / "bit.lock").read_bytes()
    assert any("submodule" in args for args in traced_check(project))
    assert run([bit, "run", "--locked", "--offline"], project).stdout == b"7\n"
    original, = (work / "cache/pkg/locked").glob(f"*/*/sha1/{oid}")

    # An ignored extra file in a nested submodule must be detected even
    # when the outer gitlink still matches. A repair preserves old readers.
    extra = original / "sub/nested/extra.generated"
    extra.write_text("unexpected input", encoding="utf-8")
    def repair():
        error = run([bit, "check", "--offline"], project, code=1)
        assert oid.encode() in error.stderr and b"bit fetch" in error.stderr, error
        run([bit, "fetch"], project)
        assert run([bit, "run", "--offline"], project).stdout == b"7\n"
        assert (project / "bit.lock").read_bytes() == snapshot
    repair()
    assert extra.is_file()
    repaired = original.with_name(oid + ".repair1")
    assert not (repaired / "sub/nested/extra.generated").exists()

    # Parent status alone cannot tell whether a nested index hides changes.
    sub = repaired / "sub/nested"
    git(sub, "update-index", "--skip-worktree", "code.goose")
    run([bit, "check", "--locked", "--offline"], project, code=1)
    git(sub, "update-index", "--no-skip-worktree", "code.goose")
    run([bit, "check", "--locked", "--offline"], project)

    # A clean working tree at the wrong submodule commit is also invalid.
    code.write_text("namespace helpers;\nfn answer() -> i64 { return 8; }\n", encoding="utf-8")
    other = commit(leaf)
    git(sub, "fetch", "-q", "origin", other)
    git(sub, "checkout", "-q", "--detach", other)
    repair()
    assert git(sub, "rev-parse", "HEAD") == other
    repaired = original.with_name(oid + ".repair2")
    git(repaired, "submodule", "deinit", "-q", "-f", "--", "sub")
    repair()
    repaired = original.with_name(oid + ".repair3")
    (repaired / "lib.goose").write_text("namespace lib;\nfn answer() -> i64 { return 9; }\n", encoding="utf-8")
    repair()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        check(args.exe.resolve(), Path(tmp).resolve())
    print("Sunbit ordinary and recursive cache integrity checks passed")

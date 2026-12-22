"""Create a local SQLite Git package and two independent bit lang applications pinned to it."""
import argparse
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
CONTRACT = "tests/empty_blob_test.goose"
LIB_FILES = ("bit.project", "bit.lock", "sqlite.goose", "sqlite.build",
             "tests/transaction_test.goose", "tests/columns_test.goose", CONTRACT, "README.md")
APPS = ("blobput", "blobget")


def environment(home):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.pop("SUNBIT_CACHE_DIR", None)
    env.update(SUNBIT_HOME=str(home), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_ALLOW_PROTOCOL="file")
    return env


def git(repo, env, *args):
    return subprocess.check_output(
        ["git", "-c", "user.name=Sunbit Examples", "-c", "user.email=examples@sunbit.invalid",
         "-c", "core.autocrlf=false", *args], cwd=repo, env=env, text=True, timeout=60).strip()


def init(repo, env):
    repo.mkdir()
    git(repo, env, "init", "-q", "--template=", "--initial-branch=main", "--object-format=sha1")
    (repo / ".gitignore").write_bytes(b".bit.lock.guard\nbit.lock.*.tmp\n")


def commit(repo, env, message, *files):
    git(repo, env, "add", "--force", "--", *files)
    git(repo, env, "commit", "-qm", message)
    return git(repo, env, "rev-parse", "HEAD")


def _retry_readonly(function, path, error):
    # Git objects are read-only on Windows. Leave other errors intact.
    exc = error[1] if isinstance(error, tuple) else error
    if os.name != "nt" or not isinstance(exc, PermissionError) or not stat.S_ISREG(os.lstat(path).st_mode):
        raise exc
    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    function(path)


def setup(bit, out):
    # The Git URL in each lock must refer to the final location. Claim it
    # before starting, without resolving an existing (even dangling) link.
    out.mkdir(parents=True, exist_ok=False)
    try:
        return _populate(bit, out.resolve(strict=True))
    except BaseException:
        if sys.version_info >= (3, 12):
            shutil.rmtree(out, onexc=_retry_readonly)
        else:
            shutil.rmtree(out, onerror=_retry_readonly)
        raise


def _populate(bit, out):
    lib = out / "sqlite"
    env = environment(out / "homes/sqlite")
    init(lib, env)
    # Never include a local database, lock guard or build output in the package.
    for rel in LIB_FILES:
        dest = lib / rel
        dest.parent.mkdir(exist_ok=True)
        shutil.copyfile(EXAMPLES / "blobput/sqlite" / rel, dest)
    oid = commit(lib, env, "Create the standalone SQLite library", ".gitignore", *LIB_FILES)
    for name in APPS:
        app = out / name
        env = environment(out / "homes" / name)
        init(app, env)
        subprocess.run([bit, "init"], cwd=app, env=env, check=True, timeout=60)
        shutil.copyfile(EXAMPLES / name / "main.goose", app / "main.goose")
        # A consumer's upgrade must check its own frozen expectation, even
        # if a later version of the dependency changes its tests as well.
        (app / "tests").mkdir()
        shutil.copyfile(lib / CONTRACT, app / CONTRACT)
        subprocess.run([bit, "add", "sqlite", "--git", lib.as_uri(), "--rev", oid],
                       cwd=app, env=env, check=True, timeout=120)
        commit(app, env, f"Pin SQLite at {oid}", ".gitignore", "bit.project", "bit.lock", "main.goose", CONTRACT)
    return oid


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True, help="path to bit")
    parser.add_argument("--out", type=Path, required=True, help="new directory for the repositories and caches")
    args = parser.parse_args()
    directory = args.out.absolute()
    revision = setup(args.exe.resolve(strict=True), directory)
    print(f"SQLite {revision}\n{(directory / 'sqlite').as_uri()}\nApplications in {directory}")

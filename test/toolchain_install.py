"""Install the two pinned releases, then rebuild the original path dependency on a second host."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
from time import perf_counter
import zipfile

from minimal_inventory import check_minimal, minimal_name
from packidx_cli import make_index
from release_preview import ACCEPTED, CURRENT_ROLLBACK, rollback_asset

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import bitup

OLD = "snapshot-949caaa"
NEW = CURRENT_ROLLBACK
TARGET = bitup.host()
LOCK = "df7d3fcfcce3e0838208a0f7a74f00522374d77f560f401c4389b0f783808d62"


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(folder):
    return {p.relative_to(folder).as_posix(): digest(p) for p in sorted(folder.rglob("*")) if p.is_file()}


def fixture(path, root, entry):
    if bitup.EXE:
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(f"{root}/{entry}", b"x")
    else:
        with tarfile.open(path, "w:gz") as archive:
            item = tarfile.TarInfo(f"{root}/{entry}")
            item.size = 1
            archive.addfile(item, io.BytesIO(b"x"))


def exercise(args, work):
    require(NEW != OLD, "select two distinct accepted releases")
    old = args.assets / rollback_asset(OLD, TARGET)[1]
    new = args.assets / rollback_asset(NEW, TARGET)[1]
    small = args.assets / minimal_name(NEW, TARGET)
    entries = check_minimal(small, new, NEW, TARGET)
    sha = ACCEPTED[NEW][1][TARGET]
    report = dict(target=TARGET, minimal_files=entries, steps=[])
    home = args.home.resolve() if args.mode == "build" else work / "another home"
    home.mkdir(parents=True, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GOOSE_", "SUNBIT_"))}
    env.update(BITUP_HOME=str(home), SUNBIT_HOME=str(work / "cache"), NO_PROXY="127.0.0.1")
    original = [sys.executable, "-I", ROOT / "scripts/bitup.py"]
    subprocess.run([*original, "setup"], env=env, cwd=work, check=True)
    launcher = home / "bin" / ("bit.cmd" if bitup.EXE else "bit")
    # The wrapper and the standalone manager should see the same local state.
    command = [launcher]
    git_env = {k: v for k, v in env.items() if not k.upper().startswith("GIT_")}
    git_env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_ALLOW_PROTOCOL="")
    index, offsets = make_index(work, "sha1", git_env)

    def call(*argv, cwd=work, error=None):
        start = perf_counter()
        result = subprocess.run([*command, *argv], cwd=cwd, env=env, capture_output=True, timeout=120)
        require(result.returncode != 0 and error.encode() in result.stderr if error else result.returncode == 0,
                (argv, result.returncode, result.stdout[:300], result.stderr[:500]))
        report["steps"].append(dict(action=" ".join(map(str, argv[:2])), error=error,
                                    ms=round((perf_counter() - start) * 1000, 1)))
        return result.stdout

    def manage(action, *args, **kwargs):
        return call("toolchain", action, *args, **kwargs)

    def assert_selected(name, cwd=work, project=False):
        selected = json.loads(manage("show", cwd=cwd))
        require(selected["id"] == name and selected["source"].endswith(
            "bit-toolchain" if project else "user default"), selected)
        require(selected["identity"].encode() in call("version", cwd=cwd), selected["identity"])

    def rebuild(project, outfile):
        files = snapshot(project)
        require(files["bit.lock"] == LOCK and len(json.loads((project / "bit.lock").read_bytes())["packages"]) == 1,
                "the original packidx lock must include packindex")
        timestamp = (project / "bit.lock").stat().st_mtime_ns
        call("check", "--locked", "--offline", cwd=project)
        exe = work / (outfile + bitup.EXE)
        call("build", "--locked", "--offline", "-o", exe, cwd=project)
        result = subprocess.run([exe], capture_output=True, cwd=work, timeout=20)
        require(result.returncode == 2 and result.stderr.startswith(b"usage: packidx "), result)
        result = subprocess.run([exe, index, *offsets], cwd=work, capture_output=True, timeout=20)
        require(result.returncode == 0 and not result.stderr
                and result.stdout.splitlines() == list(offsets.values()), result)
        require(files == snapshot(project) and timestamp == (project / "bit.lock").stat().st_mtime_ns,
                "rebuild changed project or lock")

    if args.mode == "verify":
        before = json.loads((args.input / "install.json").read_bytes())
        require(before["target"] == TARGET and before["project"] == snapshot(args.input / "packidx"),
                "wrong handoff or modified project")
        require(before["small_sha256"] == digest(small), "minimal archive differs")
        manage("install", small, "--sha256", before["small_sha256"])
        project = shutil.copytree(args.input / "packidx", work / "moved")
        assert_selected(NEW + "-minimal", project)
        rebuild(project, "second")
        report["project"] = snapshot(project)
        return report

    args.out.mkdir(parents=True, exist_ok=True)
    require(not any(args.out.iterdir()), "expected an empty output directory")
    manage("install", old, "--sha256", ACCEPTED[OLD][1][TARGET])
    assert_selected(OLD)
    if bitup.EXE:
        require(OLD.encode() in subprocess.check_output([launcher, "version"], cwd=work, env=env), "bit.cmd")
    project = shutil.copytree(home / "toolchains" / OLD / "examples/packidx", args.out / "packidx")
    report["project"] = snapshot(project)
    rebuild(project, "baseline")
    other = "macos-arm64" if TARGET != "macos-arm64" else "linux-x64"
    manage("update", rollback_asset(NEW, other)[1], "--sha256", sha, error="expected a " + TARGET)
    manage("update", new, "--sha256", "0" * 64, error="SHA256 mismatch")
    fake = work / new.name
    fixture(fake, rollback_asset(NEW, TARGET)[0], "LICENSE")
    manage("update", fake, "--sha256", digest(fake), error="missing component bit")
    fixture(fake, rollback_asset(NEW, TARGET)[0], "../escape")
    manage("update", fake, "--sha256", digest(fake), error="unsafe or unexpected archive path")

    class Mirror(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", str(new.stat().st_size))
            self.end_headers()
            with new.open("rb") as stream:
                if self.path.startswith("/partial/"):
                    self.wfile.write(stream.read(500))
                else:
                    shutil.copyfileobj(stream, self.wfile)

    with ThreadingHTTPServer(("127.0.0.1", 0), Mirror) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        url = f"http://127.0.0.1:{server.server_port}/"
        try:
            manage("update", url + "partial/" + new.name, "--sha256", sha, error="SHA256 mismatch")
            assert_selected(OLD)
            require(list((home / "toolchains").iterdir()) == [home / "toolchains" / OLD], "stale stage")
            manage("update", url + new.name, "--sha256", sha)
        finally:
            server.shutdown()
            worker.join()
    assert_selected(NEW)
    rebuild(project, "upgraded")
    if not bitup.EXE:
        # A content hash cannot detect a missing executable permission.
        old_bit = home / "toolchains" / OLD / "bit"
        mode = old_bit.stat().st_mode & 0o777
        defaults = home / "default.json"
        before = defaults.read_bytes()
        try:
            old_bit.chmod(mode & ~0o111)
            manage("rollback", error="compiler is not executable")
            require(defaults.read_bytes() == before, "failed rollback changed defaults")
            assert_selected(NEW)
        finally:
            old_bit.chmod(mode)
    manage("rollback")
    assert_selected(OLD)
    rebuild(project, "rolled-back")
    manage("use", NEW)
    manage("uninstall", OLD, error="cannot uninstall")
    report["small_sha256"] = digest(small)
    manage("install", small, "--sha256", report["small_sha256"])
    report["installs"] = [json.loads(line) for line in manage("list").splitlines()]
    sizes = {r["id"]: r["installed"] for r in report["installs"]}
    require(len(sizes) == 3 and sizes[NEW] > sizes[NEW + "-minimal"], sizes)
    outer, inner = project, project / "packindex"
    manage("pin", OLD, cwd=outer)
    assert_selected(OLD, inner, True)
    manage("pin", NEW + "-minimal", cwd=inner)
    assert_selected(NEW + "-minimal", inner, True)
    assert_selected(OLD, outer, True)
    manage("unpin", cwd=inner)
    manage("pin", NEW + "-minimal", cwd=outer)
    rebuild(project, "offline")
    extra = home / "toolchains" / (NEW + "-minimal") / "user.txt"
    extra.write_bytes(b"keep")
    manage("uninstall", NEW + "-minimal", error="modified installation")
    manage("use", NEW + "-minimal", error="modified installation")
    require(extra.read_bytes() == b"keep", "user data lost")
    extra.unlink()
    manage("uninstall", NEW + "-minimal")
    manage("show", cwd=outer, error="not installed")
    manage("unpin", cwd=outer)
    assert_selected(NEW, outer)
    # The next CI steps need both full SDKs. Exercise removal with only
    # two versions left, then restore the previous one from its archive.
    manage("forget-rollback", NEW, error="is not the rollback version")
    manage("uninstall", OLD, error="forget-rollback")
    manage("forget-rollback", OLD)
    manage("rollback", error="no previous default")
    manage("uninstall", NEW, error="cannot uninstall")
    manage("uninstall", OLD)
    require(not (home / "toolchains" / OLD).exists(), "old version still installed")
    assert_selected(NEW)
    manage("install", old, "--sha256", ACCEPTED[OLD][1][TARGET])
    assert_selected(NEW)
    require(report["project"] == snapshot(project), "project changed")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("build", "verify"))
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--home", type=Path)
    parser.add_argument("--input", type=Path)
    args = parser.parse_args()
    if args.mode == "build" and not args.home or args.mode == "verify" and not args.input:
        parser.error("specify --home to build or --input to verify")
    args.assets, args.out = args.assets.resolve(), args.out.resolve()
    with tempfile.TemporaryDirectory(prefix="bit install ") as directory:
        record = exercise(args, Path(directory))
    dest = args.out / "install.json" if args.mode == "build" else args.out
    with dest.open("x", encoding="utf-8") as stream:
        stream.write(json.dumps(record, indent=2) + "\n")
    print(args.mode, record["target"], len(record["steps"]), "steps passed")

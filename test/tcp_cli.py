"""Check the TCP loopback program and the cancellation rules of its native driver."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from release_target import RELEASE_TARGETS, check_release_target, standalone_environment


def check_loopback(exe, project, *, jit=True, target=None):
    exe = Path(exe).resolve()
    with tempfile.TemporaryDirectory(prefix="sunbit tcp ") as tmp:
        root = Path(tmp)
        src = root / "source"
        shutil.copytree(project, src)
        entry = src / "main.goose"
        dest = root / "independent"
        dest.mkdir()
        cache = str(root / "empty cache")
        env = dict(os.environ, SUNBIT_HOME=cache, GOOSE_HOME=cache)
        env.pop("GOOSE_STDLIB", None)
        env.pop("GOOSE_TCCLIB", None)
        runtime_env = standalone_environment()
        for opt in ("-O0", "-O2"):
            app = src / ("loopback.exe" if os.name == "nt" else "loopback")
            cmd = [exe, "build", "--offline", opt, "-o", app, entry]
            built = subprocess.run(cmd, cwd=src, env=env, capture_output=True, timeout=120)
            if built.returncode:
                raise RuntimeError(f"TCP loopback build {opt}: {built.stderr!r}")
            moved = dest / app.name
            app.replace(moved)
            if target:
                check_release_target(moved, target)
            runs = [[moved]]
            if jit:
                runs.append([exe, "run", "--offline", opt, entry])
            for run in runs:
                r = subprocess.run(run, env=env if run[0] == exe else runtime_env,
                                   cwd=dest, capture_output=True, timeout=30)
                if r.returncode or r.stderr or r.stdout != b"received 6 bytes; reply 1\n":
                    raise RuntimeError(f"loopback {opt}: exit {r.returncode}, {r.stdout!r} {r.stderr!r}")


def check_native_driver(exe, base, cc, extra=(), *, stop_owner=False):
    import toolchain as tc

    fixtures = tc.REPO_ROOT / "test/runtime/fixtures"
    exe = Path(exe).resolve()
    with tempfile.TemporaryDirectory(prefix="network-driver-", dir=base) as tmp:
        root = Path(tmp)
        app = root / ("probe" + tc.EXE_SUFFIX)
        libs = tc.async_driver_link(exe, cc)
        metadata = json.loads((libs[0].parent / "backend.json").read_text(encoding="utf-8"))
        version = metadata["version"]
        source = tc.REPO_ROOT / "third_party/libuv" / f"libuv-v{version}.tar.gz"
        if metadata["name"] != "libuv" or hashlib.sha256(source.read_bytes()).hexdigest() != metadata["source_sha256"]:
            raise RuntimeError("packaged libuv provenance differs from the verified source archive")
        ok, log = cc.compile(fixtures / "tcp_backpressure.c", app, libs=libs, extra=extra)
        if not ok:
            raise RuntimeError(log)
        code, out, err = tc.run_capture([app], timeout=45)
        if code or err or out != f"queued write cancellation and physical close verified\nlibuv {version}\n":
            raise RuntimeError(f"real TCP backpressure: {code}\n{out}{err}")
        if stop_owner and os.name == "posix":
            probe = root / "stop-owner"
            ok, log = cc.compile(fixtures / "stop_owner.c", probe, libs=libs, extra=extra)
            if not ok:
                raise RuntimeError(log)
            code, out, err = tc.run_capture([probe], timeout=15)
            if code or err or out != "stop subscription released and host handler preserved\n":
                raise RuntimeError(f"stop ownership: {code}\n{out}{err}")
        for level in (0, 2):
            generated = root / "write.c"
            code, out, err = tc.run_capture([exe, f"-O{level}", "--standalone", "-o", generated,
                                             fixtures / "tcp_write_progress.goose"], timeout=90)
            if code:
                raise RuntimeError(out + err)
            ok, log = cc.compile([generated, fixtures.parent / "mock_tcp_driver.c"], app, opt=level, extra=extra)
            if not ok:
                raise RuntimeError(log)
            for unknown, line in ((False, "written 2"), (True, "failure -55 Progress.Unknown")):
                env = dict(os.environ)
                env.pop("SUNBIT_TEST_WRITE_UNKNOWN", None)
                if unknown:
                    env["SUNBIT_TEST_WRITE_UNKNOWN"] = "1"
                all_line = "failure -55 0 Progress.Unknown" if unknown else "interrupted 2 1"
                expected = "Completed { true }\n"
                for progress in (line + "\n", all_line + "\n", ""):
                    expected += (f"{progress}closed\nCancelled {{ 1 }}\n"
                                 f"{progress}closed\nCompleted {{ 7 }}\n")
                code, out, err = tc.run_capture([app], env=env, timeout=10)
                if code or out != expected or err:
                    raise RuntimeError(f"committed TCP write at -O{level}: exit {code}\n{out}{err}")
        return version


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True)
    parser.add_argument("--project", default=Path(__file__).resolve().parents[1] / "examples/tcp-loopback")
    parser.add_argument("--no-jit", action="store_true")
    parser.add_argument("--release-platform", choices=RELEASE_TARGETS)
    parser.add_argument("--check-stop-owner", action="store_true", help="also exercise the POSIX stop subscription owner")
    parser.add_argument("--driver", action="store_true", help="also check host backpressure, cancellation and queued accepts")
    args = parser.parse_args()
    check_loopback(args.exe, args.project, jit=not args.no_jit, target=args.release_platform)
    if args.driver or args.check_stop_owner:
        repo = Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(repo / "scripts"))
        import toolchain as tc
        with tempfile.TemporaryDirectory(prefix="tcp-driver-") as tmp:
            version = check_native_driver(args.exe, Path(tmp), tc.test_cc(os.environ.get("GOOSE_CC")),
                                          stop_owner=args.check_stop_owner)
            print(f"Verified libuv {version} from the packaged static library")
            for fixture in ("async_io/tcp_backlog", "async_io/tcp_deadline", "async_io/tcp_exact",
                            "codegen/async_failure_report"):
                original = repo / "test" / (fixture + ".goose")
                entry = Path(shutil.copy2(original, Path(tmp) / original.name))
                name = entry.stem
                expected = (repo / "test/expected" / (name + ".out")).read_text(encoding="utf-8")
                app = Path(tmp) / (name + tc.EXE_SUFFIX)
                compiler = Path(args.exe).resolve()
                cache = str(Path(tmp) / (name + "-cache"))
                env = dict(os.environ, SUNBIT_HOME=cache, GOOSE_HOME=cache)
                env.pop("GOOSE_STDLIB", None)
                env.pop("GOOSE_TCCLIB", None)
                subprocess.run([compiler, "build", "--offline", "-O2", "-o", app, entry],
                               check=True, env=env, cwd=tmp, timeout=120)
                if args.release_platform:
                    check_release_target(app, args.release_platform)
                runs = [([app], standalone_environment())]
                if not args.no_jit:
                    runs.append(([compiler, "run", "--offline", "-O2", entry], env))
                for command, run_env in runs:
                    code, out, err = tc.run_capture(command, cwd=tmp, env=run_env, timeout=30)
                    if code or err or out != expected:
                        raise RuntimeError(f"{name}: exit {code}\n{out}{err}")
    print("TCP loopback: fragmented transfer, half-close, response and relocated offline build verified")

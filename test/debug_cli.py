"""Exercise bit debug at the public command boundary, including its exit status."""
import argparse
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from debug_artifacts import ENTRY, require
from debug_validate import validate_report


def check_stalled_output(bit, work, env, args):
    # Keep the reader alive, but never drain it. Bit must finish even
    # when the pipe was already full before this request started.
    r, w = os.pipe()
    with os.fdopen(r, "rb"), os.fdopen(w, "wb") as stream:
        os.set_blocking(w, False)
        while True:
            try:
                os.write(w, b"x" * 512)
            except BlockingIOError:
                break
        os.set_blocking(w, True)
        for flags in ([], ["--json=1"], ["--json=1", *args]):
            p = subprocess.run([bit, "debug", *flags], cwd=work, env=env,
                               stdout=stream, stderr=stream, timeout=5)
            require(p.returncode == 1 and os.get_blocking(w), (flags, p.returncode))


def check_interface(bit, work):
    env = dict(os.environ, SUNBIT_HOME=str(work / "cache"), PATH=str(work / "missing-tools"),
               DEVELOPER_DIR=str(work / "no-xcode"))

    def run(*args, exe=bit):
        return subprocess.run([exe, *args], cwd=work, env=env, capture_output=True, timeout=20)

    help_text = run("help", "debug")
    require(help_text.returncode == 0 and b"usage: bit debug " in help_text.stdout, help_text)
    require(b"  debug " in run("help").stdout and b".SS debug" in run("help", "--man").stdout, help_text)
    require(all(run("debug", key).stdout == help_text.stdout for key in ("-h", "--help")), help_text)
    for shell in ("bash", "zsh", "fish", "powershell"):
        completion = run("completion", shell)
        prefix = b"-l " if shell == "fish" else b"--"
        require(completion.returncode == 0 and all(prefix + key in completion.stdout
                for key in (b"break", b"json=1", b"watch")), shell)
    goose = bit.with_name("goose" + bit.suffix)
    if goose.is_file():
        require(b"  debug " not in run("help", exe=goose).stdout, goose)
        require(run("debug", exe=goose).returncode != 0, goose)

    args = ["--test", ENTRY, "--break", ENTRY + ":2", "--watch", "w,h,a"]
    for flags in ([], ["--json"], ["--json=2"], ["--json=1", "--json=2"]):
        p = run("debug", *args, *flags)
        require(p.returncode == 2 and not p.stdout and p.stderr.strip() == b"debug requires --json=1", p)
    for flags in ([], args + ["--help"], args + ["--json=1"], args + ["--next", "2"],
                  args + ["--jit"], args + ["--profile", "dev-fast"], args + ["--", "SECRET"],
                  args + ["--backend", "SECRET"], [*args[:-1], "SECRET()"],
                  ["--test", "../SECRET_test.goose", *args[2:]],
                  [*args[:3], "/SECRET:2", *args[4:]], [*args[:3], "@calc/../SECRET:2", *args[4:]]):
        p = run("debug", "--json=1", *flags)
        require(p.returncode == 2 and not p.stderr and b"SECRET" not in p.stdout, p)
        r = validate_report(p.stdout, p.returncode)
        require(r["outcome"] == "invalid_request" and r["program"] == {"state": "not_started"}
                and r["cleanup"] == "not_needed" and "build" not in r, r)
    if os.name == "posix":
        # A failed report write must override even an invalid request.
        read_fd, write_fd = os.pipe()
        os.close(read_fd)
        with os.fdopen(write_fd, "wb") as stream:
            p = subprocess.run([bit, "debug", "--json=1"], cwd=work, env=env,
                               stdout=stream, stderr=subprocess.PIPE, timeout=10)
        require(p.returncode == 1 and not p.stderr, p)
        check_stalled_output(bit, work, env, args)
    # Missing GDB, unavailable Xcode, or Windows. Do not even read a project.
    p = run("debug", "--json=1", *args)
    require(p.returncode == 2 and not p.stderr, p)
    r = validate_report(p.stdout, p.returncode)
    require(r["outcome"] == "unsupported_backend" and r["program"] == {"state": "not_started"}
            and r["cleanup"] == "not_needed" and "build" not in r, r)
    require(not list(work.iterdir()), list(work.iterdir()))
    print("bit debug help, completions, request rejection and missing backend passed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--require-debugger", action="store_true")
    mode.add_argument("--no-live", action="store_true", help="only run checks independent of a host debugger")
    args = parser.parse_args()
    bit = args.exe.resolve()
    with TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        check_interface(bit, work)
        from debug_cli_failure import check_failures
        failure = work / "failure"
        failure.mkdir()
        check_failures(bit, failure)
        if not args.no_live:
            from debug_cli_live import check_live
            live = work / "live"
            live.mkdir()
            check_live(bit, live, args.require_debugger)


if __name__ == "__main__":
    main()

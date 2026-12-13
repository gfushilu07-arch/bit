"""The runtime's standard input and files at their edges (stdlib/os.goose),
built by `goose build` and, where the JIT runs, run by `goose run`: stdin
read as the bytes piped in, a carriage return before a line break and a
Ctrl-Z among them, which Windows' text mode would translate and stop at;
read_line taking off a carriage return only before a newline, never one the
builder held before or one at EOF, and keeping a NUL byte and a 70,000-byte
line, longer than stdio's buffer; read_stdin(out, max) appending at most max
bytes a call, past its 64 KB buffer too, and reading nothing for a max of 0;
and on POSIX write_file_atomic keeping the permissions of the file it
replaces."""
import errno
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import toolchain as tc


def reader_close_cases():
    """Totals and events. !N is failed attempt N, +/-N identify successful open N."""
    def sequential(numbers):
        return [f"{sign}{n}" for n in numbers for sign in ("+", "-")]

    def unwind(numbers):
        return [f"+{n}" for n in numbers] + [f"-{n}" for n in reversed(numbers)]

    paused = ["+3", "+4", "-4", "-3"]  # Reader 3 is still live when probe 4 opens.
    paired = ["+9", "+10", "-10", "-9", "+11", "+12", "-11", "-12"]
    return [
        ("stdlib/file_reader", [6, 5, 5], sequential(range(1, 6)) + ["!6"]),
        ("codegen/async_group_reader", [15, 15, 15],
         sequential((1,)) + [event for n in range(2, 16, 2)
                             for event in (f"+{n}", f"+{n+1}", f"-{n+1}", f"-{n}")]),
        # Two setup writes, one partial and two full pairs in sync mode,
        # then the same three async paths and a full pair cancelled mid-wait.
        # Defers close each full pair in acquisition order.
        ("codegen/async_bundle_cleanup", [16, 14, 14],
         sequential((1, 2)) + ["+3", "!4", "-3", "+4", "+5", "-4", "-5", "+6", "+7", "-6", "-7"] +
         ["+8", "!10", "-8"] + [event for n in (9, 11, 13)
                             for event in (f"+{n}", f"+{n+1}", f"-{n}", f"-{n+1}")]),
        # Two writes, partial acquisition, then cold parameters (5,4).
        # After entry, defers run in reverse acquisition order. The child
        # probe closes first on both completion and cancellation of a group.
        ("codegen/async_bundle_handoff", [16, 15, 15],
         sequential((1, 2)) + ["+3", "!4", "-3", "+4", "+5", "-4", "-5"] +
         unwind((6, 7)) + unwind((8, 9)) + unwind((10, 11, 12)) + unwind((13, 14, 15))),
        ("codegen/async_deadline_cleanup", [3, 3, 3], sequential(range(1, 4))),
        ("codegen/async_recursive_reader", [16, 16, 16],
         sequential((1,)) + unwind(range(2, 6)) + unwind(range(6, 9)) + unwind(range(9, 13)) + unwind(range(13, 17))),
        ("codegen/async_channel_reader", [8, 8, 8],
         sequential((1,)) + ["+2", "+3", "-2", "-3", "+4", "+5", "-4", "-5", "+6", "+7", "-7", "-6"] + sequential((8,))),
        ("codegen/async_stream_reader", [7, 7, 7], sequential(range(1, 8))),
        ("codegen/async_reader_failure", [7, 7, 7],
         sequential((1,)) + ["+2", "+3", "-3", "-2", "+4", "+5", "-5", "-4", "+6", "+7", "-7", "-6"]),
        ("codegen/coroutine_owned_reader", [14, 14, 14],
         sequential((1, 2)) + paused + sequential(range(5, 9)) + paired + sequential((13, 14))),
    ]


def check_reader_failures(exe, base, cc, extra=(), *, traced_jit=False):
    """Exercise the same FILE shim in standalone generated C and a traced JIT."""
    fixtures = tc.REPO_ROOT / "test/runtime/fixtures"
    source = fixtures / "file_read_failure.goose"
    with tempfile.TemporaryDirectory(prefix="reader-fault-", dir=base) as tmp:
        root = Path(tmp).resolve()
        (root / "input.bin").write_bytes(b"a" * 65536 + b"Btail")
        cfile = root / "program.c"
        wrapper = root / "wrapped.c"
        header = (fixtures / "reader_failure.h").as_posix()
        tc.write_text(wrapper, f'#include "{header}"\n#include "program.c"\n')
        app = root / ("reader" + tc.EXE_SUFFIX)
        events, observed = root / "events", root / "observed.errno"
        for level in (0, 2):
            opt = f"-O{level}"
            def build(entry):
                code, out, err = tc.run_capture([exe, opt, "--standalone", "-o", cfile, entry])
                if code:
                    raise RuntimeError(out + err)
                ok, log = cc.compile(wrapper, app, opt=1 if extra else level, extra=extra)
                if not ok:
                    raise RuntimeError(log)

            build(source)
            commands = [[app]]
            if traced_jit:
                commands.append([exe, "run", opt, source, "--"])
            for cmd in commands:
                for mode in ("partial", "unknown", "legacy", "real"):
                    events.unlink(missing_ok=True)
                    observed.unlink(missing_ok=True)
                    env = dict(os.environ, BIT_READER_EVENTS=str(events), BIT_READER_FAULT=mode)
                    rc, out, err = tc.run_capture([*cmd, mode], cwd=root, env=env, timeout=30)
                    trace = events.read_text().splitlines() if events.exists() else []
                    if rc or err or trace != ["+1", "-1"]:
                        raise RuntimeError(f"{cmd} {opt} {mode}: exit {rc}, events {trace}\n{out}{err}")
                    if mode == "legacy":
                        expected = "legacy\n"
                    else:
                        raw = int(observed.read_text()) if mode == "real" else (errno.EACCES if mode == "partial" else 0)
                        kind = "PermissionDenied" if raw in (errno.EACCES, errno.EPERM) else "Other"
                        expected = f"{raw} ErrorKind.{kind}\n"
                    if out != expected:
                        raise RuntimeError(f"{cmd} {opt} {mode}: expected {expected!r}, got {out!r}")

            if traced_jit:
                # The CLI must forward the actual CRT failure, even on hosts
                # where opening a directory fails before a read can be tested.
                manifest = tc.REPO_ROOT / "examples/sumcheck/bit.project"
                (root / "SHA256SUMS").write_bytes(b"")
                events.unlink(missing_ok=True)
                observed.unlink(missing_ok=True)
                env = dict(os.environ, BIT_READER_EVENTS=str(events), BIT_READER_FAULT="real")
                rc, out, err = tc.run_capture(
                    [exe, "run", opt, "--locked", "--offline", "--project", manifest, "--"],
                    cwd=root, env=env, timeout=60)
                trace = events.read_text().splitlines() if events.exists() else []
                raw = int(observed.read_text()) if observed.exists() else 0
                if (rc != 2 or out or not raw or trace != ["+1", "-1"] or
                        err != f"sumcheck: SHA256SUMS: read failed ({raw})\n"):
                    raise RuntimeError(f"sumcheck {opt}: exit {rc}, errno {raw}, events {trace}\n{out}{err}")

            # --only runs the archive reader after closing the manifest.
            project = tc.REPO_ROOT / "examples/sumcheck"
            build(project / "main.goose")
            (root / "SHA256SUMS").write_bytes(b"0" * 64 + b"  input.bin\n")
            commands = [[app]]
            if traced_jit:
                commands.append([exe, "run", opt, "--locked", "--offline", "--project", project / "bit.project", "--"])
            for cmd in commands:
                events.unlink(missing_ok=True)
                observed.unlink(missing_ok=True)
                env = dict(os.environ, BIT_READER_EVENTS=str(events), BIT_READER_FAULT="archive-both")
                rc, out, err = tc.run_capture([*cmd, "--only", "input.bin"], cwd=root, env=env, timeout=60)
                trace = events.read_text().splitlines() if events.exists() else []
                raw = int(observed.read_text()) if observed.exists() else 0
                expected = (f"sumcheck: input.bin: read failed ({raw})\n"
                            f"sumcheck: input.bin: close failed ({errno.EIO})\n")
                if (rc != 1 or out != "input.bin: FAILED\n" or not raw or err != expected or
                        trace != ["+1", "-1", "+2", "-2"]):
                    raise RuntimeError(f"sumcheck {opt}: exit {rc}, errno {raw}, events {trace}\n{out}{err}")


def check_reader_closes(exe, base, cc, extra=(), *, traced_jit=False):
    """Observe the C library calls independently of the language's ownership checks."""
    check_reader_failures(exe, base, cc, extra, traced_jit=traced_jit)
    with tempfile.TemporaryDirectory(prefix="reader-closes-", dir=base) as tmp:
        root = Path(tmp).resolve()
        generated = root / "program.c"
        wrapper = root / "traced.c"
        trace = tc.REPO_ROOT / "bench" / "logq_reader" / "trace.h"
        tc.write_text(wrapper, f'#include "{trace.as_posix()}"\n#include "program.c"\n')
        report = root / "counts"
        app = root / ("reader" + tc.EXE_SUFFIX)
        events = root / "events"
        env = dict(os.environ, BIT_READER_TRACE=str(report), BIT_READER_EVENTS=str(events))

        def verify(command, label, expected, counts, order):
            report.unlink(missing_ok=True)
            events.unlink(missing_ok=True)
            code, out, err = tc.run_capture(command, cwd=root, env=env, timeout=120)
            actual = report.read_text().split() if report.exists() else []
            observed = events.read_text().splitlines() if events.exists() else []
            if code or err or out != expected or actual != list(map(str, counts)) or observed != order:
                raise RuntimeError(f"{label}: exit {code}, counts {actual}, events {observed}\n"
                                   f"expected counts {counts}, events {order}\n{out}{err}")

        for program, counts, order in reader_close_cases():
            fixture = tc.REPO_ROOT / "test" / (program + ".goose")
            expected = (tc.REPO_ROOT / "test/expected" / (fixture.stem + ".out")).read_text()
            for level in (0, 2):
                label = f"{program} at -O{level}"
                if traced_jit:
                    verify([exe, "run", f"-O{level}", fixture], "JIT " + label, expected, counts, order)
                code, out, err = tc.run_capture([exe, f"-O{level}", "--standalone", "-o", generated, fixture])
                if code:
                    raise RuntimeError(f"generating {label}:\n{out}{err}")
                ok, log = cc.compile(wrapper, app, opt=1 if extra else level, extra=extra)
                if not ok:
                    raise RuntimeError(f"building {label}:\n{log}")
                verify([app], "native " + label, expected, counts, order)

PROGRAM = """\
import std;
import os;

// Standard input as the program reads it: with `all`, read_stdin's bytes;
// with `lines`, read_line's lines, each followed by a `|`, into a builder
// that holds `x` and a carriage return already; with `pieces` and a max,
// read_stdin(got, max) until it returns false, printing got.len after each
// call; with a path, nothing, but write_file_atomic of `new` over that file.
fn main() {
    let argv = args();
    var got: u8[>..] = [];
    if argv[1] == "all" {
        read_stdin(got);
    } else if argv[1] == "lines" {
        got.append("x\\r");
        while read_line(got) { got.append("|"); }
    } else if argv[1] == "status" {
        got.append("x");
        print(read_line_status(got));
        print(read_line_status(got));
    } else if argv[1] == "bounded" {
        let max, _ = parse_int(argv[2]);
        got.append("x");
        print(read_line_status(got, max));
        print(read_line_status(got, max));
    } else if argv[1] == "pieces" {
        let max, _ = parse_int(argv[2]);
        while read_stdin(got, max) { print(got.len); }
    } else {
        print(write_file_atomic(argv[1], "new"));
        return;
    }
    print(got.len);
    for b in got { print(b); }
}
"""


def check_runtime_io(exe, base, *, jit):
    """Raises RuntimeError on a failure."""
    base = Path(base).resolve()
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="runtime-io-", dir=base) as tmp:
        root = Path(tmp)
        env = dict(os.environ, GOOSE_HOME=str(root / "home"))
        source = root / "runtime_io.goose"
        tc.write_text(source, PROGRAM)
        app = root / ("runtime_io" + tc.EXE_SUFFIX)

        def run(argv, stdin=b""):
            r = subprocess.run([str(a) for a in argv], cwd=root, env=env, input=stdin,
                               capture_output=True, timeout=300)
            return r.returncode, tc.decode(r.stdout), tc.decode(r.stderr)

        code, out, err = run([exe, "build", "-o", app, source])
        if code != 0:
            raise RuntimeError(f"runtime io: goose build:\n{out}{err}")
        runners = [("built", [app])] + ([("JIT", [exe, "run", source, "--"])] if jit else [])
        cases = [("status", b"", [0, 0, 1, 120]),
                 ("status", b"z", [1, 0, 2, 120, 122]),
                 ("status", b"\r\n", [1, 0, 1, 120]),
                 ("bounded 0", b"\r\n\n", [1, 1, 1, 120]),
                 ("bounded -1", b"z\n", [-2, 0, 1, 120]),
                 ("bounded 3", b"a\0b\r\n\r", [1, 1, 5, 120, 97, 0, 98, 13]),
                 ("bounded 3", b"xy\r\r\nxyz", [1, 1, 7, 120, 120, 121, 13, 120, 121, 122]),
                 ("bounded 3", b"xyz\r", [-2, 0, 1, 120]),
                 ("bounded 3", b"ok\n" + b"z" * 1000000, [1, -2, 3, 120, 111, 107]),
                 ("bounded 3", b"z" * 1000000 + b"\r\nok", [-2, 1, 3, 120, 111, 107]),
                 ("all", b"a\r\nb\x1ac", [6, 97, 13, 10, 98, 26, 99]),
                 ("lines", b"\nab\r\n", [6, 120, 13, 124, 97, 98, 124]),
                 ("lines", b"ab\r", [6, 120, 13, 97, 98, 13, 124]),
                 ("lines", b"\r", [4, 120, 13, 13, 124]),
                 ("lines", b"ab", [5, 120, 13, 97, 98, 124]),
                 ("lines", b"", [2, 120, 13]),
                 ("lines", b"ab\r\ncd\r", [9, 120, 13, 97, 98, 124, 99, 100, 13, 124]),
                 ("lines", b"ab\r\r\n", [6, 120, 13, 97, 98, 13, 124]),
                 ("lines", b"a\x00b\n" + b"z" * 70000 + b"\r\n",
                  [70007, 120, 13, 97, 0, 98, 124] + [122] * 70000 + [124]),
                 ("pieces 3", b"abcdefg", [3, 6, 7, 7, 97, 98, 99, 100, 101, 102, 103]),
                 ("pieces 3", b"", [0]),
                 ("pieces 0", b"ab", [0]),
                 ("pieces 100000", b"z" * 150000, [100000, 150000, 150000] + [122] * 150000)]
        for how, argv in runners:
            for mode, data, want in cases:
                code, out, err = run(argv + mode.split(), data)
                if code != 0 or out.split() != [str(n) for n in want]:
                    raise RuntimeError(f"runtime io: the {how} program reading {data!r} with "
                                       f"{mode}: wanted {want}, got exit {code}:\n{out}{err}")
        if tc.IS_WINDOWS:
            return
        for how, argv in runners:
            for flags in (["status"], ["bounded", "3"]):
                rd, wr = os.pipe()
                try:
                    os.set_blocking(rd, False)
                    os.write(wr, b"partial")
                    r = subprocess.run([*argv, *flags], cwd=root, env=env, stdin=rd,
                                       capture_output=True, timeout=300)
                    if r.returncode or tc.decode(r.stdout) != "-1\n-1\n1\n120\n" or r.stderr:
                        raise RuntimeError(f"runtime io: {how} failed to preserve the builder on read error: {r}")
                finally:
                    os.close(rd)
                    os.close(wr)
        for mode in (0o600, 0o755):
            target = root / f"kept_{mode:o}.txt"
            target.write_text("old")
            target.chmod(mode)
            for how, argv in runners:
                code, out, err = run(argv + [target])
                have = stat.S_IMODE(target.stat().st_mode)
                if code != 0 or target.read_text() != "new" or have != mode:
                    raise RuntimeError(f"runtime io: the {how} program's write_file_atomic over a "
                                       f"file of mode {mode:o} left mode {have:o}, exit {code}:"
                                       f"\n{out}{err}")
                target.write_text("old")


def check_positioned_reads(exe, base, *, jit):
    """Compare JIT and relocated offline native programs against the same byte and cleanup observations."""
    fixture = tc.REPO_ROOT / "test/async_io/positioned_read.goose"
    expected = (tc.REPO_ROOT / "test/expected/positioned_read.out").read_text()
    with tempfile.TemporaryDirectory(prefix="positioned-read-", dir=base) as tmp:
        root = Path(tmp).resolve()
        source = root / fixture.name
        source.write_bytes(fixture.read_bytes())
        env = dict(os.environ, GOOSE_HOME=str(root / "empty home"))
        dest = root / "independent run"
        dest.mkdir()
        app = root / ("program" + tc.EXE_SUFFIX)
        for opt in ("-O0", "-O2"):
            code, out, err = tc.run_capture([exe, "build", opt, "--offline", "-o", app, source],
                                            cwd=root, env=env, timeout=120)
            if code:
                raise RuntimeError(f"positioned read build {opt}:\n{out}{err}")
            moved = dest / (opt + tc.EXE_SUFFIX)
            app.rename(moved)
            runs = [[moved]]
            if jit:
                runs.append([exe, "run", opt, "--offline", source])
            for command in runs:
                code, out, err = tc.run_capture(command, cwd=dest, env=env, timeout=30)
                if code or out != expected or err:
                    raise RuntimeError(f"positioned read {command[0]} {opt}: exit {code}\n{out}{err}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Compare real Reader calls in a traced JIT and standalone C.")
    parser.add_argument("--traced-jit", type=Path, required=True, help="bit built with test/reader_trace.cmake")
    args = parser.parse_args()
    check_reader_closes(args.traced_jit.resolve(), None, tc.test_cc("native"), traced_jit=True)
    print(f"Reader error cases and {len(reader_close_cases())} close traces matched on JIT and native at -O0/-O2")

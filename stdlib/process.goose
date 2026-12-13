// Synchronous binary capture. Buffers bound each stream independently.
namespace process;

enum Status { Exited, Signaled, StartError, TimedOut, OutputLimit, IoError, Invalid }
struct Result { status: Status, code: i64, stdout_len: i64, stderr_len: i64 }

extern fn capture_bytes(argv: const u8[:], cwd: const u8[:], timeout_ms: i64,
                        stdout: u8[:], stderr: u8[:], code: i64&, nout: i64&, nerr: i64&) -> i64 = "gs_process_capture";

extern fn capture_managed_bytes(argv: const u8[:], cwd: const u8[:], timeout_ms: i64,
                        stdout: u8[:], stderr: u8[:], code: i64&, nout: i64&, nerr: i64&) -> i64 = "gs_process_capture_managed";

fn run_impl<T>(executable: const u8[:], args: T[:], cwd: const u8[:], timeout_ms: i64,
       stdout: u8[:], stderr: u8[:], managed: bool) -> Result {
    var result = Result { status: Status.Invalid, code: 0, stdout_len: 0, stderr_len: 0 };
    var argv: u8[>..] = [];
    for c in executable { if c == 0 { return result; } }
    argv.append(executable);
    argv.push(0);
    for arg in args {
        for c in arg { if c == 0 { return result; } }
        argv.append(arg);
        argv.push(0);
    }
    var dir: u8[>..] = [];
    dir.append(cwd);
    dir.push(0);
    let tag = if managed {
        capture_managed_bytes(argv, dir, timeout_ms, stdout, stderr, result.code, result.stdout_len, result.stderr_len)
    } else {
        capture_bytes(argv, dir, timeout_ms, stdout, stderr, result.code, result.stdout_len, result.stderr_len)
    };
    if tag == 0 { result.status = Status.Exited; }
    else if tag == 1 { result.status = Status.Signaled; }
    else if tag == 2 { result.status = Status.StartError; }
    else if tag == 3 { result.status = Status.TimedOut; }
    else if tag == 4 { result.status = Status.OutputLimit; }
    else if tag == 5 { result.status = Status.IoError; }
    return result;
}

fn run<T>(executable: const u8[:], args: T[:], cwd: const u8[:], timeout_ms: i64,
       stdout: u8[:], stderr: u8[:]) -> Result {
    return run_impl<T>(executable, args, cwd, timeout_ms, stdout, stderr, false);
}

// Supplies an element type for an empty argument literal.
fn run(executable: const u8[:], args: (const u8[:])[0], cwd: const u8[:], timeout_ms: i64,
       stdout: u8[:], stderr: u8[:]) -> Result {
    return run<const u8[:]>(executable, args, cwd, timeout_ms, stdout, stderr);
}

fn run_managed<T>(executable: const u8[:], args: T[:], cwd: const u8[:], timeout_ms: i64,
       stdout: u8[:], stderr: u8[:]) -> Result {
    return run_impl<T>(executable, args, cwd, timeout_ms, stdout, stderr, true);
}

// Supplies an element type for an empty argument literal.
fn run_managed(executable: const u8[:], args: (const u8[:])[0], cwd: const u8[:], timeout_ms: i64,
       stdout: u8[:], stderr: u8[:]) -> Result {
    return run_managed<const u8[:]>(executable, args, cwd, timeout_ms, stdout, stderr);
}

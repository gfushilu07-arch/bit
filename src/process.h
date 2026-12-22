// Goose compiler — other processes. Starting a program and collecting what it
// prints, finding one on PATH, and setting this process's environment: the
// compiler's one window onto the tools it calls (a C compiler, cmake, git).
// Implemented in process.cpp over third_party/subprocess/subprocess.h, a
// translation unit of its own, so that no platform header reaches the
// compiler's own.
#pragma once

namespace goose {

struct ProcessResult {
    bool started = false;   // False: the program could not be run, and `output` says why.
    int code = -1;          // Its exit code, once started.
    string output;          // What it wrote to stdout and stderr, interleaved as it came.
    bool timed_out = false; // Deadline expired, possibly before launch. No exit code.
};

// Runs argv (argv[0] the program: a path, or a name looked up on PATH) in
// `cwd`, or in this process's working directory when that is empty, with
// this process's environment, and collects what it prints. Its stdin is
// closed immediately: no input is sent. With `echo` the
// output is also written to stderr as it arrives, for -v; either way the
// live line (progress.h) sees it.
// A forward stream receives child output immediately instead of retaining it in memory.
ProcessResult RunProcess(const vector<string> &argv, const string &cwd = "", bool echo = false, FILE *forward = nullptr);
// Capture command output without exposing it to the terminal progress line.
ProcessResult RunQuietProcess(const vector<string> &argv);

using ProcessDeadline = chrono::steady_clock::time_point;

// Bind on each participating thread. Shared cache helpers without an
// explicit deadline must still observe the enclosing request's budget.
class ProcessBudget {
    static thread_local const ProcessBudget *current;
    const ProcessBudget *previous;
public:
    const ProcessDeadline deadline;
    const atomic<bool> &cancel;
    struct Expired { bool cancelled; bool unconfirmed = false; };
    struct CleanupFailed {};

    ProcessBudget(ProcessDeadline end, const atomic<bool> &flag)
        : previous(current), deadline(end), cancel(flag) { current = this; }
    ~ProcessBudget() { current = previous; }
    ProcessBudget(const ProcessBudget &) = delete;
    ProcessBudget &operator=(const ProcessBudget &) = delete;
    static const ProcessBudget *Current() { return current; }
    void Check() const {
        if (cancel.load()) throw Expired{true};
        if (chrono::steady_clock::now() >= deadline) throw Expired{false};
    }
};

// Each adapter owns one session. Send/Receive exchange payloads, either
// Content-Length framed (DAP) or one record per line (MI). The owner must
// check Finish even after a Failure. Success also requires !ProtocolError()
// after the last drain, in case invalid input followed a valid response.
class DebugSession {
    struct State;
    unique_ptr<State> state;
public:
    struct Failure { string outcome; };
    DebugSession(ProcessDeadline deadline, const atomic<bool> &cancel, bool lines = false);
    ~DebugSession();
    void Start(const vector<string> &debugger, const string &cwd = "");
    void StartProgram(const vector<string> &program, const string &cwd = "");
    void Send(const string &payload);
    // The one-shot Linux MI driver can adopt and reap an inferior's
    // children. Prepare before -exec-run and verify the reported leader.
    void PrepareInferior(const string &program);
    void TrackInferior(int pid, const string &program);
    // A reported PID can already be gone. Only a live, pinned process
    // supplies evidence for a Linux stop.
    bool InferiorAlive() const;
    // One-way shutdown, even after timeout or cancellation. Only one
    // fixed protocol exit request is allowed. The adapter must match its
    // response via Receive. The last 300 ms of the 2 s are for Finish.
    void BeginCleanup();
    void SendDisconnect(int seq);
    void SendGdbExit(int seq);
    string Receive();
    uint64_t ProgramBytes() const;
    uint64_t LogBytes() const;
    bool ProtocolError() const;
    // An LLDB-launched program can have its own process group. A local
    // PID from the adapter is for checking exit only, never for killing.
    bool Finish(int local_pid = 0);
    // Only the adapter knows which messages can follow a shutdown reply.
    // After Finish the reader has joined and the queue cannot grow.
    deque<string> TakeRemaining();
};

// Run an absolute executable in its own process group or job. Both child
// streams go directly to forward. No pipe has to reach EOF before cleanup.
ProcessResult RunProcessUntil(const vector<string> &argv, const string &cwd,
                              FILE *forward, ProcessDeadline deadline);

// The development loop monitors edits and the group leader on one
// thread. The process tree must have a single owner, even on exceptions.
class WatchProcess {
    struct State;
    unique_ptr<State> state;
public:
    WatchProcess();
    ~WatchProcess();
    void Start(const vector<string> &argv, const string &cwd);
    optional<int> Poll(); // A completed leader is reaped, including its group.
    int Stop();
    // Run a preflight helper with merged binary output. Cancellation also
    // ends helpers that still hold the pipe after their parent exits.
    static ProcessResult Capture(const vector<string> &argv, const atomic<bool> &cancel);
};

// Exchange framed binary requests and replies. Keep stderr out of the data
// stream and drain it concurrently even when the child is tracing each read.
void RunProcessSession(const vector<string> &argv, const function<void(FILE *, FILE *)> &exchange);

// The full path of the program `name` on PATH, or on `path` (a list in PATH's
// form) where that is given, or "" when there is none. On Windows a name
// without an extension is tried with the ones PATHEXT lists (.exe, .cmd,
// .bat, ...). A name holding a path separator is returned as it is when it
// exists.
string FindOnPath(const string &name, const char *path = nullptr);

// Sets a variable in this process's environment, where getenv and every
// process started from here see it.
void SetEnvVar(const string &name, const string &value);

#ifdef _WIN32
// For a fixed cmd /u probe. Decode its UTF-16LE pipe without displaying
// the environment on the live progress line. Empty on command failure.
string RunCmdProbe(const vector<string> &argv, const string &cwd);
#endif

// Read one generation while another process may atomically replace the file.
// A missing file returns nullopt. Other I/O errors are reported to the caller.
optional<string> ReadFileSnapshot(const string &path);

// Only regular files supply bytes. Do not wait for a FIFO writer, even
// when a save replaces the directory entry while we are opening it.
filesystem::file_type ReadWatchFile(const string &path, bool follow, optional<string> &bytes);

// An exclusive cross-process lock on a persistent file. The OS releases it
// when this object (or the process) exits; children do not inherit it. The
// file must not be removed, since waiters may already have it open. While
// another process holds it, the live line (progress.h) says `waiting`.
class FileLock {
    intptr_t handle = -1;
public:
    FileLock(const string &path, const string &waiting, ProcessDeadline deadline = ProcessDeadline::max());
    bool acquired() const { return handle != -1; }  // False only on deadline expiry.
    ~FileLock();
    FileLock(const FileLock &) = delete;
    FileLock &operator=(const FileLock &) = delete;
};

// Loads the shared library at `path`, a package's JIT library, and reads
// the table its goose_symbols function hands out (native.h): the names of
// the package's C functions and their addresses, appended to `out`. False,
// with `err` saying why, when it cannot be loaded or has no such table.
bool LoadSharedSymbols(const string &path, vector<pair<string, const void *>> &out, string &err);

// The macOS SDK this machine has active, where the C library's headers are;
// "" elsewhere, or where none is installed.
string MacSdkPath();

// argv as one line a shell would read back as argv, for printing a command
// (-v, --dry-run): arguments with spaces or shell characters are quoted.
string CommandLineText(const vector<string> &argv);

// Best-effort output between workers. Include the newline in text.
// The POSIX supervisor must ignore SIGPIPE.
void WatchMessage(const string &text, FILE *stream = stderr);

}  // namespace goose

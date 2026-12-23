// Included only by process.cpp: keep OS types out of the compiler headers.
namespace session_detail {
using SessionClock = chrono::steady_clock;
using SessionFailure = DebugSession::Failure;
#ifdef _WIN32
constexpr gs_group_stream NoStream = nullptr;
#else
constexpr gs_group_stream NoStream = -1;
#endif

// Only the parent's endpoint is nonblocking. A backend may use ordinary
// buffered stdio. Each child gets only its own end via gs_group_start_io.
struct SessionPipe {
    gs_group_stream parent = NoStream, child = NoStream;
    bool eof = false;
    SessionPipe() = default;
    SessionPipe(const SessionPipe &) = delete;
    SessionPipe &operator=(const SessionPipe &) = delete;
    ~SessionPipe() { Reset(); }
    void Reset() { Close(child); Close(parent); }

    static void Close(gs_group_stream &stream) {
        if (stream == NoStream) return;
#ifdef _WIN32
        CloseHandle(stream);
#else
        close(stream);
#endif
        stream = NoStream;
    }

    void Open(bool input = false) {
#ifdef _WIN32
        if (!input) {
            if (!CreatePipe(&parent, &child, nullptr, 65536)) throw SessionFailure{"launch_failed"};
            return;
        }
        // PIPE_NOWAIT on a byte pipe permits partial writes. In particular
        // never wait on a debugger that stopped reading its command channel.
        static atomic<unsigned> serial {0};
        auto name = L"\\\\.\\pipe\\sunbit-session-" + to_wstring(GetCurrentProcessId()) + L"-" +
                    to_wstring(++serial);
        parent = CreateNamedPipeW(name.c_str(), PIPE_ACCESS_OUTBOUND | FILE_FLAG_FIRST_PIPE_INSTANCE,
                                  PIPE_TYPE_BYTE | PIPE_NOWAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                  1, 65536, 0, 0, nullptr);
        if (parent == INVALID_HANDLE_VALUE) {
            parent = NoStream;
            throw SessionFailure{"launch_failed"};
        }
        child = CreateFileW(name.c_str(), GENERIC_READ, 0, nullptr, OPEN_EXISTING, 0, nullptr);
        if (child == INVALID_HANDLE_VALUE) {
            child = NoStream;
            throw SessionFailure{"launch_failed"};
        }
#else
        int fd[2];
        if (input ? socketpair(AF_UNIX, SOCK_STREAM, 0, fd) : pipe(fd))
            throw SessionFailure{"launch_failed"};
        parent = fd[0];
        child = fd[1];
        for (auto stream : {&parent, &child}) {
            if (*stream <= STDERR_FILENO) {
                int moved = fcntl(*stream, F_DUPFD_CLOEXEC, STDERR_FILENO + 1);
                if (moved < 0) throw SessionFailure{"launch_failed"};
                close(*stream);
                *stream = moved;
            } else if (fcntl(*stream, F_SETFD, FD_CLOEXEC) < 0) throw SessionFailure{"launch_failed"};
        }
        if (fcntl(parent, F_SETFL, O_NONBLOCK) < 0) throw SessionFailure{"launch_failed"};
#ifdef SO_NOSIGPIPE
        int yes = 1;
        if (input && setsockopt(parent, SOL_SOCKET, SO_NOSIGPIPE, &yes, sizeof yes))
            throw SessionFailure{"launch_failed"};
#endif
#endif
    }

    // An empty read and a temporarily empty pipe are different evidence
    // when a grandchild may still own a writer.
    int Read(char *buf, unsigned capacity) {
        if (eof || parent == NoStream) return 0;
#ifdef _WIN32
        DWORD ready = 0, n = 0;
        if (PeekNamedPipe(parent, nullptr, 0, nullptr, &ready, nullptr)) {
            if (!ready) return 0;
            if (ReadFile(parent, buf, min<DWORD>(ready, capacity), &n, nullptr)) return (int)n;
        }
        if (GetLastError() != ERROR_BROKEN_PIPE) return -1;
#else
        ssize_t n;
        do { n = read(parent, buf, capacity); } while (n < 0 && errno == EINTR);
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return 0;
        if (n) return (int)n;
#endif
        eof = true;
        return 0;
    }

    int Write(string_view bytes) {
#ifdef _WIN32
        DWORD written = 0;
        // A nonblocking pipe can decline a write larger than its entire
        // buffer without transferring even the header. Make partial progress
        // explicit so a stalled send cannot be followed by another frame.
        DWORD chunk = (DWORD)min<size_t>(bytes.size(), 16384);
        if (WriteFile(parent, bytes.data(), chunk, &written, nullptr)) return (int)written;
        return -1;
#else
#ifdef MSG_NOSIGNAL
        auto n = send(parent, bytes.data(), bytes.size(), MSG_NOSIGNAL);
#else
        auto n = send(parent, bytes.data(), bytes.size(), 0);
#endif
        if (n < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)) return 0;
        return (int)n;
#endif
    }
};

struct SessionChild {
    gs_group group {};
    bool active = false, attempted = false;
    int code = -1;
    SessionChild() = default;
    SessionChild(const SessionChild &) = delete;
    SessionChild &operator=(const SessionChild &) = delete;
    ~SessionChild() { Stop(SessionClock::now() + chrono::seconds(2)); }

    int Start(const vector<string> &argv, const string &cwd, SessionPipe &out,
              SessionPipe *err = nullptr, SessionPipe *in = nullptr,
              [[maybe_unused]] const char *cmd_probe = nullptr) {
        if (exchange(attempted, true) || argv.empty() || argv.front().empty())
            throw SessionFailure{"launch_failed"};
        out.Open();
        if (err) err->Open();
        if (in) in->Open(true);
        vector<char *> args;
        for (auto &s : argv) args.push_back(const_cast<char *>(s.c_str()));
        args.push_back(nullptr);
        auto input = in ? in->child : NoStream;
        auto diagnostic = err ? err->child : out.child;
#ifdef _WIN32
        auto error = gs_group_start_io(&group, args.data(), cwd.c_str(), input, out.child, diagnostic, cmd_probe);
#else
        auto error = gs_group_start_io(&group, args.data(), cwd.c_str(), input, out.child, diagnostic);
#endif
        active = !error;
        SessionPipe::Close(out.child);
        if (err) SessionPipe::Close(err->child);
        if (in) SessionPipe::Close(in->child);
        return error;
    }

    bool Exited() {
        int done = 0;
#ifdef _WIN32
        int error = gs_group_wait(&group, 0, &done);
#else
        int error = gs_group_poll(&group, &done);
#endif
        if (error) throw SessionFailure{"protocol_error"};
        return done != 0;
    }

    // Never use the normal gs_group_finish's unbounded wait in a session.
    // Retain the guard until after signalling so a recycled group id can
    // never be mistaken for a descendant of this request.
    bool Stop(ProcessDeadline end) {
        if (!active) return true;
        active = false;
#ifdef _WIN32
        bool ok = TerminateJobObject(group.job, 1) != 0;
        JOBOBJECT_BASIC_ACCOUNTING_INFORMATION counts {};
        do {
            if (!QueryInformationJobObject(group.job, JobObjectBasicAccountingInformation,
                                            &counts, sizeof counts, nullptr)) { ok = false; break; }
            if (!counts.ActiveProcesses) break;
        } while (WaitForRetry(end));
        DWORD status;
        auto left = chrono::ceil<chrono::milliseconds>(end - SessionClock::now()).count();
        if (counts.ActiveProcesses || WaitForSingleObject(group.process, (DWORD)max<int64_t>(0, left)) != WAIT_OBJECT_0 ||
            !GetExitCodeProcess(group.process, &status)) ok = false;
        else code = (int)status;
        CloseHandle(group.process);
        CloseHandle(group.job);
        return ok;
#else
        int done = 0;
        bool ok = !gs_group_peek(group.guard, &done);
        int error = ok && kill(-group.guard, SIGKILL) < 0 ? errno : 0;
        close(group.owner);
        if (gs_group_peek(group.pid, &done)) ok = false;
        else {
#ifdef __APPLE__
            if (done && error == EPERM) error = 0;
#endif
            if (!done && kill(group.pid, SIGKILL) < 0 && errno != ESRCH) ok = false;
        }
        auto reap = [&](pid_t child, int *status) {
            do {
                auto result = waitpid(child, status, WNOHANG);
                if (result == child) return true;
                if (result < 0 && errno != EINTR) return false;
            } while (WaitForRetry(end));
            return false;
        };
        int status;
        if (!reap(group.guard, nullptr)) ok = false;
        if (!reap(group.pid, &status)) return false;
        code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
        return ok && (!error || error == ESRCH);
#endif
    }
};

// GDB launches the inferior as a separate process group. The debugger's
// guard cannot protect that group. Only the single-request MI driver uses
// the process-wide subreaper setting, and restores it in Finish.
struct Inferior {
    string program;
    bool prepared = false, trusted = true;
    int leader = 0;
#if defined(__linux__) && defined(SYS_pidfd_open) && defined(SYS_pidfd_send_signal)
    int debugger = 0, fd = -1, previous = 0, reported = 0;
    set<int> existing;
    struct stat image {};

    void Prepare(int owner, const string &path) {
        // Snapshot the driver's own children before it can adopt any new
        // ones. Only a fresh, matching group leader is eligible for recovery.
        if (stat(path.c_str(), &image) || !S_ISREG(image.st_mode) ||
            !Children(getpid(), [&](int pid) { existing.insert(pid); }))
            throw SessionFailure{"unsupported_backend"};
        // Check support before launch, without signalling any other process.
        int probe = (int)syscall(SYS_pidfd_open, getpid(), 0);
        if (probe < 0) throw SessionFailure{"unsupported_backend"};
        bool available = !syscall(SYS_pidfd_send_signal, probe, 0, nullptr, 0);
        close(probe);
        if (!available || prctl(PR_GET_CHILD_SUBREAPER, &previous) ||
            (!previous && prctl(PR_SET_CHILD_SUBREAPER, 1L))) throw SessionFailure{"unsupported_backend"};
        debugger = owner;
    }

    static bool Children(int owner, const function<void(int)> &visit) {
        auto path = cat("/proc/", owner, "/task/", owner, "/children");
        auto file = fopen(path.c_str(), "r");
        if (!file) return false;
        int pid;
        while (fscanf(file, "%d", &pid) == 1) visit(pid);
        bool ok = feof(file) && !ferror(file);
        fclose(file);
        return ok;
    }

    static bool Child(int pid, int owner) {
        auto path = cat("/proc/", pid, "/status");
        auto file = fopen(path.c_str(), "r");
        if (!file) return false;
        char line[512];
        int parent = 0;
        while (fgets(line, sizeof line, file))
            if (sscanf(line, "PPid: %d", &parent) == 1) break;
        fclose(file);
        return parent == owner;
    }

    bool Alive() const {
        struct pollfd watch { fd, POLLIN, 0 };
        return fd >= 0 && poll(&watch, 1, 0) == 0;
    }

    // Linux 6.9 introduced PIDFD_SIGNAL_PROCESS_GROUP. Using the pidfd
    // rather than a numeric PGID also protects against reuse after exit.
    void Signal() {
        if (fd < 0) return;
        constexpr unsigned group = 1U << 2;
        if (!syscall(SYS_pidfd_send_signal, fd, SIGKILL, nullptr, group) || errno == ESRCH) return;
        if (errno == EINVAL && (!syscall(SYS_pidfd_send_signal, fd, SIGKILL, nullptr, 0) || errno == ESRCH))
            return;  // Old kernel: still require the whole group to disappear.
        trusted = false;
    }

    bool Pin(int pid, int owner, ProcessDeadline end) {
        if (pid <= 1 || pid == debugger || pid == getpid()) return false;
        int handle = (int)syscall(SYS_pidfd_open, pid, 0);
        if (handle < 0) return errno == ESRCH;
        // A launch notification can precede exec or setpgid. Pin first,
        // then wait briefly for both. An exited handle cannot authenticate
        // a process which later reused the same numeric PID.
        auto path = cat("/proc/", pid, "/exe");
        struct pollfd watch { handle, POLLIN, 0 };
        do {
            struct stat current {};
            bool related = Child(pid, owner);
            bool matches = related && getpgid(pid) == pid && S_ISREG(image.st_mode) &&
                           !stat(path.c_str(), &current) && current.st_dev == image.st_dev &&
                           current.st_ino == image.st_ino;
            int ready = poll(&watch, 1, 0);
            if (ready > 0 && (watch.revents & (POLLIN | POLLHUP))) {
                close(handle);
                return true;
            }
            if (ready < 0 && errno == EINTR) continue;
            if (ready || !related) break;
            if (matches) {
                leader = pid;
                fd = handle;
                return true;
            }
        } while (WaitForRetry(end));
        close(handle);
        return false;
    }

    // Cancellation or disconnect can race the first notification. Recover
    // only by independent OS evidence. Never trust a reported PID alone.
    void Recover(int owner, ProcessDeadline end) {
        auto limit = min(end, SessionClock::now() + chrono::milliseconds(80));
        bool read = Children(owner, [&](int pid) {
            if (fd >= 0 || existing.contains(pid)) return;
            if (SessionClock::now() >= limit) { trusted = false; return; }
            if (!Pin(pid, owner, limit)) {
                // A surviving orphan which cannot be attributed to this
                // image is never ours to signal, nor proof of cleanup.
                if (owner == getpid()) trusted = false;
            } else if (fd >= 0 && reported && reported != pid) trusted = false;
        });
        if (!read && owner == getpid()) trusted = false;
    }

    void Stop(ProcessDeadline end) {
        if (!prepared) return;
        if (fd < 0) Recover(debugger, end);
        Signal();
    }

    bool Finish(ProcessDeadline end) {
        if (!prepared) return true;
        if (fd < 0) Recover(getpid(), end);
        // A very short run can exit before pidfd_open. The reported group
        // may only be probed for absence; never signal or reap by that ID.
        if (reported && reported != leader && (!kill(-reported, 0) || errno != ESRCH)) trusted = false;
        if (fd >= 0) {
            Signal();
            close(fd);
            fd = -1;
        }
        if (leader > 1) {
            for (;;) {
                auto child = waitpid(-leader, nullptr, WNOHANG);
                if (child < 0 && errno == ECHILD && kill(-leader, 0) < 0 && errno == ESRCH) break;
                if (SessionClock::now() >= end) { trusted = false; break; }
                if (child <= 0) WaitForRetry(end);
            }
        }
        if (!previous && prctl(PR_SET_CHILD_SUBREAPER, 0L)) trusted = false;
        return trusted;
    }
#else
    void Stop(ProcessDeadline) {}
    bool Finish(ProcessDeadline) { return trusted; }
#endif
};

constexpr size_t MaxFrame = 1024 * 1024, MaxPending = 4 * MaxFrame;

// DAP carries UTF-8 JSON. Check whole payloads, since a code point may
// span several reads. A raw NUL must be escaped by the JSON producer.
static bool DapText(string_view bytes) {
    for (size_t i = 0; i < bytes.size();) {
        if (!bytes[i]) return false;
        if ((uint8_t)bytes[i] < 0x80) { ++i; continue; }
        auto c = Utf8CharAt(bytes.data() + i, bytes.data() + bytes.size());
        if (c.empty()) return false;
        i += c.size();
    }
    return true;
}
} // namespace session_detail

// Build helpers use a single merged output pipe. Keep draining an oversized
// diagnostic until exit or cancellation, never parse a truncated tool reply.
static ProcessResult RunBudgeted(const vector<string> &argv, const string &cwd, const ProcessBudget &budget,
                                 const atomic<bool> *additional, const char *cmd_probe) {
    using namespace session_detail;
    constexpr size_t limit = 8 * 1024 * 1024;
    SessionPipe output;
    SessionChild tool;
    ProcessResult result;
    bool overflow = false;
    auto check = [&] {
        budget.Check();
        if (additional && additional->load()) throw Cancelled {};
    };
    auto read = [&] {
        char bytes[32768];
        int n = output.Read(bytes, sizeof bytes);
        if (n < 0) throw SessionFailure{"protocol_error"};
        if (result.output.size() + n > limit) overflow = true;
        if (!overflow) result.output.append(bytes, (size_t)n);
        return n;
    };
    auto cleanup = [&] {
        auto end = SessionClock::now() + chrono::seconds(2);
        bool ok = tool.Stop(end);
        while (!output.eof && SessionClock::now() < end) {
            try {
                if (!read() && !output.eof) WaitForRetry(end);
            } catch (...) { return false; }
        }
        return ok && output.eof && SessionClock::now() <= end;
    };
    check();
    if (argv.empty() || argv.front().empty()) return {false, -1, "cannot start (nothing)"};
    try {
        auto command = argv;
        if (command.front().find_first_of("/\\") == string::npos) {
            auto exe = FindOnPath(command.front());
            if (exe.empty()) return {false, -1, cat("cannot find ", command.front())};
            command.front() = exe;
        }
        auto error = tool.Start(command, cwd, output, nullptr, nullptr, cmd_probe);
        if (error) return {false, -1, cat("cannot start ", argv.front(), " (error ", error, ")")};
        result.started = true;
        for (;;) {
            check();
            if (tool.Exited()) break;
            if (!read()) WaitForRetry(budget.deadline);
        }
    } catch (const ProcessBudget::Expired &expired) {
        throw ProcessBudget::Expired{expired.cancelled, tool.active && !cleanup()};
    } catch (const SessionFailure &) {
        if (tool.active && !cleanup()) throw ProcessBudget::CleanupFailed{};
        throw CompileError { cat("cannot capture ", argv.front()) };
    } catch (...) {
        if (tool.active && !cleanup()) throw ProcessBudget::CleanupFailed{};
        throw;
    }
    bool confirmed = cleanup();
    if (budget.cancel || SessionClock::now() >= budget.deadline)
        throw ProcessBudget::Expired{budget.cancel.load(), !confirmed};
    if (!confirmed) throw ProcessBudget::CleanupFailed{};
    if (overflow) throw CompileError { cat("too much output from ", argv.front()) };
    result.code = tool.code;
    return result;
}

using session_detail::SessionClock;
using session_detail::MaxFrame;
using session_detail::MaxPending;

struct DebugSession::State {
    ProcessDeadline deadline;
    const atomic<bool> &cancel;
    bool lines;
    session_detail::SessionChild debugger, program;
    session_detail::Inferior inferior;
    session_detail::SessionPipe input, protocol, log, output;
    atomic<uint64_t> log_bytes{0}, program_bytes{0};
    atomic<bool> program_ready{false}, stop{false}, failed{false}, closed{false};
    thread reader;
    optional<bool> cleaned;
    // Owner thread only. The reader drains independently until Finish.
    optional<ProcessDeadline> cleanup_end;
    bool disconnect_sent = false;

    mutex lock;
    deque<string> queue;
    size_t pending = 0;
    string partial;
    size_t length = 0;

    State(ProcessDeadline end, const atomic<bool> &flag, bool line_mode)
        : deadline(end), cancel(flag), lines(line_mode) {}

    void Check() const {
        if (!cleanup_end && cancel) throw Failure{"cancelled"};
        if (SessionClock::now() >= deadline) throw Failure{"timeout"};
        if (failed || cleaned) throw Failure{"protocol_error"};
    }

    // After EOF, queued replies remain readable but no new action can
    // receive a response. A descendant may keep a dead backend's pipe open.
    void CheckWritable() {
        Check();
        if (!debugger.active || closed || debugger.Exited()) throw Failure{"protocol_error"};
    }

    // Consume the header separately so it never determines an allocation
    // before both the per-frame and outstanding byte limits have been checked.
    bool Feed(string_view bytes) {
        while (!bytes.empty()) {
            if (!lines && !length) {
                partial += bytes.front();
                bytes.remove_prefix(1);
                if (partial.size() > 64) return false;
                if (!partial.ends_with("\r\n\r\n")) continue;
                constexpr string_view prefix = "Content-Length: ";
                if (!partial.starts_with(prefix)) return false;
                auto end = partial.data() + partial.size() - 4;
                auto parsed = from_chars(partial.data() + prefix.size(), end, length);
                if (parsed.ec != errc{} || parsed.ptr != end || !length ||
                    length > MaxFrame || length + pending > MaxPending) return false;
                partial.clear();
                continue;
            }
            auto count = lines ? bytes.find('\n') : length - partial.size();
            auto take = min(count, bytes.size());
            if (lines && partial.size() + take > min(MaxFrame, MaxPending - pending) + 1) return false;
            partial.append(bytes.data(), take);
            bytes.remove_prefix(take);
            if (lines) {
                bool cr = partial.ends_with('\r');
                if (partial.size() - cr > MaxFrame || pending + partial.size() - cr > MaxPending) return false;
                if (bytes.empty()) break;
                bytes.remove_prefix(1);
                if (cr) partial.pop_back();
                if (partial.empty() || partial.find('\r') != string::npos) return false;
            } else {
                if (partial.size() != length) break;
                if (!session_detail::DapText(partial)) return false;
            }
            if (queue.size() >= 65536) return false;
            pending += partial.size();
            queue.push_back(std::move(partial));
            partial.clear();
            length = 0;
        }
        return true;
    }

    // A single reader services all three streams fairly, including while
    // the adapter is interpreting an event or blocked on a long send.
    int Drain(bool exited = false) {
        char buffer[32768];
        int a = protocol.Read(buffer, sizeof buffer);
        if (a > 0 && closed) failed = true; // A surviving writer is not the backend.
        if (a > 0 && !failed) {
            lock_guard guard(lock);
            try {
                if (!Feed(string_view(buffer, (size_t)a))) failed = true;
            } catch (...) { failed = true; }
        }
        // A backend may exit with a final reply still buffered and a
        // descendant holding stdout open. Exhaust that reply first, then
        // stop waiting for new events. Finish still requires real EOF.
        if ((protocol.eof || (exited && !a)) && !closed) {
            lock_guard guard(lock);
            if (length || !partial.empty()) failed = true;
            closed = true;
        }
        int b = log.Read(buffer, sizeof buffer);
        if (b > 0) log_bytes += b;
        int c = program_ready ? output.Read(buffer, sizeof buffer) : 0;
        if (c > 0) program_bytes += c;
        return a < 0 || b < 0 || c < 0 ? -1 : a + b + c;
    }

    void ReadLoop() {
        try {
            // The owner may need a final exchange after the request expires.
            // Keep the same reader (and any incomplete incoming frame) alive.
            while (!stop) {
                int n = Drain(!closed && debugger.Exited());
                if (n < 0) { failed = true; break; }
                if (!n) WaitForRetry(ProcessDeadline::max());
            }
        } catch (...) { failed = true; }
    }

    bool Finish(int local_pid) {
        if (cleaned) return *cleaned;
        auto end = cleanup_end.value_or(SessionClock::now() + chrono::seconds(2));
        bool started = debugger.active;
        // Join before closing the process handle polled by ReadLoop.
        stop = true;
        if (reader.joinable()) reader.join();
        bool ok = program.Stop(end);
        inferior.Stop(end);
        if (!debugger.Stop(end)) ok = false;
        if (!inferior.Finish(end)) ok = false;
        input.Reset();
        if (started) {
            auto drained = [&] { return protocol.eof && log.eof && (!program_ready || output.eof); };
            while (!drained()) {
                if (SessionClock::now() >= end) { ok = false; break; }
                int n = Drain();
                if (n < 0) { ok = false; break; }
                if (!n && !drained()) WaitForRetry(end);
            }
        }
#ifndef _WIN32
        if (local_pid > 1 && !inferior.prepared) {
            // debugserver launches the inferior as a group leader. Forked
            // children can survive its exit. Probe only, never signal an
            // unpinned PID or process group supplied by a protocol peer.
            auto exists = [](int pid) { return kill(pid, 0) == 0 || errno != ESRCH; };
            while (exists(local_pid) || exists(-local_pid)) {
                if (!WaitForRetry(end)) { ok = false; break; }
            }
        }
#else
        (void)local_pid;
#endif
        protocol.Reset();
        log.Reset();
        output.Reset();
        cleaned = ok && SessionClock::now() <= end;
        return *cleaned;
    }

    void Write(const string &payload) {
        auto frame = lines ? payload + "\n" : cat("Content-Length: ", payload.size(), "\r\n\r\n", payload);
        string_view remaining(frame);
        try {
            while (!remaining.empty()) {
                CheckWritable();
                int n = input.Write(remaining);
                if (n < 0) throw Failure{"protocol_error"};
                if (!n) WaitForRetry(deadline);
                remaining.remove_prefix((size_t)n);
            }
        } catch (...) {
            // A second header would be consumed as the unfinished body.
            if (remaining.size() != frame.size()) failed = true;
            throw;
        }
        Check();
    }
};

DebugSession::DebugSession(ProcessDeadline deadline, const atomic<bool> &cancel, bool lines)
    : state(make_unique<State>(deadline, cancel, lines)) {}
DebugSession::~DebugSession() { Finish(); }

void DebugSession::Start(const vector<string> &debugger, const string &cwd) {
    if (state->cleanup_end) throw Failure{"protocol_error"};
    state->Check();
    if (state->debugger.Start(debugger, cwd, state->protocol, &state->log, &state->input))
        throw Failure{"launch_failed"};
    try {
        state->reader = thread(&State::ReadLoop, state.get());
    } catch (const system_error &) { throw Failure{"launch_failed"}; }
}

void DebugSession::StartProgram(const vector<string> &program, const string &cwd) {
    if (state->cleanup_end) throw Failure{"protocol_error"};
    state->CheckWritable();
    if (state->program.Start(program, cwd, state->output))
        throw Failure{"launch_failed"};
    state->program_ready = true;
}

void DebugSession::Send(const string &payload) {
    if (state->cleanup_end || payload.empty() || payload.size() > MaxFrame ||
        (state->lines ? payload.find_first_of("\r\n") != string::npos : !session_detail::DapText(payload)))
        throw Failure{"protocol_error"};
    state->Write(payload);
}

void DebugSession::PrepareInferior(const string &program) {
    auto &target = state->inferior;
    if (state->cleanup_end || !state->lines || target.prepared || program.empty())
        throw Failure{"protocol_error"};
    state->CheckWritable();
    target.program = program;
#if defined(__linux__) && defined(SYS_pidfd_open) && defined(SYS_pidfd_send_signal)
    target.Prepare(state->debugger.group.pid, program);
#elif defined(__linux__)
    throw Failure{"unsupported_backend"};
#endif
    target.prepared = true;
}

void DebugSession::TrackInferior(int pid, const string &program) {
    auto &target = state->inferior;
    if (!target.prepared || state->cleaned || pid <= 1 || target.program != program)
        throw Failure{"protocol_error"};
    if (target.leader) {
        if (state->cleanup_end && target.leader == pid && target.trusted) return;
        throw Failure{"protocol_error"};
    }
#if defined(__linux__) && defined(SYS_pidfd_open) && defined(SYS_pidfd_send_signal)
    target.reported = pid;
    if (!target.Pin(pid, target.debugger, min(state->deadline, SessionClock::now() + chrono::milliseconds(150)))) {
        target.trusted = false;
        throw Failure{"protocol_error"};
    }
#else
    target.leader = pid;
#endif
}

bool DebugSession::InferiorAlive() const {
#if defined(__linux__) && defined(SYS_pidfd_open) && defined(SYS_pidfd_send_signal)
    return state->inferior.Alive();
#else
    return true;
#endif
}

void DebugSession::BeginCleanup() {
    if (state->cleanup_end || state->cleaned || !state->debugger.active)
        throw Failure{"protocol_error"};
    state->cleanup_end = SessionClock::now() + chrono::seconds(2);
    state->deadline = *state->cleanup_end - chrono::milliseconds(300);
    state->Check();
}

void DebugSession::SendDisconnect(int seq) {
    if (!state->cleanup_end || state->lines || seq <= 0 || exchange(state->disconnect_sent, true))
        throw Failure{"protocol_error"};
    state->Write(cat(R"({"type":"request","seq":)", seq,
                     R"(,"command":"disconnect","arguments":{"terminateDebuggee":true}})"));
}

void DebugSession::SendGdbExit(int seq) {
    if (!state->cleanup_end || !state->lines || seq <= 0 || exchange(state->disconnect_sent, true))
        throw Failure{"protocol_error"};
    state->inferior.Stop(state->deadline);
    state->Write(cat(seq, "-gdb-exit"));
}

string DebugSession::Receive() {
    if (!state->debugger.active) throw Failure{"protocol_error"};
    for (;;) {
        {
            lock_guard guard(state->lock);
            state->Check();
            if (!state->queue.empty()) {
                auto result = std::move(state->queue.front());
                state->queue.pop_front();
                state->pending -= result.size();
                return result;
            }
            if (state->closed) throw Failure{"protocol_error"};
        }
        WaitForRetry(state->deadline);
    }
}

uint64_t DebugSession::ProgramBytes() const { return state->program_bytes; }
uint64_t DebugSession::LogBytes() const { return state->log_bytes; }
bool DebugSession::ProtocolError() const { return state->failed; }
bool DebugSession::Finish(int local_pid) { return state->Finish(local_pid); }

deque<string> DebugSession::TakeRemaining() {
    if (!state->cleaned) throw Failure{"protocol_error"};
    return std::move(state->queue);
}

// Goose compiler — other processes (process.h), over subprocess.h. This is
// the one translation unit besides main.cpp, kept apart so that the platform
// headers it needs stay out of the compiler's.

#include "includes.h"
#include "utils.h"
#include "process.h"
#include "progress.h"

#ifdef _MSC_VER
    #pragma warning(push, 0)
#endif
#include "subprocess.h"
#ifdef _MSC_VER
    #pragma warning(pop)
#endif

#ifdef _WIN32
    #define WIN32_LEAN_AND_MEAN
    #define NOMINMAX
    #include <windows.h>
    #include <io.h>
    #include <fcntl.h>
#else
    #include <unistd.h>
    #include <dlfcn.h>
    #include <fcntl.h>
    #include <sys/file.h>
    #include <poll.h>
    #include <sys/stat.h>
    #ifdef __linux__
        #include <sys/prctl.h>
        #include <sys/syscall.h>
    #endif
#endif
#include "process_group.h"

namespace goose {

static ProcessResult RunBudgeted(const vector<string> &argv, const string &cwd, const ProcessBudget &budget,
                                 const atomic<bool> *additional, const char *cmd_probe = nullptr);

static ProcessResult RunProcessImpl(const vector<string> &argv, const string &cwd, bool echo,
                                    FILE *forward, bool progress) {
    ProcessResult r;
    if (argv.empty()) {
        r.output = "cannot start (nothing)";
        return r;
    }
    if (auto budget = ProcessBudget::Current()) return RunBudgeted(argv, cwd, *budget, nullptr);
    vector<const char *> args;
    for (auto &a : argv) args.push_back(a.c_str());
    args.push_back(nullptr);
    // Everything the program prints comes back through one pipe, in order,
    // which is also what keeps it from filling the other one while this
    // process reads the first. Async mode is what makes the output readable
    // as it comes rather than only after the exit.
    auto options = subprocess_option_combined_stdout_stderr | subprocess_option_inherit_environment |
                   subprocess_option_search_user_path | subprocess_option_enable_async |
                   subprocess_option_no_window;
    subprocess_s p;
    if (subprocess_create_ex(args.data(), options, nullptr, cwd.empty() ? nullptr : cwd.c_str(),
                             &p)) {
        // subprocess.h leaves the reason in GetLastError on Windows, in
        // errno elsewhere.
        auto what = cat("cannot start ", argv.empty() ? string("(nothing)") : argv[0]);
        #ifdef _WIN32
            r.output = cat(what, " (Windows error ", (unsigned)GetLastError(), ")");
        #else
            r.output = cat(what, ": ", strerror(errno));
        #endif
        return r;
    }
    r.started = true;
    // No input is sent. Give the child EOF before reading its output, since
    // it may wait for input before it prints anything or exits.
    fclose(p.stdin_file);
    p.stdin_file = nullptr;
#ifdef _WIN32
    // The worker already translated its line endings. Forward bytes as
    // received, even across multiple pipes (upgrade -> test -> worker).
    int fd = forward ? _fileno(forward) : -1;
    int mode = fd >= 0 && !fflush(forward) ? _setmode(fd, _O_BINARY) : -1;
#endif
    char buf[4096];
    for (;;) {
        #ifndef _WIN32
            errno = 0;
        #endif
        auto n = subprocess_read_stdout(&p, buf, sizeof buf);
        if (!n) {
            #ifndef _WIN32
                if (errno == EINTR) continue;
            #endif
            break;
        }
        if (forward) {
            fwrite(buf, 1, n, forward);
            fflush(forward);
        } else r.output.append(buf, n);
        if (echo) fwrite(buf, 1, n, stderr);
        if (progress) ProgressOutput(buf, n);
    }
#ifdef _WIN32
    if (mode != -1) _setmode(fd, mode);  // Each forwarded chunk was flushed.
#endif
    int code = -1;
    if (subprocess_join(&p, &code)) code = -1;
    subprocess_destroy(&p);
    r.code = code;
    return r;
}

ProcessResult RunProcess(const vector<string> &argv, const string &cwd, bool echo, FILE *forward) {
    return RunProcessImpl(argv, cwd, echo, forward, true);
}

ProcessResult RunQuietProcess(const vector<string> &argv) {
    return RunProcessImpl(argv, "", false, nullptr, false);
}

// A timed worker writes directly to the diagnostic sink. A full pipe can
// block the worker, but never the thread enforcing the deadline. Descendants
// can inherit the sink without keeping a read loop in this process alive.
static bool WaitForRetry(ProcessDeadline deadline) {
    auto now = chrono::steady_clock::now();
    if (now >= deadline) return false;
    this_thread::sleep_until(min(deadline, now + chrono::milliseconds(3)));
    return true;
}

#include "debug_session.inc"

ProcessResult RunProcessUntil(const vector<string> &argv, const string &cwd,
                              FILE *forward, ProcessDeadline deadline) {
    ProcessResult result;
    if (chrono::steady_clock::now() >= deadline) {
        result.timed_out = true;
        return result;
    }
    if (argv.empty()) {
        result.output = "cannot start managed process: missing command";
        return result;
    }
    // The child writes directly, so its failed writes won't set ferror
    // in the driver. Reject an unusable sink before publishing a result.
    if (!forward || fflush(forward) || ferror(forward))
        throw CompileError { "cannot write managed process diagnostics" };
#ifdef _WIN32
    auto fd = _fileno(forward);
    auto source = fd < 0 ? INVALID_HANDLE_VALUE : reinterpret_cast<HANDLE>(_get_osfhandle(fd));
    DWORD written;
    if (source == INVALID_HANDLE_VALUE ||
        (GetFileType(source) == FILE_TYPE_DISK && !WriteFile(source, "", 0, &written, nullptr)))
        throw CompileError { "cannot write managed process diagnostics" };
#else
    int source = fileno(forward);
    auto flags = fcntl(source, F_GETFL);
    if (flags < 0 || (flags & O_ACCMODE) == O_RDONLY)
        throw CompileError { "cannot write managed process diagnostics" };
#endif
    vector<char *> args;
    for (const auto &arg : argv) args.push_back(const_cast<char *>(arg.c_str()));
    args.push_back(nullptr);
    gs_group group {};
    auto error = gs_group_start(&group, args.data(), cwd.c_str(), source, source);
    if (error) {
#ifdef _WIN32
        result.output = cat("cannot start ", argv[0], " (Windows error ", error, ")");
#else
        result.output = cat("cannot start ", argv[0], ": ", strerror(error));
#endif
        return result;
    }
    result.started = true;
    int done = 0;
#ifdef _WIN32
    auto left = chrono::ceil<chrono::milliseconds>(deadline - chrono::steady_clock::now()).count();
    error = gs_group_wait(&group, (DWORD)max<int64_t>(0, left), &done);
#else
    do {
        error = gs_group_poll(&group, &done);
    } while (!done && !error && WaitForRetry(deadline));
#endif
    int code = -1, sig = 0;
    auto cleanup = gs_group_finish(&group, &code, &sig);
    if (error || cleanup)
        throw CompileError { cat("cannot wait for managed process (error ", error ? error : cleanup, ")") };
    result.timed_out = !done;
    if (done) result.code = code;
    return result;
}

struct WatchProcess::State {
    gs_group group {};
    bool active = true;
    State(const vector<string> &argv, const string &cwd, gs_group_stream out, gs_group_stream err) {
        assert(!argv.empty());
        vector<char *> args;
        for (const auto &arg : argv) args.push_back(const_cast<char *>(arg.c_str()));
        args.push_back(nullptr);
        auto error = gs_group_start(&group, args.data(), cwd.c_str(), out, err);
        if (error) throw CompileError { cat("cannot start ", argv.front(), " (error ", error, ")") };
    }
    ~State() {
        if (!active) return;
        int code, sig;
        gs_group_finish(&group, &code, &sig);
    }
};

WatchProcess::WatchProcess() = default;
WatchProcess::~WatchProcess() = default;

void WatchProcess::Start(const vector<string> &argv, const string &cwd) {
    assert(!state);
    // No relay pipe. If a reader stalls, only the child blocks. The
    // supervisor can still poll the project and dispose of the whole group.
#ifdef _WIN32
    auto out = reinterpret_cast<HANDLE>(_get_osfhandle(_fileno(stdout)));
    auto err = reinterpret_cast<HANDLE>(_get_osfhandle(_fileno(stderr)));
#else
    int out = STDOUT_FILENO, err = STDERR_FILENO;
#endif
    state = make_unique<State>(argv, cwd, out, err);
}

optional<int> WatchProcess::Poll() {
    if (!state) return nullopt;
    int done = 0;
#ifdef _WIN32
    auto error = gs_group_wait(&state->group, 0, &done);
#else
    auto error = gs_group_poll(&state->group, &done);
#endif
    if (error) throw CompileError { cat("cannot poll development worker (error ", error, ")") };
    if (!done) return nullopt;
    return Stop();
}

int WatchProcess::Stop() {
    if (!state) return 0;
    int code = -1, sig = 0;
    state->active = false;
    auto error = gs_group_finish(&state->group, &code, &sig);
    state.reset();
    if (error) throw CompileError { cat("cannot stop development worker (error ", error, ")") };
    return sig ? 128 + sig : code;
}

// Only the preflight helper needs capture. The watcher must be able to
// cancel it during a silent command, a flood or a wait for pipe EOF.
ProcessResult WatchProcess::Capture(const vector<string> &argv, const atomic<bool> &cancel) {
    if (auto budget = ProcessBudget::Current()) return RunBudgeted(argv, "", *budget, &cancel);
    if (cancel) throw Cancelled {};
    struct Pipe {
#ifdef _WIN32
        HANDLE reader = nullptr, writer = nullptr;
        void Open() {
            if (!CreatePipe(&reader, &writer, nullptr, 0)) throw CompileError { "cannot open helper pipe" };
        }
        void CloseWriter() {
            if (writer) CloseHandle(writer);
            writer = nullptr;
        }
        ~Pipe() { CloseWriter(); if (reader) CloseHandle(reader); }
        int Read(char *buf, unsigned capacity) {
            DWORD ready, n;
            if (PeekNamedPipe(reader, nullptr, 0, nullptr, &ready, nullptr)) {
                if (!ready) return 0;
                if (ReadFile(reader, buf, min<DWORD>(ready, capacity), &n, nullptr)) return (int)n;
            }
            if (GetLastError() == ERROR_BROKEN_PIPE) return 0;
            throw CompileError { "cannot read helper pipe" };
        }
#else
        int fd[2] = {-1, -1};
        int &writer = fd[1];
        void Open() {
            if (pipe(fd)) throw CompileError { "cannot open helper pipe" };
            // Keep both ends private. The child receives just the dup2
            // copies, even if the caller started with a closed stdio fd.
            for (int &end : fd) {
                if (end <= STDERR_FILENO) {
                    int moved = fcntl(end, F_DUPFD_CLOEXEC, STDERR_FILENO + 1);
                    if (moved < 0) throw CompileError { "cannot relocate helper pipe" };
                    close(end);
                    end = moved;
                } else if (fcntl(end, F_SETFD, FD_CLOEXEC) < 0)
                    throw CompileError { "cannot configure helper pipe" };
            }
            if (fcntl(fd[0], F_SETFL, O_NONBLOCK) < 0) throw CompileError { "cannot configure helper pipe" };
        }
        void CloseWriter() {
            if (writer >= 0) close(writer);
            writer = -1;
        }
        ~Pipe() { CloseWriter(); if (fd[0] >= 0) close(fd[0]); }
        int Read(char *buf, unsigned capacity) {
            auto n = read(fd[0], buf, capacity);
            if (n >= 0) return (int)n;
            if (errno == EAGAIN || errno == EWOULDBLOCK) return 0;
            if (errno == EINTR) return -1;
            throw CompileError { "cannot read helper pipe" };
        }
#endif
    } output;
    output.Open();
    WatchProcess child;
    child.state = make_unique<State>(argv, "", output.writer, output.writer);
    output.CloseWriter();
    ProcessResult result;
    result.started = true;
    char buffer[16384];
    for (;;) {
        if (cancel) throw Cancelled {};
        auto n = output.Read(buffer, sizeof buffer);
        if (n < 0) continue;
        if (n) {
            result.output.append(buffer, (size_t)n);
            continue;
        }
        // After reaping, drain any bytes written between Read and Poll.
        if (!child.state) return result;
        if (auto code = child.Poll()) result.code = *code;
        else this_thread::sleep_for(chrono::milliseconds(2));
    }
}

void RunProcessSession(const vector<string> &argv, const function<void(FILE *, FILE *)> &exchange) {
    vector<const char *> args;
    for (auto &a : argv) args.push_back(a.c_str());
    args.push_back(nullptr);
    subprocess_s p;
    if (subprocess_create(args.data(), subprocess_option_inherit_environment |
                          subprocess_option_no_window | subprocess_option_search_user_path, &p))
        throw CompileError { cat("cannot start ", argv.front()) };
    string errors;
    thread drain;
    try {
        drain = thread([&] {
            char buf[4096];
            while (auto n = fread(buf, 1, sizeof buf, p.stderr_file))
                if (errors.size() < 8192) errors.append(buf, n);
        });
        exchange(p.stdin_file, p.stdout_file);
    } catch (...) {
        // Git for Windows can launch the actual writer through a wrapper.
        // Terminating the wrapper alone leaves the writer blocked on a full
        // stdout pipe while our stderr reader waits for that writer to exit.
        fclose(p.stdout_file);
        p.stdout_file = nullptr;
        subprocess_terminate(&p);
        subprocess_join(&p, nullptr);
        if (drain.joinable()) drain.join();
        // subprocess_destroy closes stderr only when stdout is still set.
        fclose(p.stderr_file);
        p.stderr_file = nullptr;
        subprocess_destroy(&p);
        throw;
    }
    int code = -1;
    if (subprocess_join(&p, &code)) code = -1;
    drain.join();
    subprocess_destroy(&p);
    if (code != 0) throw CompileError { cat(argv.front(), " exited with code ", code, " ", errors) };
}

static bool IsFile(const string &path) {
    #ifdef _WIN32
        auto attr = GetFileAttributesA(path.c_str());
        return attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY);
    #else
        // A directory one may search is X_OK too.
        struct stat st;
        return stat(path.c_str(), &st) == 0 && S_ISREG(st.st_mode) &&
               access(path.c_str(), X_OK) == 0;
    #endif
}

string FindOnPath(const string &name, const char *path) {
    if (name.find_first_of("/\\") != string::npos) return IsFile(name) ? name : "";
    vector<string> exts = { "" };
    #ifdef _WIN32
        constexpr char sep = ';';
        if (name.find('.') == string::npos) {
            auto pathext = getenv("PATHEXT");
            string list = pathext ? pathext : ".COM;.EXE;.BAT;.CMD";
            for (size_t i = 0; i < list.size();) {
                auto end = list.find(';', i);
                if (end == string::npos) end = list.size();
                auto ext = list.substr(i, end - i);
                for (auto &c : ext) c = (char)tolower((unsigned char)c);
                if (!ext.empty()) exts.push_back(ext);
                i = end + 1;
            }
        }
    #else
        constexpr char sep = ':';
    #endif
    if (!path) path = getenv("PATH");
    if (!path) return "";
    string dirs = path;
    for (size_t i = 0; i <= dirs.size();) {
        auto end = dirs.find(sep, i);
        if (end == string::npos) end = dirs.size();
        auto dir = dirs.substr(i, end - i);
        i = end + 1;
        if (dir.empty()) continue;
        for (auto &ext : exts) {
            #ifdef _WIN32
                const char *slash = "\\";
            #else
                const char *slash = "/";
            #endif
            auto cand = cat(dir, dir.back() == '/' || dir.back() == '\\' ? "" : slash, name, ext);
            if (IsFile(cand)) return cand;
        }
    }
    return "";
}

#ifdef _WIN32
string RunCmdProbe(const vector<string> &argv, const string &cwd) {
    ProcessResult r;
    if (auto budget = ProcessBudget::Current()) {
        // cmd parses the fixed vcvars query itself. CRT quoting would turn
        // its redirection, && and grouping operators into literal arguments.
        // Never include the installation directory or any user input here.
        string line;
        for (const auto &word : argv) {
            if (!line.empty()) line += ' ';
            line += word;
        }
        r = RunBudgeted(argv, cwd, *budget, nullptr, line.c_str());
    } else {
        r = RunProcessImpl(argv, cwd, false, nullptr, false);
    }
    if (!r.started || r.code != 0) return {};
    auto &bytes = r.output;
    if (bytes.empty()) return {};
    if (bytes.size() % sizeof(wchar_t) || bytes.size() > INT_MAX)
        throw CompileError { "invalid UTF-16 output from cmd /u" };
    wstring wide(bytes.size() / sizeof(wchar_t), L'\0');
    memcpy(wide.data(), bytes.data(), bytes.size());
    auto convert = [&](char *dst, int len) {
        return WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, wide.data(), (int)wide.size(),
                                   dst, len, nullptr, nullptr);
    };
    int n = convert(nullptr, 0);
    string result(n, '\0');
    if (!n || convert(result.data(), n) != n)
        throw CompileError { "cannot decode UTF-16 output from cmd /u" };
    return result;
}
#endif

void SetEnvVar(const string &name, const string &value) {
    #ifdef _WIN32
        // Both the C runtime's copy, which getenv reads, and the process's
        // own block, which a started process inherits.
        _putenv_s(name.c_str(), value.c_str());
        SetEnvironmentVariableA(name.c_str(), value.c_str());
    #else
        setenv(name.c_str(), value.c_str(), 1);
    #endif
}

optional<string> ReadFileSnapshot(const string &path) {
    string contents;
    #ifdef _WIN32
        // An ordinary CRT reader omits FILE_SHARE_DELETE. During an atomic
        // rename it can both block the writer and be denied access itself.
        filesystem::path name(u8string(path.begin(), path.end()));
        HANDLE file = CreateFileW(name.c_str(), GENERIC_READ,
                                  FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                  nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) {
            auto error = GetLastError();
            if (error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND) return nullopt;
            throw CompileError { cat("cannot read ", path, " (Windows error ", (unsigned)error, ")") };
        }
        std::unique_ptr<void, decltype(&CloseHandle)> opened(file, CloseHandle);
        char buffer[16384];
        DWORD count;
        do {
            if (!ReadFile(file, buffer, sizeof buffer, &count, nullptr))
                throw CompileError { cat("cannot read ", path, " (Windows error ", (unsigned)GetLastError(), ")") };
            contents.append(buffer, count);
        } while (count != 0);
    #else
        if (!LoadFile(path, contents)) {
            if (errno == ENOENT) return nullopt;
            throw CompileError { cat("cannot read ", path, ": ", strerror(errno)) };
        }
    #endif
    return contents;
}

filesystem::file_type ReadWatchFile(const string &path, bool follow, optional<string> &bytes) {
    using Type = filesystem::file_type;
#ifdef _WIN32
    filesystem::path name(u8string(path.begin(), path.end()));
    auto attrs = GetFileAttributesW(name.c_str());
    if (attrs == INVALID_FILE_ATTRIBUTES) return Type::not_found;
    if (attrs & FILE_ATTRIBUTE_REPARSE_POINT) {
        if (!follow) return Type::symlink;
        error_code ec;
        auto type = filesystem::status(name, ec).type();
        if (type != Type::regular) return type;
    } else if (attrs & FILE_ATTRIBUTE_DIRECTORY) return Type::directory;
    try { bytes = ReadFileSnapshot(path); }
    catch (const CompileError &) {} // Keep the unreadable path to detect recovery.
#else
    error_code ec;
    auto type = (follow ? filesystem::status(path, ec) : filesystem::symlink_status(path, ec)).type();
    if (type != Type::regular) return type;
    int fd = open(path.c_str(), O_RDONLY | O_NONBLOCK | O_CLOEXEC | (follow ? 0 : O_NOFOLLOW));
    if (fd < 0) return Type::none;
    auto close_fd = [](int *p) { close(*p); };
    unique_ptr<int, decltype(close_fd)> guard(&fd, close_fd);
    struct stat opened {};
    if (fstat(fd, &opened) || !S_ISREG(opened.st_mode)) return Type::none;
    string data;
    char chunk[16384];
    for (;;) {
        auto n = read(fd, chunk, sizeof chunk);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0) return Type::none;
        if (!n) break;
        data.append(chunk, (size_t)n);
    }
    bytes = std::move(data);
#endif
    return Type::regular;
}

thread_local const ProcessBudget *ProcessBudget::current = nullptr;

FileLock::FileLock(const string &path, const string &waiting, ProcessDeadline deadline) {
    auto budget = ProcessBudget::Current();
    if (budget) {
        budget->Check();
        deadline = min(deadline, budget->deadline);
    }
    auto retry = [&] {
        bool again = WaitForRetry(deadline);
        if (budget) budget->Check();
        return again;
    };
    ProgressStep step(waiting);
    bool timed = budget || deadline != ProcessDeadline::max();
    #ifdef _WIN32
        auto h = CreateFileA(path.c_str(), GENERIC_READ | GENERIC_WRITE,
                             FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS,
                             FILE_ATTRIBUTE_NORMAL, nullptr);
        auto error = h == INVALID_HANDLE_VALUE ? GetLastError() : ERROR_SUCCESS;
        if (h != INVALID_HANDLE_VALUE) {
            unique_ptr<void, decltype(&CloseHandle)> guard(h, &CloseHandle);
            OVERLAPPED offset = {};
            auto flags = LOCKFILE_EXCLUSIVE_LOCK | (timed ? LOCKFILE_FAIL_IMMEDIATELY : 0);
            do {
                if (LockFileEx(h, flags, 0, 1, 0, &offset)) {
                    if (budget) budget->Check();
                    handle = reinterpret_cast<intptr_t>(guard.release());
                    return;
                }
                error = GetLastError();
                if (!timed || error != ERROR_LOCK_VIOLATION) break;
            } while (retry());
            if (timed && error == ERROR_LOCK_VIOLATION) return;
        }
        throw CompileError { cat("cannot lock ", path, " (Windows error ", (unsigned)error, ")") };
    #else
        auto fd = open(path.c_str(), O_CREAT | O_RDWR | O_CLOEXEC, 0666);
        if (fd >= 0) {
            auto close_fd = [](int *p) { close(*p); };
            unique_ptr<int, decltype(close_fd)> guard(&fd, close_fd);
            for (;;) {
                if (flock(fd, LOCK_EX | (timed ? LOCK_NB : 0)) == 0) {
                    if (budget) budget->Check();
                    guard.release();
                    handle = fd;
                    return;
                }
                auto error = errno;
                if (error == EINTR || (timed && error == EWOULDBLOCK)) {
                    if (!timed || retry()) continue;
                    return;
                }
                guard.reset();
                errno = error;
                break;
            }
        }
        throw CompileError { cat("cannot lock ", path, ": ", strerror(errno)) };
    #endif
}

FileLock::~FileLock() {
    if (!acquired()) return;
    #ifdef _WIN32
        CloseHandle(reinterpret_cast<HANDLE>(handle));
    #else
        close((int)handle);
    #endif
}

// The table's entry, as native.h's goose_symbols.c lays it out.
struct GooseSymbolEntry {
    const char *name;
    const void *addr;
};

bool LoadSharedSymbols(const string &path, vector<pair<string, const void *>> &out, string &err) {
    typedef const GooseSymbolEntry *(*TableFn)(void);
    TableFn table = nullptr;
    #ifdef _WIN32
        auto wide = MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, nullptr, 0);
        vector<wchar_t> wpath((size_t)wide + 1);
        MultiByteToWideChar(CP_UTF8, 0, path.c_str(), -1, wpath.data(), wide);
        auto h = LoadLibraryW(wpath.data());
        if (!h) {
            err = cat("cannot load ", path, " (Windows error ", (unsigned)GetLastError(), ")");
            return false;
        }
        table = (TableFn)GetProcAddress(h, "goose_symbols");
    #else
        auto h = dlopen(path.c_str(), RTLD_NOW | RTLD_LOCAL);
        if (!h) {
            auto why = dlerror();
            err = cat("cannot load ", path, ": ", why ? why : "unknown error");
            return false;
        }
        table = (TableFn)dlsym(h, "goose_symbols");
    #endif
    if (!table) {
        err = cat(path, " has no goose_symbols table");
        return false;
    }
    for (auto e = table(); e->name; e++) out.emplace_back(e->name, e->addr);
    return true;
}

string MacSdkPath() {
    string sdk;
    #ifdef __APPLE__
        // As TinyCC finds the SDK's libraries (tccmacho.c's
        // tcc_add_macos_sdkpath): the SDK xcode-select made active, which
        // libxcselect knows without running xcrun.
        if (auto xcs = dlopen("libxcselect.dylib", RTLD_GLOBAL | RTLD_LAZY)) {
            auto f = (int (*)(unsigned, char **))dlsym(xcs, "xcselect_host_sdk_path");
            char *path = nullptr;
            if (f) f(1, &path);
            if (path) {
                sdk = path;
                free(path);
            }
        }
    #endif
    return sdk;
}

string CommandLineText(const vector<string> &argv) {
    string s;
    for (auto &a : argv) {
        if (!s.empty()) s += ' ';
        if (!a.empty() && a.find_first_of(" \t\"'&|<>^();$`\\*?[") == string::npos) {
            s += a;
            continue;
        }
        // Backslashes stand unless they precede a quote (including the closing
        // one), where both Windows and POSIX command-line rules escape them.
        s += '"';
        size_t bs = 0;
        for (auto c : a) {
            if (c == '\\') {
                bs++;
                continue;
            }
            if (c == '"') s.append(bs * 2 + 1, '\\');
            else s.append(bs, '\\');
            bs = 0;
            s += c;
        }
        s.append(bs * 2, '\\');
        s += '"';
    }
    return s;
}

#ifdef _WIN32
struct WatchPipeWrite {
    HANDLE pipe;
    const string &text;
};

static DWORD WINAPI WriteWatchPipe(void *arg) {
    auto &write = *static_cast<WatchPipeWrite *>(arg);
    string_view remaining = write.text;
    while (!remaining.empty()) {
        DWORD n;
        // A cancelled oversized write can discard the entire diagnostic.
        // Deliver its prefix even when the reader stops draining the pipe.
        auto size = (DWORD)min<size_t>(remaining.size(), 512);
        if (!WriteFile(write.pipe, remaining.data(), size, &n, nullptr) || !n) break;
        remaining.remove_prefix(n);
    }
    return 0;
}
#endif

void WatchMessage(const string &text, FILE *stream) {
    // Do not change blocking flags: a child may inherit the same
    // open file description. Never queue output behind a stalled reader.
#ifdef _WIN32
    auto fd = _fileno(stream);
    if (fd < 0) return;
    auto sink = reinterpret_cast<HANDLE>(_get_osfhandle(fd));
    if (GetFileType(sink) != FILE_TYPE_PIPE) {
        fwrite(text.data(), 1, text.size(), stream);
        fflush(stream);
        return;
    }
    WatchPipeWrite write { sink, text };
    auto writer = CreateThread(nullptr, 0, WriteWatchPipe, &write, 0, nullptr);
    if (!writer) return;
    // Cancellation can race the start of WriteFile. Retry until the writer
    // has stopped using the message, even if the first request found no I/O.
    if (WaitForSingleObject(writer, 20) == WAIT_TIMEOUT) {
        do {
            CancelSynchronousIo(writer);
        } while (WaitForSingleObject(writer, 1) == WAIT_TIMEOUT);
    }
    CloseHandle(writer);
#else
    // No worker is writing. Keep each write within the POSIX minimum
    // PIPE_BUF and check for space again before writing another chunk.
    pollfd sink { fileno(stream), POLLOUT, 0 };
    string_view remaining = text;
    while (!remaining.empty() && poll(&sink, 1, 0) == 1 && sink.revents == POLLOUT) {
        auto n = write(sink.fd, remaining.data(), min<size_t>(remaining.size(), 512));
        if (n <= 0) break;
        remaining.remove_prefix((size_t)n);
    }
#endif
}

}  // namespace goose

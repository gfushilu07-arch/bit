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
    #include <spawn.h>
    #include <sys/wait.h>
    #include <sys/stat.h>
    extern char **environ;
#endif

namespace goose {

static ProcessResult RunProcessImpl(const vector<string> &argv, const string &cwd, bool echo,
                                    FILE *forward, bool progress) {
    ProcessResult r;
    if (argv.empty()) {
        r.output = "cannot start (nothing)";
        return r;
    }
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

// A timed worker writes directly to the diagnostic sink. A full pipe can
// block the worker, but never the thread enforcing the deadline. Descendants
// can inherit the sink without keeping a read loop in this process alive.
static bool WaitForRetry(ProcessDeadline deadline) {
    auto now = chrono::steady_clock::now();
    if (now >= deadline) return false;
    this_thread::sleep_until(min(deadline, now + chrono::milliseconds(3)));
    return true;
}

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
    auto failed = [&](DWORD error) {
        result.output = cat("cannot start ", argv[0], " (Windows error ", error, ")");
        return result;
    };
    auto wide = [](const string &s) {
        auto n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.c_str(), -1, nullptr, 0);
        wstring w(n, 0);
        if (n) MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.c_str(), -1, w.data(), n);
        return w;
    };
    auto exe = wide(argv.front()), line = wide(CommandLineText(argv)), dir = wide(cwd);
    if (exe.empty() || line.empty() || dir.empty()) return failed(ERROR_NO_UNICODE_TRANSLATION);

    // Assign the job atomically at process creation. No child code can
    // run (or start a compiler of its own) before it belongs to this job.
    using Handle = unique_ptr<void, decltype(&CloseHandle)>;
    Handle job(CreateJobObjectW(nullptr, nullptr), CloseHandle);
    if (!job) return failed(GetLastError());
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job.get(), JobObjectExtendedLimitInformation, &limits, sizeof limits))
        return failed(GetLastError());

    SECURITY_ATTRIBUTES security = {sizeof security, nullptr, TRUE};
    auto in = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                          &security, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (in == INVALID_HANDLE_VALUE) return failed(GetLastError());
    Handle input(in, CloseHandle);
    HANDLE out;
    auto self = GetCurrentProcess();
    if (!DuplicateHandle(self, source, self, &out, 0, TRUE, DUPLICATE_SAME_ACCESS))
        return failed(GetLastError());
    Handle output(out, CloseHandle);
    HANDLE streams[] = {in, out}, jobs[] = {job.get()};
    SIZE_T bytes = 0;
    InitializeProcThreadAttributeList(nullptr, 2, 0, &bytes);
    vector<unsigned char> storage(bytes);
    auto attrs = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(storage.data());
    if (!bytes || !InitializeProcThreadAttributeList(attrs, 2, 0, &bytes))
        return failed(GetLastError());
    unique_ptr<_PROC_THREAD_ATTRIBUTE_LIST, decltype(&DeleteProcThreadAttributeList)>
        cleanup(attrs, DeleteProcThreadAttributeList);
    if (!UpdateProcThreadAttribute(attrs, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                   streams, sizeof streams, nullptr, nullptr) ||
        !UpdateProcThreadAttribute(attrs, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                                   jobs, sizeof jobs, nullptr, nullptr))
        return failed(GetLastError());
    STARTUPINFOEXW si = {};
    si.StartupInfo.cb = sizeof si;
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    si.StartupInfo.hStdInput = in;
    si.StartupInfo.hStdOutput = si.StartupInfo.hStdError = out;
    si.lpAttributeList = attrs;
    PROCESS_INFORMATION pi = {};
    if (!CreateProcessW(exe.c_str(), line.data(), nullptr, nullptr, TRUE,
                        EXTENDED_STARTUPINFO_PRESENT, nullptr, cwd.empty() ? nullptr : dir.c_str(),
                        &si.StartupInfo, &pi))
        return failed(GetLastError());
    CloseHandle(pi.hThread);
    Handle child(pi.hProcess, CloseHandle);
    result.started = true;
    auto left = chrono::ceil<chrono::milliseconds>(deadline - chrono::steady_clock::now()).count();
    auto wait = WaitForSingleObject(child.get(), (DWORD)max<int64_t>(0, left));
    if (wait != WAIT_OBJECT_0) {
        result.timed_out = wait == WAIT_TIMEOUT;
        if (!TerminateJobObject(job.get(), 1)) job.reset();  // Kill on final close.
        WaitForSingleObject(child.get(), INFINITE);
    } else {
        DWORD code;
        if (GetExitCodeProcess(child.get(), &code)) result.code = (int)code;
    }
#else
    auto flags = fcntl(fileno(forward), F_GETFL);
    if (flags < 0 || (flags & O_ACCMODE) == O_RDONLY)
        throw CompileError { "cannot write managed process diagnostics" };
    vector<char *> args;
    for (const auto &arg : argv) args.push_back(const_cast<char *>(arg.c_str()));
    args.push_back(nullptr);
    posix_spawnattr_t attr;
    posix_spawn_file_actions_t io;
    pid_t pid;
    auto err = posix_spawnattr_init(&attr);
    if (!err) {
        err = posix_spawn_file_actions_init(&io);
        if (!err) {
            err = posix_spawnattr_setpgroup(&attr, 0);
            if (!err) err = posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETPGROUP);
            if (!err && !cwd.empty()) {
#if SUBPROCESS_ADDCHDIR_IS_POSIX
                err = posix_spawn_file_actions_addchdir(&io, cwd.c_str());
#elif SUBPROCESS_HAVE_CWD && !SUBPROCESS_SPAWN_VIA_FORK
                err = posix_spawn_file_actions_addchdir_np(&io, cwd.c_str());
#else
                err = ENOTSUP;
#endif
            }
            if (!err) err = posix_spawn_file_actions_addopen(&io, STDIN_FILENO, "/dev/null", O_RDONLY, 0);
            if (!err) err = posix_spawn_file_actions_adddup2(&io, fileno(forward), STDOUT_FILENO);
            if (!err) err = posix_spawn_file_actions_adddup2(&io, STDOUT_FILENO, STDERR_FILENO);
            if (!err) err = posix_spawn(&pid, args[0], &io, &attr, args.data(), environ);
            posix_spawn_file_actions_destroy(&io);
        }
        posix_spawnattr_destroy(&attr);
    }
    if (err) {
        result.output = cat("cannot start ", argv[0], ": ", strerror(err));
        return result;
    }
    result.started = true;
    // Keep the leader waitable until the group has been signalled. Its
    // PID cannot be reused for an unrelated group between wait and kill.
    for (;;) {
        siginfo_t info = {};
        if (waitid(P_PID, pid, &info, WEXITED | WNOHANG | WNOWAIT) == 0) {
            if (info.si_pid == pid) break;
        } else if (errno != EINTR) {
            if (errno == ECHILD) return result;
            break;
        }
        if (!WaitForRetry(deadline)) {
            result.timed_out = true;
            break;
        }
    }
    // Clean up descendants even if the leader exited with a normal code.
    kill(-pid, SIGKILL);
    if (result.timed_out) kill(pid, SIGKILL);
    int status;
    pid_t reaped;
    do { reaped = waitpid(pid, &status, 0); } while (reaped < 0 && errno == EINTR);
    if (reaped == pid && !result.timed_out)
        result.code = WIFEXITED(status) ? WEXITSTATUS(status) : EXIT_FAILURE;
#endif
    return result;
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
        // A partially consumed object may still be filling the output pipe.
        subprocess_terminate(&p);
        subprocess_join(&p, nullptr);
        if (drain.joinable()) drain.join();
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
    auto r = RunProcessImpl(argv, cwd, false, nullptr, false);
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

FileLock::FileLock(const string &path, const string &waiting, ProcessDeadline deadline) {
    ProgressStep step(waiting);
    bool timed = deadline != ProcessDeadline::max();
    #ifdef _WIN32
        auto h = CreateFileA(path.c_str(), GENERIC_READ | GENERIC_WRITE,
                             FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS,
                             FILE_ATTRIBUTE_NORMAL, nullptr);
        auto error = h == INVALID_HANDLE_VALUE ? GetLastError() : ERROR_SUCCESS;
        if (h != INVALID_HANDLE_VALUE) {
            OVERLAPPED offset = {};
            auto flags = LOCKFILE_EXCLUSIVE_LOCK | (timed ? LOCKFILE_FAIL_IMMEDIATELY : 0);
            do {
                if (LockFileEx(h, flags, 0, 1, 0, &offset)) {
                    handle = reinterpret_cast<intptr_t>(h);
                    return;
                }
                error = GetLastError();
                if (!timed || error != ERROR_LOCK_VIOLATION) break;
            } while (WaitForRetry(deadline));
            CloseHandle(h);
            if (timed && error == ERROR_LOCK_VIOLATION) return;
        }
        throw CompileError { cat("cannot lock ", path, " (Windows error ", (unsigned)error, ")") };
    #else
        auto fd = open(path.c_str(), O_CREAT | O_RDWR | O_CLOEXEC, 0666);
        if (fd >= 0) {
            for (;;) {
                if (flock(fd, LOCK_EX | (timed ? LOCK_NB : 0)) == 0) {
                    handle = fd;
                    return;
                }
                auto error = errno;
                if (error == EINTR || (timed && error == EWOULDBLOCK)) {
                    if (!timed || WaitForRetry(deadline)) continue;
                    close(fd);
                    return;
                }
                close(fd);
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

}  // namespace goose

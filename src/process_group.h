/* Private process ownership for the C runtime and the C++ compiler driver.
   Callers own the two output descriptors. Start takes no ownership of them.
   A successful start must be paired with finish, even on timeout or I/O error.
   Return values are native errors (zero on success). */
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

/* Compare elapsed time rather than adding a possibly huge millisecond limit. */
static inline uint64_t gs_group_remaining(uint64_t start, uint64_t now, uint64_t timeout_ms) {
    uint64_t elapsed = (now - start) / 1000000;
    return elapsed >= timeout_ms ? 0 : timeout_ms - elapsed;
}

#ifdef _WIN32
#include <windows.h>
typedef HANDLE gs_group_stream;
typedef struct { HANDLE process, job; } gs_group;

static wchar_t *gs_group_wide(const char *s) {
    int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s, -1, NULL, 0);
    if (!n) return NULL;
    wchar_t *w = (wchar_t *)malloc((size_t)n * sizeof(wchar_t));
    if (!w) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); return NULL; }
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s, -1, w, n)) {
        free(w);
        return NULL;
    }
    return w;
}

/* CRT argv quoting, including empty arguments and trailing backslashes. */
static wchar_t *gs_group_command(char *const *args) {
    size_t cap = 1;
    for (size_t i = 0; args[i]; i++) {
        size_t n = strlen(args[i]);
        if (n > 4 * 32767 || cap > 8 * 32767) {
            SetLastError(ERROR_FILENAME_EXCED_RANGE);
            return NULL;
        }
        cap += 2 * n + 3;
    }
    char *s = (char *)malloc(cap);
    if (!s) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); return NULL; }
    char *p = s;
    for (size_t i = 0; args[i]; i++) {
        if (i) *p++ = ' ';
        *p++ = '"';
        size_t slashes = 0;
        for (const char *a = args[i]; ; a++) {
            if (*a == '"' || !*a) {
                for (size_t j = 0; j < slashes; j++) *p++ = '\\';
                if (!*a) break;
                *p++ = '\\';
            }
            slashes = *a == '\\' ? slashes + 1 : 0;
            *p++ = *a;
        }
        *p++ = '"';
    }
    *p = 0;
    wchar_t *w = gs_group_wide(s);
    free(s);
    return w;
}

static int gs_group_start_io(gs_group *g, char *const *argv, const char *cwd,
                             HANDLE input, HANDLE out, HANDLE err, const char *cmd_probe) {
#if !defined(PROC_THREAD_ATTRIBUTE_JOB_LIST) || defined(SUNBIT_TEST_NO_PROCESS_GROUP)
    return ERROR_NOT_SUPPORTED;
#else
    int error = 0, initialized = 0;
    HANDLE self = GetCurrentProcess(), streams[3] = { NULL, NULL, NULL };
    DWORD count = out == err ? 2 : 3;
    SECURITY_ATTRIBUTES security = {sizeof security, NULL, TRUE};
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits = {0};
    STARTUPINFOEXW si = {0};
    PROCESS_INFORMATION pi = {0};
    SIZE_T bytes = 0;
    wchar_t *exe = NULL, *line = NULL, *dir = NULL;

    if (!(exe = gs_group_wide(argv[0])) ||
        !(line = cmd_probe ? gs_group_wide(cmd_probe) : gs_group_command(argv)) ||
        (*cwd && !(dir = gs_group_wide(cwd)))) goto done;
    g->job = CreateJobObjectW(NULL, NULL);
    if (!g->job) goto done;
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(g->job, JobObjectExtendedLimitInformation, &limits, sizeof limits))
        goto done;
    if (input) {
        if (!DuplicateHandle(self, input, self, &streams[0], 0, TRUE, DUPLICATE_SAME_ACCESS))
            goto done;
    } else streams[0] = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                    &security, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (streams[0] == INVALID_HANDLE_VALUE) goto done;
    for (DWORD i = 1; i < count; i++) {
        if (!DuplicateHandle(self, i == 1 ? out : err, self, &streams[i], 0, TRUE,
                             DUPLICATE_SAME_ACCESS)) goto done;
    }
    InitializeProcThreadAttributeList(NULL, 2, 0, &bytes);
    if (!bytes) goto done;
    si.lpAttributeList = (LPPROC_THREAD_ATTRIBUTE_LIST)malloc(bytes);
    if (!si.lpAttributeList) { SetLastError(ERROR_NOT_ENOUGH_MEMORY); goto done; }
    if (!InitializeProcThreadAttributeList(si.lpAttributeList, 2, 0, &bytes)) goto done;
    initialized = 1;
    /* Assignment is atomic. No child code runs outside the job. */
    if (!UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                   streams, count * sizeof(HANDLE), NULL, NULL) ||
        !UpdateProcThreadAttribute(si.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_JOB_LIST,
                                   &g->job, sizeof(HANDLE), NULL, NULL)) goto done;
    si.StartupInfo.cb = sizeof si;
    si.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    si.StartupInfo.hStdInput = streams[0];
    si.StartupInfo.hStdOutput = streams[1];
    si.StartupInfo.hStdError = streams[count - 1];
    if (!CreateProcessW(exe, line, NULL, NULL, TRUE, EXTENDED_STARTUPINFO_PRESENT,
                        NULL, dir, &si.StartupInfo, &pi)) goto done;
    CloseHandle(pi.hThread);
    g->process = pi.hProcess;
done:
    if (!g->process) {
        error = (int)GetLastError();
        if (!error) error = ERROR_GEN_FAILURE;
        if (g->job) CloseHandle(g->job);
    }
    if (initialized) DeleteProcThreadAttributeList(si.lpAttributeList);
    free(si.lpAttributeList);
    for (DWORD i = 0; i < count; i++)
        if (streams[i] && streams[i] != INVALID_HANDLE_VALUE) CloseHandle(streams[i]);
    free(dir);
    free(line);
    free(exe);
    return error;
#endif
}

static int gs_group_wait(gs_group *g, unsigned ms, int *done) {
    DWORD result = WaitForSingleObject(g->process, ms);
    *done = result == WAIT_OBJECT_0;
    return result == WAIT_FAILED ? (int)GetLastError() : 0;
}

static int gs_group_finish(gs_group *g, int *code, int *sig) {
    DWORD status;
    int error = 0;
    /* KILL_ON_JOB_CLOSE also covers a leader that has already exited. */
    CloseHandle(g->job);
    if (WaitForSingleObject(g->process, INFINITE) != WAIT_OBJECT_0 ||
        !GetExitCodeProcess(g->process, &status)) error = (int)GetLastError();
    else *code = (int)status;
    *sig = 0;
    CloseHandle(g->process);
    return error;
}

#else
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <poll.h>
#include <pthread.h>
#include <sys/socket.h>
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __APPLE__
#include <AvailabilityMacros.h>
#include <libproc.h>
#elif defined(__linux__)
#include <sys/syscall.h>
#endif
extern char **environ;
typedef int gs_group_stream;
typedef struct { pid_t pid, guard; int owner; } gs_group;

static int gs_group_reap(pid_t child, int *status) {
    pid_t result;
    do { result = waitpid(child, status, 0); } while (result < 0 && errno == EINTR);
    return result < 0 ? errno : 0;
}

/* The guard never execs. Even CLOEXEC descriptors from concurrent captures
   would keep pipes and listeners open. Only its control socket at fd 0 stays. */
static int gs_guard_close_fds(long limit) {
#ifdef __APPLE__
    (void)limit;
    /* XNU's proc_pidinfo wraps the proc_info syscall. A sparse descriptor
       table can have a million slots. Drain the live descriptors in batches. */
    struct proc_fdinfo fds[64];
    for (;;) {
        int bytes = proc_pidinfo(getpid(), PROC_PIDLISTFDS, 0, fds, sizeof fds);
        if (bytes <= 0) return errno ? errno : EIO;
        int count = bytes / (int)sizeof(fds[0]);
        for (int i = 0; i < count; i++)
            if (fds[i].proc_fd > 0 && close(fds[i].proc_fd) < 0 && errno != EBADF) return errno;
        if (count < 64) return 0;
    }
#else
#ifdef SYS_close_range
    if (syscall(SYS_close_range, 1u, ~0u, 0u) == 0) return 0;
#endif
    if (limit < 0) return ENOTSUP;
    for (long fd = 1; fd < limit; fd++) close((int)fd);
    return 0;
#endif
}

/* Create the group before launching the command. Its leader is a second
   waitable child, so the command remains a direct child with its own status.
   EOF means the owner died, including when an enclosing group was killed.
   The guard only ever signals its own group after setpgid succeeded. */
static int gs_group_guard(gs_group *g) {
    int pair[2];
#ifdef SOCK_CLOEXEC
    if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair)) return errno;
#else
    if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) return errno;
    if (fcntl(pair[0], F_SETFD, FD_CLOEXEC) || fcntl(pair[1], F_SETFD, FD_CLOEXEC)) {
        int error = errno;
        close(pair[0]);
        close(pair[1]);
        return error;
    }
#endif
    /* This endpoint stays open in the caller until finish. Leave closed
       standard streams free for the caller to reopen in the meantime. */
    if (pair[0] <= STDERR_FILENO) {
        int moved = fcntl(pair[0], F_DUPFD_CLOEXEC, STDERR_FILENO + 1);
        int error = errno;
        close(pair[0]);
        if (moved < 0) { close(pair[1]); return error; }
        pair[0] = moved;
    }
    /* Do not run the host's handlers on the forked stack. In particular
       SIGPIPE during the handshake must not interrupt the guard. */
    pid_t owner = getpid();
    long limit = sysconf(_SC_OPEN_MAX);
    sigset_t all, previous;
    sigfillset(&all);
    int rc = pthread_sigmask(SIG_BLOCK, &all, &previous);
    if (!rc) {
        g->guard = fork();
        if (!g->guard) {
            close(pair[0]);
            if (pair[1] != 0 && dup2(pair[1], 0) < 0) _exit(1);
            int setup = setpgid(0, 0) ? errno : gs_guard_close_fds(limit);
            if (write(0, &setup, sizeof setup) != sizeof setup || setup) _exit(1);
            /* Normally EOF wakes us immediately. A sibling fork that
               has not exec'd can still hold a copy of the owner's socket. */
            struct pollfd life = { 0, POLLIN, 0 };
            while (getppid() == owner) {
                int ready = poll(&life, 1, 50);
                if (ready > 0 || (ready < 0 && errno != EINTR)) break;
            }
            kill(0, SIGKILL);
            _exit(1);
        }
        if (g->guard < 0) rc = errno;
        pthread_sigmask(SIG_SETMASK, &previous, NULL);
    }
    close(pair[1]);
    if (!rc) {
        int setup;
        ssize_t n;
        do { n = read(pair[0], &setup, sizeof setup); } while (n < 0 && errno == EINTR);
        if (n == sizeof setup && !setup) {
            g->owner = pair[0];
            return 0;
        }
        rc = n < 0 ? errno : n == sizeof setup ? setup : EIO;
        kill(g->guard, SIGKILL);
        gs_group_reap(g->guard, NULL);
    }
    close(pair[0]);
    return rc;
}

static int gs_group_start_io(gs_group *g, char *const *argv, const char *cwd,
                             int input, int out, int err) {
#if !defined(POSIX_SPAWN_SETPGROUP) || !defined(POSIX_SPAWN_SETSIGDEF) || \
    !defined(POSIX_SPAWN_SETSIGMASK) || !defined(WNOWAIT) || defined(SUNBIT_TEST_NO_PROCESS_GROUP)
    return ENOTSUP;
#else
    /* Check before opening the control socket, which could otherwise
       occupy a closed output descriptor and be inherited as a stream. */
    if (fcntl(out, F_GETFD) < 0 || fcntl(err, F_GETFD) < 0) return errno;
    /* Group identity depends on retaining our waitable child. */
    struct sigaction action;
    if (sigaction(SIGCHLD, NULL, &action) < 0) return errno;
    if (action.sa_handler == SIG_IGN || (action.sa_flags & SA_NOCLDWAIT)) return ENOTSUP;
    posix_spawnattr_t attr;
    posix_spawn_file_actions_t io;
    int rc = posix_spawnattr_init(&attr);
    if (rc) return rc;
    rc = posix_spawn_file_actions_init(&io);
    if (!rc) {
        /* Match the direct libuv runner. Neither ignored signals nor the
           launching thread's signal mask should change a test's outcome. */
        sigset_t defaults, blocked;
        sigfillset(&defaults);
        sigemptyset(&blocked);
        rc = posix_spawnattr_setsigdefault(&attr, &defaults);
        if (!rc) rc = posix_spawnattr_setsigmask(&attr, &blocked);
        if (!rc) rc = posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETPGROUP |
                                               POSIX_SPAWN_SETSIGDEF | POSIX_SPAWN_SETSIGMASK);
        if (!rc && *cwd) {
#if defined(__APPLE__) && MAC_OS_X_VERSION_MIN_REQUIRED >= 260000
            rc = posix_spawn_file_actions_addchdir(&io, cwd);
#elif defined(__APPLE__) || defined(__linux__) || defined(__FreeBSD__)
            rc = posix_spawn_file_actions_addchdir_np(&io, cwd);
#else
            rc = ENOTSUP;
#endif
        }
        /* A diagnostic file opened with stdin closed can itself be fd 0. */
        if (!rc) rc = posix_spawn_file_actions_adddup2(&io, out, STDOUT_FILENO);
        if (!rc) rc = posix_spawn_file_actions_adddup2(&io, out == err ? STDOUT_FILENO : err, STDERR_FILENO);
        if (!rc && input >= 0) rc = posix_spawn_file_actions_adddup2(&io, input, STDIN_FILENO);
        else if (!rc) rc = posix_spawn_file_actions_addopen(&io, STDIN_FILENO, "/dev/null", O_RDONLY, 0);
        if (!rc) rc = gs_group_guard(g);
        if (!rc) {
            rc = posix_spawnattr_setpgroup(&attr, g->guard);
            if (!rc) rc = posix_spawn(&g->pid, argv[0], &io, &attr, argv, environ);
            if (rc) {
                kill(g->guard, SIGKILL);
                close(g->owner);
                gs_group_reap(g->guard, NULL);
            }
        }
        posix_spawn_file_actions_destroy(&io);
    }
    posix_spawnattr_destroy(&attr);
    return rc;
#endif
}

/* Leave both children waitable. The guard pins the group ID and the
   command supplies the actual status after any pipe drain. */
static int gs_group_peek(pid_t pid, int *done) {
#ifdef WNOWAIT
    if (pid <= 0) return ECHILD;
    siginfo_t info;
    info.si_pid = 0;
    while (waitid(P_PID, pid, &info, WEXITED | WNOHANG | WNOWAIT) < 0) {
        if (errno != EINTR) return errno;
    }
    *done = info.si_pid == pid;
    return 0;
#else
    return ENOTSUP;
#endif
}

static int gs_group_poll(gs_group *g, int *done) {
    return gs_group_peek(g->pid, done);
}

static int gs_group_finish(gs_group *g, int *code, int *sig) {
    /* Never signal an ID which an embedding host already reaped. */
    int done = 0;
    int rc = gs_group_peek(g->guard, &done);
    int group_error = 0;
    if (!rc && kill(-g->guard, SIGKILL) < 0 && errno != ESRCH) group_error = errno;
    close(g->owner);
    int error = gs_group_reap(g->guard, NULL);
    if (!rc) rc = error;
    error = gs_group_peek(g->pid, &done);
    if (error) return error;
#ifdef __APPLE__
    /* Darwin skips zombies during group signalling. If the command
       killed its own group, both children can be exiting concurrently.
       Check after reaping the guard and before signalling the command. */
    if (group_error == EPERM && done) group_error = 0;
#endif
    if (!rc) rc = group_error;
    if (!done && kill(g->pid, SIGKILL) < 0 && errno != ESRCH && !rc) rc = errno;
    int status;
    error = gs_group_reap(g->pid, &status);
    if (error) return error;
    *code = WIFEXITED(status) ? WEXITSTATUS(status) : EXIT_FAILURE;
    *sig = WIFSIGNALED(status) ? WTERMSIG(status) : 0;
    return rc;
}
#endif

static int gs_group_start(gs_group *g, char *const *argv, const char *cwd,
                          gs_group_stream out, gs_group_stream err) {
#ifdef _WIN32
    return gs_group_start_io(g, argv, cwd, NULL, out, err, NULL);
#else
    return gs_group_start_io(g, argv, cwd, -1, out, err);
#endif
}

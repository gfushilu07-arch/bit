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

static int gs_group_start(gs_group *g, char *const *argv, const char *cwd,
                          HANDLE out, HANDLE err) {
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

    if (!(exe = gs_group_wide(argv[0])) || !(line = gs_group_command(argv)) ||
        (*cwd && !(dir = gs_group_wide(cwd)))) goto done;
    g->job = CreateJobObjectW(NULL, NULL);
    if (!g->job) goto done;
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(g->job, JobObjectExtendedLimitInformation, &limits, sizeof limits))
        goto done;
    streams[0] = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE,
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
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __APPLE__
#include <AvailabilityMacros.h>
#endif
extern char **environ;
typedef int gs_group_stream;
typedef struct { pid_t pid; } gs_group;

static int gs_group_start(gs_group *g, char *const *argv, const char *cwd,
                          int out, int err) {
#if !defined(POSIX_SPAWN_SETPGROUP) || !defined(POSIX_SPAWN_SETSIGDEF) || \
    !defined(POSIX_SPAWN_SETSIGMASK) || !defined(WNOWAIT) || defined(SUNBIT_TEST_NO_PROCESS_GROUP)
    return ENOTSUP;
#else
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
        rc = posix_spawnattr_setpgroup(&attr, 0);
        if (!rc) rc = posix_spawnattr_setsigdefault(&attr, &defaults);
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
        if (!rc) rc = posix_spawn_file_actions_addopen(&io, STDIN_FILENO, "/dev/null", O_RDONLY, 0);
        if (!rc) rc = posix_spawn_file_actions_adddup2(&io, out, STDOUT_FILENO);
        if (!rc) rc = posix_spawn_file_actions_adddup2(&io, out == err ? STDOUT_FILENO : err, STDERR_FILENO);
        if (!rc) rc = posix_spawn(&g->pid, argv[0], &io, &attr, argv, environ);
        posix_spawn_file_actions_destroy(&io);
    }
    posix_spawnattr_destroy(&attr);
    return rc;
#endif
}

/* Keep the leader waitable until finish. Its PID cannot be reused for
   an unrelated group while descendants still hold the capture pipes. */
static int gs_group_poll(gs_group *g, int *done) {
#ifdef WNOWAIT
    siginfo_t info;
    info.si_pid = 0;
    if (waitid(P_PID, g->pid, &info, WEXITED | WNOHANG | WNOWAIT) < 0) {
        if (errno == EINTR) { *done = 0; return 0; }
        if (errno == ECHILD) g->pid = 0;
        return errno;
    }
    *done = info.si_pid == g->pid;
    return 0;
#else
    return ENOTSUP;
#endif
}

static int gs_group_finish(gs_group *g, int *code, int *sig) {
    if (g->pid <= 0) return ECHILD;
    int rc = 0;
    if (kill(-g->pid, SIGKILL) < 0 && errno != ESRCH) rc = errno;
#ifdef __APPLE__
    /* Darwin reports EPERM for a group with only the waitable leader.
       Check that it actually exited before accepting an empty group. */
    if (rc == EPERM) {
        int done = 0;
        int error = gs_group_poll(g, &done);
        if (error) return error;
        if (done) rc = 0;
    }
#endif
    if (kill(g->pid, SIGKILL) < 0 && errno != ESRCH && !rc) rc = errno;
    int status;
    pid_t child;
    do { child = waitpid(g->pid, &status, 0); } while (child < 0 && errno == EINTR);
    if (child < 0) return errno;
    *code = WIFEXITED(status) ? WEXITSTATUS(status) : EXIT_FAILURE;
    *sig = WIFSIGNALED(status) ? WTERMSIG(status) : 0;
    return rc;
}
#endif

// Trace only the cc commands emitted by src/toolchain.h and src/build.h.
// Preserve the driver's stdout/stderr and argv. A combined invocation is
// one observation, not an estimate of how much work the linker did.
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;

static int64_t now_ns(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) {
        perror("clock_gettime");
        exit(125);
    }
    return (int64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

static const char *phase(char **args) {
    int source = 0;
    for (; *args; ++args) {
        if (!strcmp(*args, "--version") || !strcmp(*args, "-dumpmachine")) return "probe";
        if (!strcmp(*args, "-c")) return "compile";
        if (!strcmp(*args, "-o") && args[1]) {
            ++args;
            continue;
        }
        const char *ext = strrchr(*args, '.');
        if (**args != '-' && **args != '@' && ext && !strcmp(ext, ".c")) source = 1;
    }
    return source ? "compile_link" : "link";
}

int main(int argc, char **argv) {
    const char *path = getenv("EDIT_BUILD_TRACE");
    if (!path || !argc) return 125;
    int fd = open(path, O_WRONLY | O_APPEND | O_CLOEXEC);
    if (fd < 0) {
        perror("open trace");
        return 125;
    }
    argv[0] = "/usr/bin/cc";
    pid_t pid;
    int64_t start = now_ns();
    int error = posix_spawn(&pid, argv[0], NULL, NULL, argv, environ);
    if (error) {
        fprintf(stderr, "spawn cc: %s\n", strerror(error));
        return 125;
    }
    int status;
    while (waitpid(pid, &status, 0) < 0) {
        if (errno == EINTR) continue;
        perror("waitpid");
        return 125;
    }
    int64_t elapsed = now_ns() - start;
    int code = WIFEXITED(status) ? WEXITSTATUS(status) : 128 + WTERMSIG(status);
    char row[96];
    const char *opt = "";
    for (char **p = argv + 1; *p; ++p) {
        if (strncmp(*p, "-O", 2) == 0) opt = *opt ? "multiple" : *p;
    }
    int n = snprintf(row, sizeof row, "%s %" PRId64 " %d%s%s\n", phase(argv + 1),
                     elapsed, code, *opt ? " " : "", opt);
    if (n <= 0 || (size_t)n >= sizeof row || write(fd, row, n) != n || close(fd)) {
        fprintf(stderr, "cannot record cc trace\n");
        return 125;
    }
    return code;
}

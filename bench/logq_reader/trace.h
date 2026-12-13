// Test-only instrumentation of the standalone runtime or the JIT host.
// Reader fixtures use a single thread. Leave unrelated runs uninstrumented.
#include <stdio.h>
#include <stdlib.h>
#include <errno.h>
#ifdef _WIN32
#include <wchar.h>
#endif

static int attempts, opened, closed;
// The coroutine fixture also has two Readers open in the same cold frame.
static struct { FILE *file; int sequence; } tracked[16];

static int trace_enabled(void) {
    int saved_errno = errno;
    int enabled = getenv("BIT_READER_TRACE") || getenv("BIT_READER_EVENTS");
    errno = saved_errno;
    return enabled;
}

static void trace_event(char event, int sequence) {
    const char *path = getenv("BIT_READER_EVENTS");
    if (!path) return;
    FILE *report = fopen(path, "a");
    if (!report) abort();
    fprintf(report, "%c%d\n", event, sequence);
    if (fclose(report) != 0) abort();
}

static void report_counts(void) {
    const char *path = getenv("BIT_READER_TRACE");
    if (!path) return;
    FILE *report = fopen(path, "w");
    if (!report) abort();
    fprintf(report, "%d %d %d\n", attempts, opened, closed);
    if (fclose(report) != 0) abort();
}

static FILE *track_open(FILE *f) {
    if (!trace_enabled()) return f;
    int saved_errno = errno;
    ++attempts;
    if (f) {
        size_t i = 0;
        while (i < sizeof tracked / sizeof *tracked && tracked[i].file) ++i;
        if (i == sizeof tracked / sizeof *tracked) abort();
        tracked[i].file = f;
        tracked[i].sequence = ++opened;
        trace_event('+', opened);
    } else trace_event('!', attempts);
    // Sunbit's exit can bypass atexit. Persist even a failed open.
    report_counts();
    errno = saved_errno;
    return f;
}

static int trace_close(FILE *f) {
    if (!trace_enabled()) return fclose(f);
    size_t i = 0;
    while (i < sizeof tracked / sizeof *tracked && tracked[i].file != f) ++i;
    if (!f || i == sizeof tracked / sizeof *tracked) {
        // Never forward a possible duplicate close to the CRT. Benchmarks
        // requesting only totals may also close streams opened elsewhere.
        if (!getenv("BIT_READER_EVENTS")) return fclose(f);
        trace_event('?', 0);
        errno = EBADF;
        return EOF;
    }
    tracked[i].file = NULL;
    int rc = fclose(f);
    int saved_errno = errno;
    if (rc == 0) {
        ++closed;
        trace_event('-', tracked[i].sequence);
    } else trace_event('x', tracked[i].sequence);
    report_counts();
    errno = saved_errno;
    return rc;
}

#ifdef _WIN32
#define _fdopen(fd, mode) track_open(_fdopen(fd, mode))
#define _wfopen(path, mode) track_open(_wfopen(path, mode))
#else
#define fdopen(fd, mode) track_open(fdopen(fd, mode))
#define fopen(path, mode) track_open(fopen(path, mode))
#endif
#define fclose(f) trace_close(f)

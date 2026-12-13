/* Synchronous bounded capture, direct child or managed group. */
#if defined(__linux__) && !defined(_GNU_SOURCE)
#define _GNU_SOURCE
#endif
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <uv.h>
#include "process_group.h"

/* The extern function takes Sunbit byte slices by value (runtime_ext.h).
   Its integer output references can point into packed Sunbit values. */
#pragma pack(push, 1)
typedef struct { uint8_t *data; int64_t len; } gs_process_bytes;
#pragma pack(pop)

enum { GS_PROC_EXITED, GS_PROC_SIGNALED, GS_PROC_START_ERROR, GS_PROC_TIMEOUT,
       GS_PROC_LIMIT, GS_PROC_IO_ERROR, GS_PROC_INVALID };

typedef struct {
    uv_pipe_t handle;
    gs_process_bytes dest;
    char scratch[8192];
    size_t used;
    int open;
} gs_process_pipe;

typedef struct {
    uv_process_t child;
    uv_timer_t timer;
    gs_process_pipe pipes[2];
    int live, timer_open, status;
    int64_t detail;
} gs_capture;

static void gs_capture_close_pipe(gs_process_pipe *p) {
    if (!p->open) return;
    p->open = 0;
    uv_close((uv_handle_t *)&p->handle, NULL);
}

static void gs_capture_close_timer(gs_capture *c) {
    if (!c->timer_open) return;
    c->timer_open = 0;
    uv_close((uv_handle_t *)&c->timer, NULL);
}

static void gs_capture_finished(gs_capture *c) {
    if (!c->live && !c->pipes[0].open && !c->pipes[1].open) gs_capture_close_timer(c);
}

static void gs_capture_stop(gs_capture *c, int status, int64_t detail) {
    c->status = status;
    c->detail = detail;
    gs_capture_close_pipe(&c->pipes[0]);
    gs_capture_close_pipe(&c->pipes[1]);
    gs_capture_close_timer(c);
    if (c->live) {
        int rc = uv_process_kill(&c->child, SIGKILL);
        if (rc < 0 && rc != UV_ESRCH) { c->status = GS_PROC_IO_ERROR; c->detail = rc; }
    }
}

static void gs_capture_timeout(uv_timer_t *timer) {
    gs_capture_stop((gs_capture *)timer->loop->data, GS_PROC_TIMEOUT, 0);
}

static void gs_capture_exit(uv_process_t *p, int64_t code, int sig) {
    gs_capture *c = (gs_capture *)p->loop->data;
    c->live = 0;
    if (c->status == GS_PROC_EXITED) {
        c->status = sig ? GS_PROC_SIGNALED : GS_PROC_EXITED;
        c->detail = sig ? sig : code;
    }
    uv_close((uv_handle_t *)p, NULL);
    gs_capture_finished(c);
}

static void gs_capture_alloc(uv_handle_t *h, size_t requested, uv_buf_t *buf) {
    gs_process_pipe *p = (gs_process_pipe *)h->data;
    (void)requested;
    *buf = uv_buf_init(p->scratch, sizeof p->scratch);
}

static int gs_capture_append(gs_process_pipe *p, const char *data, size_t n) {
    size_t left = (size_t)p->dest.len - p->used;
    size_t take = n < left ? n : left;
    if (take) memcpy(p->dest.data + p->used, data, take);
    p->used += take;
    return take == n;
}

static void gs_capture_read(uv_stream_t *stream, ssize_t n, const uv_buf_t *buf) {
    gs_capture *c = (gs_capture *)stream->loop->data;
    gs_process_pipe *p = (gs_process_pipe *)stream->data;
    if (!p->open || n == 0) return;
    if (n == UV_EOF) {
        gs_capture_close_pipe(p);
        gs_capture_finished(c);
    } else if (n < 0) {
        gs_capture_stop(c, GS_PROC_IO_ERROR, n);
    } else if (!gs_capture_append(p, buf->base, (size_t)n)) {
        gs_capture_stop(c, GS_PROC_LIMIT, 0);
    }
}

/* The managed runner retains the group leader through pipe EOF. uv_spawn
   would reap it as soon as the direct child exited. */
#ifdef _WIN32
#define GS_NO_STREAM NULL
static int gs_open_capture(gs_group_stream pair[2]) {
    return CreatePipe(&pair[0], &pair[1], NULL, 0) ? 0 : uv_translate_sys_error(GetLastError());
}

static int gs_read_capture(gs_group_stream stream, char *buf, unsigned len) {
    DWORD ready, got;
    if (PeekNamedPipe(stream, NULL, 0, NULL, &ready, NULL)) {
        if (!ready) return 0;
        if (ReadFile(stream, buf, ready < len ? ready : len, &got, NULL)) return (int)got;
    }
    DWORD error = GetLastError();
    return error == ERROR_BROKEN_PIPE ? UV_EOF : uv_translate_sys_error(error);
}

static void gs_close_stream(gs_group_stream *stream) {
    if (*stream) CloseHandle(*stream);
    *stream = NULL;
}
#else
#include <limits.h>
#include <poll.h>
#define GS_NO_STREAM (-1)
static int gs_open_capture(gs_group_stream pair[2]) {
    int fds[2];
    int rc = uv_pipe(fds, UV_NONBLOCK_PIPE, 0);
    if (rc < 0) return rc;
    /* The spawn actions replace 0/1/2, even if one was originally closed. */
    if (fds[1] <= STDERR_FILENO) {
        int fd = fcntl(fds[1], F_DUPFD_CLOEXEC, STDERR_FILENO + 1);
        int error = errno;
        close(fds[1]);
        if (fd < 0) { close(fds[0]); return uv_translate_sys_error(error); }
        fds[1] = fd;
    }
    pair[0] = fds[0];
    pair[1] = fds[1];
    return 0;
}

static int gs_read_capture(gs_group_stream stream, char *buf, unsigned len) {
    ssize_t n = read(stream, buf, len);
    if (n >= 0) return n ? (int)n : UV_EOF;
    if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) return 0;
    return uv_translate_sys_error(errno);
}

static void gs_close_stream(gs_group_stream *stream) {
    if (*stream >= 0) close(*stream);
    *stream = -1;
}
#endif

static int gs_capture_group(gs_capture *c, char **args, const char *cwd, int64_t timeout) {
    gs_group group = {0};
    gs_group_stream streams[2][2] = {
        { GS_NO_STREAM, GS_NO_STREAM }, { GS_NO_STREAM, GS_NO_STREAM }
    };
    unsigned idle_ms = 1;
    uint64_t start = uv_hrtime();
    int status = GS_PROC_IO_ERROR, done = 0, code = 0, sig = 0;
    int rc = gs_open_capture(streams[0]);
    if (!rc) rc = gs_open_capture(streams[1]);
    if (rc) { c->detail = rc; goto cleanup; }
    rc = gs_group_start(&group, args, cwd, streams[0][1], streams[1][1]);
    if (rc) {
        c->detail = uv_translate_sys_error(rc);
        status = GS_PROC_START_ERROR;
        goto cleanup;
    }
    for (int i = 0; i < 2; i++) gs_close_stream(&streams[i][1]);
    for (;;) {
        /* Bound each turn so a busy stream cannot starve the other or the timer. */
        if (!gs_group_remaining(start, uv_hrtime(), (uint64_t)timeout)) {
            status = GS_PROC_TIMEOUT;
            break;
        }
        int progress = 0;
        for (int i = 0; i < 2; i++) {
            if (streams[i][0] == GS_NO_STREAM) continue;
            gs_process_pipe *p = &c->pipes[i];
            int n = gs_read_capture(streams[i][0], p->scratch, sizeof p->scratch);
            if (n == UV_EOF) gs_close_stream(&streams[i][0]);
            else if (n < 0) { status = GS_PROC_IO_ERROR; c->detail = n; goto finish; }
            else if (n > 0) {
                progress = 1;
                /* Give both ready streams a turn even if stdout overflows. */
                if (!gs_capture_append(p, p->scratch, (size_t)n)) status = GS_PROC_LIMIT;
            }
        }
        if (status == GS_PROC_LIMIT) break;
        if (progress) { idle_ms = 1; continue; }
        uint64_t left = gs_group_remaining(start, uv_hrtime(), (uint64_t)timeout);
        if (!left) { status = GS_PROC_TIMEOUT; break; }
        if (streams[0][0] == GS_NO_STREAM && streams[1][0] == GS_NO_STREAM) {
#ifdef _WIN32
            rc = gs_group_wait(&group, left > INT32_MAX ? INT32_MAX : (unsigned)left, &done);
#else
            rc = gs_group_poll(&group, &done);
#endif
            if (rc) { c->detail = uv_translate_sys_error(rc); break; }
            if (done) { status = GS_PROC_EXITED; break; }
#ifdef _WIN32
            continue;
#endif
        }
#ifndef _WIN32
        else {
            struct pollfd readers[2] = {{streams[0][0], POLLIN, 0}, {streams[1][0], POLLIN, 0}};
            if (poll(readers, 2, left > INT_MAX ? INT_MAX : (int)left) < 0 && errno != EINTR) {
                c->detail = uv_translate_sys_error(errno);
                break;
            }
            continue;
        }
#endif
        /* Synchronous Windows pipes and POSIX waitid have no joint wait. */
        uv_sleep(left < idle_ms ? (unsigned)left : idle_ms);
        if (idle_ms < 8) idle_ms *= 2;
    }
finish:
    rc = gs_group_finish(&group, &code, &sig);
    if (rc) { c->detail = uv_translate_sys_error(rc); status = GS_PROC_IO_ERROR; }
    else if (status == GS_PROC_EXITED) {
        if (sig) status = GS_PROC_SIGNALED;
        c->detail = sig ? sig : code;
    }
cleanup:
    for (int i = 0; i < 2; i++) {
        gs_close_stream(&streams[i][0]);
        gs_close_stream(&streams[i][1]);
    }
    return status;
}

static int gs_capture_absolute(const char *path) {
#ifdef _WIN32
    int drive = (path[0] >= 'a' && path[0] <= 'z') || (path[0] >= 'A' && path[0] <= 'Z');
    return (drive && path[1] == ':' && (path[2] == '/' || path[2] == '\\')) ||
           ((path[0] == '/' || path[0] == '\\') && (path[1] == '/' || path[1] == '\\'));
#else
    return path[0] == '/';
#endif
}

/* argv is executable NUL arg NUL ...; cwd includes a trailing NUL.
   Both are immutable for the duration of this call. */
static int64_t gs_capture_impl(gs_process_bytes argv, gs_process_bytes cwd, int64_t timeout,
                              gs_process_bytes out, gs_process_bytes err,
                              void *detail, void *out_len, void *err_len, int managed) {
    gs_capture c = {0};
    c.status = GS_PROC_INVALID;
    if (timeout <= 0 || argv.len < 2 || argv.data[argv.len - 1] ||
        cwd.len < 1 || cwd.data[cwd.len - 1] || memchr(cwd.data, 0, (size_t)cwd.len - 1) ||
        !gs_capture_absolute((const char *)argv.data) ||
        (cwd.len > 1 && !gs_capture_absolute((const char *)cwd.data))) goto done;
    if (out.len && err.len) {
        uintptr_t a = (uintptr_t)out.data, b = (uintptr_t)err.data;
        if (a <= b ? b - a < (uint64_t)out.len : a - b < (uint64_t)err.len) goto done;
    }
    size_t count = 0;
    for (int64_t i = 0; i < argv.len; ++i) if (!argv.data[i]) ++count;
    if (count >= SIZE_MAX / sizeof(char *)) goto done;
    char **args = (char **)calloc(count + 1, sizeof *args);
    if (!args) { c.status = GS_PROC_IO_ERROR; c.detail = UV_ENOMEM; goto done; }
    size_t at = 0;
    for (size_t i = 0; i < count; ++i) {
        args[i] = (char *)argv.data + at;
        at += strlen(args[i]) + 1;
    }

    c.pipes[0].dest = out;
    c.pipes[1].dest = err;
    if (managed) {
        c.status = gs_capture_group(&c, args, (const char *)cwd.data, timeout);
        free(args);
        goto done;
    }
    uv_loop_t loop;
    int rc = uv_loop_init(&loop);
    if (rc < 0) { free(args); c.status = GS_PROC_IO_ERROR; c.detail = rc; goto done; }
    loop.data = &c;
    c.status = GS_PROC_EXITED;
    uv_stdio_container_t io[3] = {0}; /* UV_IGNORE stdin */
    for (int i = 0; i < 2; ++i) {
        gs_process_pipe *p = &c.pipes[i];
        rc = uv_pipe_init(&loop, &p->handle, 0);
        if (rc < 0) break;
        p->open = 1;
        p->handle.data = p;
        io[i + 1].flags = (uv_stdio_flags)(UV_CREATE_PIPE | UV_WRITABLE_PIPE);
        io[i + 1].data.stream = (uv_stream_t *)&p->handle;
    }
    if (rc == 0) {
        rc = uv_timer_init(&loop, &c.timer);
        if (rc == 0) {
            c.timer_open = 1;
            rc = uv_timer_start(&c.timer, gs_capture_timeout, (uint64_t)timeout, 0);
        }
    }
    if (rc == 0) {
        uv_process_options_t opts = {0};
        opts.exit_cb = gs_capture_exit;
        opts.file = args[0];
        opts.args = args;
        opts.cwd = cwd.len > 1 ? (const char *)cwd.data : NULL;
        opts.stdio = io;
        opts.stdio_count = 3;
        opts.flags = UV_PROCESS_WINDOWS_FILE_PATH_EXACT_NAME;
        rc = uv_spawn(&loop, &c.child, &opts);
        c.live = uv_is_active((uv_handle_t *)&c.child);
        if (rc < 0 && !c.live) uv_close((uv_handle_t *)&c.child, NULL);
        if (rc < 0) c.status = GS_PROC_START_ERROR;
    }
    free(args);
    for (int i = 0; rc == 0 && i < 2; ++i)
        rc = uv_read_start((uv_stream_t *)&c.pipes[i].handle, gs_capture_alloc, gs_capture_read);
    if (rc < 0) gs_capture_stop(&c, c.status == GS_PROC_START_ERROR ? c.status : GS_PROC_IO_ERROR, rc);
    uv_run(&loop, UV_RUN_DEFAULT);
    if (uv_loop_close(&loop) != 0) abort();

done:
    memcpy(detail, &c.detail, sizeof c.detail);
    int64_t a = (int64_t)c.pipes[0].used, b = (int64_t)c.pipes[1].used;
    memcpy(out_len, &a, sizeof a);
    memcpy(err_len, &b, sizeof b);
    return c.status;
}

int64_t gs_process_capture(gs_process_bytes argv, gs_process_bytes cwd, int64_t timeout,
                              gs_process_bytes out, gs_process_bytes err,
                              void *detail, void *out_len, void *err_len) {
    return gs_capture_impl(argv, cwd, timeout, out, err, detail, out_len, err_len, 0);
}

int64_t gs_process_capture_managed(gs_process_bytes argv, gs_process_bytes cwd, int64_t timeout,
                              gs_process_bytes out, gs_process_bytes err,
                              void *detail, void *out_len, void *err_len) {
    return gs_capture_impl(argv, cwd, timeout, out, err, detail, out_len, err_len, 1);
}

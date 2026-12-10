/* A synchronous, bounded child-process capture on a private libuv loop. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#include <uv.h>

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

static void gs_capture_read(uv_stream_t *stream, ssize_t n, const uv_buf_t *buf) {
    gs_capture *c = (gs_capture *)stream->loop->data;
    gs_process_pipe *p = (gs_process_pipe *)stream->data;
    if (!p->open || n == 0) return;
    if (n == UV_EOF) {
        gs_capture_close_pipe(p);
        gs_capture_finished(c);
    } else if (n < 0) {
        gs_capture_stop(c, GS_PROC_IO_ERROR, n);
    } else {
        size_t left = (size_t)p->dest.len - p->used;
        size_t take = (size_t)n < left ? (size_t)n : left;
        if (take) memcpy(p->dest.data + p->used, buf->base, take);
        p->used += take;
        if (take != (size_t)n) gs_capture_stop(c, GS_PROC_LIMIT, 0);
    }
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
int64_t gs_process_capture(gs_process_bytes argv, gs_process_bytes cwd, int64_t timeout,
                              gs_process_bytes out, gs_process_bytes err,
                              void *detail, void *out_len, void *err_len) {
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

    uv_loop_t loop;
    int rc = uv_loop_init(&loop);
    if (rc < 0) { free(args); c.status = GS_PROC_IO_ERROR; c.detail = rc; goto done; }
    loop.data = &c;
    c.status = GS_PROC_EXITED;
    c.pipes[0].dest = out;
    c.pipes[1].dest = err;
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

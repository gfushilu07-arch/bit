#include <stdint.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <uv.h>
#include "runtime/runtime_io_abi.h"

typedef struct { void (*cancel)(void *); } gs_uv_pending;
typedef struct gs_uv_host_request gs_uv_host_request;
typedef struct gs_uv_stop gs_uv_stop;
typedef struct gs_uv_net_request gs_uv_net_request;
typedef struct {
    uv_loop_t loop;
    gs_uv_host_request *cancelled_hosts;
    unsigned abandoned_lookups;
    gs_uv_net_request *done_head, *done_tail;
    uv_timer_t timer;
    gs_uv_stop *stop;
    gs_io_completion complete;
} gs_uv_loop;

typedef struct {
    gs_uv_pending pending;
    uv_fs_t fs;
    uv_buf_t buffer;
    uint8_t *unknown_progress;
    uint64_t domain, job, serial;
} gs_uv_fs;

#include "async_stop_uv.h"

static void *gs_uv_open(gs_io_completion complete) {
    gs_uv_loop *host = (gs_uv_loop *)calloc(1, sizeof *host);
    if (!host) return NULL;
    if (uv_loop_init(&host->loop) < 0) { free(host); return NULL; }
    if (uv_timer_init(&host->loop, &host->timer) < 0) {
        uv_loop_close(&host->loop);
        free(host);
        return NULL;
    }
    host->complete = complete;
    host->loop.data = host;
    return host;
}

static void gs_uv_drain_loop(void *loop) {
    gs_uv_loop *host = (gs_uv_loop *)loop;
    uv_run(&host->loop, UV_RUN_DEFAULT);
    if (uv_loop_close(&host->loop) != 0) abort();
    free(host);
}

static void gs_uv_close(void *loop) {
    gs_uv_loop *host = (gs_uv_loop *)loop;
    gs_uv_stop_release(host);
    uv_close((uv_handle_t *)&host->timer, NULL);
    if (host->abandoned_lookups) {
        /* All task waits and sockets have been released. Only native lookup
           callbacks survive; an OS resolver already running may ignore cancel. */
        uv_thread_t worker;
        host->complete = NULL;
        if (uv_thread_create(&worker, gs_uv_drain_loop, host) == 0) {
            if (uv_thread_detach(&worker) != 0) uv_thread_join(&worker);
            return;
        }
    }
    gs_uv_drain_loop(host);
}

static void gs_uv_timeout(uv_timer_t *timer) { (void)timer; }

static void gs_uv_deliver_net(gs_uv_loop *host);
static void gs_uv_host_detach(gs_uv_loop *host);

static void gs_uv_poll(void *loop, int64_t timeout_ms) {
    gs_uv_loop *host = (gs_uv_loop *)loop;
    if (host->cancelled_hosts) { gs_uv_host_detach(host); timeout_ms = 0; }
    if (host->done_head || gs_uv_stop_ready(host)) timeout_ms = 0;
    if (timeout_ms > 0) {
        uv_update_time(&host->loop);
        uv_timer_start(&host->timer, gs_uv_timeout, (uint64_t)timeout_ms, 0);
    }
    uv_run(&host->loop, timeout_ms == 0 ? UV_RUN_NOWAIT : UV_RUN_ONCE);
    if (timeout_ms > 0) uv_timer_stop(&host->timer);
    gs_uv_deliver_net(host);
    gs_uv_stop_deliver(host);
}

static void gs_uv_fs_done(uv_fs_t *fs) {
    gs_uv_fs *r = (gs_uv_fs *)fs->data;
    gs_uv_loop *host = (gs_uv_loop *)fs->loop->data;
    int64_t result = fs->result;
    if (r->unknown_progress) *r->unknown_progress = result < 0 && result != UV_ECANCELED;
    uv_fs_req_cleanup(fs);
    host->complete(r->domain, r->job, r->serial, result);
    free(r);
}

static void gs_uv_cancel_fs(void *request);

static gs_uv_fs *gs_uv_request(uint64_t domain, uint64_t job, uint64_t serial) {
    gs_uv_fs *r = (gs_uv_fs *)calloc(1, sizeof *r);
    if (r) {
        r->pending.cancel = gs_uv_cancel_fs;
        r->domain = domain;
        r->job = job;
        r->serial = serial;
        r->fs.data = r;
    }
    return r;
}

static int gs_uv_submitted(gs_uv_fs *r, int rc, void **request) {
    if (rc < 0) {
        uv_fs_req_cleanup(&r->fs);
        free(r);
    } else *request = r;
    return rc;
}

static int gs_uv_read_at(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                         int fd, int64_t offset, unsigned char *buffer, unsigned size, void **request) {
    gs_uv_loop *host = (gs_uv_loop *)loop;
    gs_uv_fs *r = gs_uv_request(domain, job, serial);
    if (!r) return UV_ENOMEM;
    r->buffer = uv_buf_init((char *)buffer, size);
    int rc = uv_fs_read(&host->loop, &r->fs, fd, &r->buffer, 1, offset, gs_uv_fs_done);
    return gs_uv_submitted(r, rc, request);
}

static int gs_uv_write_at(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                          int fd, int64_t offset, unsigned char *bytes, unsigned size,
                          uint8_t *unknown, void **request) {
    gs_uv_loop *host = (gs_uv_loop *)loop;
    gs_uv_fs *r = gs_uv_request(domain, job, serial);
    if (!r) return UV_ENOMEM;
    r->buffer = uv_buf_init((char *)bytes, size);
    r->unknown_progress = unknown;
    int rc = uv_fs_write(&host->loop, &r->fs, fd, &r->buffer, 1, offset, gs_uv_fs_done);
    return gs_uv_submitted(r, rc, request);
}

static int gs_uv_open_file(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                           const char *path, int flags, int mode, void **request) {
    gs_uv_loop *host = (gs_uv_loop *)loop;
    gs_uv_fs *r = gs_uv_request(domain, job, serial);
    if (!r) return UV_ENOMEM;
    int rc = uv_fs_open(&host->loop, &r->fs, path, flags, mode, gs_uv_fs_done);
    return gs_uv_submitted(r, rc, request);
}

static int gs_uv_open_reader(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                             const char *path, void **request) {
    return gs_uv_open_file(loop, domain, job, serial, path, UV_FS_O_RDONLY, 0, request);
}

static int gs_uv_create_new(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                            const char *path, void **request) {
    return gs_uv_open_file(loop, domain, job, serial, path,
                           UV_FS_O_WRONLY | UV_FS_O_CREAT | UV_FS_O_EXCL, 0666, request);
}

static void gs_uv_cancel_fs(void *request) {
    gs_uv_fs *r = (gs_uv_fs *)request;
    /* UV_EBUSY still owes the original completion. */
    (void)uv_cancel((uv_req_t *)&r->fs);
}

static void gs_uv_cancel(void *request) { ((gs_uv_pending *)request)->cancel(request); }

/* A single-use async handle per pending wait. Completion and cancellation
   can race and coalesce. Either way the owner receives one acknowledgement.
   No libuv worker is occupied waiting for a Sunbit thread. */
typedef struct {
    gs_uv_pending pending;
    uv_async_t event;
    uint64_t domain, job, serial;
} gs_uv_thread_wait;

static void gs_uv_thread_free(uv_handle_t *handle) { free(handle->data); }

static void gs_uv_thread_ready(uv_async_t *event) {
    gs_uv_thread_wait *r = (gs_uv_thread_wait *)event->data;
    gs_uv_loop *host = (gs_uv_loop *)event->loop->data;
    host->complete(r->domain, r->job, r->serial, 0);
    uv_close((uv_handle_t *)event, gs_uv_thread_free);
}

static void gs_uv_thread_notify(void *request) {
    gs_uv_thread_wait *r = (gs_uv_thread_wait *)request;
    if (uv_async_send(&r->event) < 0) abort();
}

static int gs_uv_thread_start(void *loop, uint64_t domain, uint64_t job, uint64_t serial, void **request) {
    gs_uv_loop *host = (gs_uv_loop *)loop;
    gs_uv_thread_wait *r = (gs_uv_thread_wait *)calloc(1, sizeof *r);
    if (!r) return UV_ENOMEM;
    int rc = uv_async_init(&host->loop, &r->event, gs_uv_thread_ready);
    if (rc < 0) { free(r); return rc; }
    r->pending.cancel = gs_uv_thread_notify;
    r->event.data = r;
    r->domain = domain;
    r->job = job;
    r->serial = serial;
    *request = r;
    return 0;
}

#include "async_tcp_uv.h"

/* Opens report positive codes; reads and writes retain the negative result.
   The task runtime can also reject a request locally with a CRT errno. */
int64_t gs_uv_file_errno(int64_t code) {
    int64_t negative = code > 0 ? -code : code;
    switch (negative) {
        case UV_ENOENT: return ENOENT;
        case UV_EEXIST: return EEXIST;
        case UV_EACCES: return EACCES;
        case UV_EPERM: return EPERM;
        default: return negative == INT64_MIN ? 0 : -negative;
    }
}

static const gs_io_driver gs_uv_io = {
    gs_uv_open, gs_uv_close, gs_uv_poll, gs_uv_read_at, gs_uv_cancel,
    gs_uv_open_reader, &gs_uv_network, gs_uv_create_new, gs_uv_write_at
};

uint64_t gs_uv_backend_token(void) {
    return (uint64_t)(uintptr_t)&gs_uv_io;
}

uint64_t gs_uv_thread_token(void) {
    static const gs_thread_driver thread = { &gs_uv_io, gs_uv_thread_start, gs_uv_thread_notify };
    return (uint64_t)(uintptr_t)&thread;
}

uint64_t gs_uv_stop_token(void) {
    static const gs_stop_driver stop = { &gs_uv_io, gs_uv_stop_enable, gs_uv_stop_wait };
    return (uint64_t)(uintptr_t)&stop;
}

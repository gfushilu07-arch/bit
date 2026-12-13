/* Delegate opens, reads and short writes to libuv. For cancellation, retain
   the user's borrowed bytes until the scheduler asks for acknowledgement. */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../../src/runtime/runtime_io_abi.h"

extern uint64_t gs_uv_backend_token(void);
static const gs_io_driver *host;
static gs_io_completion complete;
static uint64_t domain, job, serial;
static unsigned char *payload;
static uint8_t *uncertain;
static int cancelled;
static int64_t first_offset;
static int writer_fd;
static const char *mode;

int64_t sunbit_test_file_write_pending(void) { return payload != NULL; }

static void *open_loop(gs_io_completion cb) {
    complete = cb;
    mode = getenv("SUNBIT_FILE_WRITE_TEST");
    if (!mode) abort();
    first_offset = 0;
    return host->open_loop(cb);
}

static int read_at(void *loop, uint64_t d, uint64_t j, uint64_t s, int fd, int64_t offset,
                   unsigned char *bytes, unsigned size, void **req) {
    if (offset > 0 && !strcmp(mode, "read-error")) return -54;
    return host->read_at(loop, d, j, s, fd, offset, bytes, size, req);
}

static int create_new(void *loop, uint64_t d, uint64_t j, uint64_t s, const char *path, void **req) {
    if (!strcmp(mode, "deny-create")) return -EACCES;
    if (!strcmp(mode, "other-create")) return -55;
    return host->create_new(loop, d, j, s, path, req);
}

static int write_at(void *loop, uint64_t d, uint64_t j, uint64_t s, int fd, int64_t offset,
                    unsigned char *bytes, unsigned size, uint8_t *unknown, void **req) {
    if (!size || offset != first_offset || payload) abort();
    if (!strncmp(mode, "cancel-", 7)) {
        if (size != 4) abort();
        payload = bytes;
        uncertain = unknown;
        writer_fd = fd;
        domain = d; job = j; serial = s;
        *req = &payload;
        return 0;
    }
    if (first_offset && !strcmp(mode, "reject")) return -55;
    if (first_offset && !strcmp(mode, "zero")) return 0;
    if (first_offset && !strcmp(mode, "unknown")) { *unknown = 1; return -55; }
    if (!strcmp(mode, "bounds")) abort(); /* Invalid input must never be submitted. */
    unsigned limit = size > 733 ? 733 : size;
    first_offset += limit;
    return host->write_at(loop, d, j, s, fd, offset, bytes, limit, unknown, req);
}

static void cancel_request(void *req) {
    if (req != &payload) { host->cancel(req); return; }
    if (!payload || cancelled) abort();
    cancelled = 1;
}

static void poll_loop(void *loop, int64_t timeout) {
    if (!payload) { host->poll(loop, timeout); return; }
    if (!cancelled) { if (timeout < 0) abort(); return; }
    if (memcmp(payload, "abcd", 4)) abort();
    int64_t result = -EACCES;
    *uncertain = !strcmp(mode, "cancel-unknown");
    if (!strcmp(mode, "cancel-short")) {
        /* A real two-byte write races the logical cancellation. */
        void *req = NULL;
        if (host->write_at(loop, domain, job, serial, writer_fd, 0, payload, 2, uncertain, &req) || !req) abort();
        payload = NULL;
        cancelled = 0;
        return;
    }
    payload = NULL;
    cancelled = 0;
    complete(domain, job, serial, result);
    complete(domain, job, serial, result); /* Late duplicate must be ignored. */
}
uint64_t gs_test_file_backend(void) {
    static gs_io_driver driver;
    host = (const gs_io_driver *)(uintptr_t)gs_uv_backend_token();
    driver = *host;
    driver.open_loop = open_loop;
    driver.create_new = create_new;
    driver.read_at = read_at;
    driver.write_at = write_at;
    driver.cancel = cancel_request;
    driver.poll = poll_loop;
    return (uint64_t)(uintptr_t)&driver;
}

/* Link this driver to the emitted program to arrange write completion after
   cancellation. It neither sends traffic nor needs a system network library. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "../../src/runtime/runtime_io_abi.h"

static gs_io_completion complete;
static uint64_t domain, job, serial;
static gs_net_operation *pending;
static int cancelled, live, scripted, step;

static void *start(gs_io_completion cb) { complete = cb; return &live; }
static void stop(void *host) { if (host != &live || live || pending) abort(); }
static void close_peer(void *socket) {
    if (socket != &live || !live || pending || (scripted && step != 16)) abort();
    live = 0;
}
static void cancel(void *req) { if (!pending || req != pending || cancelled) abort(); cancelled = 1; }
static void poll(void *host, int64_t timeout) {
    (void)host;
    if (!pending || !cancelled) { if (timeout < 0) abort(); return; }
    if (pending->size != 4) abort();
    int reading = pending->kind == GS_NET_READ;
    if (reading) memcpy(pending->bytes, "late", 4);
    else if (memcmp(pending->bytes, "abcd", 4)) abort();
    int unknown = !reading && getenv("SUNBIT_TEST_WRITE_UNKNOWN") != NULL;
    pending->unknown_progress = (uint8_t)unknown;
    pending = NULL;
    complete(domain, job, serial, reading ? 4 : unknown ? -55 : 2);
    complete(domain, job, serial, -99); /* Same wait receives one result. */
}
static int64_t submit(void *host, uint64_t d, uint64_t j, uint64_t n, gs_net_operation *op, void **req) {
    if (host != &live) abort();
    if (op->kind == GS_NET_CONNECT && !live) {
        scripted = op->address.port == 1;
        step = 0;
        op->acquired = &live;
        live = 1;
        return 0;
    }
    if ((op->kind != GS_NET_WRITE && op->kind != GS_NET_READ) || !live || pending) abort();
    if (scripted) {
        static const char *const suffix[] = { "abcd", "cd", "efgh", "gh", "ijkl", "jkl", "mnop", "op" };
        static const int results[] = { 2, 2, 2, -51, 1, 0, 2, -55 };
        int i = step++;
        if (i < 8) {
            if (op->kind != GS_NET_WRITE || op->size != strlen(suffix[i]) ||
                memcmp(op->bytes, suffix[i], op->size)) abort();
            op->unknown_progress = i == 7;
            op->committed = results[i] > 0 || op->unknown_progress;
            return results[i];
        }
        if (i < 13) {
            if (op->kind != GS_NET_READ) abort();
            if (i == 12) return 4097;
            if (op->size != (i % 2 ? 2u : 4u)) abort();
            if (i == 9) return -56;
            if (i == 11) return 3; /* more than the remaining two bytes */
            memcpy(op->bytes, "xy", 2);
            return 2;
        }
        if (i > 15 || op->kind != GS_NET_WRITE || op->size != (i == 14 ? 2u : 4u)) abort();
        op->committed = 1;
        if (i == 13) return 2;
        if (i == 14) return 3;
        op->unknown_progress = 1;
        return 1; /* a positive count cannot also be unknown */
    }
    pending = op;
    *req = op;
    domain = d; job = j; serial = n;
    op->committed = op->kind == GS_NET_WRITE;
    cancelled = 0;
    return 0;
}
static const gs_net_driver network = { submit, NULL, close_peer };
uint64_t gs_uv_backend_token(void) {
    static const gs_io_driver driver = { start, stop, poll, NULL, cancel, NULL, &network };
    return (uint64_t)(uintptr_t)&driver;
}

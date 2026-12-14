/* Build a test-only host with the same libuv archive as bit. Count actual
   TCP close callbacks, including closes that precede the owner's defer. */
#include <stdio.h>
#include <stdlib.h>
#include <uv.h>

static unsigned opened, closing, closed;
static uv_close_cb tcp_callback;

static void report_counts(void) {
    FILE *out = fopen("tcp-counts.txt", "a");
    if (!out || fprintf(out, "%u %u %u\n", opened, closing, closed) < 0 || fclose(out)) abort();
}

static int counted_init(uv_loop_t *loop, uv_tcp_t *tcp) {
    int rc = uv_tcp_init(loop, tcp);
    if (!rc && ++opened == 1 && atexit(report_counts)) abort();
    return rc;
}

static void counted_callback(uv_handle_t *handle) {
    ++closed;
    tcp_callback(handle);
}

static void counted_close(uv_handle_t *handle, uv_close_cb callback) {
    if (handle->type == UV_TCP) {
        if (!callback || (tcp_callback && tcp_callback != callback)) abort();
        tcp_callback = callback;
        ++closing;
        callback = counted_callback;
    }
    uv_close(handle, callback);
}

#define uv_tcp_init counted_init
#define uv_close counted_close
#include "../../../src/async_io_uv.c"

/* Force read outcomes which cannot be scheduled reliably on a real peer.
   Use libuv's actual descriptor and wait/cancel path for would-block. */
#include <uv.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <unistd.h>

#ifdef MSG_DONTWAIT
static void check(int ok, const char *reason) {
    if (!ok) { fprintf(stderr, "TCP receive: %s\n", reason); exit(2); }
}

static int step, callbacks;
static ssize_t receive(int fd, void *bytes, size_t size, int flags) {
    check(fd >= 0 && size == 2 && flags == MSG_DONTWAIT, "nonblocking, bounded read");
    switch (step++) {
        case 0: errno = EINTR; return -1;
        case 1: *(unsigned char *)bytes = 42; return 1;
        case 2: errno = EAGAIN; return -1;
        case 3: return 0;
        case 4: errno = ECONNRESET; return -1;
        default: abort();
    }
}

#define recv receive
#include "../../../src/async_io_uv.c"
#undef recv

static void done(uint64_t domain, uint64_t job, uint64_t serial, int64_t result) {
    check(domain == 1 && job == 2 && serial == 3 && result == UV_ECANCELED, "cancelled read");
    ++callbacks;
}

int main(void) {
    void *loop = gs_uv_open(done), *endpoint = NULL, *req = NULL;
    check(loop && !gs_uv_tcp_create(loop, &endpoint), "create socket");
    gs_uv_socket *s = endpoint;
    struct sockaddr_in addr;
    socklen_t len = sizeof addr;
    int listener = socket(AF_INET, SOCK_STREAM, 0);
    int client = socket(AF_INET, SOCK_STREAM, 0);
    check(listener >= 0 && client >= 0 && !uv_ip4_addr("127.0.0.1", 0, &addr), "open loopback");
    check(!bind(listener, (struct sockaddr *)&addr, len) && !listen(listener, 1) &&
          !getsockname(listener, (struct sockaddr *)&addr, &len), "listen");
    check(!connect(client, (struct sockaddr *)&addr, len), "connect");
    int peer = accept(listener, NULL, NULL);
    check(peer >= 0 && !uv_tcp_open(&s->tcp, peer), "adopt connected socket");
    close(listener);
    unsigned char bytes[] = {0, 12, 13};
    gs_net_operation op = {0};
    op.socket = s;
    op.bytes = bytes;
    op.size = 2;
    op.kind = GS_NET_READ;
    check(gs_uv_net_start(loop, 1, 2, 3, &op, &req) == 1 && !req && step == 2 &&
          bytes[0] == 42 && bytes[1] == 12 && bytes[2] == 13, "short read after EINTR");
    check(!gs_uv_net_start(loop, 1, 2, 3, &op, &req) && req, "pending read after EAGAIN");
    gs_uv_cancel_net(req);
    gs_uv_poll(loop, 0);
    check(callbacks == 1 && !s->waiter, "one acknowledgement");
    req = NULL;
    check(!gs_uv_net_start(loop, 1, 2, 3, &op, &req) && !req && !s->read_failed, "EOF");
    check(gs_uv_net_start(loop, 1, 2, 3, &op, &req) == UV_ECONNRESET && !req, "report reset");
    check(gs_uv_net_start(loop, 1, 2, 3, &op, &req) == UV_ENOTCONN, "reset must not become EOF");
    op.kind = GS_NET_WRITE;
    check(gs_uv_net_start(loop, 1, 2, 3, &op, &req) == UV_EPIPE && !op.committed, "write after reset");
    op.kind = GS_NET_SHUTDOWN;
    check(gs_uv_net_start(loop, 1, 2, 3, &op, &req) == UV_ENOTCONN && !req, "shutdown after reset");
    gs_uv_tcp_release(s);
    close(client);
    gs_uv_close(loop);
    check(callbacks == 1 && step == 5, "no duplicate completions");
    puts("TCP immediate read, would-block, cancellation, EOF and reset verified");
}
#else
int main(void) { return 0; }
#endif

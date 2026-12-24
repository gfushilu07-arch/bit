/* One outstanding operation uses a socket at a time. A logical owner keeps
   its handle storage alive even if cancellation physically closes it. */
typedef struct {
    uv_tcp_t tcp;
    gs_uv_loop *loop;
    gs_uv_net_request *waiter;
    unsigned incoming;
    int accept_error;
    uint8_t closing, closed, read_failed;
} gs_uv_socket;

struct gs_uv_net_request {
    gs_uv_pending pending;
    gs_uv_net_request *next;
    gs_uv_socket *socket;
    gs_net_operation *op;
    uint64_t domain, job, serial;
    union { uv_connect_t connect; uv_write_t write; uv_shutdown_t shutdown; } req;
    uv_buf_t buffer;
    int64_t result;
    uint8_t finished, queued;
};

static void gs_uv_net_queue(gs_uv_net_request *r) {
    if (!r->finished || r->queued || (r->socket->closing && !r->socket->closed)) return;
    r->queued = 1;
    gs_uv_loop *host = r->socket->loop;
    if (host->done_tail) host->done_tail->next = r;
    else host->done_head = r;
    host->done_tail = r;
}

static void gs_uv_net_finish(gs_uv_net_request *r, int64_t result) {
    r->result = result;
    r->finished = 1;
    gs_uv_net_queue(r);
}

static void gs_uv_deliver_net(gs_uv_loop *host) {
    while (host->done_head) {
        gs_uv_net_request *r = host->done_head;
        host->done_head = r->next;
        if (!host->done_head) host->done_tail = NULL;
        r->socket->waiter = NULL;
        host->complete(r->domain, r->job, r->serial, r->result);
        free(r);
    }
}

static void gs_uv_tcp_closed(uv_handle_t *handle) {
    gs_uv_socket *s = (gs_uv_socket *)handle->data;
    s->closed = 1;
    if (s->waiter) gs_uv_net_queue(s->waiter);
}

static void gs_uv_tcp_stop(gs_uv_socket *s) {
    if (!s->closing) {
        s->closing = 1;
        uv_close((uv_handle_t *)&s->tcp, gs_uv_tcp_closed);
    }
}

static void gs_uv_tcp_release(void *socket) {
    gs_uv_socket *s = (gs_uv_socket *)socket;
    if (s->waiter) abort();
    gs_uv_tcp_stop(s);
    while (!s->closed) gs_uv_poll(s->loop, -1);
    free(s);
}

static int gs_uv_tcp_create(gs_uv_loop *host, void **out) {
    gs_uv_socket *s = (gs_uv_socket *)calloc(1, sizeof *s);
    if (!s) return UV_ENOMEM;
    int rc = uv_tcp_init(&host->loop, &s->tcp);
    if (rc < 0) { free(s); return rc; }
    s->tcp.data = s;
    s->loop = host;
    *out = s;
    return 0;
}

static int gs_uv_address(const gs_net_address *a, struct sockaddr_storage *out) {
    memset(out, 0, sizeof *out);
    if (a->family == 4) {
        struct sockaddr_in *v = (struct sockaddr_in *)out;
        v->sin_family = AF_INET;
        v->sin_port = htons(a->port);
        memcpy(&v->sin_addr, a->bytes, 4);
    } else if (a->family == 6) {
        struct sockaddr_in6 *v = (struct sockaddr_in6 *)out;
        v->sin6_family = AF_INET6;
        v->sin6_port = htons(a->port);
        v->sin6_scope_id = a->scope;
        memcpy(&v->sin6_addr, a->bytes, 16);
    } else return UV_EAFNOSUPPORT;
    return 0;
}

static int gs_uv_tcp_local(void *socket, gs_net_address *address) {
    gs_uv_socket *s = (gs_uv_socket *)socket;
    struct sockaddr_storage out;
    int len = sizeof out;
    if (s->closing) return UV_EBADF;
    int rc = uv_tcp_getsockname(&s->tcp, (struct sockaddr *)&out, &len);
    if (rc < 0) return rc;
    memset(address, 0, sizeof *address);
    if (out.ss_family == AF_INET) {
        const struct sockaddr_in *v = (const struct sockaddr_in *)&out;
        address->family = 4;
        address->port = ntohs(v->sin_port);
        memcpy(address->bytes, &v->sin_addr, 4);
    } else if (out.ss_family == AF_INET6) {
        const struct sockaddr_in6 *v = (const struct sockaddr_in6 *)&out;
        address->family = 6;
        address->port = ntohs(v->sin6_port);
        address->scope = v->sin6_scope_id;
        memcpy(address->bytes, &v->sin6_addr, 16);
    } else return UV_EAFNOSUPPORT;
    return 0;
}

static int gs_uv_accept_one(gs_uv_socket *listener, gs_net_operation *op) {
    if (!listener->incoming) {
        int rc = listener->accept_error;
        listener->accept_error = 0;
        return rc;
    }
    int rc = gs_uv_tcp_create(listener->loop, &op->acquired);
    if (rc < 0) return rc;
    --listener->incoming;
    gs_uv_socket *client = (gs_uv_socket *)op->acquired;
    return uv_accept((uv_stream_t *)&listener->tcp, (uv_stream_t *)&client->tcp);
}

static void gs_uv_incoming(uv_stream_t *stream, int status) {
    gs_uv_socket *s = (gs_uv_socket *)stream->data;
    /* IOCP can deliver several AcceptEx completions before the program
       polls its listener. Each success corresponds to one pending socket. */
    if (status < 0) s->accept_error = status;
    else ++s->incoming;
    if (s->waiter && !s->waiter->finished) {
        int rc = gs_uv_accept_one(s, s->waiter->op);
        gs_uv_net_finish(s->waiter, rc);
    }
}

static void gs_uv_connected(uv_connect_t *req, int status) {
    gs_uv_net_finish((gs_uv_net_request *)req->data, status);
}
static void gs_uv_shutdown_done(uv_shutdown_t *req, int status) {
    gs_uv_net_finish((gs_uv_net_request *)req->data, status);
}
static void gs_uv_written(uv_write_t *req, int status) {
    gs_uv_net_request *r = (gs_uv_net_request *)req->data;
    r->op->unknown_progress = status < 0;
    gs_uv_net_finish(r, status < 0 ? (int64_t)status : (int64_t)r->op->size);
}
static void gs_uv_read_buffer(uv_handle_t *h, size_t suggested, uv_buf_t *buf) {
    gs_uv_socket *s = (gs_uv_socket *)h->data;
    (void)suggested;
    *buf = s->waiter->buffer;
}
static void gs_uv_tcp_read(uv_stream_t *stream, ssize_t count, const uv_buf_t *buf) {
    gs_uv_socket *s = (gs_uv_socket *)stream->data;
    (void)buf;
    if (!count) return;
    uv_read_stop(stream);
    gs_uv_net_finish(s->waiter, count == UV_EOF ? 0 : count);
}

static void gs_uv_cancel_net(void *request) {
    gs_uv_net_request *r = (gs_uv_net_request *)request;
    if (r->finished) return;
    if (r->op->kind == GS_NET_READ || r->op->kind == GS_NET_ACCEPT) {
        if (r->op->kind == GS_NET_READ) uv_read_stop((uv_stream_t *)&r->socket->tcp);
        gs_uv_net_finish(r, UV_ECANCELED);
    } else {
        /* Queued writes and connects must retain their request through both
           the operation callback and the handle-close callback. */
        gs_uv_tcp_stop(r->socket);
    }
}

#include "async_host_uv.h"

static int64_t gs_uv_net_start(void *loop, uint64_t domain, uint64_t job, uint64_t serial,
                               gs_net_operation *op, void **request) {
    gs_uv_loop *host = (gs_uv_loop *)loop;
    if (op->kind == GS_NET_CONNECT_HOST) return gs_uv_host_start(host, domain, job, serial, op, request);
    gs_uv_socket *s = (gs_uv_socket *)op->socket;
    struct sockaddr_storage addr;
    int rc;
    if (op->kind == GS_NET_CONNECT || op->kind == GS_NET_LISTEN) {
        rc = gs_uv_address(&op->address, &addr);
        if (rc < 0) return rc;
        rc = gs_uv_tcp_create(host, &op->acquired);
        if (rc < 0) return rc;
        s = (gs_uv_socket *)op->acquired;
    }
    if (!s || s->closing) return UV_EBADF;
    if (s->waiter) return UV_EBUSY;
    uv_stream_t *stream = (uv_stream_t *)&s->tcp;
    if (op->kind == GS_NET_LISTEN) {
        rc = uv_tcp_bind(&s->tcp, (struct sockaddr *)&addr, 0);
        return rc < 0 ? rc : uv_listen(stream, op->backlog, gs_uv_incoming);
    }
    if (op->kind == GS_NET_ACCEPT && (s->incoming || s->accept_error)) return gs_uv_accept_one(s, op);
#if !defined(_WIN32) && defined(MSG_DONTWAIT)
    /* No libuv read is active while this socket has no waiter. As for
       uv_try_write below, an immediate result still crosses gs_io_park.
       An empty receive queue uses the cancellable libuv request instead. */
    if (s->read_failed) return op->kind == GS_NET_WRITE ? UV_EPIPE : UV_ENOTCONN;
    if (op->kind == GS_NET_READ && !op->defer_read && uv_is_readable(stream)) {
        uv_os_fd_t fd;
        if (uv_fileno((uv_handle_t *)stream, &fd) == 0) {
            ssize_t n;
            do {
                n = recv(fd, op->bytes, op->size, MSG_DONTWAIT);
            } while (n < 0 && errno == EINTR);
            if (n >= 0) return n;
            if (errno != EAGAIN && errno != EWOULDBLOCK) {
                /* recv consumed the socket error. Mirror libuv's terminal
                   read/write state without touching private handle flags.
                   In contrast, a zero read leaves the write half open. */
                s->read_failed = 1;
                return uv_translate_sys_error(errno);
            }
        }
    }
#endif
    uv_buf_t buf = uv_buf_init((char *)op->bytes, op->size);
    if (op->kind == GS_NET_WRITE) {
        rc = uv_try_write(stream, &buf, 1);
        if (rc >= 0) op->committed = 1;
        if (rc != UV_EAGAIN && rc != UV_ENOSYS) return rc;
    }
    gs_uv_net_request *r = (gs_uv_net_request *)calloc(1, sizeof *r);
    if (!r) return UV_ENOMEM;
    r->pending.cancel = gs_uv_cancel_net;
    r->domain = domain;
    r->job = job;
    r->serial = serial;
    r->op = op;
    r->socket = s;
    r->buffer = buf;
    s->waiter = r;
    switch (op->kind) {
        case GS_NET_CONNECT:
            r->req.connect.data = r;
            rc = uv_tcp_connect(&r->req.connect, &s->tcp, (struct sockaddr *)&addr, gs_uv_connected);
            break;
        case GS_NET_ACCEPT: rc = 0; break;
        case GS_NET_READ: rc = uv_read_start(stream, gs_uv_read_buffer, gs_uv_tcp_read); break;
        case GS_NET_WRITE:
            r->req.write.data = r;
            rc = uv_write(&r->req.write, stream, &r->buffer, 1, gs_uv_written);
            if (rc == 0) op->committed = 1;
            break;
        case GS_NET_SHUTDOWN:
            r->req.shutdown.data = r;
            rc = uv_shutdown(&r->req.shutdown, stream, gs_uv_shutdown_done);
            break;
        default: rc = UV_EINVAL;
    }
    if (rc < 0) { s->waiter = NULL; free(r); }
    else *request = r;
    return rc;
}
static const gs_net_driver gs_uv_network = { gs_uv_net_start, gs_uv_tcp_local, gs_uv_tcp_release };

/* Control resolver results and one refused connection. Successful attempts use
   real TCP sockets. The gated reply models a lookup that cannot be interrupted. */
#include <uv.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void check(int ok, const char *what) {
    if (!ok) { fprintf(stderr, "hostname fixture: %s\n", what); abort(); }
}
typedef struct {
    uv_async_t signal;
    uv_getaddrinfo_t *req;
    uv_getaddrinfo_cb callback;
    int port, missing, fallback;
} resolver_reply;
static resolver_reply *gated;
static uv_sem_t freed;
static unsigned attempts, lookups;

static struct addrinfo *address(const char *ip, int port) {
    struct addrinfo *ai = (struct addrinfo *)calloc(1, sizeof *ai + sizeof(struct sockaddr_in));
    check(ai != NULL, "allocate candidate");
    ai->ai_addr = (struct sockaddr *)(ai + 1);
    ai->ai_addrlen = sizeof(struct sockaddr_in);
    ai->ai_family = AF_INET;
    check(uv_ip4_addr(ip, port, (struct sockaddr_in *)ai->ai_addr) == 0, "make candidate");
    return ai;
}
static void dispose_addresses(struct addrinfo *ai) {
    while (ai) {
        struct addrinfo *next = ai->ai_next;
        free(ai);
        ai = next;
    }
    uv_sem_post(&freed);
}
static void reply_closed(uv_handle_t *h) { free(h->data); }
static void resolve_now(uv_async_t *signal) {
    resolver_reply *r = (resolver_reply *)signal->data;
    struct addrinfo *result = NULL;
    if (!r->missing) {
        result = address("127.0.0.1", r->port);
        if (r->fallback) {
            struct addrinfo *first = address("127.0.0.1", 0);
            first->ai_next = result;
            result = first;
        }
    }
    uv_close((uv_handle_t *)signal, reply_closed);
    r->callback(r->req, r->missing ? UV_EAI_NONAME : 0, result);
}
static int resolve(uv_loop_t *loop, uv_getaddrinfo_t *req, uv_getaddrinfo_cb cb,
                   const char *host, const char *service, const struct addrinfo *hints) {
#ifdef SUNBIT_HOSTNAME_DEADLINE
    if (!lookups) check(!uv_sem_init(&freed, 0), "late release counter");
#endif
    ++lookups;
    check(hints->ai_family == AF_UNSPEC && hints->ai_socktype == SOCK_STREAM, "resolver hints");
    resolver_reply *r = (resolver_reply *)calloc(1, sizeof *r);
    check(r != NULL && uv_async_init(loop, &r->signal, resolve_now) == 0, "schedule reply");
    r->signal.data = r;
    r->req = req;
    r->callback = cb;
    r->port = atoi(service);
    r->missing = strcmp(host, "missing.test") == 0;
    r->fallback = strcmp(host, "fallback.test") == 0;
    if (!strcmp(host, "late.test")) gated = r;
    else uv_async_send(&r->signal);
    return 0;
}
static int already_resolving(uv_req_t *req) { (void)req; return UV_EBUSY; }
static uv_async_t refused;
static uv_connect_t *refused_req;
static uv_connect_cb refused_cb;
static void refuse(uv_async_t *signal) {
    uv_close((uv_handle_t *)signal, NULL);
    refused_cb(refused_req, UV_ECONNREFUSED);
}
static int connect_one(uv_connect_t *req, uv_tcp_t *tcp, const struct sockaddr *addr, uv_connect_cb cb) {
    ++attempts;
    if (((const struct sockaddr_in *)addr)->sin_port == 0) {
        refused_req = req;
        refused_cb = cb;
        check(!uv_async_init(tcp->loop, &refused, refuse), "script refusal");
        return uv_async_send(&refused);
    }
    return uv_tcp_connect(req, tcp, addr, cb);
}
#define uv_getaddrinfo resolve
#define uv_freeaddrinfo dispose_addresses
#define uv_cancel already_resolving
#define uv_tcp_connect connect_one
#include "../../../src/async_io_uv.c"

#ifdef SUNBIT_HOSTNAME_DEADLINE
void sunbit_test_release_lookup(void) {
    check(gated != NULL && attempts == 0 && lookups == 2, "fresh executor before late callback");
    uv_async_send(&gated->signal);
    uv_sem_wait(&freed);
    uv_sem_destroy(&freed);
}
#else
static unsigned seen[40];
static int64_t results[40];
static void finished(uint64_t domain, uint64_t job, uint64_t serial, int64_t result) {
    check(domain == 31 && job < sizeof seen / sizeof seen[0] && serial == job && !seen[job], "single delivery to owner");
    ++seen[job];
    results[job] = result;
}

int main(void) {
    check(!uv_sem_init(&freed, 0), "release counter");
    const gs_io_driver *d = &gs_uv_io;
    void *loop = d->open_loop(finished), *request = NULL;
    gs_net_operation listener = {0}, op = {0}, waiting = {0};
    check(loop != NULL, "open loop");
    listener.kind = GS_NET_LISTEN;
    listener.address.family = 4;
    listener.address.bytes[0] = 127;
    listener.address.bytes[3] = 1;
    listener.backlog = 8;
    check(!d->net->start(loop, 31, 0, 0, &listener, &request), "listen");
    op.kind = GS_NET_CONNECT_HOST;
    check(!d->net->local_address(listener.acquired, &op.address), "port");
    waiting = op;
    waiting.bytes = (unsigned char *)"late.test";
    check(!d->net->start(loop, 31, 1, 1, &waiting, &request) && request, "lookup");
    d->cancel(request);
    check(!seen[1], "cancel outside callback");
    while (!seen[1]) d->poll(loop, -1);
    check(results[1] == UV_ECANCELED && !waiting.acquired, "logical cancellation");

    const char *names[] = { "one.test", "fallback.test", "missing.test" };
    for (unsigned i = 0; i < 3; ++i) {
        op.bytes = (unsigned char *)names[i];
        op.acquired = NULL;
        request = NULL;
        check(!d->net->start(loop, 31, i + 2, i + 2, &op, &request) && request, "next lookup");
        while (!seen[i + 2]) d->poll(loop, -1);
        if (i < 2) {
            check(results[i + 2] == 0 && op.acquired, "connected");
            d->net->close(op.acquired);
            check(!uv_sem_trywait(&freed), "released candidate list");
        } else check(results[4] == UV_EAI_NONAME && !op.acquired, "missing name");
    }
    check(lookups == 4 && attempts == 3, "ordered fallback");
    /* One uncancellable lookup still owns a slot. Fill the other 31 with
       queued missing names, check admission, then prove the slots return. */
    op.bytes = (unsigned char *)"missing.test";
    for (unsigned i = 5; i < 36; ++i) {
        request = NULL;
        check(!d->net->start(loop, 31, i, i, &op, &request) && request, "resolver admission");
    }
    request = NULL;
    check(d->net->start(loop, 31, 36, 36, &op, &request) == UV_EBUSY && !request, "resolver capacity");
    for (unsigned i = 5; i < 36; ++i) {
        while (!seen[i]) d->poll(loop, -1);
        check(results[i] == UV_EAI_NONAME, "release failed lookup");
    }
    check(!d->net->start(loop, 31, 36, 36, &op, &request) && request, "admission recovers");
    while (!seen[36]) d->poll(loop, -1);
    d->net->close(listener.acquired);
    d->close_loop(loop);
    /* A root must return even if the native resolver still owns its reply.
       Its eventual list is released without opening a socket or calling back. */
    uv_async_send(&gated->signal);
    uv_sem_wait(&freed);
    uv_sem_destroy(&freed);
    puts("hostname lookup, ordered TCP fallback, cancellation, late release and fresh requests passed");
    return 0;
}
#endif

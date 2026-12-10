/* One task wait spans system resolution and every TCP attempt. A cancelled
   resolver may finish after its task. Only the private native request survives. */
/* Bound work that can outlive its caller if the system resolver stalls. */
static uv_once_t gs_uv_dns_once = UV_ONCE_INIT;
static uv_sem_t gs_uv_dns_slots;
static int gs_uv_dns_init_error;
static void gs_uv_dns_init(void) { gs_uv_dns_init_error = uv_sem_init(&gs_uv_dns_slots, 32); }

struct gs_uv_host_request {
    gs_uv_pending pending;
    gs_uv_loop *host;
    gs_uv_host_request *next_cancel;
    gs_net_operation *op;
    uint64_t domain, job, serial;
    uv_getaddrinfo_t lookup;
    struct addrinfo *addresses, *next;
    uv_connect_t connect;
    gs_uv_socket *attempt;
    int last_error;
    uint8_t cancelled;
};

static void gs_uv_host_end(gs_uv_host_request *r, int status) {
    if (r->addresses) uv_freeaddrinfo(r->addresses);
    if (r->op) r->host->complete(r->domain, r->job, r->serial, status);
    free(r);
}

static void gs_uv_host_next(gs_uv_host_request *r);

static void gs_uv_host_closed(uv_handle_t *handle) {
    gs_uv_host_request *r = (gs_uv_host_request *)handle->data;
    free(r->attempt);
    r->attempt = NULL;
    if (r->cancelled) gs_uv_host_end(r, UV_ECANCELED);
    else gs_uv_host_next(r);
}

static void gs_uv_host_drop_attempt(gs_uv_host_request *r) {
    if (uv_is_closing((uv_handle_t *)&r->attempt->tcp)) return;
    r->attempt->tcp.data = r;
    uv_close((uv_handle_t *)&r->attempt->tcp, gs_uv_host_closed);
}

static void gs_uv_host_connected(uv_connect_t *req, int status) {
    gs_uv_host_request *r = (gs_uv_host_request *)req->data;
    if (status < 0 || r->cancelled) {
        r->last_error = status;
        gs_uv_host_drop_attempt(r);
    } else {
        r->op->acquired = r->attempt;
        gs_uv_host_end(r, 0);
    }
}

static void gs_uv_host_next(gs_uv_host_request *r) {
    while (r->next) {
        const struct addrinfo *addr = r->next;
        r->next = addr->ai_next;
        if (addr->ai_family != AF_INET && addr->ai_family != AF_INET6) continue;
        void *socket = NULL;
        int rc = gs_uv_tcp_create(r->host, &socket);
        if (rc < 0) { gs_uv_host_end(r, rc); return; }
        r->attempt = (gs_uv_socket *)socket;
        r->connect.data = r;
        rc = uv_tcp_connect(&r->connect, &r->attempt->tcp, addr->ai_addr, gs_uv_host_connected);
        if (rc < 0) {
            r->last_error = rc;
            gs_uv_host_drop_attempt(r);
        }
        return;
    }
    gs_uv_host_end(r, r->last_error);
}

static void gs_uv_host_resolved(uv_getaddrinfo_t *req, int status, struct addrinfo *addresses) {
    gs_uv_host_request *r = (gs_uv_host_request *)req->data;
    uv_sem_post(&gs_uv_dns_slots);
    if (!r->op) --r->host->abandoned_lookups;
    r->addresses = addresses;
    r->next = addresses;
    if (r->cancelled || status < 0) gs_uv_host_end(r, r->cancelled ? UV_ECANCELED : status);
    else gs_uv_host_next(r);
}

static void gs_uv_cancel_host(void *request) {
    gs_uv_host_request *r = (gs_uv_host_request *)request;
    if (r->cancelled) return;
    r->cancelled = 1;
    if (r->attempt) {
        gs_uv_host_drop_attempt(r);
    } else {
        (void)uv_cancel((uv_req_t *)&r->lookup);
        r->next_cancel = r->host->cancelled_hosts;
        r->host->cancelled_hosts = r;
    }
}

/* Run before entering libuv, while queued lookup requests still exist. */
static void gs_uv_host_detach(gs_uv_loop *host) {
    while (host->cancelled_hosts) {
        gs_uv_host_request *r = host->cancelled_hosts;
        host->cancelled_hosts = r->next_cancel;
        r->op = NULL;
        ++host->abandoned_lookups;
        host->complete(r->domain, r->job, r->serial, UV_ECANCELED);
    }
}

static int gs_uv_host_start(gs_uv_loop *host, uint64_t domain, uint64_t job, uint64_t serial,
                            gs_net_operation *op, void **request) {
    uv_once(&gs_uv_dns_once, gs_uv_dns_init);
    if (gs_uv_dns_init_error) return gs_uv_dns_init_error;
    if (uv_sem_trywait(&gs_uv_dns_slots) != 0) return UV_EBUSY;
    gs_uv_host_request *r = (gs_uv_host_request *)calloc(1, sizeof *r);
    if (!r) { uv_sem_post(&gs_uv_dns_slots); return UV_ENOMEM; }
    r->pending.cancel = gs_uv_cancel_host;
    r->host = host;
    r->domain = domain;
    r->job = job;
    r->serial = serial;
    r->op = op;
    r->lookup.data = r;
    r->last_error = UV_EAI_NONAME;
    char service[6];
    snprintf(service, sizeof service, "%u", (unsigned)op->address.port);
    struct addrinfo hints;
    memset(&hints, 0, sizeof hints);
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;
    hints.ai_flags = AI_NUMERICSERV;
    int rc = uv_getaddrinfo(&host->loop, &r->lookup, gs_uv_host_resolved,
                            (const char *)op->bytes, service, &hints);
    if (rc < 0) { uv_sem_post(&gs_uv_dns_slots); free(r); }
    else *request = r;
    return rc;
}

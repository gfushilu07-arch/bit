/* A request's buffer lives outside the movable task slot table. It remains
   available to the driver until acknowledgement, even on cancellation. */
typedef struct gs_io_operation {
#if GS_NEED_THREADS
    gs_thread_watch watch;
#endif
    uint64_t serial;
    void *request;
    int64_t result;
    FILE *opened;
    gs_net_operation net;
    uint64_t net_slot;
    unsigned write_size;
    uint8_t opening, creating, cancelling, unknown_progress;
    unsigned char bytes[4096];
} gs_io_operation;

static void gs_io_complete(uint64_t domain, uint64_t job, uint64_t serial, int64_t result) {
    gs_task_slot *s = gs_task_lookup(job);
    if (gs_tasks.domain != domain || !s || !s->io || s->io->serial != serial || !s->io->request) return;
#if GS_NEED_THREADS
    if (s->io->watch.notify) gs_thread_unobserve(&s->io->watch);
#endif
    s->io->request = NULL;
    s->io->result = result;
    if (s->io->opening && result >= 0) {
        /* Keep the newly opened file with the request across the caller's
           cancellation checkpoint. An unclaimed success is closed on drop. */
        const char *mode = s->io->creating ? "wb" : "rb";
#ifdef _WIN32
        s->io->opened = _fdopen((int)result, mode);
#else
        s->io->opened = fdopen((int)result, mode);
#endif
        s->io->result = s->io->opened ? 0 : -errno;
        if (!s->io->opened) {
#ifdef _WIN32
            _close((int)result);
#else
            close((int)result);
#endif
        }
    }
    --gs_tasks.io_pending;
    if (s->state == GS_TASK_WAITING) gs_task_enqueue(s);
}

static int gs_io_interrupt(gs_task_slot *s) {
    if (!s->io->request) return 0;
    if (!s->io->cancelling) {
        s->io->cancelling = 1;
        gs_tasks.io_driver->cancel(s->io->request);
    }
    return 1;
}

static void gs_io_drain(gs_task_slot *s) {
    if (s->io && gs_io_interrupt(s)) {
        while (s->io->request) gs_tasks.io_driver->poll(gs_tasks.io_loop, -1);
    }
    if (s->io && s->io->net.acquired) {
        gs_tasks.io_driver->net->close(s->io->net.acquired);
        s->io->net.acquired = NULL;
    }
    if (s->io && s->io->opened) {
        fclose(s->io->opened);
        s->io->opened = NULL;
    }
}

static void gs_io_dispose(gs_task_slot *s) {
    gs_io_drain(s);
    if (s->io->net_slot) gs_task_release(gs_task_lookup(s->io->net_slot));
    free(s->io);
    s->io = NULL;
}

static int gs_io_use_driver(const gs_io_driver *driver) {
    if (gs_tasks.io_loop) return gs_tasks.io_driver == driver;
    gs_tasks.io_driver = driver;
    gs_tasks.io_loop = driver->open_loop(gs_io_complete);
    return gs_tasks.io_loop != NULL;
}

static int gs_io_available(gs_task_slot *s) {
    if (!s || s->io) abort();
    if (gs_tasks.io_pending >= gs_tasks.io_limit || gs_tasks.io_serial == UINT64_MAX) {
        gs_task_set_error(s, GS_TASK_CAPACITY);
        return 0;
    }
    return 1;
}

static gs_io_operation *gs_io_reserve(uint64_t driver) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!gs_io_available(s)) return NULL;
    if (!gs_io_use_driver((const gs_io_driver *)(uintptr_t)driver)) {
        gs_task_set_error(s, GS_TASK_CAPACITY);
        return NULL;
    }
    s->io = (gs_io_operation *)calloc(1, sizeof *s->io);
    if (!s->io) { gs_task_set_error(s, GS_TASK_CAPACITY); return NULL; }
    s->io->serial = ++gs_tasks.io_serial;
    return s->io;
}

/* True only for an already published result. Keep the admission check and
   a cancellation checkpoint, but don't open a loop or allocate a request. */
static uint8_t gs_io_observe_worker(uint64_t token, int64_t id, int64_t seen) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
#if GS_NEED_THREADS
    int active = gs_tasks.virtual_clock ? -1 : gs_thread_observe(id, seen, NULL);
    if (active < 0) { gs_task_set_error(s, GS_TASK_CLOSED); return 0; }
    if (!active) return gs_io_available(s);
    const gs_thread_driver *driver = (const gs_thread_driver *)(uintptr_t)token;
    gs_io_operation *r = gs_io_reserve((uint64_t)(uintptr_t)driver->io);
    if (!r) return 0;
    if (driver->start(gs_tasks.io_loop, gs_tasks.domain, s->id, r->serial, &r->request) < 0) {
        gs_task_set_error(s, GS_TASK_CAPACITY);
        return 0;
    }
    ++gs_tasks.io_pending;
    r->watch.request = r->request;
    r->watch.notify = driver->notify;
    if (!gs_thread_observe(id, seen, &r->watch)) {
        /* Completion raced event creation. No observer was linked. */
        r->watch.notify = NULL;
        driver->notify(r->request);
    }
#else
    (void)token;
    (void)id;
    (void)seen;
    gs_task_set_error(s, GS_TASK_CLOSED);
#endif
    return 0;
}

GS_API uint8_t gs_io_thread_begin(uint64_t token, int64_t id) {
    return gs_io_observe_worker(token, id, -1);
}

GS_API uint8_t gs_io_progress_begin(uint64_t token, int64_t id, int64_t seen) {
    if (seen < 0) {
        gs_task_set_error(gs_task_lookup(gs_tasks.current), GS_TASK_CLOSED);
        return 0;
    }
    return gs_io_observe_worker(token, id, seen);
}

/* A progress edge is sticky until observed. It carries no payload. A worker
   must enqueue its result before publishing and a consumer must drain after
   reading the new cursor, including when the worker has already exited. */
GS_API uint8_t gs_io_notify_progress(void) {
    uint8_t published = 0;
#if GS_NEED_THREADS
    gs_mutex_lock(&gs_threads_mutex);
    for (gs_thread *t = gs_threads; t; t = t->next) {
        if (t->id != gs_current_thread_id) continue;
        if (t->generation != INT64_MAX) {
            ++t->generation;
            gs_thread_wake(&t->updates);
            published = 1;
        }
        break;
    }
    gs_mutex_unlock(&gs_threads_mutex);
#endif
    return published;
}

GS_API int64_t gs_io_progress_value(int64_t id) {
    int64_t value = 0;
#if GS_NEED_THREADS
    gs_mutex_lock(&gs_threads_mutex);
    for (gs_thread *t = gs_threads; t; t = t->next) {
        if (t->id == id) { value = t->generation; break; }
    }
    gs_mutex_unlock(&gs_threads_mutex);
#else
    (void)id;
#endif
    return value;
}

GS_API int64_t gs_io_stop_enable(uint64_t token) {
    const gs_stop_driver *driver = (const gs_stop_driver *)(uintptr_t)token;
    if (!gs_tasks.current || gs_tasks.virtual_clock) return -EINVAL;
    if (!gs_io_use_driver(driver->io)) return -EBUSY;
    return driver->enable(gs_tasks.io_loop);
}

GS_API void gs_io_stop_begin(uint64_t token) {
    const gs_stop_driver *driver = (const gs_stop_driver *)(uintptr_t)token;
    gs_io_operation *r = gs_io_reserve((uint64_t)(uintptr_t)driver->io);
    if (!r) return;
    r->result = driver->wait(gs_tasks.io_loop, gs_tasks.domain, gs_tasks.current, r->serial, &r->request);
    if (r->request) ++gs_tasks.io_pending;
}

GS_API int64_t gs_io_wait_result(void) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || !s->io || s->io->request) abort();
    int64_t result = s->io->result;
    gs_io_dispose(s);
    return result;
}

static void gs_io_start_open(uint64_t driver, sl_u8 path, int64_t size, uint8_t creating) {
    gs_io_operation *r = gs_io_reserve(driver);
    if (!r) return;
    r->opening = 1;
    r->creating = creating;
    if (size < 0 || size >= GS_OS_PATH_MAX || size > path.len) { r->result = -EINVAL; return; }
    path.len = size;
    gs_os_char native[GS_OS_PATH_MAX];
    if (gs_os_native(path, native) < 0) { r->result = -EINVAL; return; }
    memcpy(r->bytes, path.data, (size_t)size);
    r->bytes[size] = 0;
    const gs_io_driver *io = gs_tasks.io_driver;
    r->result = (creating ? io->create_new : io->open_reader)(gs_tasks.io_loop, gs_tasks.domain, gs_tasks.current,
                                                             r->serial, (const char *)r->bytes, &r->request);
    if (r->request) ++gs_tasks.io_pending;
}

GS_API void gs_io_open_begin(uint64_t driver, sl_u8 path, int64_t size) {
    gs_io_start_open(driver, path, size, 0);
}
GS_API void gs_io_create_begin(uint64_t driver, sl_u8 path, int64_t size) {
    gs_io_start_open(driver, path, size, 1);
}

static int gs_io_file_descriptor(uint64_t token) {
    FILE *file = (FILE *)(uintptr_t)token;
#ifdef _WIN32
    return _fileno(file);
#else
    return fileno(file);
#endif
}

GS_API void gs_io_read_begin(uint64_t driver, uint64_t token, int64_t offset, int64_t size) {
    if (!token) abort();
    gs_io_operation *r = gs_io_reserve(driver);
    if (!r) return;
    if (offset < 0 || size <= 0 || size > (int64_t)sizeof r->bytes) { r->result = -EINVAL; return; }
    int fd = gs_io_file_descriptor(token);
    if (fd < 0) { r->result = -errno; return; }
    r->result = gs_tasks.io_driver->read_at(gs_tasks.io_loop, gs_tasks.domain, gs_tasks.current, r->serial,
                                            fd, offset, r->bytes, (unsigned)size, &r->request);
    if (r->request) ++gs_tasks.io_pending;
}

GS_API void gs_io_write_begin(uint64_t driver, uint64_t token, int64_t offset, sl_u8 bytes, int64_t size) {
    if (!token) abort();
    gs_io_operation *r = gs_io_reserve(driver);
    if (!r) return;
    if (size <= 0 || size > (int64_t)sizeof r->bytes || size > bytes.len ||
        offset < 0 || offset > INT64_MAX - size) { r->result = -EINVAL; return; }
    int fd = gs_io_file_descriptor(token);
    if (fd < 0) { r->result = -errno; return; }
    r->write_size = (unsigned)size;
    memcpy(r->bytes, bytes.data, (size_t)size);
    r->result = gs_tasks.io_driver->write_at(gs_tasks.io_loop, gs_tasks.domain, gs_tasks.current, r->serial,
                                             fd, offset, r->bytes, r->write_size, &r->unknown_progress, &r->request);
    if (r->request) ++gs_tasks.io_pending;
    if (r->request || r->result > 0) gs_task_lookup(gs_tasks.current)->write_committed = 1;
}

GS_API int64_t gs_io_write_take(uint8_t *unknown) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || !s->io || s->io->request) abort();
    gs_io_operation *r = s->io;
    int64_t n = r->result;
    *unknown = r->unknown_progress;
    if (n > r->write_size) { n = -EIO; *unknown = 1; }
    if (n == 0) n = -EIO;
    gs_io_dispose(s);
    return n;
}

GS_API void gs_io_park(uint64_t job) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || s->id != job || (!s->io && !s->failed)) abort();
    if (!s->io || !s->io->request) { gs_task_requeue(); return; }
    s->state = GS_TASK_WAITING;
    gs_tasks.current = 0;
    if (s->failed || s->cancelled) gs_io_interrupt(s);
}

GS_API int64_t gs_io_open_error(void) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || !s->io || !s->io->opening || s->io->request) abort();
    return -s->io->result;
}

GS_API uint64_t gs_io_open_take(void) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || !s->io || !s->io->opening || s->io->request) abort();
    uint64_t token = (uint64_t)(uintptr_t)s->io->opened;
    s->io->opened = NULL;
    gs_io_dispose(s);
    return token;
}

GS_API int64_t gs_io_read_take(void *bytes) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || !s->io || s->io->opening || s->io->request) abort();
    int64_t n = s->io->result;
    /* A short final frame can request much less than the host buffer.
       Reject an inconsistent completion before exposing any of its bytes. */
    if (s->io->net.kind == GS_NET_READ && n > s->io->net.size) n = -EIO;
    if (n > (int64_t)sizeof s->io->bytes) abort();
    if (n > 0) memcpy(bytes, s->io->bytes, (size_t)n);
    gs_io_dispose(s);
    return n;
}

GS_API void gs_task_set_io_limit(uint32_t limit) { gs_tasks.io_limit = limit; }

/* The language holds versioned tickets, never uv handles. Reserve the
   destination slot before submitting an operation which creates a socket. */
static gs_io_operation *gs_net_prepare(uint64_t driver, uint8_t kind, uint64_t domain, uint64_t target) {
    gs_io_operation *r = gs_io_reserve(driver);
    if (!r) return NULL;
    r->net.kind = kind;
    int connecting = kind == GS_NET_CONNECT || kind == GS_NET_CONNECT_HOST;
    if (!connecting && kind != GS_NET_LISTEN) {
        gs_task_slot *s = gs_task_lookup(target);
        if (domain != gs_tasks.domain || !s || !s->socket ||
            s->kind != (kind == GS_NET_ACCEPT ? GS_TASK_LISTENER : GS_TASK_SOCKET)) {
            r->result = -EBADF;
            return NULL;
        }
        r->net.socket = s->socket;
    }
    if (kind == GS_NET_LISTEN || connecting || kind == GS_NET_ACCEPT) {
        gs_task_slot *s = gs_task_allocate(kind == GS_NET_LISTEN ? GS_TASK_LISTENER : GS_TASK_SOCKET);
        if (!s) { gs_task_set_error(gs_task_lookup(gs_tasks.current), GS_TASK_CAPACITY); return NULL; }
        r->net_slot = s->id;
    }
    return r;
}

static void gs_net_submit(gs_io_operation *r) {
    r->result = gs_tasks.io_driver->net->start(gs_tasks.io_loop, gs_tasks.domain, gs_tasks.current,
                                               r->serial, &r->net, &r->request);
    if (r->request) ++gs_tasks.io_pending;
    if (r->net.committed) gs_task_lookup(gs_tasks.current)->write_committed = 1;
}

GS_API void gs_net_start_address(uint64_t driver, uint8_t kind, uint8_t family, sl_u8 address,
                                  uint16_t port, uint32_t scope, int64_t backlog) {
    if (kind != GS_NET_LISTEN && kind != GS_NET_CONNECT) abort();
    gs_io_operation *r = gs_net_prepare(driver, kind, 0, 0);
    if (!r) return;
    if (address.len != 16 || (kind == GS_NET_LISTEN && (backlog <= 0 || backlog > INT32_MAX))) {
        r->result = -EINVAL; return;
    }
    r->net.address.family = family;
    r->net.address.port = port;
    r->net.address.scope = scope;
    memcpy(r->net.address.bytes, address.data, 16);
    r->net.backlog = (int)backlog;
    gs_net_submit(r);
}

GS_API void gs_net_start_host(uint64_t driver, sl_u8 name, int64_t len, uint16_t port) {
    gs_io_operation *r = gs_net_prepare(driver, GS_NET_CONNECT_HOST, 0, 0);
    if (!r) return;
    if (len <= 0 || len > 254 || len > name.len || memchr(name.data, 0, (size_t)len)) {
        r->result = -EINVAL; return;
    }
    memcpy(r->bytes, name.data, (size_t)len);
    r->bytes[len] = 0;
    r->net.bytes = r->bytes;
    r->net.address.port = port;
    gs_net_submit(r);
}

GS_API void gs_net_start_socket(uint64_t driver, uint8_t kind, uint64_t domain, uint64_t target,
                                sl_u8 bytes, int64_t count) {
    if (kind != GS_NET_ACCEPT && kind != GS_NET_READ && kind != GS_NET_WRITE && kind != GS_NET_SHUTDOWN) abort();
    gs_io_operation *r = gs_net_prepare(driver, kind, domain, target);
    if (!r) return;
    if (kind == GS_NET_WRITE && count == 0) return;
    if (kind == GS_NET_READ || kind == GS_NET_WRITE) {
        if (count <= 0 || count > (int64_t)sizeof r->bytes || (kind == GS_NET_WRITE && count > bytes.len)) {
            r->result = -EINVAL; return;
        }
        r->net.size = (unsigned)count;
        r->net.bytes = r->bytes;
        if (kind == GS_NET_READ) r->net.defer_read = gs_tasks.virtual_clock;
        if (kind == GS_NET_WRITE) memcpy(r->bytes, bytes.data, (size_t)count);
    }
    gs_net_submit(r);
}

GS_API int64_t gs_net_status(void) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || !s->io || s->io->request) abort();
    return s->io->result;
}

GS_API uint64_t gs_net_take(void) {
    gs_task_slot *job = gs_task_lookup(gs_tasks.current);
    if (!job || !job->io || job->io->request) abort();
    gs_io_operation *r = job->io;
    uint64_t id = 0;
    if (r->result >= 0) {
        gs_task_slot *s = gs_task_lookup(r->net_slot);
        if (!s || !r->net.acquired) abort();
        id = r->net_slot;
        s->socket = r->net.acquired;
        r->net_slot = 0;
        r->net.acquired = NULL;
    }
    gs_io_dispose(job);
    return id;
}

GS_API int64_t gs_net_finish(uint8_t *unknown) {
    gs_task_slot *job = gs_task_lookup(gs_tasks.current);
    if (!job || !job->io || job->io->request) abort();
    int64_t result = job->io->result;
    *unknown = job->io->net.unknown_progress;
    if (job->io->net.kind == GS_NET_WRITE && result >= 0 &&
        (*unknown || result > job->io->net.size)) {
        result = -EIO;
        *unknown = 1;
    }
    gs_io_dispose(job);
    return result;
}

GS_API void gs_net_write_delivered(void) { gs_io_write_delivered(); }

GS_API void gs_io_write_delivered(void) {
    gs_task_lookup(gs_tasks.current)->write_committed = 0;
}

GS_API int64_t gs_net_local(uint64_t domain, uint64_t target, uint8_t *family, void *address,
                            void *port, void *scope) {
    gs_task_slot *s = gs_task_lookup(target);
    if (!s || !s->socket || gs_tasks.domain != domain) return -EBADF;
    gs_net_address a;
    int rc = gs_tasks.io_driver->net->local_address(s->socket, &a);
    if (!rc) {
        /* Sunbit may pass the fields of a packed Address directly. */
        *family = a.family;
        memcpy(port, &a.port, sizeof a.port);
        memcpy(scope, &a.scope, sizeof a.scope);
        memcpy(address, a.bytes, sizeof a.bytes);
    }
    return rc;
}

GS_API void gs_net_close(uint64_t domain, uint64_t target) {
    gs_task_slot *s = gs_task_lookup(target);
    if (s && gs_tasks.domain == domain && s->socket) gs_task_release(s);
}

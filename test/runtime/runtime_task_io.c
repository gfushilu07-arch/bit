/* Drive completion, cancellation acknowledgement and stale notifications
   separately. An operating system cannot reliably force these orders. */
#define GS_SEPARATE_RUNTIME 1
#define GS_RUNTIME_OBJECT 1
#define GS_NEED_THREADS 1
#include "../../src/runtime/runtime.h"
#include "../../src/runtime/runtime_impl.h"
#include "../../src/runtime/runtime_threads.h"
#include "../../src/runtime/runtime_ext.h"
#include "../../src/runtime/runtime_os.h"
#include "../../src/runtime/runtime_io_abi.h"
#include "../../src/runtime/runtime_tasks.h"
#include "../../src/runtime/runtime_task_calls.h"
#include "../../src/runtime/runtime_channels.h"
/* Count only adoption and disposal by the executor itself. The handoff
   path also closes its reader, separately, under the caller's ownership. */
static int adopted, abandoned;
static FILE *adopt_fd(int fd, const char *mode) {
#ifdef _WIN32
    FILE *f = _fdopen(fd, mode);
#else
    FILE *f = fdopen(fd, mode);
#endif
    if (f) ++adopted;
    return f;
}
static int discard_open(FILE *f) { ++abandoned; return fclose(f); }
#ifdef _WIN32
#define _fdopen adopt_fd
#else
#define fdopen adopt_fd
#endif
#define fclose discard_open
#include "../../src/runtime/runtime_task_io.h"
#undef fclose
#ifdef _WIN32
#undef _fdopen
#else
#undef fdopen
#endif

static void check(int yes, const char *msg) {
    if (!yes) { fprintf(stderr, "host I/O: %s\n", msg); exit(2); }
}
typedef struct { uint64_t domain, job, serial; } ticket;
static ticket current, previous;
static gs_io_completion notify;
static unsigned char *buffer;
static const char *path;
static int pending, cancels, closes, completes, drops, probes;
static int64_t timeout_seen;
static FILE *file;

static int deny_open, open_attempts;
static void *open_host(gs_io_completion callback) {
    ++open_attempts;
    if (deny_open) return NULL;
    notify = callback;
    return &current;
}
static void close_host(void *host) { check(host == &current && !pending, "drain before close"); ++closes; }
static int submit(void *host, uint64_t domain, uint64_t job, uint64_t serial, int fd,
                  int64_t offset, unsigned char *out, unsigned size, void **req) {
    check(host == &current && fd >= 0 && !pending && size == 1 && offset == 0, "submit");
    previous = current;
    current.domain = domain;
    current.job = job;
    current.serial = serial;
    buffer = out;
    pending = 1;
    *req = &current;
    return 0;
}
static int submit_open(void *host, uint64_t domain, uint64_t job, uint64_t serial,
                       const char *name, void **req) {
    check(host == &current && !pending, "open request");
    previous = current;
    current.domain = domain;
    current.job = job;
    current.serial = serial;
    pending = 1;
    path = name;
    *req = &current;
    return 0;
}
static void finish(void) {
    check(pending, "one completion");
    pending = 0;
    int64_t result = 1;
    if (path) {
        check(strcmp(path, "abc") == 0, "owned path snapshot");
        path = NULL;
#ifdef _WIN32
        result = _dup(_fileno(file));
#else
        result = dup(fileno(file));
#endif
        check(result >= 0, "return open descriptor");
    } else *buffer = 42;
    ++completes;
    notify(current.domain, current.job, current.serial, result);
}
static void poll_host(void *host, int64_t timeout) {
    check(host == &current, "owner loop");
    timeout_seen = timeout;
    if (timeout != 0) finish();
    else ++probes;
}
static void cancel(void *request) {
    check(request == &current && pending, "cancel an outstanding operation");
    ++cancels;
}
static int local_address(void *socket, gs_net_address *address) {
    check(socket == &current, "query live socket");
    memset(address, 0, sizeof *address);
    address->family = 6;
    address->bytes[15] = 1;
    address->port = 43123;
    address->scope = 0x12345678;
    return 0;
}
static void close_socket(void *socket) { check(socket == &current, "close live socket"); }
static const gs_net_driver network = { NULL, local_address, close_socket };
static const gs_io_driver driver = { open_host, close_host, poll_host, submit, cancel, submit_open, &network, submit_open, NULL };
static void start(void) { gs_io_read_begin((uint64_t)(uintptr_t)&driver, (uint64_t)(uintptr_t)file, 0, 1); }

static void child(uint64_t job, int64_t mode, int64_t sp, const gs_loc *at) {
    (void)sp; (void)at;
    if (mode == 2) {
        check(!pending && completes == 4 && cancels == 1, "child cleanup after acknowledgement");
        check(!fclose(file), "close borrowed file");
        file = NULL;
        ++drops;
        gs_task_finish(2, 0);
    } else {
        start();
        gs_io_park(job);
    }
}

/* No real workers in this test. End a worker at the exact point between
   the runtime's first lookup and its attempt to link the observer. */
static int end_during_start, publish_during_start, signals;
static int start_watch(void *host, uint64_t domain, uint64_t job, uint64_t serial, void **req) {
    static unsigned char unused;
    if (publish_during_start) ++gs_threads->generation;
    if (end_during_start) gs_threads = NULL;
    return submit(host, domain, job, serial, 1, 0, &unused, 1, req);
}
static void signal_watch(void *req) {
    check(req == &current && pending, "signal a live event");
    ++signals;
}
static const gs_thread_driver events = { &driver, start_watch, signal_watch };

static void abort_observer(void (*entry)(uint8_t *), uint8_t *args) {
    (void)entry; (void)args;
    check(gs_task_enter(0), "contained observer");
    uint64_t root = gs_task_next();
    gs_io_thread_begin((uint64_t)(uintptr_t)&events, gs_threads->id);
    gs_io_park(root);
    check(gs_threads->observers && pending, "registered before abort");
    gs_fail("observer", 8, NULL, 0);
}
static void thread_observers(void) {
    uint64_t token = (uint64_t)(uintptr_t)&events;
    gs_thread worker = {0};
    worker.id = gs_numthreads++;
    gs_threads = &worker;
    gs_thread_watch first = {0}, middle = {0}, last = {0};
    check(gs_thread_observe(worker.id, -1, &first) && gs_thread_observe(worker.id, -1, &middle) &&
          gs_thread_observe(worker.id, -1, &last), "three concurrent observers");
    gs_thread_unobserve(&middle);
    check(worker.observers == &last && last.next == &first && !middle.link, "remove middle observer");
    gs_thread_unobserve(&last);
    gs_thread_unobserve(&middle);
    gs_thread_unobserve(&first);
    check(!worker.observers && !first.link && !last.link, "observers detach independently");
    int before = cancels;
    check(gs_task_enter(0), "observe active thread");
    uint64_t root = gs_task_next();
    gs_io_thread_begin(token, worker.id);
    gs_io_park(root);
    check(worker.observers && pending && !signals, "linked before parking");
    gs_task_leave();
    check(!worker.observers && !pending && cancels == before + 1, "detach on root shutdown");

    gs_thread observer = {0};
    gs_contained failure = {0};
    observer.run = abort_observer;
    int closed = closes;
    check(gs_run_contained(&observer, &failure) && failure.len == 8, "contained abort");
    free(failure.msg);
    check(!worker.observers && !pending && !gs_tasks.root && closes == closed + 1,
          "contained abort must detach and close before worker exit");

    publish_during_start = 1;
    check(gs_task_enter(0), "observe racing publication");
    root = gs_task_next();
    check(!gs_io_progress_begin(token, worker.id, 0), "event created before progress");
    gs_io_park(root);
    check(gs_threads && !worker.updates && signals == 1, "racing progress signals once");
    finish();
    check(gs_task_next() == root && gs_io_wait_result() == 1 &&
          gs_io_progress_value(worker.id) == 1, "read cursor after racing publication");
    check(gs_io_progress_begin(token, worker.id, 0) && !pending && !worker.updates,
          "previous generation immediately observable");
    publish_during_start = 0;
    check(!gs_io_progress_begin(token, worker.id, 1) && worker.updates, "next progress pending");
    gs_io_park(root);
    gs_task_leave();
    check(!worker.updates && !pending && !worker.observers, "detach progress on shutdown");
    signals = 0;

    end_during_start = 1;
    check(gs_task_enter(0), "observe racing exit");
    root = gs_task_next();
    gs_io_thread_begin(token, worker.id);
    gs_io_park(root);
    check(!gs_threads && !worker.observers && signals == 1, "exit during registration signals once");
    notify(previous.domain, previous.job, previous.serial, 0);
    check(!gs_tasks.head && gs_tasks.io_pending == 1, "old observation cannot resume the new root");
    finish();
    check(gs_task_next() == root && gs_io_wait_result() == 1, "consume observation");
    check(gs_io_thread_begin(token, worker.id) && !pending && signals == 1 && !gs_task_lookup(root)->io,
          "already completed worker needs no event");
    gs_task_leave();

    /* A completed worker must also be observable on a new executor whose
       host cannot create another event loop. */
    deny_open = 1;
    int opened = open_attempts;
    check(gs_task_enter(0), "observe after worker exit");
    root = gs_task_next();
    check(gs_io_thread_begin(token, worker.id) && !gs_task_lookup(root)->failed &&
          !gs_task_lookup(root)->io && open_attempts == opened,
          "completed worker should not depend on a new host loop");
    gs_threads = &worker;
    check(!gs_io_thread_begin(token, worker.id) && gs_task_lookup(root)->failed &&
          gs_task_lookup(root)->error == GS_TASK_CAPACITY && open_attempts == opened + 1 &&
          !worker.observers && !gs_tasks.io_pending, "live worker needs a functioning host loop");
    gs_threads = NULL;
    gs_task_leave();
    deny_open = 0;
}

int main(void) {
    unsigned char out[4096];
    file = tmpfile();
    check(file && gs_task_enter(1), "first root");
    uint64_t root = gs_task_next(), group = gs_task_group_open();
    start();
    finish(); /* Notification arrives before the caller parks. */
    gs_io_park(root);
    check(gs_task_next() == root && !gs_tasks.head && gs_io_read_take(out) == 1 && out[0] == 42, "early delivery");
    start();
    gs_io_park(root);
    notify(previous.domain, previous.job, previous.serial, 9);
    check(!gs_tasks.head && gs_tasks.io_pending == 1, "previous wait cannot wake new wait");
    finish();
    notify(current.domain, current.job, current.serial, 17);
    check(gs_task_next() == root && !gs_tasks.head && gs_io_read_take(out) == 1, "one delivery");
    gs_task_set_deadline(group, gs_task_after_ms(10000));
    start();
    gs_io_park(root);
    check(gs_task_next() == root && timeout_seen > 0 && timeout_seen <= 10000, "bounded host poll");
    check(gs_io_read_take(out) == 1, "completion before deadline");
    uint64_t worker = gs_task_spawn(group, NULL);
    gs_task_bind_callback(worker, child);
    gs_task_requeue();
    check(gs_task_next() == worker, "child scheduled");
    gs_task_drive_current(0, NULL);
    check(pending && gs_task_next() == root, "parent resumes independently");
    /* A ready parent must neither starve its child's I/O nor poll every tick. */
    int initial = probes, last = probes, skipped = 0;
    for (int i = 0; i < 16; ++i) {
        gs_task_requeue();
        check(gs_task_next() == root && pending, "keep running with a pending read");
        skipped = probes == last ? skipped + 1 : 0;
        check(skipped < 4, "bounded delay before polling");
        last = probes;
    }
    check(probes - initial < 16, "share host polls across ready tasks");
    gs_task_set_io_limit(1);
    for (int i = 0; i < 2; ++i) {
        gs_task_requeue();
        ++last;
        check(gs_task_next() == root && probes == last, "poll before running at capacity");
    }
    gs_task_set_io_limit(64);
    gs_task_use_virtual_clock();
    for (int i = 0; i < 2; ++i) {
        gs_task_requeue();
        ++last;
        check(gs_task_next() == root && probes == last, "virtual clock keeps per-turn polling");
    }
    gs_task_drain_close(group, 0, NULL);
    check(drops == 1 && !gs_tasks.io_pending, "group left after child cleanup");
    gs_task_leave();
    check(closes == 1, "host closed");
    check(gs_task_enter(0), "next root");
    root = gs_task_next();
    file = tmpfile();
    check(file != NULL, "new file");
    start();
    gs_io_park(root);
    notify(previous.domain, previous.job, previous.serial, 21);
    check(!gs_tasks.head && gs_tasks.io_pending == 1, "retired root");
    gs_task_leave();
    check(cancels == 2 && closes == 2 && completes == 5, "shutdown acknowledgement");
    for (int mode = 0; mode < 6; ++mode) {
        check(gs_task_enter(0), "open root");
        root = gs_task_next();
        unsigned char name[] = "abc";
        sl_u8 view = { name, 3 };
        /* The second three schedules exercise unclaimed exclusive creates. */
        if (mode >= 3) gs_io_create_begin((uint64_t)(uintptr_t)&driver, view, 3);
        else gs_io_open_begin((uint64_t)(uintptr_t)&driver, view, 3);
        name[0] = 'x';
        gs_io_park(root);
        if (mode % 3 == 1) gs_task_cancel_job(gs_task_lookup(root), GS_CANCEL_REQUESTED);
        finish();
        if (mode % 3 == 2) gs_task_cancel_job(gs_task_lookup(root), GS_CANCEL_REQUESTED);
        check(gs_task_next() == root && !gs_tasks.io_pending, "wake with open result");
        if (mode % 3 == 0) {
            check(gs_io_open_error() == 0, "open succeeded");
            FILE *owned = (FILE *)(uintptr_t)gs_io_open_take();
            check(owned && !fclose(owned), "caller owns successful open");
        } else {
            check(gs_task_cancelled() && abandoned == mode - mode / 3, "unclaimed open closed before cleanup");
        }
        gs_task_leave();
    }
    check(adopted == 6 && abandoned == 4, "every successful open has one owner");
    check(gs_task_enter(0), "root for address query");
    gs_tasks.io_driver = &driver;
    gs_tasks.io_loop = open_host(gs_io_complete);
    gs_task_slot *listener = gs_task_allocate(GS_TASK_LISTENER);
    check(listener != NULL, "listener slot");
    uint64_t ticket_id = listener->id;
    listener->socket = &current;
    uint32_t storage[6] = {0};
    uint8_t *packed = (uint8_t *)storage;
    check(gs_net_local(gs_tasks.domain, ticket_id, packed, packed + 1, packed + 17, packed + 19) == 0,
          "copy to packed address");
    uint16_t port;
    uint32_t scope;
    memcpy(&port, packed + 17, sizeof port);
    memcpy(&scope, packed + 19, sizeof scope);
    check(packed[0] == 6 && packed[16] == 1 && port == 43123 && scope == 0x12345678, "address fields");
    gs_net_close(gs_tasks.domain, ticket_id);
    check(gs_net_local(gs_tasks.domain, ticket_id, packed, packed + 1, packed + 17, packed + 19) < 0,
          "retired socket ticket");
    gs_task_leave();
    fclose(file);
    thread_observers();
    puts("host request lifetime verified");
    return 0;
}

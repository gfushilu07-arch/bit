/* One registration. The dispatcher keeps a ticket for queued work, acquires
   the C context at entry and drops it on return. No Sunbit address is saved. */
#include <stdint.h>
#include <stdlib.h>

#ifdef _WIN32
#include <windows.h>
#define API __declspec(dllexport)
static SRWLOCK lock = SRWLOCK_INIT;
static CONDITION_VARIABLE changed = CONDITION_VARIABLE_INIT;
static DWORD owner;
#define enter() AcquireSRWLockExclusive(&lock)
#define leave() ReleaseSRWLockExclusive(&lock)
#define wait_change() SleepConditionVariableSRW(&changed, &lock, INFINITE, 0)
#define notify() WakeAllConditionVariable(&changed)
#define self() GetCurrentThreadId()
#define on_owner() (owner == self())
#else
#include <pthread.h>
#define API __attribute__((visibility("default")))
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static pthread_t owner;
#define enter() pthread_mutex_lock(&lock)
#define leave() pthread_mutex_unlock(&lock)
#define wait_change() pthread_cond_wait(&changed, &lock)
#define notify() pthread_cond_broadcast(&changed)
#define self() pthread_self()
#define on_owner() pthread_equal(owner, self())
#endif

enum { STALE = -1, BUSY = -2, WRONG_THREAD = -3, CANCELLED = 0, OK = 1 };
typedef struct subscription {
    uint64_t ticket, epoch;
    uint8_t value;
    int running, paused;
    int32_t (*callback)(struct subscription *, const uint8_t *, int32_t);
} subscription;

static subscription *slot;
static uint64_t sequence;
static int32_t acquired, released, calls, reentries;

static int matches(uint64_t ticket) {
    return slot && slot->ticket == ticket;
}

static void destroy(subscription *s) {
    free(s);
    ++released;
}

API int32_t cb_cancel(uint64_t ticket) {
    enter();
    int rc = STALE;
    if (matches(ticket) && slot->callback) {
        if (!on_owner()) rc = WRONG_THREAD;
        else {
            slot->callback = NULL;
            rc = OK;
        }
    }
    leave();
    return rc;
}

/* Called on a worker, including a nested attempt from the callback itself. */
API int32_t cb_emit(uint64_t ticket, uint8_t byte, int32_t pause) {
    enter();
    int rc = STALE;
    if (matches(ticket) && slot->callback) {
        if (slot->running) rc = BUSY;
        else if (on_owner()) rc = WRONG_THREAD;
        else {
            subscription *s = slot;
            s->running = 1;
            int32_t (*invoke)(subscription *, const uint8_t *, int32_t) = s->callback;
            leave();
            rc = invoke(s, &byte, pause);
            enter();
            s->running = 0;
            notify();
        }
    }
    leave();
    return rc;
}

static int32_t receive(subscription *s, const uint8_t *borrowed, int32_t pause) {
    /* The owner might have cancelled between admission and invocation. */
    int nested = cb_emit(s->ticket, 0, 0);
    int cancel = cb_cancel(s->ticket);
    if ((nested != BUSY && nested != STALE) || (cancel != WRONG_THREAD && cancel != STALE)) abort();
    enter();
    ++calls;
    if (nested == BUSY && cancel == WRONG_THREAD) ++reentries;
    /* An earlier cancel/drain must not leave us waiting for a second drain. */
    if (pause && s->callback) {
        s->paused = 1;
        notify();
        while (s->paused) wait_change();
    }
    int rc = CANCELLED;
    if (s->callback && s->epoch != UINT64_MAX) {
        s->value = *borrowed;
        ++s->epoch;
        rc = OK;
    }
    leave();
    return rc;
}

API uint64_t cb_open(int32_t fail) {
    enter();
    uint64_t ticket = 0;
    if (!slot && sequence != UINT64_MAX) {
        subscription *s = calloc(1, sizeof *s);
        if (!s) abort();
        ++acquired;
        if (fail) destroy(s);  /* Registration failed after acquiring the context. */
        else {
            owner = self();
            slot = s;
            s->ticket = ticket = ++sequence;
            s->callback = receive;
        }
    }
    leave();
    return ticket;
}

API int32_t cb_read(uint64_t ticket, uint64_t epoch, uint8_t *out) {
    enter();
    int rc = STALE;
    if (matches(ticket) && slot->callback && epoch && slot->epoch == epoch && on_owner()) {
        *out = slot->value;
        rc = OK;
    }
    leave();
    return rc;
}

/* Test barrier. The owner can deterministically revoke a live callback,
   attempt an early release and send a late event before allowing it to exit. */
API int32_t cb_wait(uint64_t ticket) {
    enter();
    int rc = STALE;
    if (matches(ticket) && slot->callback && on_owner()) {
        while (!slot->paused) wait_change();
        rc = OK;
    }
    leave();
    return rc;
}

API int32_t cb_drain(uint64_t ticket) {
    enter();
    int rc = STALE;
    if (matches(ticket) && !slot->callback && on_owner()) {
        slot->paused = 0;
        notify();
        while (slot->running) wait_change();
        rc = OK;
    }
    leave();
    return rc;
}

API int32_t cb_release(uint64_t ticket) {
    enter();
    int rc = STALE;
    if (matches(ticket) && on_owner()) {
        if (slot->callback || slot->running) rc = BUSY;
        else {
            destroy(slot);
            slot = NULL;
            rc = OK;
        }
    }
    leave();
    return rc;
}

/* Only the owner acquires/releases. Read callback counts after joining. */
API int32_t cb_acquired(void) { return acquired; }
API int32_t cb_released(void) { return released; }
API int32_t cb_calls(void) { return calls; }
API int32_t cb_reentries(void) { return reentries; }

/* Single-threaded structured task executor. A public ticket names a slot and
   its incarnation. The ready list uses indices so growing the table cannot
   invalidate a link. Code that drives a frame can allocate more slots. */
enum gs_task_kind { GS_TASK_FREE, GS_TASK_JOB, GS_TASK_GROUP, GS_TASK_CHANNEL, GS_TASK_SENDER, GS_TASK_RECEIVER,
                    GS_TASK_LISTENER, GS_TASK_SOCKET };
enum gs_task_state { GS_TASK_READY, GS_TASK_RUNNING, GS_TASK_WAITING, GS_TASK_IDLE, GS_TASK_ENDED };
enum gs_task_cancel_reason { GS_CANCEL_REQUESTED = 1, GS_CANCEL_DEADLINE = 2 };
/* Error codes exposed by stdlib/task.goose. */
enum gs_task_error_code { GS_TASK_CLOSED = -1, GS_TASK_CAPACITY = -2, GS_TASK_STALLED = -3 };

enum gs_ready_kind { GS_READY_TIMER = 1, GS_READY_FINISHED = 2, GS_READY_READABLE = 3, GS_READY_GROUP_BELOW = 4 };

typedef struct {
    uint64_t ticket;
    int64_t at;
    uint8_t kind;
} gs_task_choice;

typedef struct {
    gs_task_choice *choices;
    uint32_t count, cursor, winner;
    uint8_t readable;
} gs_task_selection;

typedef struct {
    uint64_t endpoint, channel;
    uint32_t prev, next;
    void *payload;
    void (*drop)(const void *);
    size_t bytes;
    uint8_t sending, linked, result;
} gs_channel_request;

/* Only reporting roots keep task creation order. A failed record survives
   release of its frame and slot, up to the caller's copy of the report. */
typedef struct gs_task_trace {
    struct gs_task_trace *prev, *next;
    const gs_loc *created, *suspended, *site;
    uint64_t sequence;
    int64_t code;
    uint8_t recorded;
} gs_task_trace;

typedef struct {
    gs_task_selection selection;
    gs_channel_request transfer;
    gs_task_trace *trace;
    struct gs_task_calls *calls;
    struct gs_io_operation *io;
    void *socket;
    uint8_t write_committed;
    uint64_t id, parent, owner, scope, waiting;
    uint32_t next, timer_prev, timer_next;
    int64_t due;
    uint8_t timed;
    uint8_t kind, state, cancelled, failed, live_box, terminal, dropping;
    uint8_t stream, closing, consumed, item_ready, release_on_finish;
    void *item;
    size_t item_size;
    uint32_t children;
    int64_t error;
    void *box;
    size_t size;
    gs_task_callback callback;
} gs_task_slot;

typedef struct {
    gs_task_slot *slots;
    gs_task_trace root_trace, *last_trace, *report_cursor;
    uint64_t last_sequence;
    uint64_t last_call;
    uint32_t frames, frame_limit;
    uint32_t io_pending, io_limit;
    uint8_t io_ticks_left;
    uint64_t io_serial;
    const gs_io_driver *io_driver;
    void *io_loop;
    uint32_t used, capacity, free_head, head, tail, jobs, job_limit;
    uint64_t root, current, domain;
    uint32_t first_timer, last_timer, channel_observers;
    uint8_t virtual_clock;
    int64_t virtual_now;
} gs_task_loop;

/* The queue implementation follows the executor in the runtime image. */
static void gs_channel_drop_request(gs_task_slot *s);
static void gs_channel_dispose_payload(gs_channel_request *r);
static void gs_channel_discard_ring(gs_task_slot *s);
static int gs_io_interrupt(gs_task_slot *s);
static void gs_io_dispose(gs_task_slot *s);
static void gs_io_drain(gs_task_slot *s);
static void gs_task_free_calls(struct gs_task_calls *calls);
static uint8_t gs_task_drive_call(gs_task_slot *s, int64_t sp, const gs_loc *at);
static int gs_channel_readable(uint64_t receiver);

static GS_TLS gs_task_loop gs_tasks;
/* Preserve the generation across consecutive task::run invocations. */
static GS_TLS uint32_t gs_task_generation;

static gs_task_slot *gs_task_lookup(uint64_t id) {
    uint32_t index = (uint32_t)id;
    if (!index || index > gs_tasks.used) return NULL;
    gs_task_slot *s = &gs_tasks.slots[index - 1];
    return s->id == id ? s : NULL;
}

GS_API void gs_task_report_begin(const gs_loc *at) {
    gs_task_slot *root = gs_task_lookup(gs_tasks.root);
    if (!root || gs_tasks.last_trace) abort();
    root->trace = gs_tasks.last_trace = &gs_tasks.root_trace;
    root->trace->created = root->trace->site = at;
}

GS_API void gs_task_source_site(const gs_loc *at) {
    if (!gs_tasks.last_trace) return;
    gs_task_trace *trace = gs_task_lookup(gs_tasks.current)->trace;
    if (!trace->recorded) trace->site = at;
}

GS_API void gs_task_note_wait(void) {
    if (gs_tasks.last_trace) {
        gs_task_trace *trace = gs_task_lookup(gs_tasks.current)->trace;
        trace->suspended = trace->site;
    }
}

static void gs_task_record_error(gs_task_slot *s, int64_t code, const gs_loc *at) {
    if (s->trace && !s->trace->recorded) {
        s->trace->recorded = 1;
        s->trace->code = code;
        if (at) s->trace->site = at;
    }
}

static void gs_task_set_error(gs_task_slot *s, int64_t code) {
    if (!s->failed) {
        gs_task_record_error(s, code, NULL);
        s->failed = 1;
        s->error = code;
    }
}

GS_API int64_t gs_task_observe_error(int64_t code, const gs_loc *at) {
    if (gs_tasks.last_trace) {
        gs_task_slot *s = gs_task_lookup(gs_tasks.current);
        if (!s->failed) gs_task_record_error(s, code, at);
    }
    return code;
}

GS_API uint8_t gs_task_report_next(void) {
    gs_task_trace *t = gs_tasks.report_cursor ? gs_tasks.report_cursor->next : &gs_tasks.root_trace;
    while (t && !t->recorded) t = t->next;
    gs_tasks.report_cursor = t;
    return t != NULL;
}

GS_API void gs_task_report_codes(gs_u64 *sequence, gs_i64 *code) {
    gs_task_trace *t = gs_tasks.report_cursor;
    *sequence = t->sequence;
    *code = t->code;
}

GS_API int64_t gs_task_report_site(uint8_t kind, gs_rref file) {
    gs_task_trace *t = gs_tasks.report_cursor;
    const gs_loc *at = kind == 0 ? t->created : kind == 1 ? t->suspended : t->site;
    if (!at) return 0;
    gs_bld_append(file, at->file, (int64_t)strlen(at->file));
    return at->line;
}

static gs_task_slot *gs_task_allocate(uint8_t kind) {
    uint32_t index = gs_tasks.free_head;
    if (gs_task_generation == UINT32_MAX) return NULL;
    if (index) {
        gs_tasks.free_head = gs_tasks.slots[index - 1].next;
    } else {
        if (gs_tasks.used == gs_tasks.capacity) {
            uint32_t old = gs_tasks.capacity;
            uint32_t cap = !old ? 8 : old <= UINT32_MAX / 2 ? old * 2 : UINT32_MAX;
            if (cap == old || SIZE_MAX / cap < sizeof(gs_task_slot)) return NULL;
            void *slots = realloc(gs_tasks.slots, (size_t)cap * sizeof(gs_task_slot));
            if (!slots) return NULL;
            gs_tasks.slots = (gs_task_slot *)slots;
            gs_tasks.capacity = cap;
        }
        index = ++gs_tasks.used;
    }
    gs_task_slot *s = &gs_tasks.slots[index - 1];
    memset(s, 0, sizeof *s);
    s->id = ((uint64_t)++gs_task_generation << 32) | index;
    s->kind = kind;
    return s;
}

/* One pending timer per job or lexical group. Links are slot indices, so a
   table reallocation cannot invalidate them. Equal times preserve registration
   order, with lexical deadlines preceding ordinary wakes. */
static void gs_task_disarm(gs_task_slot *s) {
    if (!s->timed) return;
    if (s->timer_prev) gs_tasks.slots[s->timer_prev - 1].timer_next = s->timer_next;
    else gs_tasks.first_timer = s->timer_next;
    if (s->timer_next) gs_tasks.slots[s->timer_next - 1].timer_prev = s->timer_prev;
    else gs_tasks.last_timer = s->timer_prev;
    s->timed = 0;
    s->timer_prev = s->timer_next = 0;
}

static void gs_task_arm(gs_task_slot *s, int64_t due) {
    gs_task_disarm(s);
    uint32_t prev = gs_tasks.last_timer, self = (uint32_t)s->id;
    while (prev) {
        gs_task_slot *other = &gs_tasks.slots[prev - 1];
        if (other->due < due || (other->due == due &&
            (s->kind == GS_TASK_JOB || other->kind == GS_TASK_GROUP))) break;
        prev = other->timer_prev;
    }
    uint32_t next = prev ? gs_tasks.slots[prev - 1].timer_next : gs_tasks.first_timer;
    if (prev) gs_tasks.slots[prev - 1].timer_next = self;
    else gs_tasks.first_timer = self;
    if (next) gs_tasks.slots[next - 1].timer_prev = self;
    else gs_tasks.last_timer = self;
    s->timer_prev = prev;
    s->timer_next = next;
    s->due = due;
    s->timed = 1;
}

GS_API int64_t gs_task_now(void) {
    return gs_tasks.virtual_clock ? gs_tasks.virtual_now : gs_os_clock_ns();
}

GS_API void gs_task_use_virtual_clock(void) { gs_tasks.virtual_clock = 1; }

GS_API int64_t gs_task_after_ms(int64_t ms) {
    int64_t now = gs_task_now();
    if (ms <= 0) return now;
    if (ms > (INT64_MAX - now) / 1000000) return INT64_MAX;
    return now + ms * 1000000;
}

static void gs_task_due(int64_t now);

static void gs_task_clear_choices(gs_task_slot *s) {
    if (s->selection.readable) {
        --gs_tasks.channel_observers;
        s->selection.readable = 0;
    }
    free(s->selection.choices);
    s->selection.choices = NULL;
    s->selection.count = 0;
}

static void gs_task_release(gs_task_slot *s) {
    gs_task_free_calls(s->calls);
    s->calls = NULL;
    gs_task_trace *trace = s->trace;
    if (trace && !trace->recorded) {
        trace->prev->next = trace->next;
        if (trace->next) trace->next->prev = trace->prev;
        else gs_tasks.last_trace = trace->prev;
        free(trace);
    }
    s->trace = NULL;
    if (s->io) gs_io_dispose(s);
    if (s->socket) { gs_tasks.io_driver->net->close(s->socket); s->socket = NULL; }
    if (s->transfer.endpoint) gs_channel_drop_request(s);
    gs_task_clear_choices(s);
    gs_task_disarm(s);
    uint32_t index = (uint32_t)s->id;
    if (s->kind == GS_TASK_CHANNEL) gs_channel_discard_ring(s);
    free(s->box);
    free(s->item);
    if (s->kind == GS_TASK_JOB && s->parent) --gs_tasks.jobs;
    s->box = NULL;
    s->item = NULL;
    s->id = 0;
    s->kind = GS_TASK_FREE;
    s->next = gs_tasks.free_head;
    gs_tasks.free_head = index;
}

static void gs_task_enqueue(gs_task_slot *s) {
    if (s->io && (s->failed || s->cancelled) && gs_io_interrupt(s)) {
        s->state = GS_TASK_WAITING;
        return;
    }
    if (s->transfer.endpoint && (s->failed || s->cancelled)) gs_channel_drop_request(s);
    gs_task_clear_choices(s);
    gs_task_disarm(s);
    uint32_t index = (uint32_t)s->id;
    s->state = GS_TASK_READY;
    s->waiting = 0;
    s->next = 0;
    if (gs_tasks.tail) gs_tasks.slots[gs_tasks.tail - 1].next = index;
    else gs_tasks.head = index;
    gs_tasks.tail = index;
}

GS_API uint8_t gs_task_enter(uint32_t job_limit) {
    if (gs_tasks.root) return 0;
    gs_task_slot *root = gs_task_allocate(GS_TASK_JOB);
    if (!root) return 0;
    /* An observation may outlive its root or be passed between threads.
       Slot generations alone distinguish incarnations only within one thread. */
#ifdef _WIN32
    static volatile LONG64 domain;
    gs_tasks.domain = (uint64_t)InterlockedIncrement64(&domain);
#else
    static uint64_t domain;
    gs_tasks.domain = __atomic_add_fetch(&domain, 1, __ATOMIC_SEQ_CST);
#endif
    gs_tasks.root = root->id;
    if (gs_contain) gs_contain->leave_root = gs_task_leave;
    gs_tasks.job_limit = job_limit;
    gs_tasks.frame_limit = 65536;
    gs_tasks.io_limit = 64;
    gs_task_enqueue(root);
    return 1;
}

GS_API void gs_task_leave(void) {
    if (gs_contain) gs_contain->leave_root = NULL;
    if (gs_tasks.io_loop) {
        for (uint32_t i = 0; i < gs_tasks.used; ++i) {
            if (gs_tasks.slots[i].io) gs_io_interrupt(&gs_tasks.slots[i]);
        }
        while (gs_tasks.io_pending) gs_tasks.io_driver->poll(gs_tasks.io_loop, -1);
        for (uint32_t i = 0; i < gs_tasks.used; ++i) {
            gs_task_slot *s = &gs_tasks.slots[i];
            if (s->io) gs_io_dispose(s);
            if (s->socket) { gs_tasks.io_driver->net->close(s->socket); s->socket = NULL; }
        }
        gs_tasks.io_driver->close_loop(gs_tasks.io_loop);
    }
    for (gs_task_trace *t = gs_tasks.root_trace.next; t;) {
        gs_task_trace *next = t->next;
        free(t);
        t = next;
    }
    for (uint32_t i = 0; i < gs_tasks.used; ++i) {
        if (gs_tasks.slots[i].io) gs_io_dispose(&gs_tasks.slots[i]);
        gs_task_free_calls(gs_tasks.slots[i].calls);
        if (gs_tasks.slots[i].kind == GS_TASK_CHANNEL) gs_channel_discard_ring(&gs_tasks.slots[i]);
        gs_channel_dispose_payload(&gs_tasks.slots[i].transfer);
        free(gs_tasks.slots[i].box);
        free(gs_tasks.slots[i].item);
        free(gs_tasks.slots[i].selection.choices);
    }
    free(gs_tasks.slots);
    memset(&gs_tasks, 0, sizeof gs_tasks);
}

/* A tick belongs to one task until it yields, waits or finishes. Check
   deadlines on every turn, but let ready jobs share a host poll. The limit
   also bounds the wait for a completion when a job continually requeues. */
enum { GS_IO_POLL_TICKS = 4 };

GS_API uint64_t gs_task_next(void) {
    if (gs_tasks.current) return 0;
    for (;;) {
        int64_t now = gs_tasks.first_timer ? gs_task_now() : 0;
        if (gs_tasks.first_timer) gs_task_due(now);
        if (gs_tasks.head) {
            if (!gs_tasks.io_pending) gs_tasks.io_ticks_left = 0;
            else {
                /* Don't defer a possible capacity release or reorder a
                   virtual-clock observation relative to an I/O completion. */
                if (!gs_tasks.io_ticks_left || gs_tasks.io_pending >= gs_tasks.io_limit ||
                    gs_tasks.virtual_clock) {
                    gs_tasks.io_driver->poll(gs_tasks.io_loop, 0);
                    gs_tasks.io_ticks_left = GS_IO_POLL_TICKS;
                }
                --gs_tasks.io_ticks_left;
            }
            break;
        }
        if (!gs_tasks.first_timer && !gs_tasks.io_pending) break;
        int64_t timeout = -1;
        if (gs_tasks.first_timer) {
            int64_t due = gs_tasks.slots[gs_tasks.first_timer - 1].due;
            if (gs_tasks.virtual_clock) { gs_tasks.virtual_now = due; continue; }
            int64_t remaining = due - now;
            timeout = remaining / 1000000 + (remaining % 1000000 != 0);
        }
        if (gs_tasks.io_pending) {
            gs_tasks.io_driver->poll(gs_tasks.io_loop, timeout);
            gs_tasks.io_ticks_left = GS_IO_POLL_TICKS;
        }
        else gs_os_sleep_ms(timeout);
    }
    if (!gs_tasks.head) {
        /* No timer or host request remains that could satisfy a wait. */
        gs_task_slot *root = gs_task_lookup(gs_tasks.root);
        if (!root || root->state != GS_TASK_WAITING) return 0;
        gs_task_set_error(root, GS_TASK_STALLED);
        gs_task_enqueue(root);
    }
    gs_task_slot *s = &gs_tasks.slots[gs_tasks.head - 1];
    gs_tasks.head = s->next;
    if (!gs_tasks.head) gs_tasks.tail = 0;
    s->next = 0;
    s->state = GS_TASK_RUNNING;
    gs_tasks.current = s->id;
    return s->id;
}

GS_API void gs_task_requeue(void) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (s && s->state == GS_TASK_RUNNING) {
        gs_tasks.current = 0;
        gs_task_enqueue(s);
    }
}

GS_API uint64_t gs_task_group_open(void) {
    uint64_t owner = gs_tasks.current;
    gs_task_slot *job = gs_task_lookup(owner);
    if (!job) return 0;
    uint64_t parent = job->scope;
    gs_task_slot *group = gs_task_allocate(GS_TASK_GROUP);
    if (!group) return 0;
    group->parent = parent;
    group->owner = owner;
    gs_task_lookup(owner)->scope = group->id;
    return group->id;
}

static uint8_t gs_task_group_close(uint64_t id) {
    gs_task_slot *g = gs_task_lookup(id);
    gs_task_slot *job = gs_task_lookup(gs_tasks.current);
    if (!g || !job || g->kind != GS_TASK_GROUP || g->owner != job->id || job->scope != id) return 0;
    if (g->children) return 0;
    for (uint32_t i = 0; i < gs_tasks.used; ++i) {
        gs_task_slot *s = &gs_tasks.slots[i];
        if (s->kind == GS_TASK_JOB && s->parent == id) gs_task_release(s);
    }
    job->scope = g->parent;
    gs_task_release(g);
    return 1;
}

static void gs_task_cancel_job(gs_task_slot *job, uint8_t reason) {
    if (job->state == GS_TASK_ENDED) return;
    if (!job->cancelled) job->cancelled = reason;
    if (job->transfer.endpoint) gs_channel_drop_request(job);
    if (job->state == GS_TASK_WAITING || job->state == GS_TASK_IDLE) gs_task_enqueue(job);
}

static void gs_task_cancel_descendants(uint64_t group, uint8_t reason) {
    for (uint32_t i = 0; i < gs_tasks.used; ++i) {
        gs_task_slot *s = &gs_tasks.slots[i];
        if (s->kind != GS_TASK_JOB) continue;
        uint64_t p = s->parent;
        while (p && p != group) {
            gs_task_slot *ancestor = gs_task_lookup(p);
            if (!ancestor) break;
            p = ancestor->parent;
        }
        if (p == group) gs_task_cancel_job(s, reason);
    }
}

GS_API uint8_t gs_task_group_cancel(uint64_t id) {
    gs_task_slot *g = gs_task_lookup(id);
    if (!g || g->kind != GS_TASK_GROUP || g->owner != gs_tasks.current) return 0;
    gs_task_cancel_job(gs_task_lookup(g->owner), GS_CANCEL_REQUESTED);
    gs_task_cancel_descendants(id, GS_CANCEL_REQUESTED);
    return 1;
}

GS_API uint8_t gs_task_request_cancel(uint64_t id) {
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || s->kind != GS_TASK_JOB || !s->parent) return 0;
    gs_task_slot *g = gs_task_lookup(s->parent);
    if (!g || g->owner != gs_tasks.current) return 0;
    gs_task_cancel_job(s, GS_CANCEL_REQUESTED);
    if (s->scope == s->parent) return 1;  /* No private group to cancel. */
    for (uint32_t i = 0; i < gs_tasks.used; ++i) {
        gs_task_slot *scope = &gs_tasks.slots[i];
        if (scope->kind == GS_TASK_GROUP && scope->owner == id) gs_task_cancel_descendants(scope->id, GS_CANCEL_REQUESTED);
    }
    return 1;
}

GS_API uint64_t gs_task_domain(void) { return gs_tasks.domain; }

GS_API uint8_t gs_task_select_begin(int64_t count) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || s->selection.choices) abort();
    if (count < 1 || count > UINT32_MAX || (uint64_t)count > SIZE_MAX / sizeof(gs_task_choice)) return 0;
    s->selection.choices = (gs_task_choice *)calloc((size_t)count, sizeof(gs_task_choice));
    if (!s->selection.choices) return 0;
    s->selection.count = (uint32_t)count;
    return 1;
}

GS_API void gs_task_select_add(int64_t index, uint8_t kind, uint64_t domain, uint64_t target, int64_t at) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || index < 0 || (uint64_t)index >= s->selection.count) abort();
    gs_task_choice *choice = &s->selection.choices[index];
    int local = domain == gs_tasks.domain || (!domain && kind == GS_READY_TIMER && !gs_tasks.virtual_clock);
    choice->kind = local ? kind : 0;
    if (choice->kind == GS_READY_READABLE && !s->selection.readable) {
        s->selection.readable = 1;
        ++gs_tasks.channel_observers;
    }
    choice->ticket = target;
    choice->at = at;
}

/* May run on another job's completion or on the timer path. Inspect the
   whole set before committing, so an invalid ticket never wins by position. */
static void gs_task_probe_choices(gs_task_slot *s, int64_t now) {
    gs_task_selection *set = &s->selection;
    uint32_t i = set->cursor % set->count, winner = UINT32_MAX;
    int64_t earliest = INT64_MAX;
    int timed = 0;
    for (uint32_t n = 0; n < set->count; ++n) {
        gs_task_choice *c = &set->choices[i];
        int ready;
        if (c->kind == GS_READY_TIMER) {
            ready = c->at <= now;
            if (c->at < earliest) earliest = c->at;
            timed = 1;
        } else if (c->kind == GS_READY_READABLE) {
            ready = gs_channel_readable(c->ticket);
        } else if (c->kind == GS_READY_GROUP_BELOW) {
            gs_task_slot *g = gs_task_lookup(c->ticket);
            ready = g && g->kind == GS_TASK_GROUP && g->owner == s->id && c->at > 0
                  ? (int64_t)g->children < c->at : -1;
        } else {
            gs_task_slot *job = gs_task_lookup(c->ticket);
            gs_task_slot *group = job && job->kind == GS_TASK_JOB && !job->stream ? gs_task_lookup(job->parent) : NULL;
            ready = c->kind == GS_READY_FINISHED && group && group->owner == s->id ? job->state == GS_TASK_ENDED : -1;
        }
        if (ready < 0) {
            gs_task_set_error(s, GS_TASK_CLOSED);
            gs_task_enqueue(s);
            return;
        }
        if (ready && winner == UINT32_MAX) winner = i;
        if (++i == set->count) i = 0;
    }
    if (winner != UINT32_MAX) {
        set->winner = winner;
        set->cursor = winner + 1;
        gs_task_enqueue(s);
    } else if (timed && !s->timed) gs_task_arm(s, earliest);
}

GS_API void gs_task_select_wait(uint64_t ticket) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || ticket != s->id || !s->selection.count) abort();
    s->state = GS_TASK_WAITING;
    gs_tasks.current = 0;
    gs_task_probe_choices(s, gs_task_now());
}

GS_API int64_t gs_task_select_result(void) {
    return gs_task_lookup(gs_tasks.current)->selection.winner;
}

static void gs_task_due(int64_t now) {
    while (gs_tasks.first_timer) {
        gs_task_slot *s = &gs_tasks.slots[gs_tasks.first_timer - 1];
        if (s->due > now) break;
        gs_task_disarm(s);
        if (s->kind == GS_TASK_GROUP) {
            gs_task_cancel_job(gs_task_lookup(s->owner), GS_CANCEL_DEADLINE);
            gs_task_cancel_descendants(s->id, GS_CANCEL_DEADLINE);
        } else if (s->selection.choices) gs_task_probe_choices(s, now);
        else gs_task_enqueue(s);
    }
}

GS_API void gs_task_set_deadline(uint64_t group, int64_t due) {
    gs_task_slot *s = gs_task_lookup(group);
    if (!s || s->kind != GS_TASK_GROUP || s->owner != gs_tasks.current) abort();
    gs_task_arm(s, due);
    gs_task_due(gs_task_now());
}

GS_API void gs_task_sleep_until(int64_t due) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || s->state != GS_TASK_RUNNING) abort();
    s->state = GS_TASK_WAITING;
    gs_task_arm(s, due);
    gs_tasks.current = 0;
}

GS_API int64_t gs_task_cancel_reason(void) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    return s ? s->cancelled : 0;
}

GS_API uint8_t gs_task_cancelled(void) {
    if (gs_tasks.first_timer) gs_task_due(gs_task_now());
    gs_task_slot *job = gs_task_lookup(gs_tasks.current);
    if (job && job->cancelled && job->write_committed) {
        if (job->io) gs_io_interrupt(job);
        return 0;
    }
    if (job && job->cancelled && job->io) gs_io_drain(job);
    return job && job->cancelled;
}

GS_API uint8_t gs_task_failed(void) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (s && s->failed && s->write_committed) {
        if (s->io) gs_io_interrupt(s);
        return 0;
    }
    if (s && s->failed && s->io) gs_io_drain(s);
    return s && s->failed;
}
GS_API int64_t gs_task_error(void) { return gs_task_lookup(gs_tasks.current)->error; }
GS_API uint8_t gs_task_is_root(void) { return gs_tasks.current == gs_tasks.root; }

static uint64_t gs_task_admit(uint64_t group, uint8_t stream, const gs_loc *at) {
    gs_task_slot *owner = gs_task_lookup(gs_tasks.current);
    gs_task_slot *g = gs_task_lookup(group);
    if (!owner) abort();
    int closed = owner->dropping || !g || g->kind != GS_TASK_GROUP || g->owner != owner->id;
    int capacity = !closed && gs_tasks.jobs < gs_tasks.job_limit;
    gs_task_trace *trace = capacity && gs_tasks.last_trace ? (gs_task_trace *)calloc(1, sizeof *trace) : NULL;
    gs_task_slot *s = capacity && (!gs_tasks.last_trace || trace) ? gs_task_allocate(GS_TASK_JOB) : NULL;
    if (!s) {
        free(trace);
        gs_task_set_error(owner, closed ? GS_TASK_CLOSED : GS_TASK_CAPACITY);
        return 0;
    }
    if (trace) {
        trace->sequence = ++gs_tasks.last_sequence;
        trace->created = trace->site = at;
        trace->prev = gs_tasks.last_trace;
        trace->prev->next = trace;
        s->trace = gs_tasks.last_trace = trace;
    }
    ++gs_tasks.jobs;
    s->scope = s->parent = group;
    s->cancelled = gs_task_lookup(gs_tasks.current)->cancelled;
    ++gs_task_lookup(group)->children;
    s->stream = stream;
    if (stream && !s->cancelled) s->state = GS_TASK_IDLE;
    else gs_task_enqueue(s);
    return s->id;
}

GS_API void gs_task_release_on_finish(uint64_t id) {
    /* launch registers this on the submitting task, before the child is polled. */
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || s->kind != GS_TASK_JOB || s->stream || !s->parent ||
        gs_task_lookup(s->parent)->owner != gs_tasks.current || s->state != GS_TASK_READY) abort();
    s->release_on_finish = 1;
}

GS_API uint64_t gs_task_spawn(uint64_t group, const gs_loc *at) { return gs_task_admit(group, 0, at); }
GS_API uint64_t gs_task_stream(uint64_t group, const gs_loc *at) { return gs_task_admit(group, 1, at); }
GS_API uint64_t gs_task_current(void) { return gs_tasks.current; }

GS_API void gs_task_save_item(uint64_t id, const void *p, size_t size) {
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || !s->stream || id != gs_tasks.current || s->item_ready) abort();
    if (!s->item) {
        s->item = malloc(size ? size : 1);
        if (!s->item) abort();
        s->item_size = size;
    }
    if (s->item_size != size) abort();
    memcpy(s->item, p, size);
    s->item_ready = 1;
}

GS_API void gs_task_take_item(uint64_t id, void *p, size_t size) {
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || !s->item_ready || s->item_size != size || gs_task_lookup(s->parent)->owner != gs_tasks.current) abort();
    memcpy(p, s->item, size);
    s->item_ready = 0;
}

GS_API void gs_task_deliver_item(uint64_t id) {
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || id != gs_tasks.current || !s->stream || !s->item_ready) abort();
    gs_task_slot *owner = gs_task_lookup(gs_task_lookup(s->parent)->owner);
    if (owner->state == GS_TASK_WAITING && owner->waiting == id) gs_task_enqueue(owner);
    s->state = GS_TASK_IDLE;
    gs_tasks.current = 0;
}

GS_API uint8_t gs_task_stream_done(uint64_t id) {
    gs_task_slot *s = gs_task_lookup(id);
    return s && s->state == GS_TASK_ENDED;
}

GS_API void gs_task_release_stream(uint64_t id) {
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || !s->stream || s->state != GS_TASK_ENDED || gs_task_lookup(s->parent)->owner != gs_tasks.current) abort();
    gs_task_release(s);
}

GS_API void gs_task_save_bytes(uint64_t id, const void *p, size_t size) {
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || s->kind != GS_TASK_JOB || s->live_box) abort();
    if (!s->box || s->size != size) {
        void *box = realloc(s->box, size ? size : 1);
        if (!box) abort();
        s->box = box;
        s->size = size;
    }
    memcpy(s->box, p, size);
    s->live_box = 1;
}

GS_API void gs_task_take_bytes(uint64_t id, void *p, size_t size) {
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || !s->live_box || s->size != size) abort();
    memcpy(p, s->box, size);
    s->live_box = 0;
    if (s->state == GS_TASK_ENDED) {
        if (s->stream) {
            s->consumed = 1;
            free(s->box);
            s->box = NULL;
        } else gs_task_release(s);
    }
}

GS_API void gs_task_bind_callback(uint64_t id, gs_task_callback callback) {
    gs_task_slot *s = gs_task_lookup(id);
    if (!s || s->callback || !callback) abort();
    s->callback = callback;
}

GS_API void gs_task_drive_current(int64_t sp, const gs_loc *at) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || s->state != GS_TASK_RUNNING) abort();
    s->dropping = (s->cancelled || s->failed) && !s->write_committed;
    if (s->dropping && s->transfer.endpoint) gs_channel_drop_request(s);
    if (s->calls) {
        if (gs_task_drive_call(s, sp, at)) return;
        s = gs_task_lookup(gs_tasks.current);
    }
    if (!s->callback) abort();
    s->callback(s->id, s->dropping ? 2 : 1, sp, at);
}

GS_API void gs_task_wait(uint64_t target) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current), *t = gs_task_lookup(target);
    if (!s) abort();
    gs_task_slot *group = t && t->kind == GS_TASK_JOB ? gs_task_lookup(t->parent) : t;
    if (!group || group->kind != GS_TASK_GROUP || group->owner != s->id) {
        gs_task_set_error(s, GS_TASK_CLOSED);
        gs_task_requeue();
        return;
    }
    if (t->kind == GS_TASK_GROUP) {
        for (uint32_t i = 0; i < gs_tasks.used; ++i) {
            gs_task_slot *child = &gs_tasks.slots[i];
            if (child->kind == GS_TASK_JOB && child->stream && child->parent == target && child->state != GS_TASK_ENDED) {
                child->closing = 1;
                gs_task_request_cancel(child->id);
            }
        }
    }
    if (t->kind == GS_TASK_JOB && !t->closing && t->state == GS_TASK_ENDED && t->terminal == 2)
        gs_task_cancel_job(s, t->cancelled ? t->cancelled : GS_CANCEL_REQUESTED);
    if (s->failed || s->cancelled || (t->kind == GS_TASK_GROUP ? !t->children : t->state == GS_TASK_ENDED)) {
        gs_task_requeue();
        return;
    }
    s->waiting = target;
    s->state = GS_TASK_WAITING;
    gs_tasks.current = 0;
}

GS_API void gs_task_stream_wait(uint64_t id, uint8_t close) {
    gs_task_slot *s = gs_task_lookup(id);
    gs_task_slot *group = s && s->stream ? gs_task_lookup(s->parent) : NULL;
    if (!group || group->owner != gs_tasks.current || (!close && (s->closing || s->consumed))) {
        gs_task_slot *owner = gs_task_lookup(gs_tasks.current);
        gs_task_set_error(owner, GS_TASK_CLOSED);
        gs_task_requeue();
        return;
    }
    if (close) {
        s->closing = 1;
        gs_task_request_cancel(id);
    } else if (s->state == GS_TASK_IDLE && !s->item_ready) {
        gs_task_enqueue(s);
    }
    gs_task_wait(id);
}

GS_API void gs_task_finish(int64_t status, int64_t code) {
    gs_task_slot *s = gs_task_lookup(gs_tasks.current);
    if (!s || s->state != GS_TASK_RUNNING || !s->parent) abort();
    gs_task_slot *g = gs_task_lookup(s->parent);
    if (!g || !g->children) abort();
    free(s->item);
    s->item = NULL;
    s->item_ready = 0;
    s->state = GS_TASK_ENDED;
    s->terminal = s->failed || status == 1 ? 1 : s->cancelled ? 2 : (uint8_t)status;
    --g->children;
    if (status == 1 || s->failed) {
        if (!s->failed) gs_task_record_error(s, code, NULL);
        gs_task_slot *owner = gs_task_lookup(g->owner);
        if (!owner->failed) { owner->failed = 1; owner->error = s->failed ? s->error : code; }
        gs_task_cancel_descendants(g->id, GS_CANCEL_REQUESTED);
        if (owner->state == GS_TASK_WAITING) gs_task_enqueue(owner);
    }
    gs_task_slot *consumer = gs_task_lookup(g->owner);
    if (consumer->state == GS_TASK_WAITING && consumer->selection.choices)
        gs_task_probe_choices(consumer, gs_task_now());
    for (uint32_t i = 0; i < gs_tasks.used; ++i) {
        gs_task_slot *w = &gs_tasks.slots[i];
        if (w->state == GS_TASK_WAITING && (w->waiting == s->id || (!g->children && w->waiting == g->id))) {
            if (w->waiting == s->id && s->terminal == 2 && !s->closing && !w->cancelled)
                w->cancelled = s->cancelled ? s->cancelled : GS_CANCEL_REQUESTED;
            gs_task_enqueue(w);
        }
    }
    gs_tasks.current = 0;
    if (s->release_on_finish) gs_task_release(s);
}

static void gs_task_unqueue(uint32_t target) {
    uint32_t previous = 0, n = gs_tasks.head;
    while (n && n != target) { previous = n; n = gs_tasks.slots[n-1].next; }
    if (!n) return;
    uint32_t next = gs_tasks.slots[n-1].next;
    if (previous) gs_tasks.slots[previous-1].next = next;
    else gs_tasks.head = next;
    if (gs_tasks.tail == n) gs_tasks.tail = previous;
}

/* Early exits close cold or paused children before the parent's lexical
   resources. Drain host acknowledgements before a child closes its reader.
   Reacquire slots after every application callback. */
GS_API void gs_task_drain_close(uint64_t group, int64_t sp, const gs_loc *at) {
    if (gs_tasks.first_timer) gs_task_due(gs_task_now());
    uint64_t owner = gs_tasks.current;
    gs_task_slot *g = gs_task_lookup(group);
    if (!g || g->kind != GS_TASK_GROUP || g->owner != owner) abort();
    if (g->children) gs_task_cancel_descendants(group, GS_CANCEL_REQUESTED);
    /* Visit the jobs of an open scope before dropping the frame that owns
       that scope. Even a deeply nested tree uses one drop callback at a
       time. Its lexical close calls will only release already empty groups. */
    uint64_t scan = group;
    uint32_t i = 0;
    while (gs_task_lookup(scan)->children) {
        gs_task_slot *s = NULL;
        while (i < gs_tasks.used) {
            s = &gs_tasks.slots[i++];
            if (s->kind == GS_TASK_JOB && s->parent == scan && s->state != GS_TASK_ENDED) break;
            s = NULL;
        }
        if (!s) abort();
        uint64_t inner = s->scope;
        while (inner != s->parent) {
            gs_task_slot *nested = gs_task_lookup(inner);
            if (!nested || nested->owner != s->id) abort();
            if (nested->children) break;
            inner = nested->parent;
        }
        if (inner != s->parent) { scan = inner; i = 0; continue; }
        if (s->io) gs_io_drain(s);
        if (s->state == GS_TASK_READY) gs_task_unqueue((uint32_t)s->id);
        if (!s->cancelled) s->cancelled = GS_CANCEL_REQUESTED;
        s->state = GS_TASK_RUNNING;
        gs_tasks.current = s->id;
        uint64_t child = s->id;
        gs_task_drive_current(sp, at);
        gs_tasks.current = owner;
        /* A committed write may deliver its progress before cancellation
           reaches the next checkpoint. Finish this child before its owner. */
        gs_task_slot *remaining = gs_task_lookup(child);
        if (remaining && remaining->state != GS_TASK_ENDED) i = (uint32_t)child - 1;
        if (!gs_task_lookup(scan)->children && scan != group) {
            gs_task_slot *parent = gs_task_lookup(gs_task_lookup(scan)->owner);
            scan = parent->parent;
            i = (uint32_t)parent->id - 1;
        }
    }
    if (!gs_task_group_close(group)) abort();
}

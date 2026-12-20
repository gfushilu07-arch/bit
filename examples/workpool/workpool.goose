// One executor owns a Pool. Workers receive copied requests and send copied
// replies. A lane's nominal Tag selects its two process-wide typed queues.
namespace workpool;
import io;

const max_workers = 4;
const max_waiting = 16;
const capacity = max_workers + max_waiting;
struct Ticket { pool: i64 = 0, id: i64 = 0, serial: i64 = 0, slot: i64 = -1 }
struct Envelope<Tag, T> { tag: Tag, ticket: Ticket, data: T }
struct Response<Tag, T> { tag: Tag, ticket: Ticket, data: T }

fn bound<Tag, T, R>(tag: Tag, input: T, output: R) { bound<Tag, T, R>(); }
fn bound<Tag, T, R>() {
    qlimit<Envelope<Tag, T>>(2); // one request plus a shutdown marker
    qlimit<Response<Tag, R>>(1);
}
fn send<Tag, T>(tag: Tag, ticket: Ticket, data: T) {
    assert(qput(Envelope<Tag, T> { tag: tag, ticket: ticket, data: data }));
}
fn receive<Tag, T>(tag: Tag, input: T) -> Envelope<Tag, T> { return receive<Tag, T>(); }
fn receive<Tag, T>() -> Envelope<Tag, T> { return qget<Envelope<Tag, T>>(); }
fn publish<Tag, R>(tag: Tag, ticket: Ticket, data: R) {
    assert(qput(Response<Tag, R> { tag: tag, ticket: ticket, data: data }));
    assert(io::notify_progress());
}
fn result<Tag, R>(tag: Tag, output: R) -> Response<Tag, R>, bool { return result<Tag, R>(); }
fn result<Tag, R>() -> Response<Tag, R>, bool { return qpoll<Response<Tag, R>>(); }

// Borrow a flat variable-size value only while constructing the message.
// The receiver gets an independent snapshot, even on a later turn.
fn send_copy<Tag, T>(tag: Tag, ticket: Ticket, data: const T&) {
    assert(qput(Envelope<Tag, T> { tag: tag, ticket: ticket, data: copy(data) }));
}
fn publish_copy<Tag, R>(tag: Tag, ticket: Ticket, data: const R&) {
    assert(qput(Response<Tag, R> { tag: tag, ticket: ticket, data: copy(data) }));
    assert(io::notify_progress());
}

enum State { Empty, Waiting, Running, Abandoned }
enum Outcome { Delivered, Discarded, Stale }
struct Item { ticket: Ticket = Ticket {}, state: State = State.Empty }
struct Worker { thread: i64 = -1, seen: i64 = 0, active: Ticket = Ticket {} }
struct Pool {
    key:       i64                 = 0,
    workers:   i64                 = 0,
    limit:     i64                 = 0,
    lanes:     Worker[max_workers] = [Worker {}; max_workers],
    items:     Item[capacity]      = [Item {}; capacity],
    closing:   bool                = false,
    accepted:  i64                 = 0,
    released:  i64                 = 0,
    running:   i64                 = 0,
    waiting:   i64                 = 0,
    discarded: i64                 = 0,
    spawned:   i64                 = 0,
    joined:    i64                 = 0,
}

fn create(key: i64, workers: i64, queue: i64) -> Pool {
    assert(key > 0 && workers > 0 && workers <= max_workers && queue >= 0 && queue <= max_waiting);
    return Pool { key: key, workers: workers, limit: queue };
}
fn attach(p: Pool&, lane: i64, thread: i64) {
    assert(!p.closing && lane >= 0 && lane < p.workers && p.lanes[lane].thread == -1 && thread >= 0);
    for i in p.workers { assert(p.lanes[i].thread != thread); }
    p.lanes[lane] = Worker { thread: thread };
    p.spawned += 1;
}
fn same(a: Ticket, b: Ticket) -> bool {
    return a.id > 0 && a.pool == b.pool && a.serial == b.serial && a.slot == b.slot && a.id == b.id;
}
fn state(p: const Pool&, t: Ticket) -> State {
    if t.slot < 0 || t.slot >= capacity || !same(p.items[t.slot].ticket, t) { return State.Empty; }
    return p.items[t.slot].state;
}
fn submit(p: Pool&, id: i64) -> Ticket {
    if id <= 0 || p.closing || p.spawned == p.joined || p.accepted == 9223372036854775807 ||
       p.waiting + p.running >= p.limit + p.spawned - p.joined { return Ticket {}; }
    var slot = -1;
    for i in p.workers + p.limit {
        if p.items[i].ticket.id == id { return Ticket {}; }
        if p.items[i].state == State.Empty && slot < 0 { slot = i; }
    }
    assert(slot >= 0);
    p.accepted += 1;
    let t = Ticket { pool: p.key, id: id, serial: p.accepted, slot: slot };
    p.items[slot] = Item { ticket: t, state: State.Waiting };
    p.waiting += 1;
    return t;
}

// Pick the oldest waiting ticket even when cancellation left a hole.
fn dispatch(p: Pool&, lane: i64) -> Ticket {
    assert(lane >= 0 && lane < p.workers);
    if p.closing || p.waiting == 0 || p.lanes[lane].thread < 0 || p.lanes[lane].active.id != 0 { return Ticket {}; }
    var t = Ticket {};
    for i in p.workers + p.limit {
        let item = p.items[i];
        if item.state == State.Waiting && (t.id == 0 || item.ticket.serial < t.serial) { t = item.ticket; }
    }
    assert(t.id != 0);
    p.lanes[lane].active = t;
    p.items[t.slot].state = State.Running;
    p.waiting -= 1;
    p.running += 1;
    return t;
}
fn cancel(p: Pool&, t: Ticket) -> bool {
    match state(p, t) {
        Waiting => { p.items[t.slot] = Item {}; p.waiting -= 1; },
        Running => { p.items[t.slot].state = State.Abandoned; },
        _ => { return false; },
    }
    p.released += 1;
    return true;
}
// An abandoned call still occupies a physical lane until the reply or exit.
// Pass cursor zero only after observing worker exit.
fn complete(p: Pool&, lane: i64, t: Ticket, cursor: i64) -> Outcome {
    if lane < 0 || lane >= p.workers || !same(p.lanes[lane].active, t) ||
       (cursor != 0 && cursor <= p.lanes[lane].seen) { return Outcome.Stale; }
    let live = state(p, t) == State.Running;
    p.items[t.slot] = Item {};
    p.lanes[lane].active = Ticket {};
    p.lanes[lane].seen = cursor;
    p.running -= 1;
    if live { p.released += 1; return Outcome.Delivered; }
    p.discarded += 1;
    return Outcome.Discarded;
}
fn close(p: Pool&) {
    if p.closing { return; }
    p.closing = true;
    for i in p.workers + p.limit { cancel(p, p.items[i].ticket); }
}
// Only call on observed exit, or outside the executor during final drain.
fn join(p: Pool&, lane: i64) -> bool {
    assert(lane >= 0 && lane < p.workers && p.lanes[lane].active.id == 0);
    let id = p.lanes[lane].thread;
    if id < 0 { return true; }
    var message: u8[>..] = [];
    let ok = thread_wait(id, message);
    p.lanes[lane] = Worker {};
    p.joined += 1;
    return ok;
}
fn drained(p: const Pool&) -> bool {
    return p.closing && p.waiting == 0 && p.running == 0 && p.spawned == p.joined && p.accepted == p.released;
}

// After draining published replies and settling the active ticket, join the
// only reader before reusing its queue. Even a normal exit can leave a stop.
fn join_mailbox<Tag, T>(p: Pool&, lane: i64) -> bool {
    assert(lane >= 0 && lane < p.workers);
    if p.lanes[lane].thread < 0 { return true; }
    let ok = join(p, lane);
    loop {
        let pending, found = qpoll<Envelope<Tag, T>>();
        if !found { return ok; }
        assert(pending.ticket.id == 0 || pending.ticket.pool == p.key);
    }
}

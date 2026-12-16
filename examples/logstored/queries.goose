// The service executor alone owns the slots. A query keeps its slot until
// its worker has exited, even after the HTTP response has timed out.
namespace queries;
import io;
import logstore;
import os;
import route;
import task;
import time;

const capacity = 2;
const busy = 5;
struct Reply {
    id:     i64 = 0,
    slot:   i64 = 0,
    status: i64 = 500,
    count:  i64 = 0,
}
struct Slot {
    id:     i64   = 0,
    thread: i64   = -1,
    reply:  Reply = Reply {},
}
var slots: Slot[capacity] = [Slot {}; capacity];
var trace = false;
var started: i64 = 0;
var reaped:  i64 = 0;
var dropped: i64 = 0;

thread_fn execute(id: i64, slot: i64, request: route::Request) {
    let argv = args();
    let filtered = request.action == route::Action.Filter;
    var result = logstore::query(argv[1], filtered, request.level);
    if result.status.code == busy {
        // Report actual contention before the one bounded retry.
        if trace { write_stderr(str("BUSY ", id, "\n")); }
        result = logstore::query_with_wait(argv[1], filtered, request.level, 4000);
    }
    let status = if result.status.code == 0 { 200 } else if result.status.code == busy { 503 } else { 500 };
    assert(qput(Reply { id: id, slot: slot, status: status, count: result.count }));
}

fn start(id: i64, request: route::Request) -> i64 {
    for i in capacity {
        if slots[i].id != 0 { continue; }
        slots[i].id = id;
        slots[i].thread = thread_spawn_contained(execute, id, i, request);
        started += 1;
        return i;
    }
    return -1;
}

// A queue is per type, not per thread. A sibling's message may arrive first.
// Its slot cannot be reused until that sibling has also observed thread exit.
fn collect(slot: i64, ok: bool, discard: bool) -> Reply {
    let id = slots[slot].id;
    assert(id != 0);
    loop {
        let result, found = qpoll<Reply>();
        if !found { break; }
        let i = result.slot;
        assert(slots[i].id == result.id && slots[i].reply.id == 0);
        slots[i].reply = result;
    }
    var reply = slots[slot].reply;
    if !ok {
        var reason: u8[>..] = [];
        thread_wait(slots[slot].thread, reason);
        reply = Reply { id: id, slot: slot };
    }
    assert(reply.id == id);
    slots[slot] = Slot {};
    reaped += 1;
    if discard {
        dropped += 1;
        if trace { write_stderr(str("DROP ", id, " ", reply.status, "\n")); }
    }
    return reply;
}

async fn wait(slot: i64) -> Reply {
    let deadline = time::after_ms(1500);
    async scope group {
        let worker = group.spawn(io::wait_thread(slots[slot].thread));
        let choice = await task::select(task::finished(worker), time::ready_at(deadline));
        if choice == 0 {
            let ok = await task::join(take worker);
            let late = time::now_ns() >= deadline.ns;
            let reply = collect(slot, ok, late);
            if late { return Reply { status: 504 }; }
            return reply;
        }
        task::request_cancel(worker);
    }
    return Reply { status: 504 };
}

// Called after closing the connection. Never block the executor on a worker.
async fn retire(id: i64) {
    for i in capacity {
        if slots[i].id == id {
            let ok = await io::wait_thread(slots[i].thread);
            collect(i, ok, true);
        }
    }
}

// Stop cancels observers. After task::run no other client can start work.
fn drain() {
    for i in capacity {
        if slots[i].id != 0 {
            if trace { write_stderr(str("DRAIN ", slots[i].id, "\n")); }
            collect(i, thread_wait(slots[i].thread), true);
        }
    }
    let stray, found = qpoll<Reply>();
    assert(!found && started == reaped);
}

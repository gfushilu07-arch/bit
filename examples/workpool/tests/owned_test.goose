import workpool;
import io;
import slice_pool;
import task;

struct Lane {}
struct Profile { id: i64, name: u8[] }
struct Request { profile: Profile }
struct Go {}
struct Published { id: i64 }

fn empty() -> Request { return Request { profile: Profile { id: 0, name: "" } }; }

thread_fn worker() {
    loop {
        qget<Go>();
        let m = workpool::receive(Lane {}, empty());
        if m.ticket.id == 0 { return; }
        assert(m.data.profile.id == m.ticket.id && m.data.profile.name == "Alice");
        var reply = copy(m.data.profile);
        workpool::publish_copy(Lane {}, m.ticket, reply);
        reply.name[0] = 'X';
        assert(qput(Published { id: m.ticket.id }));
    }
}

var pool = workpool::Pool {};

fn dispatch(t: workpool::Ticket) {
    var bytes = slice_pool<u8> {};
    let name = bytes.take_copy("Alice");
    let view = name[..];
    var input = Request { profile: Profile { id: t.id, name: view } };
    workpool::send_copy(Lane {}, t, input);
    bytes.release(name);
    let replacement = bytes.take_copy("other");
    // A local pool view observes reuse. The worker must still see Alice.
    assert(view == "other");
    bytes.release(replacement);
    input.profile.name[0] = 'Z';
    // No waiting positions. A refused ticket does not dispatch anything.
    assert(workpool::submit(pool, 99).id == 0 && input.profile.name == "Zlice");
}

fn collect(t: workpool::Ticket, cursor: i64) {
    let published, ready = qget<Published>(5000);
    assert(ready && published.id == t.id);
    let reply, got = workpool::result(Lane {}, Profile { id: 0, name: "" });
    assert(got && workpool::same(reply.ticket, t));
    assert(reply.data.id == t.id && reply.data.name == "Alice");
    let outcome = workpool::complete(pool, 0, t, cursor);
    if t.id == 1 { assert(outcome == workpool::Outcome.Delivered); }
    else { assert(outcome == workpool::Outcome.Discarded); }
    let miss, found = workpool::result(Lane {}, Profile { id: 0, name: "" });
    assert(!found && miss.data.name.len == 0);
}

async fn verify() {
    for i in 2 {
        let t = workpool::submit(pool, i + 1);
        assert(workpool::same(t, workpool::dispatch(pool, 0)));
        dispatch(t);
        if i == 1 { assert(workpool::cancel(pool, t)); }
        assert(qput(Go {}));
        let cursor = await io::wait_progress(pool.lanes[0].thread, pool.lanes[0].seen);
        collect(t, cursor);
    }
}

fn check_limit() {
    // Exercise the mailbox's physical limit before attaching its reader.
    // send() requires an admitted ticket, so use qput to observe rejection.
    let m = workpool::Envelope<Lane, Request> {
        tag: Lane {}, ticket: workpool::Ticket {}, data: empty(),
    };
    assert(qput(m) && qput(m));
    var rejected = workpool::Envelope<Lane, Request> {
        tag: Lane {}, ticket: workpool::Ticket {}, data: Request { profile: Profile { id: 1, name: "retry" } },
    };
    assert(!qput(rejected) && rejected.data.profile.name == "retry");
    workpool::receive(Lane {}, empty());
    assert(qput(rejected));
    rejected.data.profile.name[0] = 'X';
    assert(workpool::receive(Lane {}, empty()).data.profile.name.len == 0);
    assert(workpool::receive(Lane {}, empty()).data.profile.name == "retry");
}

fn main() {
    workpool::bound(Lane {}, empty(), Profile { id: 0, name: "" });
    check_limit();
    pool = workpool::create(1, 1, 0);
    workpool::attach(pool, 0, thread_spawn_contained(worker));
    match task::run(verify()) { Completed => {}, _ => { abort("message check failed"); }, }
    workpool::close(pool);
    let stop = empty();
    workpool::send_copy(Lane {}, workpool::Ticket {}, stop);
    assert(qput(Go {}));
    assert(workpool::join(pool, 0) && workpool::drained(pool) && pool.discarded == 1);
}

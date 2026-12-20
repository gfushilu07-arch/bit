// A queue outlives its reader. Reusing its Tag must never replay a request.
import workpool;
import io;
import task;

struct Lane {}
struct Job { name: u8[] }
struct Trigger {}
var pool = workpool::Pool {};

thread_fn fail_before_receive() {
    qget<Trigger>();
    abort("failed before receive");
}
thread_fn replacement() {
    let m = workpool::receive<Lane, Job>();
    assert(m.data.name == "fresh");
    workpool::publish_copy(Lane {}, m.ticket, m.data);
}
fn dispatch(id: i64, name: const u8[:]) -> workpool::Ticket {
    let t = workpool::submit(pool, id);
    assert(workpool::same(t, workpool::dispatch(pool, 0)));
    let input = Job { name: name };
    workpool::send_copy(Lane {}, t, input);
    return t;
}
fn stop() {
    let marker = Job { name: "" };
    workpool::send_copy(Lane {}, workpool::Ticket {}, marker);
}
fn collect(t: workpool::Ticket, ready: bool) {
    let result, got = workpool::result<Lane, Job>();
    assert(ready == got);
    if got { assert(workpool::same(result.ticket, t) && result.data.name == "fresh"); }
}
async fn verify() {
    let old = dispatch(1, "old");
    assert(qput(Trigger {}));
    assert(await io::wait_progress(pool.lanes[0].thread) == 0);
    collect(old, false);
    assert(workpool::complete(pool, 0, old, 0) == workpool::Outcome.Delivered);
    assert(!workpool::join_mailbox<Lane, Job>(pool, 0));

    workpool::attach(pool, 0, thread_spawn_contained(replacement));
    let fresh = dispatch(2, "fresh");
    // Publish followed immediately by exit. A zero cursor still has a reply.
    assert(await io::wait_thread(pool.lanes[0].thread));
    assert(await io::wait_progress(pool.lanes[0].thread) == 0);
    collect(fresh, true);
    assert(workpool::complete(pool, 0, fresh, 0) == workpool::Outcome.Delivered);
    assert(workpool::join_mailbox<Lane, Job>(pool, 0));

    workpool::attach(pool, 0, thread_spawn_contained(fail_before_receive));
    let last = dispatch(3, "cancelled");
    workpool::close(pool);
    stop();
    assert(qput(Trigger {}));
    assert(await io::wait_progress(pool.lanes[0].thread) == 0);
    collect(last, false);
    assert(workpool::complete(pool, 0, last, 0) == workpool::Outcome.Discarded);
    assert(!workpool::join_mailbox<Lane, Job>(pool, 0));
}
fn main() {
    workpool::bound<Lane, Job, Job>();
    pool = workpool::create(1, 1, 0);
    workpool::attach(pool, 0, thread_spawn_contained(fail_before_receive));
    match task::run(verify()) { Completed => {}, _ => { abort("replacement failed"); }, }
    assert(workpool::drained(pool) && pool.accepted == 3 && pool.joined == 3 && pool.discarded == 1);
    let pending, found = qpoll<workpool::Envelope<Lane, Job>>();
    assert(!found);
    // A repeated join must leave a subsequent user's mailbox alone.
    stop();
    assert(workpool::join_mailbox<Lane, Job>(pool, 0));
    let marker, present = qpoll<workpool::Envelope<Lane, Job>>();
    assert(present && marker.ticket.id == 0);
}

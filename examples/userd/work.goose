// Two independent FIFO lanes. A connection never leaves its owning thread.
namespace work;
import io;
import events;
import os;
import std;
import userapi;
import userstore;
import workpool;

const capacity = 2;
const slots = 4;
struct Response {
    reply:  userapi::Reply    = userapi::Reply { result: userapi::Result.Unknown },
    effect: userstore::Effect = userstore::Effect.Unknown,
}
struct Writer {}
struct Reader {}
struct Revoke { ticket: workpool::Ticket }
struct Request {
    command:  userapi::Command = userapi::Command { action: userapi::Action.Health },
    deadline: i64              = 0,
}
struct Session<Tag> { tag: Tag }
struct Totals<Tag> {
    tag:       Tag, opened: i64 = 0, borrowed: i64 = 0, returned: i64 = 0,
    discarded: i64              = 0, closed: i64 = 0,
}
struct Job {
    ticket:  workpool::Ticket = workpool::Ticket {},
    request: Request          = Request {},
    done:    bool             = false,
    reply:   userapi::Reply   = userapi::Reply { result: userapi::Result.Unknown },
    queued:  i64              = 0,
    wait_ns: i64              = 0,
}
var pools:     workpool::Pool[capacity] = [workpool::Pool {}; capacity];
var jobs:      Job[slots]               = [Job {}; slots];
var started:   i64                      = 0;
var reaped:    i64                      = 0;
var abandoned: i64                      = 0;
var peak:      i64                      = 0;
var trace = false;
var stats = false;
// The handler owning the first failed call gets to finish its response
// before it cancels the listener and the remaining clients.
var failed_id: i64 = 0;

fn waiting() -> i64 { return pools[0].waiting + pools[1].waiting; }
fn ready() -> bool {
    return failed_id == 0 && !events::stopping && !events::failed && !pools[0].closing && !pools[1].closing && waiting() == 0;
}
fn revoked(t: workpool::Ticket) -> bool {
    let cancel, ok = qpoll<Revoke>();
    return ok && workpool::same(t, cancel.ticket);
}

fn run<Tag>(tag: Tag, lane: i64) {
    let argv = args();
    var totals = Totals<Tag> { tag: tag };
    var m = workpool::receive(tag, Request {});
    while m.ticket.id != 0 {
        var entered = false;
        var reply = Response {};
        // A contained abort skips native cleanup. Only the owner consumes
        // this marker while alive, and only after leaving the connection.
        assert(qput(Session<Tag> { tag: tag }));
        let ok = userstore::with_session(argv[1], lane == 0) {
            let db = it;
            entered = true;
            totals.opened += 1;
            loop {
                totals.borrowed += 1;
                let clean = userstore::execute_report(db, m.data.command, m.data.deadline, reply.reply, reply.effect) {
                    revoked(m.ticket)
                };
                totals.returned += 1;
                if !clean { totals.discarded += 1; break; }
                workpool::publish(tag, m.ticket, reply);
                m = workpool::receive(tag, Request {});
                if m.ticket.id == 0 { break; }
            }
        };
        if entered && !ok { abort("database session close failed"); }
        let marker, found = qpoll<Session<Tag>>();
        assert(found);
        if entered { totals.closed += 1; }
        else { reply.reply = userapi::Reply { result: userapi::Result.Failure }; reply.effect = userstore::Effect.NotStarted; }
        if m.ticket.id == 0 { break; }
        // Failure is reported only after leaving the suspect connection.
        workpool::publish(tag, m.ticket, reply);
        m = workpool::receive(tag, Request {});
    }
    assert(qput(totals));
}
thread_fn worker(lane: i64) {
    if lane == 0 { run(Writer {}, lane); } else { run(Reader {}, lane); }
}
fn start() {
    workpool::bound(Writer {}, Request {}, Response {});
    workpool::bound(Reader {}, Request {}, Response {});
    qlimit<Revoke>(1);
    qlimit<Session<Writer>>(1);
    qlimit<Session<Reader>>(1);
    qlimit<Totals<Writer>>(1);
    qlimit<Totals<Reader>>(1);
    for i in capacity {
        pools[i] = workpool::create(i + 1, 1, 1);
        workpool::attach(pools[i], 0, thread_spawn_contained(worker, i));
    }
}
fn send(lane: i64, t: workpool::Ticket, request: Request) {
    if lane == 0 { workpool::send(Writer {}, t, request); }
    else { workpool::send(Reader {}, t, request); }
}
fn find(id: i64) -> i64 {
    for i in slots { if jobs[i].ticket.id == id { return i; } }
    return -1;
}
fn pump(lane: i64) {
    if failed_id != 0 { return; }
    let t = workpool::dispatch(pools[lane], 0);
    if t.id == 0 { return; }
    let i = find(t.id);
    assert(i >= 0 && workpool::same(jobs[i].ticket, t));
    jobs[i].wait_ns = clock_ns() - jobs[i].queued;
    events::update(t.id, jobs[i].wait_ns, userstore::Effect.Pending);
    send(lane, t, jobs[i].request);
    started += 1;
    peak = max(peak, started - reaped);
    if trace { write_stderr(str("START ", t.id, "\n")); }
}
fn submit(id: i64, command: userapi::Command, deadline: i64) -> i64 {
    if failed_id != 0 { events::update(id, 0, userstore::Effect.NotStarted); return -1; }
    let lane = if command.action == userapi::Action.Read { 1 } else { 0 };
    let i = find(0);
    if i < 0 || find(id) >= 0 { return -1; }
    let ticket = workpool::submit(pools[lane], id);
    if ticket.id == 0 { return -1; }
    jobs[i] = Job { ticket: ticket, request: Request { command: command, deadline: deadline }, queued: clock_ns() };
    events::update(id, 0, userstore::Effect.Waiting);
    pump(lane);
    if trace && workpool::state(pools[lane], ticket) == workpool::State.Waiting {
        write_stderr(str("QUEUE ", id, "\n"));
    }
    return i;
}
fn read<Tag>(tag: Tag, t: workpool::Ticket, cursor: i64) -> Response {
    let m, got = workpool::result(tag, Response {});
    if !got { assert(cursor == 0); return Response {}; }
    assert(workpool::same(m.ticket, t));
    return m.data;
}
// After joining, a leftover session marker means the native connection
// may still hold locks. A replacement cannot release those locks.
fn join_worker<Tag>(lane: i64) -> bool {
    let ok = workpool::join_mailbox<Tag, Request>(pools[lane], 0);
    let marker, active = qpoll<Session<Tag>>();
    let n, reported = qpoll<Totals<Tag>>();
    if active { return false; }
    if !pools[lane].closing { return true; }
    if !ok || !reported || n.borrowed != n.returned || n.opened != n.closed { return false; }
    if stats {
        write_stderr(str("DB ", lane, " ", n.opened, " ", n.borrowed, " ", n.returned,
                         " ", n.discarded, " ", n.closed, "\n"));
    }
    return true;
}
fn join_lane(lane: i64) -> bool {
    if lane == 0 { return join_worker<Writer>(lane); }
    return join_worker<Reader>(lane);
}
fn stop_dispatch(id: i64) {
    if failed_id != 0 { return; }
    failed_id = id;
    for i in slots {
        let t = jobs[i].ticket;
        if t.id != 0 && workpool::state(pools[t.pool - 1], t) == workpool::State.Waiting {
            jobs[i].reply = userapi::Reply { result: userapi::Result.Busy };
            abandon(i);
        }
    }
}
fn collect(lane: i64, t: workpool::Ticket, cursor: i64) {
    // Multiple observers may wake on the same progress edge.
    if !workpool::same(t, pools[lane].lanes[0].active) { return; }
    let i = find(t.id);
    assert(i >= 0 && workpool::same(jobs[i].ticket, t));
    let response = if lane == 0 { read(Writer {}, t, cursor) } else { read(Reader {}, t, cursor) };
    if lane == 0 { revoked(t); } // discard a cancellation that raced commit
    jobs[i].done = true;
    jobs[i].reply = response.reply;
    let disposition = workpool::complete(pools[lane], 0, t, cursor);
    assert(disposition != workpool::Outcome.Stale);
    if disposition == workpool::Outcome.Discarded { events::settled(t.id, response.effect); }
    else { events::update(t.id, jobs[i].wait_ns, response.effect); }
    reaped += 1;
    if cursor == 0 && !pools[lane].closing {
        if !join_lane(lane) { stop_dispatch(t.id); }
        if failed_id != 0 { return; }
        workpool::attach(pools[lane], 0, thread_spawn_contained(worker, lane));
    }
    pump(lane);
}
fn abandon(i: i64) {
    if jobs[i].done || jobs[i].ticket.id == 0 { return; }
    let t = jobs[i].ticket;
    let lane = t.pool - 1;
    let state = workpool::state(pools[lane], t);
    if !workpool::cancel(pools[lane], t) { return; }
    if state == workpool::State.Waiting {
        jobs[i].done = true;
        events::update(t.id, clock_ns() - jobs[i].queued, userstore::Effect.NotStarted);
        return;
    }
    if lane == 0 { assert(qput(Revoke { ticket: t })); }
    abandoned += 1;
}
async fn wait(i: i64) {
    let lane = jobs[i].ticket.pool - 1;
    while !jobs[i].done {
        let w = pools[lane].lanes[0];
        assert(w.active.id != 0);
        let cursor = await io::wait_progress(w.thread, w.seen);
        collect(lane, w.active, cursor);
    }
}
async fn respond(id: i64, command: userapi::Command, deadline: i64) -> userapi::Reply {
    let i = submit(id, command, deadline);
    if i < 0 { return userapi::Reply { result: userapi::Result.Busy }; }
    defer abandon(i);
    await wait(i);
    let reply = jobs[i].reply;
    jobs[i] = Job {};
    return reply;
}
async fn retire(id: i64) {
    let i = find(id);
    if i >= 0 {
        abandon(i);
        await wait(i);
        jobs[i] = Job {};
    }
}
fn drain() {
    if pools[0].closing { return; }
    for i in slots { if jobs[i].ticket.id != 0 { abandon(i); } }
    for lane in capacity {
        workpool::close(pools[lane]);
        if pools[lane].lanes[0].thread >= 0 { send(lane, workpool::Ticket {}, Request {}); }
    }
    var finished: i64 = 0;
    for lane in capacity {
        let w = pools[lane].lanes[0];
        if w.thread >= 0 {
            thread_wait(w.thread);
            if w.active.id != 0 { collect(lane, w.active, 0); }
            if join_lane(lane) { finished += 1; }
        }
        assert(workpool::drained(pools[lane]));
    }
    assert(started == reaped);
    if finished != capacity {
        events::lifecycle("worker_failed", started - reaped, waiting());
        write_stderr("userd: database worker failed to drain\n");
        events::failed = true;
    }
}

// Only the executor touches the pool. The mailbox types keep workers apart.
namespace work;
import io;
import os;
import std;
import userapi;
import userstore;
import workpool;

const capacity = 2;
struct Left {}
struct Right {}
var pool = workpool::Pool {};
var started:   i64 = 0;
var reaped:    i64 = 0;
var abandoned: i64 = 0;
var peak:      i64 = 0;
var trace = false;

fn empty() -> userapi::Command { return userapi::Command { action: userapi::Action.Health }; }
fn unknown() -> userapi::Reply { return userapi::Reply { result: userapi::Result.Unknown }; }
fn run<Tag>(tag: Tag) {
    let argv = args();
    loop {
        let m = workpool::receive(tag, empty());
        if m.ticket.id == 0 { return; }
        let reply, status = userstore::execute(argv[1], m.data, 2500);
        workpool::publish(tag, m.ticket, reply);
    }
}
thread_fn worker(lane: i64) {
    if lane == 0 { run(Left {}); } else { run(Right {}); }
}
fn start() {
    pool = workpool::create(1, capacity, 0);
    workpool::bound(Left {}, empty(), unknown());
    workpool::bound(Right {}, empty(), unknown());
    for i in capacity { workpool::attach(pool, i, thread_spawn_contained(worker, i)); }
}
fn send(lane: i64, t: workpool::Ticket, command: userapi::Command) {
    if lane == 0 { workpool::send(Left {}, t, command); }
    else { workpool::send(Right {}, t, command); }
}
fn submit(id: i64, command: userapi::Command) -> i64 {
    let t = workpool::submit(pool, id);
    if t.id == 0 { return -1; }
    for lane in capacity {
        let next = workpool::dispatch(pool, lane);
        if next.id == 0 { continue; }
        assert(workpool::same(t, next));
        send(lane, t, command);
        started += 1;
        peak = max(peak, pool.running);
        if trace { write_stderr(str("START ", id, "\n")); }
        return lane;
    }
    abort("no free lane");
}
fn read<Tag>(tag: Tag, t: workpool::Ticket, cursor: i64) -> userapi::Reply {
    let m, got = workpool::result(tag, unknown());
    if !got { assert(cursor == 0); return unknown(); }
    assert(workpool::same(m.ticket, t));
    return m.data;
}
fn collect(lane: i64, cursor: i64, drop: bool) -> userapi::Reply {
    let t = pool.lanes[lane].active;
    if drop { assert(workpool::cancel(pool, t)); abandoned += 1; }
    let reply = if lane == 0 { read(Left {}, t, cursor) } else { read(Right {}, t, cursor) };
    assert(workpool::complete(pool, lane, t, cursor) != workpool::Outcome.Stale);
    reaped += 1;
    if cursor == 0 {
        workpool::join(pool, lane);
        if !pool.closing { workpool::attach(pool, lane, thread_spawn_contained(worker, lane)); }
    }
    return reply;
}
async fn wait(lane: i64, drop: bool) -> userapi::Reply {
    let worker = pool.lanes[lane];
    let cursor = await io::wait_progress(worker.thread, worker.seen);
    return collect(lane, cursor, drop);
}
async fn respond(id: i64, command: userapi::Command) -> userapi::Reply {
    let lane = submit(id, command);
    if lane < 0 { return userapi::Reply { result: userapi::Result.Busy }; }
    return await wait(lane, false);
}
async fn retire(id: i64) {
    for i in capacity {
        if pool.lanes[i].active.id == id { await wait(i, true); }
    }
}
fn drain() {
    if pool.closing { return; }
    workpool::close(pool);
    for lane in capacity { send(lane, workpool::Ticket {}, empty()); }
    for lane in capacity {
        thread_wait(pool.lanes[lane].thread);
        if pool.lanes[lane].active.id != 0 { abandoned += 1; collect(lane, 0, false); }
        else { assert(workpool::join(pool, lane)); }
    }
    assert(started == reaped && workpool::drained(pool));
}

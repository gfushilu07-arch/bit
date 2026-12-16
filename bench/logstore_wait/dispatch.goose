// One executor owns this bounded example. Only the worker's copied Job and
// the typed reply cross threads. A cancelled ticket can free its slot while
// the older worker still owns the only execution permit.
namespace dispatch;
import io;
import logstore;
import os;
import task;
import time;

enum Work { Count, Read, Fail }
struct Job {
    id:        i64      = 0,
    slot:      i64      = 0,
    kind:      Work     = Work.Count,
    submitted: i64      = 0,
    gate:      bool     = false,
    delay:     i64      = 0,
    path:      u8[4096] = [0; 4096],
    length:    i64      = 0,
}
struct Reply { id: i64 = 0, value: i64 = 0, code: i64 = 0, latency: i64 = 0 }
struct Permit { id: i64 }
struct Started { id: i64 }

thread_fn execute(job: Job) {
    if job.gate {
        assert(qput(Started { id: job.id }));
        let permit = qget<Permit>();
        assert(permit.id == job.id);
    }
    if job.delay > 0 { sleep_ms(job.delay); }
    var reply = Reply { id: job.id };
    match job.kind {
        Count => {
            let result = logstore::count(job.path[..job.length], "error");
            reply.code = result.status.code;
            reply.value = result.count;
        },
        Read => {
            var data: u8[>..] = [];
            if !read_file(job.path[..job.length], data) { reply.code = 1; }
            else { reply.value = data.len; }
        },
        Fail => { abort("contained request failed"); },
    }
    assert(qput(reply));
}

struct State {
    slots:    i64[2] = [0; 2],
    active:   Job    = Job {},
    queued:   Job    = Job {},
    thread:   i64    = -1,
    closing:  bool   = false,
    accepted: i64    = 0,
    released: i64    = 0,
    started:  i64    = 0,
    reaped:   i64    = 0,
    dropped:  i64    = 0,
    peak:     i64    = 0,
    wakes:    i64    = 0,
}
var state = State {};
var database = Job {};
var input = Job {};
fn template(path: const u8[:]) -> Job {
    assert(path.len <= 4096);
    var job = Job { length: path.len };
    job.path[..path.len].move_from(path);
    return job;
}

fn start(job: Job) {
    assert(state.thread == -1 && !state.closing);
    state.active = job;
    state.thread = thread_spawn_contained(execute, job);
    state.started += 1;
}

fn submit(kind: Work, gate: bool = false, delay: i64 = 0) -> i64 {
    if state.closing || state.queued.id != 0 { return 0; }
    let slot = if state.slots[0] == 0 { 0 } else { 1 };
    assert(state.slots[slot] == 0);
    state.accepted += 1;
    state.slots[slot] = state.accepted;
    var job = if kind == Work.Read { input } else { database };
    job.id = state.accepted;
    job.slot = slot;
    job.kind = kind;
    job.submitted = time::now_ns();
    job.gate = gate;
    job.delay = delay;
    if state.thread == -1 { start(job); }
    else { state.queued = job; state.peak = 1; }
    return job.id;
}

fn release(job: Job) {
    assert(job.id != 0 && state.slots[job.slot] == job.id);
    state.slots[job.slot] = 0;
    state.released += 1;
}

fn cancel(id: i64) -> bool {
    if id == 0 { return false; }
    if id == state.queued.id {
        release(state.queued);
        state.queued = Job {};
        return true;
    }
    if id != state.active.id || state.slots[state.active.slot] != id { return false; }
    release(state.active);
    return true;
}

fn retire(reply: Reply) -> Reply {
    let job = state.active;
    assert(reply.id == job.id);
    state.thread = -1;
    state.active = Job {};
    state.reaped += 1;
    let live = state.slots[job.slot] == job.id;
    if live { release(job); }
    else { state.dropped += 1; }
    if state.queued.id != 0 {
        let next = state.queued;
        state.queued = Job {};
        start(next);
    }
    if !live { return Reply {}; }
    return Reply { id: reply.id, value: reply.value, code: reply.code, latency: time::now_ns() - job.submitted };
}

fn take_failure(id: i64) {
    var message: u8[>..] = [];
    assert(!thread_wait(id, message) && message.len > 0);
}

async fn collect(poll: bool) -> Reply {
    let id = state.thread;
    assert(id >= 0);
    if poll {
        // Comparison only. A failed worker need not publish any message.
        for i in 5000 {
            let reply, got = qpoll<Reply>();
            if got {
                assert(thread_wait(id));
                return retire(reply);
            }
            if i != 0 { state.wakes += 1; }
            await time::sleep_ms(1);
        }
        abort("missing reply in polling comparison");
    }
    let ok = await io::wait_thread(id);
    let reply, got = qpoll<Reply>();
    if !ok {
        assert(!got);
        take_failure(id);
        return retire(Reply { id: state.active.id, code: -1 });
    }
    assert(got);
    return retire(reply);
}

async fn wait_for_gate(id: i64) {
    loop {
        let gate, got = qpoll<Started>();
        if got { assert(gate.id == id); return; }
        await time::sleep_ms(1);
    }
}

async fn expire(id: i64) {
    async scope group {
        let wait = group.spawn(io::wait_thread(state.thread));
        let chosen = await task::select(task::finished(wait), time::ready_at(time::after_ms(5)));
        assert(chosen == 1);
        task::request_cancel(wait);
        assert(cancel(id));
    }
}

fn begin_close() {
    state.closing = true;
    cancel(state.queued.id);
    cancel(state.active.id);
}

fn check_balance() {
    assert(state.accepted == state.released && state.started == state.reaped);
    assert(state.slots[0] == 0 && state.slots[1] == 0 && state.thread == -1 && state.queued.id == 0);
    let stray, got = qpoll<Reply>();
    assert(!got);
}

async fn lifecycle() {
    let first = submit(Work.Count, true);
    let pending = submit(Work.Fail);
    assert(first > 0 && pending > first && submit(Work.Read) == 0);
    assert(cancel(pending) && !cancel(pending));
    await wait_for_gate(first);
    await expire(first);
    let replacement = submit(Work.Read);
    assert(replacement > pending && state.active.slot == state.queued.slot && !cancel(first));
    assert(qput(Permit { id: first }));
    let late = await collect(false);
    assert(late.id == 0 && state.dropped == 1);
    let current = await collect(false);
    assert(current.id == replacement && current.value == 8192 && current.code == 0);
    let failing = submit(Work.Fail);
    let retry = submit(Work.Count);
    let failed = await collect(false);
    assert(failed.id == failing && failed.code == -1);
    let good = await collect(false);
    assert(good.id == retry && good.value == 2 && good.code == 0);
    let last = submit(Work.Read, true);
    let queued = submit(Work.Fail);
    await wait_for_gate(last);
    begin_close();
    assert(!cancel(queued) && submit(Work.Read) == 0);
    assert(qput(Permit { id: last }));
    let dropped = await collect(false);
    assert(dropped.id == 0 && state.dropped == 2);
    check_balance();
    assert(state.accepted == 7 && state.started == 5 && state.peak == 1);
    print("lifecycle: released ", state.released, " reaped ", state.reaped, " discarded ", state.dropped);
}

fn configure() {
    let argv = args();
    database = template(argv[1]);
    input = template(argv[2]);
    qlimit<Reply>(1);
    qlimit<Started>(1);
    qlimit<Permit>(1);
}

// Time from admission to delivery, including queue residence. Printing
// happens after measurement. One running and one waiting request at most.
const samples = 200;
var latencies: i64[samples] = [0; samples];
async fn measure(kind: Work, poll: bool) {
    state = State {};
    let slow = submit(kind, false, 100);
    let settled = await collect(poll);
    assert(settled.id == slow && settled.code == 0);
    let idle = state.wakes;
    check_balance();
    state = State {};
    let start_time = time::now_ns();
    assert(submit(kind) == 1);
    for i in samples {
        if i + 1 < samples { assert(submit(kind) == i + 2); }
        let reply = await collect(poll);
        assert(reply.id == i + 1 && reply.code == 0);
        assert(reply.value == (if kind == Work.Count { 2 } else { 8192 }));
        latencies[i] = reply.latency;
    }
    let elapsed = time::now_ns() - start_time;
    check_balance();
    assert(state.accepted == samples && state.reaped == samples && state.dropped == 0);
    print("bench ", if kind == Work.Count { "sqlite" } else { "file" }, " ", if poll { "poll" } else { "event" },
          " ", idle, " ", elapsed, " ", state.peak, " ", state.released, " ", state.reaped);
    print(latencies);
}

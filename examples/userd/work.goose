// Baseline for measuring one contained thread and one connection per job.
// Only the executor mutates slots. Each worker returns a bounded value.
namespace work;
import io;
import os;
import std;
import userapi;
import userstore;

const capacity = 2;
struct Message { id: i64 = 0, slot: i64 = 0, reply: userapi::Reply = userapi::Reply { result: userapi::Result.Unknown } }
struct Job { id: i64 = 0, thread: i64 = -1, message: Message = Message {} }
var jobs:      Job[capacity] = [Job {}; capacity];
var started:   i64           = 0;
var reaped:    i64           = 0;
var abandoned: i64           = 0;
var peak:      i64           = 0;
var trace = false;

thread_fn execute(id: i64, slot: i64, command: userapi::Command) {
    let argv = args();
    let reply, status = userstore::execute(argv[1], command, 2500);
    assert(qput(Message { id: id, slot: slot, reply: reply }));
}

fn submit(id: i64, command: userapi::Command) -> i64 {
    for slot in capacity {
        if jobs[slot].id != 0 { continue; }
        jobs[slot].id = id;
        jobs[slot].thread = thread_spawn_contained(execute, id, slot, command);
        started += 1;
        peak = max(peak, started - reaped);
        if trace { write_stderr(str("START ", id, "\n")); }
        return slot;
    }
    return -1;
}

fn collect(slot: i64, ok: bool, drop: bool) -> userapi::Reply {
    let id = jobs[slot].id;
    assert(id != 0);
    loop {
        let message, found = qpoll<Message>();
        if !found { break; }
        let i = message.slot;
        assert(jobs[i].id == message.id && jobs[i].message.id == 0);
        jobs[i].message = message;
    }
    if !ok {
        var reason: u8[>..] = [];
        thread_wait(jobs[slot].thread, reason);
    } else { assert(jobs[slot].message.id == id); }
    let reply = jobs[slot].message.reply;
    jobs[slot] = Job {};
    reaped += 1;
    if drop { abandoned += 1; }
    return reply;
}

async fn respond(id: i64, command: userapi::Command) -> userapi::Reply {
    let slot = submit(id, command);
    if slot < 0 { return userapi::Reply { result: userapi::Result.Busy }; }
    let ok = await io::wait_thread(jobs[slot].thread);
    return collect(slot, ok, false);
}

// A cancelled observer cannot free a slot until its thread actually exits.
async fn retire(id: i64) {
    for i in capacity {
        if jobs[i].id == id {
            let ok = await io::wait_thread(jobs[i].thread);
            collect(i, ok, true);
        }
    }
}

fn drain() {
    for i in capacity {
        if jobs[i].id != 0 { collect(i, thread_wait(jobs[i].thread), true); }
    }
    let extra, found = qpoll<Message>();
    assert(!found && started == reaped);
}

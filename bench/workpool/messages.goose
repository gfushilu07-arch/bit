// Replace only the entry point of a private, locked userd tree (messages.py).
// Use the production decoder and types, but keep HTTP and SQLite outside the timer.
import io;
import os;
import route;
import task;
import userapi;
import userstore;
import work;
import workpool;

enum Mode { Fixed, Owned, Image }
struct Input {
    action:   userapi::Action,
    id:       i64,
    version:  i64,
    deadline: i64,
    name:     u8[],
}
struct Image { bytes: u8[] }
const warmup = 200;
const n = 4000;
var pool = workpool::Pool {};
var samples: i64[n] = [0; n];
var elapsed: i64    = 0;

fn compact(r: work::Request) -> Input {
    let p = r.command.profile;
    return Input { action: r.command.action, id: p.id, version: p.version, deadline: r.deadline, name: p.name[..] };
}
fn encode(r: work::Request) -> Image {
    return Image { bytes: to_bytes([r]) };
}
fn request_bytes<T>(v: const T&) -> i64 {
    let messages = [workpool::Envelope<work::Writer, T> { tag: work::Writer {}, ticket: workpool::Ticket {}, data: copy(v) }];
    return bytes_of(messages).len;
}
fn prepare(mode: Mode, r: work::Request) -> i64 {
    let tag = work::Writer {};
    if mode == Mode.Fixed {
        workpool::bound(tag, r, work::Response {});
        return request_bytes(r);
    }
    if mode == Mode.Owned {
        workpool::bound(tag, compact(r), work::Response {});
        let value = compact(r);
        return request_bytes(value);
    }
    workpool::bound(tag, encode(r), work::Response {});
    let value = encode(r);
    return request_bytes(value);
}

fn send(mode: Mode, t: workpool::Ticket, r: work::Request) {
    if mode == Mode.Fixed { workpool::send(work::Writer {}, t, r); }
    else if mode == Mode.Owned {
        let value = compact(r);
        workpool::send_copy(work::Writer {}, t, value);
    } else {
        let value = encode(r);
        workpool::send_copy(work::Writer {}, t, value);
    }
}
fn receive(mode: Mode) -> workpool::Ticket, work::Request {
    if mode == Mode.Fixed {
        let m = workpool::receive(work::Writer {}, work::Request {});
        return m.ticket, m.data;
    }
    if mode == Mode.Owned {
        let m = workpool::receive(work::Writer {}, Input {
            action: userapi::Action.Health, id: 0, version: 0, deadline: 0, name: "",
        });
        var p = userapi::Profile { id: m.data.id, version: m.data.version };
        p.name.append(m.data.name);
        let cmd = userapi::Command { action: m.data.action, profile: p };
        return m.ticket, work::Request { command: cmd, deadline: m.data.deadline };
    }
    let m = workpool::receive(work::Writer {}, Image { bytes: "" });
    let values, ok = from_bytes<work::Request[]>(m.data.bytes);
    assert(ok && values.len == 1);
    return m.ticket, values[0];
}
thread_fn worker(mode: Mode) {
    loop {
        let t, r = receive(mode);
        if t.id == 0 { return; }
        assert(r.deadline == 123456 && r.command.action == userapi::Action.Update);
        var p = r.command.profile;
        assert(p.id == 7 && p.version == 1 && userapi::valid_name(p.name));
        p.version += 1;
        let reply = userapi::Reply { result: userapi::Result.Ok, profile: p };
        workpool::publish(work::Writer {}, t, work::Response { reply: reply, effect: userstore::Effect.Committed });
    }
}
async fn run(mode: Mode, r: work::Request) {
    var start: i64 = 0;
    for i in warmup + n {
        let before = clock_ns();
        if i == warmup { start = before; }
        let t = workpool::submit(pool, i + 1);
        assert(workpool::same(t, workpool::dispatch(pool, 0)));
        send(mode, t, r);
        let next = await io::wait_progress(pool.lanes[0].thread, pool.lanes[0].seen);
        let m, got = workpool::result(work::Writer {}, work::Response {});
        assert(got && next > 0 && workpool::same(t, m.ticket));
        assert(workpool::complete(pool, 0, m.ticket, next) == workpool::Outcome.Delivered);
        assert(m.data.effect == userstore::Effect.Committed && m.data.reply.result == userapi::Result.Ok);
        let p = m.data.reply.profile;
        assert(p.id == 7 && p.version == 2 && p.name == r.command.profile.name);
        if i >= warmup { samples[i - warmup] = clock_ns() - before; }
    }
    elapsed = clock_ns() - start;
}
fn main() {
    let argv = args();
    assert(argv.len == 3 && (argv[1] == "fixed" || argv[1] == "owned" || argv[1] == "image"));
    let mode = if argv[1] == "fixed" { Mode.Fixed } else if argv[1] == "owned" { Mode.Owned } else { Mode.Image };
    let d = route::decode(userapi::Action.Update, 7, argv[2]);
    assert(d.result == userapi::Result.Ok);
    let r = work::Request { command: d.command, deadline: 123456 };
    let input = prepare(mode, r);
    let reply = workpool::Response<work::Writer, work::Response> {
        tag: work::Writer {}, ticket: workpool::Ticket {}, data: work::Response {},
    };
    pool = workpool::create(1, 1, 0);
    workpool::attach(pool, 0, thread_spawn_contained(worker, mode));
    match task::run(run(mode, r)) { Completed => {}, _ => { abort("worker failure"); }, }
    workpool::close(pool);
    send(mode, workpool::Ticket {}, work::Request {});
    assert(workpool::join(pool, 0) && workpool::drained(pool) && pool.released == warmup + n);
    print(d.command.profile.name.len, " ", input, " ", bytes_of([reply]).len, " ", elapsed);
    print(samples);
}

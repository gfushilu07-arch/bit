// Synthetic profiles only. Bind a dynamic port on IPv4 loopback.
import datetime;
import http1server;
import io;
import settings;
import events;
import net;
import os;
import route;
import std;
import task;
import time;
import userapi;
import userstore;
import work;

const max_clients = 4;
var accepted: i64 = 0;
var closed:   i64 = 0;
var peak:     i64 = 0;
var port:     u16 = 0;

var sequence: i64              = 0;
var active:   i64[max_clients] = [0; max_clients];

fn reserve() -> i64 {
    for i in max_clients { if active[i] == 0 { active[i] = -1; return i; } }
    abort("client slot missing");
}
fn consume(r: http1server::Request&, pending: u8[..4096]&, data: const u8[:]) {
    let n = http1server::feed_request(r, data);
    assert(n == data.len || r.state != http1server::State.More);
    pending.append(data[n..]);
}
async fn exchange(peer: linear net::Socket, slot: i64, expires: task::Instant) {
    defer net::close(take peer);
    var pending: u8[..4096] = [];
    for index in settings::config.requests {
        var r = http1server::Request { body_limit: userapi::max_body };
        if pending.len == 0 {
            async scope idle until time::after_ms(settings::config.idle_ms) {
                match await net::read_some(peer) {
                    Data data => { pending.append(data.bytes[..data.len]); },
                    _ => { return; },
                }
            }
        }
        sequence += 1;
        let id = sequence;
        active[slot] = id;
        let deadline = task::Instant { ns: min(expires.ns, time::after_ms(settings::config.request_ms).ns) };
        async scope request until deadline {
            events::begin(slot, id, deadline.ns);
            defer events::finish(slot, false);
            let saved = pending;
            pending = [];
            consume(r, pending, saved);
            while r.state == http1server::State.More {
                match await net::read_some(peer) {
                    Data data => { consume(r, pending, data.bytes[..data.len]); },
                    Eof => { http1server::finish_request(r); },
                    ReadError => { return; },
                }
            }
            events::route(slot, route::template(r));
            let decision = route::dispatch(r, port, work::ready());
            var reply = userapi::Reply { result: decision.result };
            if decision.result == userapi::Result.Ok {
                reply = await work::respond(id, decision.command, deadline.ns);
            }
            let parsed = r.state == http1server::State.Done;
            let code = if parsed { userapi::status(reply.result) } else { http1server::error_status(r.state) };
            events::entries[slot].status = code;
            let keep = work::failed_id == 0 && parsed && !r.head.close && index + 1 < settings::config.requests &&
                       route::local(http1server::host(r.head), port);
            var body: u8[..1024] = [];
            body.append(userapi::body(reply));
            let wire, ok = http1server::json_response(code, body, datetime::now(), decision.allow, keep, id);
            if !ok { return; }
            let n = if http1server::method(r) == "HEAD" { wire.len - body.len } else { wire.len };
            match await net::write_all(peer, wire[..n]) {
                Written => {
                    events::finish(slot, true);
                    if !keep || events::failed || work::failed_id != 0 {
                        let shutdown = await net::shutdown_write(peer);
                        if code == 413 && shutdown == 0 {
                            // A rejected upload can still be arriving. Closing immediately
                            // can reset the connection before the client reads the 413.
                            async scope discard until time::after_ms(250) {
                                var left = 2 * userapi::max_body;
                                while left > 0 {
                                    match await net::read_some(peer, min(left, 4096)) {
                                        Data data => { left -= data.len; },
                                        _ => { return; },
                                    }
                                }
                            }
                        }
                        return;
                    }
                },
                _ => { return; },
            }
            active[slot] = -1;
        }
    }
}

async fn handle(peer: linear net::Socket) {
    defer closed += 1;
    let slot = reserve();
    defer active[slot] = 0;
    async scope group {
        let expires = time::after_ms(settings::config.connection_ms);
        let client = group.spawn(exchange(take peer, slot, expires));
        // A timed-out child terminates just this connection.
        if await task::select(task::finished(client), time::ready_at(expires)) != 0 {
            task::request_cancel(client);
        }
    }
    if active[slot] > 0 { await work::retire(active[slot]); }
    if events::failed || active[slot] == work::failed_id { task::fail(-1); }
}

async fn serve(limit: i64) -> i64 {
    async scope clients {
        match await net::listen(net::loopback(0)) {
            Opened listener => {
                defer net::close(take listener);
                let address = net::local_addr(listener);
                if address.family != 4 || address.port == 0 { return -1; }
                port = address.port;
                events::lifecycle("ready", 0, 0);
                if events::failed { return -1; }
                print("READY ", port);
                if !flush_stdout_checked() { return -1; }
                while limit == 0 || accepted < limit {
                    await task::select(clients.below(settings::config.clients));
                    match await net::accept(listener) {
                        Opened peer => {
                            accepted += 1;
                            peak = max(peak, accepted - closed);
                            clients.launch(handle(take peer));
                        },
                        OpenError code => { return code; },
                    }
                }
            },
            OpenError code => { return code; },
        }
    }
    return 0;
}

async fn supervised(limit: i64) -> i64 {
    if limit != 0 { return await serve(limit); }
    let armed = io::enable_stop();
    if armed < 0 { return armed; }
    async scope group {
        let stop = group.spawn(io::wait_stop());
        let service = group.spawn(serve(0));
        if await task::select(task::finished(stop), task::finished(service)) == 0 {
            events::stopping = true;
            events::lifecycle("stopping", work::started - work::reaped, work::waiting());
            task::request_cancel(service);
            return await task::join(take stop);
        }
        task::request_cancel(stop);
        return await task::join(take service);
    }
}

fn main() {
    settings::parse();
    let argv = args();
    let limit = settings::config.limit;
    work::trace = settings::config.trace;
    work::stats = settings::config.stats;
    if !events::open(argv[1]) { settings::invalid("log"); }
    let status = userstore::init(argv[1]);
    if status.code != 0 { write_stderr(str("userd: cannot initialize database (", status.code, ")\n")); exit(1); }
    work::start();
    let outcome = task::run(supervised(limit));
    let pending = work::started - work::reaped;
    if work::trace && pending > 0 { write_stderr(str("DRAIN ", pending, "\n")); }
    work::drain();
    events::lifecycle("drained", work::started - work::reaped, work::waiting());
    if events::failed || closed != accepted { exit(1); }
    match outcome {
        Completed result => {
            if result.value < 0 { write_stderr(str("userd: service error ", result.value, "\n")); exit(1); }
            print("STOP ", accepted, " ", closed, " ", work::started, " ", work::reaped, " ", work::abandoned, " ", peak, " ", work::peak);
            if !flush_stdout_checked() || closed != accepted { exit(1); }
        },
        _ => { write_stderr("userd: service interrupted\n"); exit(1); },
    }
}

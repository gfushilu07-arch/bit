// Synthetic profiles only. Bind a dynamic port on IPv4 loopback.
import datetime;
import http1server;
import io;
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

async fn exchange(peer: linear net::Socket, id: i64, deadline: task::Instant) {
    defer net::close(take peer);
    var r = http1server::Request { body_limit: userapi::max_body };
    while r.state == http1server::State.More {
        match await net::read_some(peer) {
            Data data => { http1server::feed_request(r, data.bytes[..data.len]); },
            Eof => {
                if r.head.text.len == 0 { return; }
                http1server::finish_request(r);
            },
            ReadError => { return; },
        }
    }
    let decision = route::dispatch(r, port);
    var reply = userapi::Reply { result: decision.result };
    if decision.result == userapi::Result.Ok {
        reply = await work::respond(id, decision.command, deadline.ns);
    }
    let code = if r.state == http1server::State.Done { userapi::status(reply.result) } else { http1server::error_status(r.state) };
    var body: u8[..1024] = [];
    body.append(userapi::body(reply));
    let wire, ok = http1server::json_response(code, body, datetime::now(), decision.allow);
    if !ok { return; }
    let n = if http1server::method(r) == "HEAD" { wire.len - body.len } else { wire.len };
    match await net::write_all(peer, wire[..n]) {
        Written => { await net::shutdown_write(peer); },
        _ => {},
    }
}

async fn handle(peer: linear net::Socket, id: i64, deadline: task::Instant) {
    defer closed += 1;
    async scope group {
        let client = group.spawn(exchange(take peer, id, deadline));
        if await task::select(task::finished(client), time::ready_at(deadline)) != 0 {
            task::request_cancel(client);
        }
    }
    await work::retire(id);
}

async fn serve(limit: i64) -> i64 {
    async scope clients {
        match await net::listen(net::loopback(0)) {
            Opened listener => {
                defer net::close(take listener);
                let address = net::local_addr(listener);
                if address.family != 4 || address.port == 0 { return -1; }
                port = address.port;
                print("READY ", port);
                if !flush_stdout_checked() { return -1; }
                while limit == 0 || accepted < limit {
                    await task::select(clients.below(max_clients));
                    match await net::accept(listener) {
                        Opened peer => {
                            accepted += 1;
                            peak = max(peak, accepted - closed);
                            clients.launch(handle(take peer, accepted, time::after_ms(4000)));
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
            task::request_cancel(service);
            return await task::join(take stop);
        }
        task::request_cancel(stop);
        return await task::join(take service);
    }
}

fn invalid() {
    write_stderr("usage: userd DATABASE [--trace] [--db-stats] [positive-connection-count]\n");
    exit(2);
}

fn main() {
    let argv = args();
    if argv.len < 2 || argv[1].len == 0 || starts_with(argv[1], "--") { invalid(); }
    var limit = 0;
    for i in 2..argv.len {
        if argv[i] == "--trace" && !work::trace { work::trace = true; continue; }
        if argv[i] == "--db-stats" && !work::stats { work::stats = true; continue; }
        let n, ok = parse_uint(argv[i]);
        if !ok || n == 0 || n > 2147483647 || limit != 0 { invalid(); }
        limit = n as i64;
    }
    let status = userstore::init(argv[1]);
    if status.code != 0 { write_stderr(str("userd: cannot initialize database (", status.code, ")\n")); exit(1); }
    work::start();
    let outcome = task::run(supervised(limit));
    work::drain();
    match outcome {
        Completed result => {
            if result.value < 0 { write_stderr(str("userd: service error ", result.value, "\n")); exit(1); }
            print("STOP ", accepted, " ", closed, " ", work::started, " ", work::reaped, " ", work::abandoned, " ", peak, " ", work::peak);
            if !flush_stdout_checked() || closed != accepted { exit(1); }
        },
        _ => { write_stderr("userd: service interrupted\n"); exit(1); },
    }
}

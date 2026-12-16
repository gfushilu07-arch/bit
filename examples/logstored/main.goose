// Read-only loopback companion to the logstore CLI.
import datetime;
import http1server;
import io;
import logstore;
import net;
import os;
import queries;
import route;
import std;
import task;
import time;

const usage = "usage: logstored DATABASE [--trace] [positive-request-count]\n";
const max_clients = 4;
var accepted: i64 = 0;
var closed:   i64 = 0;
var port:     u16 = 0;

fn respond(p: const http1server::Parser&, id: i64) -> i64, i64 {
    if p.state != http1server::State.Done { return http1server::error_status(p.state), -1; }
    let r = route::parse(http1server::target(p), http1server::host(p), port);
    if r.action == route::Action.Bad { return 400, -1; }
    if r.action == route::Action.Missing { return 404, -1; }
    if r.action == route::Action.Health { return 200, -1; }
    let slot = queries::start(id, r);
    if slot < 0 { return 503, -1; }
    return 200, slot;
}

async fn exchange(peer: linear net::Socket, id: i64) {
    defer net::close(take peer);
    var p = http1server::Parser {};
    while p.state == http1server::State.More {
        match await net::read_some(peer) {
            Data data => { http1server::feed(p, data.bytes[..data.len]); },
            Eof => {
                if p.text.len == 0 { return; }
                http1server::finish(p);
            },
            ReadError => { return; },
        }
    }
    let initial, slot = respond(p, id);
    var code = initial;
    var body: u8[..32] = [];
    if slot >= 0 {
        let result = await queries::wait(slot);
        code = result.status;
        if code == 200 { body.append(str(result.count, "\n")); }
    } else if code == 200 { body.append("ok\n"); }
    let wire, ok = http1server::response(code, body, datetime::now());
    if !ok { return; }
    match await net::write_all(peer, wire) {
        Written => { await net::shutdown_write(peer); },
        _ => {},
    }
}

async fn handle(peer: linear net::Socket, id: i64, deadline: task::Instant) {
    defer closed += 1;
    async scope group {
        let client = group.spawn(exchange(take peer, id));
        let winner = await task::select(task::finished(client), time::ready_at(deadline));
        if winner != 0 { task::request_cancel(client); }
    }
    await queries::retire(id);
}

async fn serve(limit: i64) -> i64 {
    // End the listener's lifetime before waiting for admitted clients.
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
                            let deadline = time::after_ms(4000);
                            accepted += 1;
                            if queries::trace { write_stderr(str("ACCEPT ", accepted, "\n")); }
                            clients.launch(handle(take peer, accepted, deadline));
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
    if armed < 0 { write_stderr("logstored: cannot enable stop notifications\n"); return armed; }
    async scope group {
        let stop = group.spawn(io::wait_stop());
        let service = group.spawn(serve(0));
        let winner = await task::select(task::finished(stop), task::finished(service));
        if winner == 0 {
            task::request_cancel(service);
            return await task::join(take stop);
        } else {
            task::request_cancel(stop);
            return await task::join(take service);
        }
    }
}

fn invalid() { write_stderr(usage); exit(2); }
fn main() {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" { write_stdout(usage); return; }
    if argv.len < 2 || argv[1].len == 0 { invalid(); }
    var limit = 0;
    for i in 2..argv.len {
        if argv[i] == "--trace" && !queries::trace { queries::trace = true; continue; }
        let n, valid = parse_uint(argv[i]);
        if !valid || n == 0 || n > 2147483647 || limit != 0 { invalid(); }
        limit = n as i64;
    }
    let probe = logstore::check_counts(argv[1]);
    if probe.code != 0 {
        write_stderr(str("logstored: cannot query database (", probe.code, ")\n"));
        exit(1);
    }
    qlimit<queries::Reply>(queries::capacity);
    let outcome = task::run(supervised(limit));
    queries::drain();
    match outcome {
        Completed result => {
            if result.value < 0 { write_stderr(str("logstored: service error ", result.value, "\n")); exit(1); }
            print("STOP ", accepted, " ", closed, " ", queries::started, " ", queries::reaped, " ", queries::dropped);
            if !flush_stdout_checked() || closed != accepted { exit(1); }
        },
        Failed e => { write_stderr(str("logstored: task failed ", e.code, "\n")); exit(1); },
        Cancelled => { write_stderr("logstored: cancelled\n"); exit(1); },
    }
}

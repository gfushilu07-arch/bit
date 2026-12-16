// Bounded JSON messages over HTTP/1.1. No TLS, SQLite or runtime plugin.
namespace httpclient;
import http1;
import net;
import std;
import task;
import time;
import url;

enum Method { Get, Post, Put, Delete }
enum Error { Ok, Invalid, Connect, Empty, Write, Read, Protocol, Deadline, Redirect, Certificate, Transport }
struct Policy { redirects: i64 = 0, retries: i64 = 0, timeout_ms: i64 = 5000 }
struct Request {
    method:        Method     = Method.Get,
    address:       u8[..2048] = [],
    body:          u8[..4096] = [],
    authorization: u8[..512]  = [],
}
struct Origin { host: u8[..254] = [], port: u16 = 0, secure: bool = false }
struct Reply {
    error:    Error      = Error.Ok,
    status:   i64        = 0,
    body:     u8[..8192] = [],
    location: u8[..2048] = [],
    close:    bool       = false,
    unknown:  bool       = false,
}
const max_batch = 4;
struct Batch { requests: Request[..max_batch] = [] }
struct Results { replies: Reply[..max_batch] = [], error: Error = Error.Ok, unknown: bool = false }

fn make(method: Method, address: const u8[:], body: const u8[:] = "", authorization: const u8[:] = "") -> Request {
    var r = Request { method: method };
    if address.len > 2048 || body.len > 4096 || authorization.len > 512 { return r; }
    r.address.append(address);
    r.body.append(body);
    r.authorization.append(authorization);
    return r;
}
fn origin(r: const Request&) -> Origin {
    var o = Origin {};
    let v, err = url::parse(r.address);
    if err.kind != url::Kind.Ok || v.has_fragment || v.ipv6 || v.host.len > 254 ||
       ((r.method == Method.Get || r.method == Method.Delete) && r.body.len != 0) { return o; }
    for c in r.authorization { if c < 32 || c > 126 { return o; } }
    o.host.append(v.host);
    o.port = v.port;
    o.secure = http1::equal_name(v.scheme, "https");
    return o;
}
fn same(a: const Origin&, b: const Origin&) -> bool {
    return a.port != 0 && a.secure == b.secure && a.port == b.port && http1::equal_name(a.host, b.host);
}
fn encode(r: const Request&, keep: bool) -> u8[..8192] {
    var wire: u8[..8192] = [];
    let o = origin(r);
    if o.port == 0 { return wire; }
    let view, err = url::parse(r.address);
    var target: u8[>..] = [];
    target.append(if view.path.len == 0 { "/" } else { view.path });
    url::append_query(target, view);
    let method = match r.method { Get => "GET", Post => "POST", Put => "PUT", Delete => "DELETE" };
    let data = http1::json_request(method, o.host, o.port, target, r.body, r.authorization, keep);
    if data.len <= 8192 { wire.append(data); }
    return wire;
}

fn result(p: const http1::Bounded&, interim: i64) -> Reply {
    if p.state != http1::State.Done || p.status < 200 || interim > http1::max_interim {
        return Reply { error: Error.Protocol };
    }
    var r = Reply { status: p.status, close: p.phase == http1::Phase.CloseBody };
    r.body.append(p.body);
    var location = false;
    for f in p.fields {
        let name = p.text[f.start..f.colon];
        let value = p.text[f.value..f.end];
        if http1::equal_name(name, "connection") && !http1::equal_name(value, "keep-alive") { r.close = true; }
        if http1::equal_name(name, "location") {
            if location || value.len > 2048 { return Reply { error: Error.Protocol }; }
            r.location.append(value);
            location = true;
        }
    }
    return r;
}
fn decode(wire: const u8[:]) -> Reply {
    var p = http1::Bounded {};
    var hints = 0;
    if http1::feed_final(p, wire, hints) != wire.len { return Reply { error: Error.Protocol }; }
    http1::finish(p);
    return result(p, hints);
}

fn failure(e: Error, method: Method) -> Reply {
    return Reply { error: e, unknown: method != Method.Get && e != Error.Invalid && e != Error.Connect };
}
fn stop(results: Results&, error: Error, method: Method) {
    results.error = error;
    results.unknown = failure(error, method).unknown;
}
async fn exchange(peer: linear net::Socket, batch: Batch, prior: Results) -> Results {
    defer net::close(take peer);
    var out = prior;
    while out.replies.len < batch.requests.len {
        let i = out.replies.len;
        let request = batch.requests[i];
        let wire = encode(request, i + 1 < batch.requests.len);
        if wire.len == 0 { out.error = Error.Invalid; return out; }
        match await net::write_all<u8[8192]>(peer, wire) {
            Written => {},
            _ => { stop(out, Error.Write, request.method); return out; },
        }
        var p = http1::Bounded {};
        var hints = 0;
        while p.state == http1::State.More {
            match await net::read_some(peer) {
                Data part => {
                    let n = http1::feed_final(p, part.bytes[..part.len], hints);
                    if n != part.len { stop(out, Error.Protocol, request.method); return out; }
                },
                Eof => {
                    if p.consumed == 0 && hints == 0 { stop(out, Error.Empty, request.method); return out; }
                    http1::finish(p);
                },
                ReadError => { stop(out, Error.Read, request.method); return out; },
            }
        }
        let reply = result(p, hints);
        if reply.error != Error.Ok { stop(out, reply.error, request.method); return out; }
        out.replies.push(reply);
        if reply.close { break; }
    }
    return out;
}

// A batch is sequential. Only proceed to a new request after a complete
// response. Explicit close on a complete reply permits a fresh connection.
async fn run_until(batch: Batch, deadline: task::Instant) -> Results {
    if batch.requests.len == 0 { return Results { error: Error.Invalid }; }
    let o = origin(batch.requests[0]);
    for i in batch.requests.len {
        let target = origin(batch.requests[i]); if o.secure || !same(o, target) { return Results { error: Error.Invalid }; }
    }
    var out = Results {};
    async scope scope1 until deadline {
        while out.replies.len < batch.requests.len {
            match await net::connect(o.host, o.port) {
                Opened peer => { out = await exchange(take peer, batch, out); },
                OpenError code => { out.error = Error.Connect; },
            }
            if out.error != Error.Ok { break; }
        }
    }
    return out;
}
fn one(r: Request, deadline: task::Instant) -> Reply {
    var batch = Batch {};
    batch.requests.push(r);
    match task::run(run_until(batch, deadline)) {
        Completed result => {
            if result.value.error != Error.Ok {
                return Reply { error: result.value.error, unknown: result.value.unknown };
            }
            return result.value.replies[0];
        },
        Cancelled => { return failure(Error.Deadline, r.method); },
        Failed => { return failure(Error.Transport, r.method); },
    }
}
fn redirects(status: i64) -> bool {
    return status == 301 || status == 302 || status == 303 || status == 307 || status == 308;
}

fn follow<F>(initial: Request, policy: Policy) -> Reply {
    if policy.timeout_ms < 1 || policy.timeout_ms > 60000 || policy.redirects < 0 || policy.redirects > 5 ||
       policy.retries < 0 || policy.retries > 2 || origin(initial).port == 0 { return Reply { error: Error.Invalid }; }
    let deadline = time::after_ms(policy.timeout_ms);
    var req = initial;
    var visited: u8[..2048][..6] = [];
    visited.push(req.address);
    var retries = policy.retries;
    loop {
        if time::now_ns() >= deadline.ns { return failure(Error.Deadline, req.method); }
        let reply = F(req, deadline);
        if time::now_ns() >= deadline.ns { return failure(Error.Deadline, req.method); }
        // No write, including PUT and DELETE, is ever replayed.
        if req.method != Method.Get { return reply; }
        if retries > 0 && (reply.error == Error.Connect || reply.error == Error.Empty) {
            retries -= 1;
            continue;
        }
        if reply.error != Error.Ok || policy.redirects == 0 || !redirects(reply.status) { return reply; }
        if visited.len > policy.redirects || reply.location.len == 0 { return Reply { error: Error.Redirect }; }
        let base, err = url::parse(req.address);
        let address, resolved = url::resolve(base, reply.location);
        if resolved.kind != url::Kind.Ok || address.len > 2048 { return Reply { error: Error.Redirect }; }
        for seen in visited { if seen == address { return Reply { error: Error.Redirect }; } }
        let prev = origin(req);
        var next = make(Method.Get, address);
        let dest = origin(next);
        if dest.port == 0 || dest.secure != prev.secure { return Reply { error: Error.Redirect }; }
        if same(prev, dest) { next.authorization = req.authorization; }
        visited.push(next.address);
        req = next;
    }
}
fn request(req: Request, policy: Policy = Policy {}) -> Reply {
    if origin(req).secure { return Reply { error: Error.Invalid }; }
    return follow(req, policy) { r, deadline => one(r, deadline) };
}

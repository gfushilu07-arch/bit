// One request per invocation. Never retry or redirect a mutation.
namespace userctl;
import httpclient;
import json;
import os;
import std;
import userapi;

const usage = "usage: userctl PORT (health | ready | create ID NAME | get ID | update ID VERSION NAME | delete ID)\n";

struct Operation {
    expected: i64                 = 0,
    profile:  userapi::Profile    = userapi::Profile {},
    request:  httpclient::Request = httpclient::Request {},
}

fn number(s: const u8[:]) -> i64 {
    let n, ok = parse_uint(s);
    if !ok || n > userapi::max_number || str(n) != s { return 0; }
    return n as i64;
}

fn parse<A>(a: A) -> Operation {
    if a.len < 3 { return Operation {}; }
    let port = number(a[1]);
    if port == 0 || port > 65535 { return Operation {}; }
    let base = str("http://127.0.0.1:", port);
    let verb = a[2];
    if a.len == 3 && (verb == "health" || verb == "ready") {
        return Operation { expected: 200, request: httpclient::make(httpclient::Method.Get, str(base, "/", verb)) };
    }
    if a.len < 4 { return Operation {}; }
    var profile = userapi::Profile { id: number(a[3]) };
    if !userapi::number(profile.id) { return Operation {}; }
    let path = str(base, "/users/", profile.id);
    if a.len == 4 && (verb == "get" || verb == "delete") {
        let method = if verb == "get" { httpclient::Method.Get } else { httpclient::Method.Delete };
        return Operation { expected: if verb == "get" { 200 } else { 204 }, profile: profile,
                           request: httpclient::make(method, path) };
    }
    let creating = verb == "create" && a.len == 5;
    if !creating && !(verb == "update" && a.len == 6) { return Operation {}; }
    let name = a[a.len - 1];
    if !userapi::valid_name(name) { return Operation {}; }
    profile.name.append(name);
    if !creating {
        profile.version = number(a[4]);
        if !userapi::number(profile.version) { return Operation {}; }
    }
    var body: u8[>..] = "{";
    if creating { body.append(str("\"id\":", profile.id, ",")); }
    body.append("\"name\":");
    json::format_string(body, name);
    if !creating { body.append(str(",\"version\":", profile.version)); }
    body.push('}');
    let method = if creating { httpclient::Method.Post } else { httpclient::Method.Put };
    let address = if creating { str(base, "/users") } else { str(path) };
    return Operation { expected: if creating { 201 } else { 200 }, profile: profile,
                       request: httpclient::make(method, address, body) };
}

// Only print responses matching the service's canonical byte contract.
fn valid(op: const Operation&, reply: const httpclient::Reply&) -> bool {
    if reply.status >= 400 {
        for r in [userapi::Result.Invalid, userapi::Result.BadId, userapi::Result.BadName,
                  userapi::Result.BadVersion, userapi::Result.NotFound, userapi::Result.Method,
                  userapi::Result.Duplicate, userapi::Result.Conflict, userapi::Result.TooLarge,
                  userapi::Result.MediaType, userapi::Result.Busy, userapi::Result.Unknown, userapi::Result.Failure] {
            if reply.status == userapi::status(r) && reply.body == userapi::body(userapi::Reply { result: r }) { return true; }
        }
        return false;
    }
    if reply.status != op.expected { return false; }
    if op.expected == 204 { return reply.body.len == 0; }
    if op.profile.id == 0 { return reply.body == userapi::body(userapi::Reply { result: userapi::Result.Healthy }); }
    var p = op.profile;
    if op.request.method == httpclient::Method.Get {
        var nodes:   json::Node[>..] = [];
        var strings: u8[>..]         = [];
        let root, err = json::parse(reply.body, nodes, strings);
        guard root else { return false; }
        let name, ok = json::as_string(json::member(root, "name"));
        let version, found = json::as_i64(json::member(root, "version"));
        if !ok || !found || !userapi::valid_name(name) || !userapi::number(version) { return false; }
        p.name.append(name);
        p.version = version;
    } else {
        p.version += 1;
        if !userapi::number(p.version) { return false; }
    }
    return reply.body == userapi::body(userapi::Reply { result: userapi::Result.Ok, profile: p });
}

fn uncertain(id: i64) -> i64 {
    write_stderr(str("userctl: write outcome unknown; check get ", id, " before retrying\n"));
    return 3;
}
fn command(a: u8[:][:]) -> i64 {
    if a.len == 2 && a[1] == "--help" { print(usage[..usage.len - 1]); return 0; }
    let op = parse(a);
    if op.expected == 0 { write_stderr(usage); return 2; }
    let reply = httpclient::request(op.request);
    if reply.error != httpclient::Error.Ok {
        if reply.unknown { return uncertain(op.profile.id); }
        write_stderr(str("userctl: ", reply.error, "\n"));
        return 1;
    }
    let write = op.request.method != httpclient::Method.Get;
    if !valid(op, reply) {
        if write { return uncertain(op.profile.id); }
        write_stderr("userctl: invalid response\n");
        return 1;
    }
    if reply.body.len == 0 { print(reply.status); }
    else { print(reply.status, " ", reply.body); }
    if !flush_stdout_checked() { return 1; }
    if write && (reply.status == 504 || reply.status == 500) { return uncertain(op.profile.id); }
    return if reply.status == op.expected { 0 } else { 1 };
}

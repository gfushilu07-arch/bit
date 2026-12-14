// One verified HTTPS GET. Emit a single top-level member as JSON, without reformatting it.
namespace getjson;
import http1;
import json;
import os;
import task;
import time;
import tls;

const usage = "usage: getjson HOST PORT CA.pem /PATH[?QUERY] FIELD [DEADLINE_MS]\n";
const max_body = 1048576;
const max_wire = max_body + 65536;
const max_interim = 8;

fn fail(message: const u8[:]) -> i64 {
    write_stderr(str("getjson: ", message, "\n"));
    return 1;
}

fn valid_host(host: const u8[:]) -> bool {
    if host.len == 0 || host.len > 253 { return false; }
    var size: i64 = 0;
    var dash = false;
    for c in host {
        if c == '.' {
            if size == 0 || dash { return false; }
            size = 0;
        } else {
            dash = c == '-';
            if !ascii::is_alnum(c) && !(dash && size > 0) { return false; }
            size += 1;
            if size > 63 { return false; }
        }
    }
    return size > 0 && !dash;
}

// Already encoded origin-form. The target cannot introduce headers or a URI fragment.
fn valid_target(s: const u8[:]) -> bool {
    if s.len == 0 || s.len > 8192 || s[0] != '/' { return false; }
    var i: i64 = 0;
    while i < s.len {
        let c = s[i];
        if c == '%' {
            if i + 2 >= s.len || ascii::hex_value(s[i + 1]) < 0 || ascii::hex_value(s[i + 2]) < 0 { return false; }
            i += 3;
            continue;
        }
        if !ascii::is_alnum(c) {
            var allowed = false;
            for b in "-._~!$&'()*+,;=:@/?" { if b == c { allowed = true; break; } }
            if !allowed { return false; }
        }
        i += 1;
    }
    return true;
}

fn request(host: const u8[:], port: u16, target: const u8[:]) -> u8[>..] {
    return str("GET ", target, " HTTP/1.1\r\nHost: ", host, ":", port,
               "\r\nAccept: application/json\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n");
}

// each_member checks escape syntax and returns the spelling inside the quotes.
fn matches(key: const u8[:], field: const u8[:]) -> bool {
    // JSON escapes never shorten the spelling and use at most six bytes
    // per decoded UTF-8 byte. Avoid allocating for unrelated long keys.
    if key.len < field.len || key.len > field.len * 6 { return false; }
    for c in key {
        if c == '\\' {
            let quoted = str("\"", key, "\"");
            var r = json::reader(quoted);
            var scratch: u8[>..] = [];
            let name = json::read_string(r, scratch);
            return json::finish(r) && name == field;
        }
    }
    return key == field;
}

enum Selection { Found, Invalid, Missing, Duplicate }

// Validate the entire document, even after finding the requested value.
// Keep offsets only. Decimal spelling, string escapes and nested values survive intact.
fn select_value(body: const u8[:], field: const u8[:]) -> Selection, const u8[:] {
    if !utf8::valid(body) { return Selection.Invalid, ""; }
    var r = json::reader(body);
    var count: i64 = 0;
    var start: i64 = 0;
    var end:   i64 = 0;
    json::each_member(r) { key =>
        let wanted = matches(key, field);
        if wanted {
            json::peek(r);
            start = r.pos;
            count += 1;
        }
        json::skip(r);
        if wanted { end = r.pos; }
    };
    if !json::finish(r) { return Selection.Invalid, ""; }
    if count == 0 { return Selection.Missing, ""; }
    if count != 1 { return Selection.Duplicate, ""; }
    return Selection.Found, body[start..end];
}

// Separate transport lifetime from parsing. The socket and TLS handle have
// both been released before anyone can inspect the reply.
fn fetch(host: const u8[:], port: u16, ca_path: const u8[:], target: const u8[:],
         deadline: task::Instant, wire: u8[>..]&) -> i64 {
    var roots: u8[>..] = [];
    let n = read_file(ca_path, 0, max_body + 1, roots);
    if n <= 0 || n > max_body { return fail("cannot read CA within 1 MiB"); }
    if time::now_ns() >= deadline.ns { return fail("preparation timed out"); }
    let data = request(host, port, target);
    let client = tls::open(host, roots, data, max_wire);
    defer tls::close(client);
    if time::now_ns() >= deadline.ns { return fail("preparation timed out"); }
    if client.error != 0 { return fail(tls::reason(client.error)); }
    match task::run(tls::request_until(client, port, deadline)) {
        Completed r => {
            if r.value.code == tls::too_large { return fail("response exceeds wire limit"); }
            if r.value.code != 0 { return fail(tls::reason(r.value.code)); }
        },
        Cancelled c => {
            if c.reason == task::DEADLINE { return fail(tls::timeout_reason(client)); }
            return fail("request cancelled");
        },
        Failed => { return fail("executor failed"); },
    }
    if time::now_ns() >= deadline.ns { return fail("response timed out"); }
    if !tls::response(client, wire) { return fail("incomplete TLS response"); }
    return 0;
}

fn response(wire: const u8[:], field: const u8[:], deadline: task::Instant) -> i64 {
    var offset: i64 = 0;
    for i in max_interim + 1 {
        if time::now_ns() >= deadline.ns { return fail("response timed out"); }
        var p = http1::Parser { limits: http1::Limits { body_bytes: max_body, framing_bytes: 32768 } };
        offset += http1::feed(p, wire[offset..]);
        let parsed = http1::finish(p);
        if time::now_ns() >= deadline.ns { return fail("response timed out"); }
        if parsed != http1::State.Done { return fail(str("HTTP ", parsed)); }
        if p.status < 200 { continue; }
        if offset != wire.len { return fail("trailing HTTP bytes"); }
        // We never issue a Range request. A complete JSON value may still
        // be just a fragment of a different representation (RFC 9110 §15.3.7).
        if p.status == 206 { return fail("unexpected HTTP partial content"); }
        if p.status >= 300 { return fail(str("HTTP status ", p.status)); }
        if p.body.len == 0 { return fail("empty response body"); }
        let state, value = select_value(p.body, field);
        if time::now_ns() >= deadline.ns { return fail("response timed out"); }
        match state {
            Invalid => { return fail("invalid JSON object"); },
            Missing => { return fail("field not found"); },
            Duplicate => { return fail("duplicate field"); },
            Found => {
                write_stdout(value);
                write_stdout("\n");
                if !flush_stdout_checked() { return fail("cannot write stdout"); }
                return 0;
            },
        }
    }
    return fail("too many informational responses");
}

fn get(host: const u8[:], port: u16, ca_path: const u8[:], target: const u8[:],
       field: const u8[:], timeout_ms: i64) -> i64 {
    if !valid_host(host) || port == 0 || !valid_target(target) || !utf8::valid(field) ||
       timeout_ms < 1 || timeout_ms > 60000 { write_stderr(usage); return 2; }
    let deadline = time::after_ms(timeout_ms);
    var wire: u8[>..] = [];
    let rc = fetch(host, port, ca_path, target, deadline, wire);
    if rc != 0 { return rc; }
    return response(wire, field, deadline);
}

fn command() -> i64 {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" {
        write_stdout(usage);
        if !flush_stdout_checked() { return 1; }
        return 0;
    }
    if argv.len < 6 || argv.len > 7 { write_stderr(usage); return 2; }
    let port, ok = parse_uint(argv[2]);
    let ms, valid = parse_uint(if argv.len == 7 { argv[6] } else { "5000" });
    if !ok || port > 65535 || !valid || ms > 60000 { write_stderr(usage); return 2; }
    return get(argv[1], port as u16, argv[3], argv[4], argv[5], ms as i64);
}

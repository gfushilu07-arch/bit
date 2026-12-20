import os;
import task;
import time;
import tls;

// Both active sessions need their PSA keys to read the next record.
// Exercise failed creation and a real release while they are suspended.
fn check_cleanup() {
    let bad = tls::open("localhost", "invalid", "unused", 16);
    defer tls::close(bad);
    assert(bad.error == -8 && tls::live_sessions() == 2);
    var roots: u8[>..] = [];
    let n = read_file(args()[3], 0, 1048576, roots);
    assert(n > 0);
    let spare = tls::open("localhost", roots, "", 0);
    defer tls::close(spare);
    assert(spare.error == 0 && tls::live_sessions() == 3);
}

// The server withholds B's suffix until A has closed its TCP socket.
async fn pair(a: tls::Client, b: tls::Client, p: u16, q: u16) -> i32 {
    async scope g until time::after_ms(8000) {
        let first = g.spawn(tls::request(a, p, 7000));
        let second = g.spawn(tls::request(b, q, 7000));
        while tls::progress(a).received == 0 || tls::progress(b).received == 0 {
            await time::sleep_ms(1);
        }
        assert(tls::progress(a).sent == 5 && tls::progress(b).sent == 6);
        check_cleanup();
        assert(tls::live_sessions() == 2);
        task::request_cancel(first);
        let done = await task::join(take second);
        return done.code;
    }
    return -1;
}

fn check(reply: u8[>..]&) -> u64, u64 {
    let argv = args();
    let p, ok = parse_uint(argv[1]);
    let q, valid = parse_uint(argv[2]);
    assert(ok && valid);
    var roots: u8[>..] = [];
    let n = read_file(argv[3], 0, 1048576, roots);
    assert(n > 0);
    let a = tls::open("localhost", roots, "alpha", 16);
    defer tls::close(a);
    assert(a.error == 0);
    let b = tls::open("localhost", roots, "bravo!", 16);
    defer tls::close(b);
    assert(b.error == 0 && tls::live_sessions() == 2);
    match task::run(pair(a, b, p as u16, q as u16)) {
        Completed result => { assert(result.value == 0); },
        _ => { abort("failed pair"); },
    }
    let pa = tls::progress(a);
    let pb = tls::progress(b);
    assert(pa.stage == 3 && pa.received == 1 && pa.sent == 5);
    assert(pb.stage == 4 && pb.received == 6 && pb.sent == 6);
    assert(!tls::response(a, reply) && reply.len == 0);
    assert(tls::response(b, reply) && reply == "second");
    match task::run(tls::request(b, q as u16, 1000)) {
        Completed result => { assert(result.value.code == tls::invalid); },
        _ => { abort("expected used session"); },
    }
    return a.ticket, b.ticket;
}

// Exercise the adapter's opaque IDs, never an address into a freed session.
fn check_stale(ticket: u64) {
    var byte: u8 = 42;
    assert(tls::copy_reply(ticket, 0, byte, 1) == tls::invalid && byte == 42);
    assert(tls::feed(ticket, byte, 1) == tls::invalid);
    assert(tls::release(ticket) == tls::invalid);
}

// The peer sends the same six bytes in one or two TLS records.
fn check_limit(port: const u8[:], limit: i64, cancelled: u64, completed: u64) {
    let number, ok = parse_uint(port);
    assert(ok);
    var roots: u8[>..] = [];
    let n = read_file(args()[3], 0, 1048576, roots);
    assert(n > 0);
    let c = tls::open("localhost", roots, "limit", limit);
    defer tls::close(c);
    assert(c.error == 0);
    check_stale(cancelled);
    check_stale(completed);
    assert(tls::live_sessions() == 1);
    match task::run(tls::request(c, number as u16, 5000)) {
        Completed r => { assert(r.value.code == tls::too_large); },
        _ => { abort("expected response limit"); },
    }
    let p = tls::progress(c);
    assert(p.stage == 3 && p.sent == 5 && p.received == limit);
    var out: u8[>..] = [];
    out.append("saved");
    assert(!tls::response(c, out) && out == "saved");
}

fn main() {
    var reply: u8[>..] = [];
    let cancelled, completed = check(reply);
    assert(tls::live_sessions() == 0);
    assert(reply == "second");
    for i in 3 {
        let limit: i64 = if i == 2 { 0 } else { 4 };
        check_limit(args()[4 + i], limit, cancelled, completed);
        assert(tls::live_sessions() == 0);
        assert(reply == "second");
    }
    print("isolated sessions closed");
}

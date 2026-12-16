// One verified TLS request and bounded response on a fresh TCP connection.
namespace tls;
import net;
import task;
import time;

extern "tls" {
    fn create(name: const u8&, size: i32, pem: const u8&, pem_size: i32, data: const u8&, length: i32, limit: i32, token: u64&) -> i32 = "sunbit_tls_create";
    fn release(token: u64) -> i32 = "sunbit_tls_release";
    fn live_sessions() -> i32 = "sunbit_tls_live";
    fn begin(token: u64, name: u8&) -> i32 = "sunbit_tls_begin";
    fn step(token: u64, stage: i32) -> i32 = "sunbit_tls_step";
    fn feed(token: u64, data: const u8&, size: i32) -> i32 = "sunbit_tls_feed";
    fn drain(token: u64, data: u8&, capacity: i32) -> i32 = "sunbit_tls_drain";
    fn counters(token: u64, sent: i32&, received: i32&) -> i32 = "sunbit_tls_progress";
    fn copy_reply(token: u64, offset: i32, dst: u8&, size: i32) -> i32 = "sunbit_tls_copy";
    fn complete(token: u64) -> i32 = "sunbit_tls_complete";
}

struct Client { ticket: u64, error: i32 }
struct Result { code: i32 = 0, transport: i64 = 0, unknown: bool = false }
struct Progress { stage: i32 = 0, sent: i32 = 0, received: i32 = 0 }
const too_large: i32 = -10;
const invalid:   i32 = -11;
const truncated: i32 = -12;
const max_size = 16777220;

// Copy the host, PEM roots and request before any suspension. Always register
// defer close(client), including when client.error reports an opening error.
trusted fn open(host: const u8[:], ca: const u8[:], data: const u8[:], limit: i64) -> linear Client {
    if host.len == 0 || host.len > 254 { return Client { 0, -6 }; }
    if ca.len == 0 || ca.len > 1048576 { return Client { 0, -8 }; }
    if data.len > max_size || limit < 0 || limit > max_size { return Client { 0, too_large }; }
    var pem: u8[>..] = [];
    pem.append(ca);
    pem.push(0);
    var token: u64 = 0;
    var code:  i32 = 0;
    if data.len == 0 {
        code = create(host[0], host.len as i32, pem[0], pem.len as i32, host[0], 0, limit as i32, token);
    } else {
        code = create(host[0], host.len as i32, pem[0], pem.len as i32, data[0], data.len as i32, limit as i32, token);
    }
    return Client { token, code };
}

// Release after the executor has drained all tasks using the session.
trusted fn close(client: linear Client) {
    if client.ticket != 0 {
        let rc = release(client.ticket);
        assert(rc == 0);
    }
}

// Plaintext accepted and received so far, including after cancellation.
fn progress(client: Client) -> Progress {
    var p = Progress {};
    p.stage = counters(client.ticket, p.sent, p.received);
    return p;
}

// Describe where the executor's deadline interrupted this request.
fn timeout_reason(client: Client) -> const u8[:] {
    return match progress(client).stage {
        0 => "connect timed out",
        1 => "handshake timed out",
        2 => "write timed out",
        3 => "read timed out",
        _ => "shutdown timed out",
    };
}

fn reason(code: i32) -> const u8[:] {
    return match code {
        -4 => "untrusted certificate chain",
        -5 => "certificate expired",
        -6 => "certificate hostname mismatch",
        -8 => "invalid CA file",
        -10 => "TLS message exceeds limit",
        -11 => "invalid or already used TLS session",
        -12 => "truncated TLS stream",
        -13 => "cannot connect",
        -14 => "TCP write failed",
        -15 => "TCP read failed",
        -16 => "invalid TCP write progress",
        _ => "TLS protocol error",
    };
}

// Append a complete response only after the peer's close notification and
// the local shutdown have both succeeded. No partial data escapes on error.
fn response(client: Client, out: u8[>..]&) -> bool {
    var block_bytes: u8[4096] = [0; 4096];
    // Verify completion before growing the caller's array. A short copy
    // includes the entire reply, even for a successful empty response.
    var at = copy_reply(client.ticket, 0, block_bytes[0], 4096);
    if at < 0 { return false; }
    let start = out.len;
    out.append(block_bytes[..at]);
    if at < 4096 { return true; }
    // The completed reply is immutable. Copy further pieces directly into
    // the destination while bounding the duration of each backend lock.
    let size = progress(client).received;
    if size < at || size > max_size { out.resize(start, 0); return false; }
    out.resize(start + size, 0);
    while at < size {
        let n = min(65536, size - at);
        if copy_reply(client.ticket, at, out[start + at], n) != n {
            out.resize(start, 0);
            return false;
        }
        at += n;
    }
    return true;
}

async fn exchange(socket: linear net::Socket, id: u64) -> Result {
    defer net::close(take socket);
    var stage:  i32      = 1;
    var cipher: u8[4096] = [0; 4096];
    loop {
        let rc = step(id, stage);
        if rc < 0 && rc != -1 && rc != -2 && rc != -3 && rc != -9 { return Result { code: rc }; }
        let n = drain(id, cipher[0], 4096);
        if n < 0 { return Result { code: n }; }
        if n > 0 {
            match await net::write_all(socket, cipher[..n]) {
                Written => {},
                WriteError e => { return Result { code: -14, transport: e.code, unknown: e.progress == net::Progress.Unknown }; },
                Interrupted => { await task::checkpoint(); return Result { code: invalid }; },
                _ => { return Result { code: -16 }; },
            }
        }
        if rc == -1 {
            match await net::read_some(socket) {
                Data part => {
                    let added = feed(id, part.bytes[0], part.len as i32);
                    if added != 0 { return Result { code: added }; }
                },
                Eof => { return Result { code: truncated }; },
                ReadError e => { return Result { code: -15, transport: e.code }; },
            }
        } else if rc == -3 {
            if stage != 3 { return Result { code: truncated }; }
            stage = 4;
        } else if rc == 0 {
            if stage == 4 { return Result { code: complete(id) }; }
            stage += 1;
        } else if rc == -2 && n == 0 { return Result { code: -16 }; }
    }
}

// Execute once. DNS, connection, handshake, write, read and close share
// a single deadline. The executor keeps cancellation separate from errors.
async fn request(client: Client, port: u16, timeout_ms: i64) -> Result {
    if client.error != 0 { return Result { code: client.error }; }
    if timeout_ms < 1 || timeout_ms > 60000 { return Result { code: invalid }; }
    return await request_until(client, port, time::after_ms(timeout_ms));
}

// Use a deadline already running on the executor's monotonic clock.
async fn request_until(client: Client, port: u16, deadline: task::Instant) -> Result {
    if client.error != 0 { return Result { code: client.error }; }
    if port == 0 { return Result { code: invalid }; }
    async scope g until deadline {
        var name: u8[254] = [0; 254];
        let n = begin(client.ticket, name[0]);
        if n < 0 { return Result { code: n }; }
        match await net::connect(name[..n], port) {
            Opened s => { return await exchange(take s, client.ticket); },
            OpenError code => { return Result { code: -13, transport: code }; },
        }
    }
    return Result { code: invalid };
}

// A fresh verified transport. The empty diagnostic means the whole reply
// was copied and all resources were released. Do not nest task::run.
fn roundtrip(host: const u8[:], port: u16, roots: const u8[:], data: const u8[:], limit: i64,
             deadline: task::Instant, wire: u8[>..]&, code: i32&) -> const u8[:] {
    code = 0;
    let client = open(host, roots, data, limit);
    defer close(client);
    if time::now_ns() >= deadline.ns { return "preparation timed out"; }
    if client.error != 0 { code = client.error; return reason(client.error); }
    match task::run(request_until(client, port, deadline)) {
        Completed r => {
            code = r.value.code;
            if r.value.code == too_large { return "response exceeds wire limit"; }
            if r.value.code != 0 { return reason(r.value.code); }
        },
        Cancelled c => {
            if c.reason == task::DEADLINE { return timeout_reason(client); }
            return "request cancelled";
        },
        Failed => { return "executor failed"; },
    }
    if time::now_ns() >= deadline.ns { return "response timed out"; }
    if !response(client, wire) { return "incomplete TLS response"; }
    return "";
}

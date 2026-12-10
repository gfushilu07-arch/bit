// A verified TLS echo client. Send a u32be length followed by the input file.
// The peer echoes the bytes and sends a TLS close notification.
namespace tls_client;
import net;
import os;
import task;
import time;

extern "tls" {
    fn tls_open(name: const u8&, size: i32, pem: const u8&, pem_size: i32, token: u64&) -> i32 = "sunbit_tls_open";
    fn tls_free(token: u64) = "sunbit_tls_free";
    fn tls_done() = "sunbit_tls_backend_done";
    fn handshake(token: u64) -> i32 = "sunbit_tls_handshake";
    fn write_plain(token: u64, data: const u8&, size: i32) -> i32 = "sunbit_tls_write";
    fn read_plain(token: u64, data: u8&, size: i32) -> i32 = "sunbit_tls_read";
    fn shutdown_tls(token: u64) -> i32 = "sunbit_tls_shutdown";
    fn feed(token: u64, data: const u8&, size: i32) -> i32 = "sunbit_tls_feed";
    fn drain(token: u64, data: u8&, capacity: i32) -> i32 = "sunbit_tls_drain";
}

const usage = "usage: tlsecho HOST PORT CA.pem INPUT DEADLINE_MS\n";
const need_read: i32 = -1;
const need_write: i32 = -2;
const peer_closed: i32 = -3;
const retry_tls: i32 = -9;
const max_input = 16777216;
var hostname: u8[>..] = [];
var request: u8[>..] = [];
var network_message: u8[>..] = [];
var stage = 0; // connect, handshake, write, read, shutdown

fn fail(text: const u8[:]) -> i64 { write_stderr(str("tlsecho: ", text, "\n")); return 1; }
fn tls_reason(code: i32) -> const u8[:] {
    return match code {
        -4 => "untrusted certificate chain",
        -5 => "certificate expired",
        -6 => "certificate hostname mismatch",
        -8 => "invalid CA file",
        _ => "TLS protocol error",
    };
}

// A committed TCP write can deliver its error while cancellation is pending.
// Report the final executor outcome once in run().
fn network_error(text: const u8[:]) -> i64 { network_message.append(text); return 1; }

async fn exchange(socket: linear net::Socket, token: u64) -> i64 {
    defer net::close(take socket);
    stage = 1;
    var sent = 0;
    var received = 0;
    var plain: u8[4096] = [0; 4096];
    var cipher: u8[4096] = [0; 4096];
    loop {
        var rc: i32 = 0;
        if stage == 1 { rc = handshake(token); }
        else if stage == 2 { rc = write_plain(token, request[sent], min(request.len - sent, 4096) as i32); }
        else if stage == 3 { rc = read_plain(token, plain[0], 4096); }
        else { rc = shutdown_tls(token); }
        if rc < 0 && rc != need_read && rc != need_write && rc != peer_closed && rc != retry_tls {
            return network_error(tls_reason(rc));
        }

        let n = drain(token, cipher[0], 4096);
        if n < 0 { return network_error(tls_reason(n)); }
        var flushed = 0;
        while flushed < n {
            match await net::write_some(socket, cipher[flushed..n]) {
                Written w => {
                    if w.count <= 0 || w.count > n - flushed { return network_error("invalid TCP write progress"); }
                    flushed += w.count;
                },
                WriteError => { return network_error("TCP write failed"); },
            }
        }
        if rc == need_read {
            match await net::read_some(socket) {
                Data part => {
                    if feed(token, part.bytes[0], part.len as i32) != 0 { return network_error("invalid TLS input"); }
                },
                Eof => { return network_error("truncated TLS stream"); },
                ReadError => { return network_error("TCP read failed"); },
            }
        } else if rc == peer_closed {
            if stage != 3 || received != request.len - 4 { return network_error("incomplete TLS echo"); }
            stage = 4;
        } else if rc >= 0 {
            if stage == 1 { stage = 2; }
            else if stage == 2 {
                if rc == 0 || rc > request.len - sent { return network_error("invalid TLS write progress"); }
                sent += rc;
                if sent == request.len { stage = 3; }
            } else if stage == 3 {
                if rc == 0 { return network_error("truncated TLS stream"); }
                if rc > request.len - 4 - received { return network_error("extra echo bytes"); }
                for i in rc { if plain[i] != request[4 + received + i] { return network_error("echo mismatch"); } }
                received += rc;
            } else { return 0; }
        }
    }
}

async fn query(token: u64, port: u16, timeout: i64) -> i64 {
    async scope g until time::after_ms(timeout) {
        match await net::connect(hostname, port) {
            Opened s => { return await exchange(take s, token); },
            OpenError code => { return network_error("cannot connect"); },
        }
    }
    return 1;
}

fn run() -> i64 {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" { write_stdout(usage); return 0; }
    if argv.len != 6 { write_stderr(usage); return 2; }
    let port, valid_port = parse_uint(argv[2]);
    let timeout, valid_timeout = parse_uint(argv[5]);
    if !valid_port || port == 0 || port > 65535 || !valid_timeout || timeout == 0 || timeout > 60000 ||
        argv[1].len == 0 || argv[1].len > 254 { write_stderr(usage); return 2; }
    hostname.append(argv[1]);
    var roots: u8[>..] = [];
    let ca_size = read_file(argv[3], 0, 1048577, roots);
    if ca_size <= 0 || ca_size > 1048576 { return fail("cannot read CA file"); }
    roots.append("\0");
    for i in 4 { request.push(0); }
    let n = read_file(argv[4], 0, max_input + 1, request);
    if n < 0 || n > max_input { return fail("cannot read input (limit 16 MiB)"); }
    for i in 4 { request[i] = ((n >> (24 - i * 8)) & 255) as u8; }
    var token: u64 = 0;
    let opened = tls_open(hostname[0], hostname.len as i32, roots[0], roots.len as i32, token);
    if opened != 0 { return fail(tls_reason(opened)); }
    defer tls_free(token);
    match task::run(query(token, port as u16, timeout as i64)) {
        Completed r => { if r.value != 0 { return fail(network_message); } },
        Cancelled => {
            return match stage {
                0 => fail("connect timed out"), 1 => fail("handshake timed out"),
                2 => fail("write timed out"), 3 => fail("read timed out"),
                _ => fail("shutdown timed out"),
            };
        },
        Failed => { return fail("executor failed"); },
    }
    print(n);
    if !flush_stdout_checked() { return fail("cannot write stdout"); }
    return 0;
}
fn command() -> i64 { defer tls_done(); return run(); }

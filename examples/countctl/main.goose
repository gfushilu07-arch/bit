// Send one binary file to countd at an explicit or loopback address and verify its reply.
import binary;
import file;
import net;
import os;
import task;
import time;

const usage = "usage: countctl [--address IP | --host NAME] PORT FILE\n";
const limit: i64 = 65536;
var hostname: u8[>..] = [];
// The input file is closed before connecting. The single network task only reads these bytes.
var payload: u8[>..] = [];

fn error(message: const u8[:]) -> i64 {
    write_stderr(str("countctl: ", message, "\n"));
    return -1;
}

fn load(path: const u8[:]) -> bool {
    match file::open_reader(path) {
        OpenError code => { write_stderr(str("countctl: cannot open ", path, " (", code, ")\n")); return false; },
        Opened reader => {
            var n: i64 = 0;
            while payload.len <= limit {
                n = file::read_into(reader, payload, limit + 1 - payload.len);
                if n <= 0 { break; }
            }
            let closed = file::close(take reader);
            if n < 0 || closed != 0 { error("cannot read input file"); return false; }
            if payload.len > limit { error("file exceeds 65536 bytes"); return false; }
            return true;
        },
    }
}

async fn exchange(peer: linear net::Socket) -> i64 {
    defer net::close(take peer);
    var sent: i64 = 0;
    while sent < payload.len {
        let end = min(sent + 4096, payload.len);
        match await net::write_all(peer, payload[sent..end]) {
            Written n => { sent += n.count; },
            WriteError e => {
                write_stderr(str("countctl: write failed (", e.code, "), confirmed ", sent + e.confirmed, " bytes\n"));
                match e.progress {
                    Unknown => { write_stderr("countctl: final write progress unknown\n"); },
                    Known => {},
                }
                return -1;
            },
            NoProgress => { return error("write made no progress"); },
            InvalidSize => { return error("invalid write size"); },
            Interrupted => { return -1; },
        }
    }
    if await net::shutdown_write(peer) < 0 { return error("cannot finish request"); }
    let reply = await net::read_exact<u8[4]>(peer);
    match reply.status {
        Complete => {},
        Eof => { return error("incomplete reply: no bytes"); },
        Truncated => { return error("incomplete reply: truncated count"); },
        ReadError e => { write_stderr(str("countctl: read failed (", e.code, ")\n")); return -1; },
        InvalidSize => { return error("invalid reply size"); },
    }
    // A complete count alone does not terminate the reply.
    let tail = await net::read_exact<u8[1]>(peer);
    match tail.status {
        Complete => { return error("extra bytes in reply"); },
        Eof => {},
        ReadError e => { write_stderr(str("countctl: read failed (", e.code, ")\n")); return -1; },
        _ => { return error("invalid EOF check"); },
    }
    let value = binary::u32be(reply.bytes, 0);
    if value == 4294967295 { return error("server rejected the file"); }
    if value != sent { return error("server returned a different byte count"); }
    return value;
}

async fn query(address: net::Address) -> i64 {
    async scope g until time::after_ms(5000) {
        if hostname.len != 0 {
            match await net::connect(hostname, address.port) {
                Opened peer => { return await exchange(take peer); },
                OpenError code => { write_stderr(str("countctl: cannot connect to host (", code, ")\n")); return -1; },
            }
        }
        match await net::connect(address) {
            Opened peer => { return await exchange(take peer); },
            OpenError code => { write_stderr(str("countctl: cannot connect (", code, ")\n")); return -1; },
        }
    }
    return -1;
}

fn main() {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" { write_stdout(usage); return; }
    let explicit = argv.len == 5 && argv[1] == "--address";
    let named = argv.len == 5 && argv[1] == "--host";
    if !explicit && !named && argv.len != 3 { write_stderr(usage); exit(2); }
    let port, ok = parse_uint(argv[argv.len - 2]);
    if !ok || port == 0 || port > 65535 { write_stderr(usage); exit(2); }
    var address = net::loopback(port as u16);
    if explicit {
        let parsed, valid = net::parse_ip(argv[2], port as u16);
        if !valid { error("invalid numeric IP address"); exit(2); }
        address = parsed;
    }
    if named {
        if argv[2].len == 0 || argv[2].len > 254 { error("invalid hostname length"); exit(2); }
        hostname.append(argv[2]);
    }
    if !load(argv[argv.len - 1]) { exit(1); }
    match task::run(query(address)) {
        Completed n => {
            if n.value < 0 { exit(1); }
            print(n.value);
            if !flush_stdout_checked() { exit(1); }
        },
        Failed e => { write_stderr(str("countctl: task failed (", e.code, ")\n")); exit(1); },
        Cancelled c => {
            if c.reason == task::DEADLINE { error("request timed out"); }
            else { error("request cancelled"); }
            exit(1);
        },
    }
}

// The length prefix and exact byte comparison belong to this application.
namespace tls_client;
import os;
import task;
import tls;

const usage = "usage: tlsecho HOST PORT CA.pem INPUT DEADLINE_MS\n";
const max_input = 16777216;
fn fail(text: const u8[:]) -> i64 { write_stderr(str("tlsecho: ", text, "\n")); return 1; }

fn command() -> i64 {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" { write_stdout(usage); return 0; }
    if argv.len != 6 { write_stderr(usage); return 2; }
    let port, valid_port = parse_uint(argv[2]);
    let timeout, valid_timeout = parse_uint(argv[5]);
    if !valid_port || port == 0 || port > 65535 || !valid_timeout || timeout == 0 || timeout > 60000 ||
        argv[1].len == 0 || argv[1].len > 254 { write_stderr(usage); return 2; }
    var request: u8[>..] = [];
    var roots:   u8[>..] = [];
    let ca_size = read_file(argv[3], 0, 1048577, roots);
    if ca_size <= 0 || ca_size > 1048576 { return fail("cannot read CA file"); }
    for i in 4 { request.push(0); }
    let n = read_file(argv[4], 0, max_input + 1, request);
    if n < 0 || n > max_input { return fail("cannot read input (limit 16 MiB)"); }
    for i in 4 { request[i] = ((n >> (24 - i * 8)) & 255) as u8; }
    let client = tls::open(argv[1], roots, request, n);
    defer tls::close(client);
    if client.error != 0 { return fail(tls::reason(client.error)); }
    match task::run(tls::request(client, port as u16, timeout as i64)) {
        Completed r => {
            if r.value.code == tls::too_large { return fail("extra echo bytes"); }
            if r.value.code != 0 { return fail(tls::reason(r.value.code)); }
        },
        Cancelled c => {
            if c.reason != task::DEADLINE { return fail("request cancelled"); }
            return match tls::progress(client).stage {
                0 => fail("connect timed out"), 1 => fail("handshake timed out"),
                2 => fail("write timed out"), 3 => fail("read timed out"),
                _ => fail("shutdown timed out"),
            };
        },
        Failed => { return fail("executor failed"); },
    }
    var reply: u8[>..] = [];
    if !tls::response(client, reply) || reply.len != n { return fail("incomplete TLS echo"); }
    if reply != request[4..] { return fail("echo mismatch"); }
    print(n);
    if !flush_stdout_checked() { return fail("cannot write stdout"); }
    return 0;
}

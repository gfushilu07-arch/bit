// Send the file verbatim and print a bounded TLS response.
import os;
import task;
import tls;

fn run() -> i64 {
    let argv = args();
    if argv.len != 5 { write_stderr("usage: tlsprobe HOST PORT CA.pem INPUT\n"); return 2; }
    let port, ok = parse_uint(argv[2]);
    if !ok || port == 0 || port > 65535 { return 2; }
    var roots: u8[>..] = [];
    var data:  u8[>..] = [];
    let n = read_file(argv[3], 0, 1048577, roots);
    let size = read_file(argv[4], 0, 1048577, data);
    if n <= 0 || n > 1048576 || size < 0 || size > 1048576 {
        write_stderr("tlsprobe: cannot read CA or input within 1 MiB\n");
        return 1;
    }
    let client = tls::open(argv[1], roots, data, 1048576);
    defer tls::close(client);
    match task::run(tls::request(client, port as u16, 5000)) {
        Completed r => {
            if r.value.code != 0 { write_stderr(str("tlsprobe: ", tls::reason(r.value.code), "\n")); return 1; }
        },
        Cancelled => { write_stderr("tlsprobe: cancelled or timed out\n"); return 1; },
        Failed => { write_stderr("tlsprobe: executor failed\n"); return 1; },
    }
    var response: u8[>..] = [];
    if !tls::response(client, response) { return 1; }
    write_stdout(response);
    if !flush_stdout_checked() { return 1; }
    return 0;
}
fn main() { let code = run(); if code != 0 { exit(code); } }

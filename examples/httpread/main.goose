// Print the status and consumed wire bytes, followed by the exact decoded body.
import http1;
import os;

fn main() {
    let argv = args();
    if argv.len != 2 { write_stderr("usage: httpread RESPONSE_FILE\n"); exit(2); }
    var wire: u8[>..] = [];
    let n = read_file(argv[1], 0, 4194305, wire);
    if n < 0 || n > 4194304 { write_stderr("httpread: cannot read response within 4 MiB\n"); exit(1); }
    var p = http1::Parser { limits: http1::Limits { body_bytes: 4194304 } };
    let used = http1::feed(p, wire);
    if http1::finish(p) != http1::State.Done {
        write_stderr(str("httpread: ", p.state, " after ", used, " bytes\n"));
        exit(1);
    }
    print(p.status, " ", used);
    write_stdout(p.body);
    if !flush_stdout_checked() { exit(1); }
}

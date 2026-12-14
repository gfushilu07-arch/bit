// One fresh parser per response. Read and validate the wire fixture outside the timed loop.
import os;
import http1;
import std;

fn main() {
    let argv = args();
    let width, ok = parse_uint(argv[2]);
    let rounds, valid = parse_uint(argv[3]);
    assert(ok && valid && width > 0 && rounds > 0);
    var wire: u8[>..] = [];
    let read_ok = read_file(argv[1], wire);
    assert(read_ok);
    var total: i64 = 0;
    let start = clock_ns();
    for iteration in rounds as i64 {
        var p = http1::Parser { limits: http1::Limits { body_bytes: 65536 } };
        var pos: i64 = 0;
        while pos < wire.len {
            let end = min(pos + (width as i64), wire.len);
            let n = http1::feed(p, wire[pos..end]);
            assert(n == end - pos);
            pos += n;
        }
        assert(p.state == http1::State.Done && p.status == 200);
        assert(p.body.len == 65536 && p.body[0] == 0 && p.body[65535] == 255);
        total += p.consumed;
    }
    let elapsed = clock_ns() - start;
    print(total, " ", elapsed);
}

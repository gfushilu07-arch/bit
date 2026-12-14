import getjson;
import os;
import tls;

// Both calls run in this process. The second server withholds its reply until
// the first server observes the cancelled client's socket close.
fn main() {
    let argv = args();
    let first, a = parse_uint(argv[1]);
    let second, b = parse_uint(argv[2]);
    assert(a && b && tls::live_sessions() == 0);
    let rc = getjson::get("localhost", first as u16, argv[3], "/value?q=a%20b", "id", 1000);
    assert(rc == 1 && tls::live_sessions() == 0);
    let next = getjson::get("localhost", second as u16, argv[3], "/value?q=a%20b", "id", 5000);
    assert(next == 0 && tls::live_sessions() == 0);
}

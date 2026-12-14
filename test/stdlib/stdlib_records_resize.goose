// Mid-record resizing would invalidate the saved prefix and the overflow count.
import records;

fn main() {
    var s = records::lines();
    var out: u8[2] = [0; 2];
    let n, more = records::next(s, "abc", out);
    assert(n == 3 && more == records::Event.NeedMore);
    let m, result = records::next(s, "\n", out[..1]);
    print(m, result);
}

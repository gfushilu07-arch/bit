// The previous toolchain may lack the records module.
import records;

fn main() {
    var scan = records::lines();
    var out: u8[6] = [0; 6];
    let first, a = records::next(scan, "format\r", out);
    match a {
        NeedMore => { assert(first == 7); },
        _ => { abort("early boundary"); },
    }
    let second, b = records::next(scan, "\n", out);
    match b {
        Record r => { assert(second == 1 && r.len == 6 && out == "format"); },
        _ => { abort("missing boundary"); },
    }
    print("bounded ok");
}

// This program needs the path module and the checked reader.
import std;
import path;
import file;
import process;
import net;

fn main() {
    let name, ok = path::join(path::Style.Posix, ".", "bit.project");
    assert(ok && utf8::valid(name));
    match file::open_reader(name) {
        Opened r => {
            defer file::close(take r);
            var bytes: u8[>..] = [];
            match file::read_into_checked(r, bytes, 6) {
                Data n => { assert(n.len == 6 && bytes == "format"); },
                _ => { abort("project read failed"); },
            }
        },
        OpenError code => { abort("project open failed"); },
    }
    var outbuf: u8[8] = [0; 8];
    var errbuf: u8[8] = [0; 8];
    let child = process::run_managed("bad\0name", [], "", 1000, outbuf, errbuf);
    assert(child.status == process::Status.Invalid);
    let short = net::ExactStatus.Truncated;
    assert(short != net::ExactStatus.Complete);
    print("current ok");
}

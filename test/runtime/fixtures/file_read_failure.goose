// Run with reader_failure.h to inject a real descriptor error or a partial read.
import os;
import file;

fn main() {
    let argv = args();
    match file::open_reader("input.bin") {
        OpenError code => { print("open failed ", code); },
        Opened reader => {
            defer file::close(take reader);
            var bytes: u8[>..] = "pre\0fix";
            if argv[1] == "legacy" {
                assert(file::read_into(reader, bytes, 70000) == -1);
                print("legacy");
            } else {
                match file::read_into_checked(reader, bytes, 70000) {
                    ReadError error => { print(error.code, " ", file::error_kind(error.code)); },
                    _ => { assert(false); },
                }
            }
            assert(bytes.len == 7 && bytes == "pre\0fix");
            bytes.push('!');
            if argv[1] != "real" {
                match file::read_into_checked(reader, bytes) {
                    Data part => { assert(part.len == 4); },
                    _ => { assert(false); },
                }
                assert(bytes == "pre\0fix!tail");
            }
        },
    }
}

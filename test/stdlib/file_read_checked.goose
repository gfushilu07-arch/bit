// runtime-debug: a zero budget is not EOF, even at the end of a file.
import file;
import os;

fn main() {
    var path: u8[>..] = "gs_read_checked_";
    format_uint(path, random_seed());
    assert(write_file(path, "A\0B"));
    match file::open_reader(path) {
        OpenError error => { print(error); },
        Opened reader => {
            defer file::close(take reader);
            var bytes: u8[>..] = "prefix";
            match file::read_into_checked(reader, bytes, -1) {
                InvalidLimit => {}, _ => { assert(false); },
            }
            match file::read_into_checked(reader, bytes, 0) {
                ZeroLimit => {}, _ => { assert(false); },
            }
            assert(file::read_into(reader, bytes, 0) == 0);
            assert(file::read_into(reader, bytes, -1) == -1);
            assert(bytes == "prefix");
            match file::read_into_checked(reader, bytes, 1) {
                Data part => { assert(part.len == 1 && bytes == "prefixA"); },
                _ => { assert(false); },
            }
            match file::read_into_checked(reader, bytes) {
                Data part => { assert(part.len == 2 && bytes == "prefixA\0B"); },
                _ => { assert(false); },
            }
            match file::read_into_checked(reader, bytes) {
                Eof => {}, _ => { assert(false); },
            }
            match file::read_into_checked(reader, bytes, 0) {
                ZeroLimit => {}, _ => { assert(false); },
            }
            assert(file::read_into(reader, bytes) == 0);
            assert(bytes == "prefixA\0B");
        },
    }
    assert(delete_file(path));
    print("checked reader passed");
}

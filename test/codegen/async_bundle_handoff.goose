// Acquire A, B. Pass B, A to the cold operation. Register A, B after entry.
// A cold discard must therefore close A, B, but a started task closes B, A.
import file;
import os;
import task;
import time;

struct Inputs { left: linear file::Reader, right: linear file::Reader }

var path_a: u8[>..] = [];
var path_b: u8[>..] = [];

async fn child(delay: i64) {
    // A third real handle brackets the implicit wait at the end of the scope.
    match file::open_reader(path_a) {
        Opened probe => {
            defer file::close(take probe);
            defer print("child cleanup at ", time::now_ns());
            await time::sleep_ms(delay);
            print("child completed");
        },
        OpenError e => print("probe failed ", e),
    }
}

async fn consume(b: linear file::Reader, a: linear file::Reader, mode: i64) -> i64 {
    print("entered");
    let pair = Inputs { left: take a, right: take b };
    let left, right = take pair;
    defer file::close(take left);
    defer file::close(take right);
    if mode == 2 { return 7; }
    async scope group until time::after_ms(5) {
        if mode == 3 {
            print("await");
            await time::sleep_ms(20);
        } else {
            group.launch(child(if mode == 4 { 1 } else { 20 }));
            print("leaving scope");
        }
    }
    var size: i64 = 0;
    {
        var bytes: u8[>..] = [];
        assert(file::read_into(left, bytes, 1) == 1);
        assert(file::read_into(right, bytes, 1) == 1);
        print(bytes);
        size = bytes.len;
    }
    return size;
}

fn dispatch(inputs: Inputs, mode: i64) {
    let a, b = take inputs;
    let op = consume(take b, take a, mode);
    if mode == 1 { task::discard(take op); print("discarded"); }
    else { print(task::run_virtual(take op)); }
}

fn drive(second: const u8[:], mode: i64) {
    match file::open_reader(path_a) {
        Opened a => {
            match file::open_reader(second) {
                Opened b => {
                    let pair = Inputs { left: take a, right: take b };
                    dispatch(take pair, mode);
                },
                OpenError e => { print("partial ", file::close(take a)); },
            }
        },
        OpenError e => print("first failed ", e),
    }
}

fn main() {
    path_a.append("gs_handoff_");
    format_uint(path_a, random_seed());
    path_b.append(path_a);
    path_b.append("_second");
    assert(write_file(path_a, "A"));
    assert(write_file(path_b, "B"));
    drive(str(path_a, "/missing"), 0);
    for i in 5 { drive(path_b, i + 1); }
    assert(delete_file(path_a));
    assert(delete_file(path_b));
}

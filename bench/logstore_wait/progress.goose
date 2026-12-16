// One resident thread; the next job is the acknowledgement for the last one.
// Both the SQLite value and the digest must reach the executor before exit.
namespace progress;
import io;
import logstore;
import os;
import sha256;
import std;
import task;

struct Job { id: i64 }
struct Result { id: i64, rows: i64 = 0, digest: u8[32] = [0; 32], sent: i64 = 0 }

thread_fn worker() {
    let argv = args();
    loop {
        let request, present = qget<Job>(10000);
        assert(present);
        if request.id == 0 { return; }
        var reply = Result { id: request.id };
        if request.id == 1 { sleep_ms(200); }
        if request.id % 2 == 1 {
            let answer = logstore::count(argv[1], "error");
            assert(answer.status.code == 0);
            reply.rows = answer.count;
        } else {
            var bytes: u8[>..] = [];
            assert(read_file(argv[2], bytes));
            var state = sha256::init();
            sha256::update(state, bytes);
            reply.digest = sha256::digest(state);
        }
        reply.sent = clock_ns();
        assert(qput(reply));
        assert(io::notify_progress());
    }
}

async fn check(id: i64) {
    var seen = 0;
    for i in 32 {
        assert(qput(Job { id: i + 1 }));
        seen = await io::wait_progress(id, seen);
        let received = clock_ns();
        let reply, found = qpoll<Result>();
        assert(found && reply.id == i + 1 && seen == i + 1);
        if i % 2 == 0 { print("sqlite ", reply.rows, " ", received - reply.sent); }
        else {
            var hex: u8[..64] = [];
            for c in reply.digest { format_int(hex, c, 16, 2, '0'); }
            print("file ", hex, " ", received - reply.sent);
        }
    }
    assert(qput(Job { id: 0 }));
    assert(await io::wait_progress(id, seen) == 0 && thread_wait(id));
}

fn run() {
    qlimit<Job>(1);
    qlimit<Result>(1);
    let id = thread_spawn_contained(worker);
    match task::run(check(id)) {
        Completed => {},
        _ => { abort("progress observer failed"); },
    }
}

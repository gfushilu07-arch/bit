// Both modes call the same blocking function and return the same bytes.
import io;
import logstore;
import os;
import sha256;
import std;
import task;
import workpool;

struct Lane {}
struct Value { digest: u8[32] = [0; 32], count: i64 = 0 }
const n = 400;
var pool = workpool::Pool {};
var samples: i64[n] = [0; n];

fn compute(query: bool) -> Value {
    let argv = args();
    if query {
        let answer = logstore::count(argv[1], "error");
        assert(answer.status.code == 0);
        return Value { count: answer.count };
    }
    var data: u8[>..] = [];
    assert(read_file(argv[2], data) && data.len == 8192);
    var state = sha256::init();
    sha256::update(state, data);
    return Value { digest: sha256::digest(state) };
}
thread_fn once(query: bool) { assert(qput(compute(query))); }
thread_fn resident() {
    loop {
        let job = workpool::receive(Lane {}, false);
        if job.ticket.id == 0 { return; }
        workpool::publish(Lane {}, job.ticket, compute(job.data));
    }
}
async fn run(query: bool, reuse: bool) {
    var value = Value {};
    var first = Value {};
    for i in n {
        let start = clock_ns();
        if reuse {
            let ticket = workpool::submit(pool, i + 1);
            assert(workpool::same(ticket, workpool::dispatch(pool, 0)));
            workpool::send(Lane {}, ticket, query);
            let next = await io::wait_progress(pool.lanes[0].thread, pool.lanes[0].seen);
            let result, got = workpool::result(Lane {}, value);
            assert(got && next > 0 && workpool::complete(pool, 0, result.ticket, next) == workpool::Outcome.Delivered);
            value = result.data;
        } else {
            let id = thread_spawn_contained(once, query);
            assert(await io::wait_thread(id));
            let v, ok = qpoll<Value>();
            assert(ok);
            value = v;
        }
        samples[i] = clock_ns() - start;
        if query { assert(value.count == 2); }
        else if i == 0 {
            first = value;
            var digest: u8[..64] = [];
            for b in value.digest { format_int(digest, b, 16, 2, '0'); }
            print(digest);
        } else { assert(value.digest == first.digest); }
    }
}
fn main() {
    let argv = args();
    assert(argv.len == 5);
    let reuse = argv[4] == "pool";
    qlimit<Value>(1);
    if reuse {
        pool = workpool::create(1, 1, 0);
        workpool::bound(Lane {}, false, Value {});
        workpool::attach(pool, 0, thread_spawn_contained(resident));
    }
    match task::run(run(argv[3] == "sqlite", reuse)) { Completed => {}, _ => { abort("worker failure"); }, }
    if reuse {
        workpool::close(pool);
        workpool::send(Lane {}, workpool::Ticket {}, false);
        assert(workpool::join(pool, 0) && workpool::drained(pool) && pool.released == n);
    }
    print(if reuse { pool.joined } else { n });
    print(samples);
}

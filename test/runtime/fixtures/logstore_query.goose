// logstore query boundary. argv[1] is the filter, the remaining arguments
// are the levels of the input records. Only owned bytes cross the boundary.
import os;

struct Filter { level: u8[32], length: i64 }
struct Query { filter: Filter }
struct Count { value: i64 }

thread_fn worker(q: Query, records: i64) {
    let level = q.filter.level[0..q.filter.length];
    var count = 0;
    for _ in records {
        let row = qget<u8[]>();
        if row == level { count++; }
    }
    assert(qput(Count { value: count }));
}

fn main() {
    let argv = args();
    if argv.len < 2 { write_stderr("missing level\n"); exit(2); }
    let input = argv[1];
    var bytes: u8[32] = [0; 32];
    if input.len > bytes.len { write_stderr("level exceeds 32 bytes\n"); exit(2); }
    for c, i in input { bytes[i] = c; }
    let q = Query { filter: Filter { level: bytes, length: input.len } };
    let id = thread_spawn(worker, q, argv.len - 2);
    for i in argv.len - 2 {
        let row: u8[] = argv[i + 2];
        assert(qput(row));
    }
    assert(thread_wait(id));
    print(qget<Count>().value);
}

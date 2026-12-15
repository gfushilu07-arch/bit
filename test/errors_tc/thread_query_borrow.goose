// error: thread_fn parameters must be flat
// error: Query.filter.level (const u8[:]) is a borrowed slice
struct Filter { level: const u8[:] }
struct Query { filter: Filter }
thread_fn worker(q: Query) {}
fn main() {}

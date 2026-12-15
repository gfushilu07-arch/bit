// error: Query.filter.level (const u8[:]) is a borrowed slice
// error: Query.filter.level (const u8[:]) is a borrowed slice
// A spawn revisits one declaration. The other worker on its line is independent.
struct Filter { level: const u8[:] }
struct Query { filter: Filter }
thread_fn first(q: Query) {} thread_fn second(q: Query) {}
fn main() { thread_spawn(first, Query { filter: Filter { level: "warn" } }); }

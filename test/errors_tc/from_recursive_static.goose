// error: cannot prove the lifetime of a reference returned through recursive walk
// A string literal at entry does not prove the parameter is always static.
recursive fn walk(s: const u8[:], n: i64) -> i64 {
    var buf: u8[1] = [67];
    if n > 0 { return walk(buf, n - 1); }
    return s from first;
}
fn first() -> const u8[:] {
    walk("A", 2);
    return "";
}
fn main() { print(first()); }

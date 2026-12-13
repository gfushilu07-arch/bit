// error: cannot prove the lifetime of a reference returned through recursive walk
// The return is checked before the back edge that replaces the parameter.
recursive fn walk(s: const u8[:], n: i64) -> i64 {
    if n == 0 { return s from first; }
    var buf: u8[1] = [67];
    return walk(buf, n - 1);
}
fn first(s: const u8[:]) -> const u8[:] {
    walk(s, 2);
    return s;
}
fn main() { var a: u8[2] = [65, 66]; print(first(a)); }

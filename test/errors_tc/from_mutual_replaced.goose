// error: cannot prove the lifetime of a reference returned through recursive step
recursive fn step(s: const u8[:], n: i64) -> i64 {
    if n == 0 { return s[0..1] from search; }
    return next(s, n - 1);
}
recursive fn next(s: const u8[:], n: i64) -> i64 {
    var buf: u8[1] = [67];
    return step(buf, n);
}
fn search(s: const u8[:]) -> const u8[:] {
    step(s, 1);
    return "";
}
fn main() { var a: u8[2] = [65, 66]; print(search(a)); }

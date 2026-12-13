// error: cannot clear b while r is still used
// Both calls of the same generic helper must reach the target's return record.
fn first(a: i64[:], b: i64[:], left: bool) -> i64& {
    fn leave<T>(s: T[:]) { return s[0] from first; }
    if left { leave(a); } else { leave(b); }
    return a[0];
}
fn main() {
    var a: i64[>..] = [1];
    var b: i64[>..] = [2];
    let r: i64& = first(a, b, false);
    b.clear();
    print(r);
}

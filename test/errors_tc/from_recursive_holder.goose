// error: cannot prove the lifetime of a reference returned through recursive walk
// A holder passed by value carries the lifetime of the slice inside it.
struct Box { value: const u8[:] }
recursive fn walk(s: Box, n: i64) -> i64 {
    if n == 0 { return s from first; }
    var buf: u8[1] = [67];
    return walk(Box { value: buf }, n - 1);
}
fn first(input: const u8[:]) -> Box {
    walk(Box { value: input }, 2);
    return Box { value: input };
}
fn main() { var a: u8[1] = [65]; print(first(a).value); }

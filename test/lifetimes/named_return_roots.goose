// runtime-debug: the direct return, a nested helper and an inline block
// all borrow the caller's bytes.
import exception;

fn direct(s: const u8[:]) -> const u8[:] { return s[0..1]; }
fn first(s: const u8[:]) -> const u8[:] {
    fn found() { return s[0..1] from first; }
    found();
    return s;
}
fn invoke<F>() { F(); }
fn via_block(s: const u8[:]) -> const u8[:] {
    invoke() { return s[0..1]; };
    return s;
}

// Map two calls back to their actual arguments, including the slice
// inside the holder. The same helper can be reached with either root.
struct View { data: const u8[:] }
fn finish(s: const u8[:]) { return View { data: s[0..1] } from choose; }
fn relay(s: const u8[:]) { finish(s); }
fn choose(a: const u8[:], b: const u8[:], left: bool) -> View {
    if left { relay(a); } else { relay(b); }
    return View { data: "" };
}

fn take_first<T>(s: T[:]) -> T& {
    fn leave(xs: T[:]) { return xs[0] from take_first; }
    leave(s);
    return s[0];
}

recursive fn walk(s: const u8[:], n: i64) -> i64 {
    if n == 0 { return s[0..1] from search; }
    return walk(s[1..], n - 1);
}
fn search(s: const u8[:]) -> const u8[:] {
    walk(s, 1);
    return "";
}

// Two distinct parameter classes relay the same caller-owned slice.
recursive fn forward_one(s: const u8[:], n: i64) -> i64 {
    if n == 0 { return s[0..1] from mutual_search; }
    return forward_two(s, n - 1);
}
recursive fn forward_two(s: const u8[:], n: i64) -> i64 {
    return forward_one(s[1..], n);
}
fn mutual_search(s: const u8[:]) -> const u8[:] {
    forward_one(s, 1);
    return "";
}

// A changing parameter cannot shorten a literal's lifetime.
recursive fn step(s: const u8[:], n: i64) -> i64 {
    var scratch: u8[1] = [67];
    if n > 0 { return step(scratch, n - 1); }
    return "OK" from literal_result;
}
fn literal_result() -> const u8[:] {
    step("A", 2);
    return "";
}

fn report(s: const u8[:]) {
    fn fail() { exception::throw(s); }
    exception::try<const u8[:]>(fail) { e => print(e); };
}

struct Node { v: i64 }
var nodes: Node[>..] = [];
trusted fn make() -> linear Node& { return nodes.push(Node { v: 7 }); }
trusted fn drop_node(h: linear Node&) { print("drop ", h.v); }
fn guarded(s: const u8[:]) -> const u8[:] {
    let h = make();
    defer drop_node(h);
    fn done() {
        defer print("inner");
        return s[0..1] from guarded;
    }
    done();
    return "";
}

fn main() {
    var a: u8[2] = [65, 66];
    var b: u8[2] = [67, 68];
    print(direct(a));
    print(first(a));
    print(via_block(a));
    print(choose(a, b, true).data);
    print(choose(a, b, false).data);
    print(search(a));
    print(mutual_search(a));
    print(literal_result());
    report(a);
    print(guarded(a));
    let ra: u8& = take_first(a[..]);
    let rb: u8& = take_first(b[..]);
    ra = 'X';
    rb = 'Y';
    print(a, b);
    var ints: i64[2] = [42, 43];
    print(take_first(ints[..]));
}

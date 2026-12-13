// error: h (linear Node&) is still held at this return, which leaves guarded
// A valid borrowed result does not excuse skipping the pending release.
struct Node { v: i64 }
var nodes: Node[>..] = [];
trusted fn make() -> linear Node& { return nodes.push(Node { v: 7 }); }
trusted fn drop_node(h: linear Node&) { print("drop ", h.v); }
fn guarded(s: const u8[:]) -> const u8[:] {
    let h = make();
    fn done() { return s from guarded; }
    done();
    drop_node(h);
    return "";
}
fn main() { var a: u8[1] = [65]; print(guarded(a)); }

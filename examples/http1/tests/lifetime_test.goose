import http1;

// A fresh, short-lived receive buffer for each call. Overwrite it before it dies.
fn fragment(p: http1::Parser&, data: const u8[:]) {
    var scratch: u8[>..] = [];
    scratch.append(data);
    assert(http1::feed(p, scratch) == data.len);
    for i in scratch.len { scratch[i] = 'x'; }
}

fn first(p: const http1::Parser&) -> const u8[:] {
    let value, found = http1::header(p, "X-Name");
    assert(found);
    return value;
}

fn main() {
    var p = http1::Parser {};
    fragment(p, "HTTP/1.1 200 OK\r");
    fragment(p, "\nx-Na");
    fragment(p, "Me: \tfirst ");
    fragment(p, "\t\r\nX-Name: second\r\nEmpty:\r\n");
    // Force growth of both independently owned header arrays.
    for i in 64 { fragment(p, "X-Other: abcdefghijklmnopqrstuvwxyz\r\n"); }
    fragment(p, "Transfer-Encoding: chunked\r\n\r\n2;tag=\"semi;");
    fragment(p, "colon\"\r\na");
    fragment(p, "b\r\n0\r\nTail: ignored\r\n\r\n");
    assert(p.state == http1::State.Done && p.body == "ab");
    let name = first(p);
    let empty, present = http1::header(p, "empty");
    let missing, found = http1::header(p, "tail");
    assert(name == "first" && present && empty.len == 0 && !found && missing.len == 0);
    assert(p.fields.len == 68 && p.field_count == 69);
}

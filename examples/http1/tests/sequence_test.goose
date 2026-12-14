import http1;

fn main() {
    // No length or chunk data can consume the next response.
    let hint = "HTTP/1.1 100 Continue\r\n\r\n";
    let body = "HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc";
    let last = "HTTP/1.1 304 Not Modified\r\nContent-Length: 10\r\n\r\n";
    let wire = str(hint, body, last);
    var a = http1::Parser {};
    let first = http1::feed(a, wire);
    assert(first == hint.len && a.state == http1::State.Done && a.status == 100);
    var b = http1::Parser {};
    let second = http1::feed(b, wire[first..]);
    assert(second == body.len && b.status == 200 && b.body == "abc");
    assert(http1::feed(b, wire[first + second..]) == 0 && b.state == http1::State.Done);
    var c = http1::Parser { limits: http1::Limits { body_bytes: 0 } };
    let third = http1::feed(c, wire[first + second..]);
    assert(c.state == http1::State.Done && c.status == 304 && c.body.len == 0);
    assert(first + second + third == wire.len);

    var stream = http1::Parser {};
    let prefix = "HTTP/1.1 200 OK\r\nX-Id: foo\r\n\r\na";
    assert(http1::feed(stream, prefix) == prefix.len);
    assert(http1::feed(stream, "") == 0 && stream.state == http1::State.More);
    let before, ready = http1::header(stream, "X-Id");
    assert(!ready && before.len == 0);
    assert(http1::feed(stream, "bc") == 2);
    assert(http1::finish(stream) == http1::State.Done && stream.body == "abc");
    let after, found = http1::header(stream, "X-Id");
    assert(found && after == "foo");
}

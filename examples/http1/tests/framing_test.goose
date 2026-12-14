import http1;

// Every prefix/suffix split and one-byte chunks must agree, including on errors.
fn check(wire: const u8[:], want: http1::State, limits: http1::Limits = http1::Limits {}, used: i64 = -1) {
    var count: i64 = -1;
    for cut in wire.len + 2 {
        var p = http1::Parser { limits: limits };
        var n: i64 = 0;
        if cut == wire.len + 1 {
            for i in wire.len { n += http1::feed(p, wire[i..i + 1]); }
        } else {
            n = http1::feed(p, wire[..cut]);
            n += http1::feed(p, wire[cut..]);
        }
        if http1::finish(p) != want {
            print(wire, " at ", cut, " expected ", want, " got ", p.state);
            abort("unexpected HTTP state");
        }
        if count < 0 { count = n; }
        assert(p.consumed == n && count == n);
        if used >= 0 { assert(n == used); }
        assert(http1::feed(p, "not consumed") == 0 && http1::finish(p) == want);
    }
}

fn main() {
    check("", http1::State.Truncated);
    check("HTTP/1.1 200 OK\r\nX: x\r\n\r", http1::State.Truncated);
    check("HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\na", http1::State.Truncated);
    check("HTTP/1.0 200 OK\r\n\r\n", http1::State.BadStatus);
    check("HTTP/1.1 200\r\n\r\n", http1::State.BadStatus);
    check("HTTP/1.1 600 Bad\r\n\r\n", http1::State.BadStatus);
    check("HTTP/1.1 200 OK\n\n", http1::State.BadStatus);
    check("HTTP/1.1 200 OK\r\nMissing\r\n\r\n", http1::State.BadHeader);
    check("HTTP/1.1 200 OK\r\nX : test\r\n\r\n", http1::State.BadHeader);
    check("HTTP/1.1 200 OK\r\nFold: ab\r\n cd\r\n\r\n", http1::State.BadHeader);
    check("HTTP/1.1 200 OK\r\nX: a\x00b\r\n\r\n", http1::State.BadHeader);
    check("HTTP/1.1 101 Switching Protocols\r\n\r\n", http1::State.Unsupported);
    check("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n", http1::State.Unsupported);
    check("HTTP/1.1 200 OK\r\nConnection: Upgrade\r\nUpgrade: h2c\r\nContent-Length: 2\r\n\r\nok", http1::State.Done);
    check("HTTP/1.1 304 Not Modified\r\nContent-Encoding: gzip\r\n\r\n", http1::State.Done);
    check("HTTP/1.1 200 OK\r\nContent-Encoding: gzip\r\n\r\n", http1::State.Unsupported);
    check("HTTP/1.1 200 OK\r\nTransfer-Encoding: gzip, chunked\r\n\r\n", http1::State.Unsupported);
    check("HTTP/1.1 204 No Content\r\nContent-Length: 2\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 205 Reset Content\r\nContent-Length: 1\r\n\r\nx", http1::State.BadLength);
    check("HTTP/1.1 205 Reset Content\r\n\r\nx", http1::State.BadLength);
    check("HTTP/1.1 205 Reset Content\r\nTransfer-Encoding: chunked\r\n\r\n1\r\nx\r\n0\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 200 OK\r\nContent-Length: +2\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 200 OK\r\nContent-Length:\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 200 OK\r\nContent-Length: 1,1\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 200 OK\r\nContent-Length: -1\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 200 OK\r\nContent-Length: 9223372036854775808\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 200 OK\r\nContent-Length: 9223372036854775807\r\n\r\n", http1::State.BodyLimit);
    check("HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 200 OK\r\nContent-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n", http1::State.BadLength);
    check("HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nContent-Length: 2\r\n\r\n", http1::State.BadLength);
    let head = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n";
    check(str(head, "0\r\nContent-Length: 0\r\n\r\n"), http1::State.BadLength);
    check(str(head, "2\r\nx"), http1::State.Truncated);
    check(str(head, "0\r\n"), http1::State.Truncated);
    check(str(head, "2\r\nxy\r\n"), http1::State.Truncated);
    check(str(head, "\r\n"), http1::State.BadChunk);
    check(str(head, "1\r\nx!\n"), http1::State.BadChunk);
    check(str(head, "8000000000000000\r\n"), http1::State.BadChunk);
    check(str(head, "g\r\n"), http1::State.BadChunk);
    check(str(head, "1;tag=\"bad\r\n"), http1::State.BadChunk);
    check(str(head, "1;=value\r\n"), http1::State.BadChunk);
    check(str(head, "1;a; b = \"c\\\"d\"\r\nx\r\n00\r\n\r\n"), http1::State.Done);

    let h = "HTTP/1.1 200 OK\r\nA: a\r\n\r\n";
    var invalid = http1::Parser { limits: http1::Limits { header_bytes: -1 } };
    assert(http1::finish(invalid) == http1::State.BadLimits && invalid.consumed == 0);
    check(h, http1::State.BadLimits, http1::Limits { fields: -1 });
    check(h, http1::State.HeaderLimit, http1::Limits { header_bytes: 0 }, 0);
    check(h, http1::State.HeaderLimit, http1::Limits { header_bytes: h.len - 1 }, h.len - 1);
    check(h, http1::State.FieldLimit, http1::Limits { fields: 0 }, 17);
    check("HTTP/1.1 200 OK\r\n\r\n", http1::State.Done, http1::Limits { fields: 0 }, 19);
    check(h, http1::State.Done, http1::Limits { fields: 1, header_bytes: h.len, body_bytes: 0 });
    let two = http1::Limits { body_bytes: 2 };
    check(str(h, "xy"), http1::State.Done, two);
    check(str(h, "xyz"), http1::State.BodyLimit, two);
    check("HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\n", http1::State.BodyLimit, two);
    check("HTTP/1.1 304 Not Modified\r\nContent-Length: 90\r\n\r\n", http1::State.Done, two);
    check(str(head, "2\r\nab\r\n1\r\n"), http1::State.BodyLimit, two);
    check(str(head, "0\r\nX: a\r\n\r\n"), http1::State.FieldLimit, http1::Limits { fields: 1 }, head.len + 3);
    check(str(head, "0\r\nUpgrade: h2c\r\n\r\n"), http1::State.BadHeader);
    check(str(head, "0\r\nX: a\r\n\r\n"), http1::State.HeaderLimit, http1::Limits { header_bytes: head.len + 2 });
    let chunks = str(head, "1\r\na\r\n0\r\n\r\n");
    check(chunks, http1::State.FramingLimit, http1::Limits { framing_bytes: 7 }, head.len + 8);
    check(chunks, http1::State.Done, http1::Limits { framing_bytes: 8 });
}

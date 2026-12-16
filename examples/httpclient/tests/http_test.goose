import httpclient;
import http1;
import time;

fn main() {
    let a = httpclient::make(httpclient::Method.Post, "http://localhost:81/users?x=%20", "{}");
    assert(httpclient::encode(a, true) == "POST /users?x=%20 HTTP/1.1\r\nHost: localhost:81\r\nAccept: application/json\r\nAccept-Encoding: identity\r\nContent-Type: application/json\r\nContent-Length: 2\r\nConnection: keep-alive\r\n\r\n{}");
    let bad = httpclient::make(httpclient::Method.Get, "http://localhost:81", "", "a\r\nb");
    assert(httpclient::request(bad).error == httpclient::Error.Invalid);
    let wire = "HTTP/1.1 103 Hints\r\nX-a: b\r\n\r\nHTTP/1.1 204 No Content\r\n\r\n";
    assert(httpclient::decode(wire).status == 204);
    assert(httpclient::decode("HTTP/1.1 200 OK\r\nContent-Length: 1\r\n\r\nxextra").error == httpclient::Error.Protocol);
    assert(httpclient::decode("HTTP/1.1 200 OK\r\nContent-Length: 8193\r\n\r\n").error == httpclient::Error.Protocol);
    var p = http1::Bounded {};
    var interim = 0;
    for i in wire.len { assert(http1::feed_final(p, wire[i..i + 1], interim) == 1); }
    assert(interim == 1 && p.status == 204 && p.fields.len == 0);
    p = http1::Bounded { limits: http1::Limits { body_bytes: 8193 } };
    assert(http1::feed(p, wire) == 0 && p.state == http1::State.BadLimits);
    var calls = 0;
    let empty = httpclient::follow(a, httpclient::Policy { retries: 2, redirects: 3 }) { req, deadline =>
        calls += 1;
        httpclient::failure(httpclient::Error.Empty, req.method)
    };
    assert(empty.unknown && calls == 1);
}

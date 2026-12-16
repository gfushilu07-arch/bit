import datetime;
import http1;
import http1server;
import std;
import task;

fn fragments(wire: const u8[:], expected: http1server::State, verb: const u8[:] = "",
             body: const u8[:] = "", budget: i64 = 4096, suffix: i64 = 0) {
    var total = -1;
    for cut in wire.len + 2 {
        var r = http1server::Request { body_limit: budget };
        var n = 0;
        if cut > wire.len {
            for i in wire.len { n += http1server::feed_request(r, wire[i..i + 1]); }
        } else {
            n = http1server::feed_request(r, wire[..cut]);
            if r.state == http1server::State.More {
                assert(n == cut && http1server::method(r) == "" && http1server::content_type(r) == "");
            }
            n += http1server::feed_request(r, wire[cut..]);
        }
        assert(http1server::finish_request(r) == expected);
        if total < 0 { total = n; }
        assert(n == total && n == r.head.text.len + r.body.len);
        assert(http1server::feed_request(r, "again") == 0);
        assert(http1server::method(r) == verb);
        if expected == http1server::State.Done {
            assert(n == wire.len - suffix && http1server::target(r.head) == "/users");
            assert(http1server::host(r.head) == "localhost" && r.body == body);
        }
    }
}

async fn copied() {
    var r = http1server::Request {};
    var data: u8[..256] = [];
    data.append("PUT /users HTTP/1.1\r\nHost: localhost\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{");
    assert(http1server::feed_request(r, data) == data.len);
    for i in data.len { data[i] = 'x'; }
    await task::checkpoint();
    assert(http1server::feed_request(r, "}next") == 1);
    assert(http1server::content_type(r) == "application/json" && http1server::method(r) == "PUT");
    assert(r.body == "{}" && http1server::target(r.head) == "/users");
}

fn main() {
    let head = "POST /users HTTP/1.1\r\nHost: localhost\r\n";
    let tail = " /users HTTP/1.1\r\nHost: localhost\r\n\r\n";
    let next = str("GET", tail);
    fragments(next, http1server::State.Done, "GET");
    fragments(str("DELETE", tail), http1server::State.Done, "DELETE");
    fragments(str(head, "Content-Length: 0\r\n\r\n"), http1server::State.Done, "POST", "", 0);
    let msg = str(head, "content-LENGTH: 3\r\n\r\n李");
    fragments(str(msg, next), http1server::State.Done, "POST", "李", 3, next.len);
    fragments(msg, http1server::State.Body, "", "", 2);
    fragments(str("PUT /users HTTP/1.1\r\nHost: localhost\r\nContent-Length: 3\r\n\r\na\x00b"),
              http1server::State.Done, "PUT", "a\x00b");
    for i in msg.len { fragments(msg[..i], http1server::State.Truncated); }
    for invalid in ["", "Content-Length: 3\r\nContent-Length: 3\r\n", "Content-Length: -1\r\n",
                    "Content-Length: 9223372036854775808\r\n", "Content-Length: 3, 3\r\n"] {
        fragments(str(head, invalid, "\r\nabc"), http1server::State.BadLength);
    }
    for verb in ["GET", "DELETE"] {
        fragments(str(verb, " /users HTTP/1.1\r\nHost: localhost\r\nContent-Length: 1\r\n\r\nx"),
                  http1server::State.Body);
    }
    fragments(str(head, "Content-Length: 2\r\nTransfer-Encoding: chunked\r\n\r\n"), http1server::State.Unsupported);
    fragments(str(head, "Transfer-Encoding: chunked\r\n\r\n"), http1server::State.Unsupported);
    fragments(str(head, "Content-Type: x\r\nContent-Type: y\r\n\r\n"), http1server::State.BadHeader);
    fragments(next, http1server::State.BadLimits, "", "", 4097);
    var full = http1server::Request {};
    let full_head = str(head, "Content-Length: 4096\r\n\r\n");
    assert(http1server::feed_request(full, full_head) == full_head.len);
    var data: u8[4097] = ['a'; 4097];
    assert(http1server::feed_request(full, data) == 4096 && full.state == http1server::State.Done);
    match task::run(copied()) { Completed => {}, _ => { abort("suspended request lost data"); }, }
    for status in [200, 201, 204, 405, 409, 415, 504] {
        let input = if status == 204 { "" } else { "{}" };
        let allow = if status == 405 { "GET, PUT, DELETE" } else { "" };
        let wire, valid = http1server::json_response(status, input, datetime::Timestamp {}, allow);
        var p = http1::Parser {};
        assert(valid && http1::feed(p, wire) == wire.len);
        assert(p.state == http1::State.Done && p.status == status && p.body == input);
        let length, present = http1::header(p, "content-length");
        assert(if status == 204 { !present } else { present && length == "2" });
    }
    for bad in ["", "GET\r\nExtra: value", "POST,", ",GET", "GET PUT"] {
        let wire, ok = http1server::json_response(405, "", datetime::Timestamp {}, bad);
        assert(!ok && wire.len == 0);
    }
}

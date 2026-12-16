import datetime;
import http1;
import http1server;
import std;

fn check(status: i64, body: const u8[:]) {
    let wire, valid = http1server::response(status, body, datetime::Timestamp { seconds: 784111777 });
    assert(valid && wire.len <= 4096);
    var p = http1::Parser {};
    for i in wire.len { assert(http1::feed(p, wire[i..i + 1]) == 1); }
    assert(p.state == http1::State.Done && p.status == status && p.body == body);
    let date, has_date = http1::header(p, "date");
    assert(has_date && date == "Sun, 06 Nov 1994 08:49:37 GMT");
    let length, has_length = http1::header(p, "content-length");
    assert(has_length && length == str(body.len));
    let connection, has_connection = http1::header(p, "connection");
    assert(has_connection && connection == "close");
    let mime, has_mime = http1::header(p, "content-type");
    assert(has_mime && mime == "text/plain; charset=utf-8");
    let allow, has_allow = http1::header(p, "allow");
    if status == 405 { assert(has_allow && allow == "GET"); }
    else { assert(!has_allow); }
}

fn reject(status: i64, body: const u8[:], at: datetime::Timestamp = datetime::Timestamp {}) {
    let wire, valid = http1server::response(status, body, at);
    assert(!valid && wire.len == 0);
}

fn main() {
    check(200, "ok\n");
    check(200, "计数 2\r\nX-Field: body only\x00");
    for status in [400, 404, 405, 408, 413, 414, 417, 431, 500, 503, 504, 505] { check(status, ""); }
    var long_body: u8[>..] = [];
    long_body.resize(http1server::max_body, 'a');
    check(431, long_body);
    long_body.push('x');
    reject(200, long_body);
    for status in [-1, 0, 101, 204, 304, 600] { reject(status, "no"); }
    reject(200, "\xff");
    reject(200, "ok", datetime::Timestamp { nanosecond: -1 });
    reject(200, "ok", datetime::Timestamp { seconds: 9223372036854775807 });
    let before, valid = http1server::http_date(datetime::Timestamp { seconds: -1 });
    assert(valid && before == "Wed, 31 Dec 1969 23:59:59 GMT");
    let old, ok = http1server::http_date(datetime::Timestamp { seconds: -2208988800 });
    assert(ok && old == "Mon, 01 Jan 1900 00:00:00 GMT");
    assert(http1server::error_status(http1server::State.Method) == 405);
    assert(http1server::error_status(http1server::State.Body) == 413);
    assert(http1server::error_status(http1server::State.FieldLimit) == 431);
    assert(http1server::error_status(http1server::State.Done) == 0);
}

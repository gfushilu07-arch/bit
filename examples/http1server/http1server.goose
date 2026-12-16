// Parser accepts one bodyless GET. Request opts into bounded writes. The application owns the socket,
// clock, routing and shutdown. No reference into a receive buffer survives feed.
namespace http1server;
import datetime;
import http1;
import std;
import url;

const max_header = 16384;
const max_target = 8192;
const get_prefix = "GET ";
struct Limits {
    header_bytes: i64 = max_header,
    fields:       i64 = 64,
    target_bytes: i64 = max_target,
}

enum State {
    More, Done, Truncated, BadLimits, HeaderLimit, FieldLimit, TargetLimit,
    BadLine, Method, Version, BadTarget, BadHeader, BadHost, BadLength, Body, Expectation, Unsupported,
}

// Fixed-capacity storage can cross await. Access target and host only after Done.
struct Parser {
    limits:      Limits           = Limits {},
    state:       State            = State.More,
    text:        u8[..max_header] = [],
    start:       i64              = 0,
    fields:      i64              = 0,
    method_end:  i64              = 0,
    target_end:  i64              = 0,
    host_start:  i64              = 0,
    host_end:    i64              = 0,
    media_start: i64              = 0,
    media_end:   i64              = 0,
    length:      i64              = 0,
    has_length:  bool             = false,
    cr:          bool             = false,
}

// The validated origin-form target retains its original escaping and query.
fn target(p: const Parser&) -> const u8[:] {
    if p.state != State.Done { return ""; }
    return p.text[p.method_end + 1..p.target_end];
}

// The original Host value includes brackets and port when present.
fn host(p: const Parser&) -> const u8[:] {
    if p.state != State.Done { return ""; }
    return p.text[p.host_start..p.host_end];
}

fn valid_limits(l: Limits) -> bool {
    return l.header_bytes >= 0 && l.header_bytes <= max_header && l.fields >= 0 &&
           l.target_bytes >= 0 && l.target_bytes <= max_target;
}

fn request_line(p: Parser&, line: const u8[:], multi: bool = false) -> State {
    let method = http1::token_end(line, 0);
    if method == 0 || method >= line.len || line[method] != ' ' { return State.BadLine; }
    let raw, version, found = split_once(line[method + 1..], ' ');
    if !found || raw.len == 0 || version.len != 8 || version[..5] != "HTTP/" ||
       !ascii::is_digit(version[5]) || version[6] != '.' || !ascii::is_digit(version[7]) {
        return State.BadLine;
    }
    if version != "HTTP/1.1" { return State.Version; }
    let verb = line[..method];
    // Request keeps a syntactically valid method so routing can distinguish
    // an unknown path from a 405 with the correct path-specific Allow list.
    if !multi && verb != "GET" { return State.Method; }
    p.method_end = method;
    if raw.len > p.limits.target_bytes { return State.TargetLimit; }
    if url::check_target(raw).kind != url::Kind.Ok { return State.BadTarget; }
    p.target_end = method + 1 + raw.len;
    return State.More;
}

fn connection(value: const u8[:]) -> bool {
    var i = 0;
    loop {
        let a = http1::skip_space(value, i);
        let b = http1::token_end(value, a);
        let name = value[a..b];
        if !http1::equal_name(name, "close") && !http1::equal_name(name, "keep-alive") { return false; }
        i = http1::skip_space(value, b);
        if i == value.len { return true; }
        if value[i] != ',' { return false; }
        i += 1;
    }
}

fn field_line(p: Parser&, line: const u8[:], multi: bool = false) -> State {
    if line.len == 0 { return if p.host_start == 0 { State.BadHost } else { State.Done }; }
    let f, valid = http1::parse_field(line);
    if !valid { return State.BadHeader; }
    p.fields += 1;
    let name = line[..f.colon];
    let value = line[f.value..f.end];
    if http1::equal_name(name, "host") {
        if p.host_start != 0 { return State.BadHost; }
        var view = url::View {};
        if url::authority(view, value, 0).kind != url::Kind.Ok { return State.BadHost; }
        p.host_start = p.start + f.value;
        p.host_end = p.start + f.end;
    } else if http1::equal_name(name, "content-length") {
        let n = http1::number(value, 10);
        if p.has_length || n < 0 { return State.BadLength; }
        if !multi && n != 0 { return State.Body; }
        p.length = n;
        p.has_length = true;
    } else if multi && http1::equal_name(name, "content-type") {
        if p.media_start != 0 || value.len == 0 { return State.BadHeader; }
        p.media_start = p.start + f.value;
        p.media_end = p.start + f.end;
    } else if http1::equal_name(name, "expect") { return State.Expectation; }
    else if http1::equal_name(name, "transfer-encoding") || http1::equal_name(name, "trailer") ||
            http1::equal_name(name, "upgrade") ||
            (http1::equal_name(name, "connection") && !connection(value)) { return State.Unsupported; }
    return State.More;
}

// Consume only the first request head. A terminal state consumes no further
// data. Discard the unused suffix and close after sending a single response.
fn feed(p: Parser&, data: const u8[:]) -> i64 { return feed_head(p, data, false); }

fn feed_head(p: Parser&, data: const u8[:], multi: bool) -> i64 {
    if p.state != State.More { return 0; }
    if !valid_limits(p.limits) { p.state = State.BadLimits; return 0; }
    let before = p.text.len;
    let remaining = max(0, p.limits.header_bytes - before);
    for c in data[..min(data.len, remaining)] {
        if p.start > 0 && p.text.len == p.start && p.fields >= p.limits.fields &&
           c != '\r' && c != '\n' { p.state = State.FieldLimit; break; }
        p.text.push(c);
        if p.cr && c == '\n' {
            p.cr = false;
            let line = p.text[p.start..p.text.len - 2];
            p.state = if p.start == 0 { request_line(p, line, multi) } else { field_line(p, line, multi) };
            p.start = p.text.len;
            if p.state != State.More { break; }
        } else if p.cr || c == '\n' {
            p.state = if p.start == 0 { State.BadLine } else { State.BadHeader };
            break;
        } else { p.cr = c == '\r'; }
    }
    // Only an incomplete head needs room for another byte. A final LF or
    // a syntax error at the exact limit already decided the result.
    if p.state == State.More && p.text.len >= p.limits.header_bytes { p.state = State.HeaderLimit; }
    return p.text.len - before;
}

// Only normal EOF finalizes a partial head. A transport error is not EOF.
fn finish(p: Parser&) -> State {
    // EOF can arrive before the first call, even with a zero byte budget.
    if p.state == State.More { feed(p, ""); }
    if p.state == State.More { p.state = State.Truncated; }
    return p.state;
}

// The head keeps its own bytes. Never retain a view into a transport buffer.
// Only Request.state == Done permits dispatch, even if the head is complete.
const max_request_body = 4096;
struct Request {
    head:       Parser                 = Parser {},
    body_limit: i64                    = max_request_body,
    body:       u8[..max_request_body] = [],
    state:      State                  = State.More,
}

fn method(r: const Request&) -> const u8[:] {
    if r.state != State.Done { return ""; }
    return r.head.text[..r.head.method_end];
}

fn content_type(r: const Request&) -> const u8[:] {
    if r.state != State.Done { return ""; }
    return r.head.text[r.head.media_start..r.head.media_end];
}

// Return exactly the bytes consumed from this fragment, leaving any suffix
// for the caller. Length is checked before copying the first body byte.
fn feed_request(r: Request&, data: const u8[:]) -> i64 {
    if r.state != State.More { return 0; }
    if r.body_limit < 0 || r.body_limit > max_request_body { r.state = State.BadLimits; return 0; }
    var used = 0;
    if r.head.state == State.More {
        used = feed_head(r.head, data, true);
        if r.head.state != State.Done { r.state = r.head.state; return used; }
        let verb = r.head.text[..r.head.method_end];
        let writes = verb == "POST" || verb == "PUT";
        if writes && !r.head.has_length { r.state = State.BadLength; return used; }
        if !writes && r.head.length != 0 { r.state = State.Body; return used; }
    }
    if r.head.length > r.body_limit { r.state = State.Body; return used; }
    let n = min(r.head.length - r.body.len, data.len - used);
    r.body.append(data[used..used + n]);
    if r.body.len == r.head.length { r.state = State.Done; }
    return used + n;
}

fn finish_request(r: Request&) -> State {
    if r.state == State.More { feed_request(r, ""); }
    if r.state == State.More { r.state = State.Truncated; }
    return r.state;
}

const max_body = 3840;

// IMF-fixdate, supplied by the application so that encoding needs no clock.
fn http_date(at: datetime::Timestamp) -> u8[..29], bool {
    var out: u8[..29] = [];
    let c, ok = datetime::to_calendar(at);
    if !ok { return out, false; }
    let weekdays = "SunMonTueWedThuFriSat";
    let months = "JanFebMarAprMayJunJulAugSepOctNovDec";
    let day = (div_euclid(at.seconds, 86400) + 4) % 7 * 3;
    let month = (c.month - 1) * 3;
    fn pair(n: i64) { format_int(out, n, 10, 2, '0'); }
    out.append(weekdays[day..day + 3]);
    out.append(", "); pair(c.day); out.push(' ');
    out.append(months[month..month + 3]); out.push(' ');
    format_int(out, c.year, 10, 4, '0');
    out.push(' '); pair(c.hour); out.push(':'); pair(c.minute); out.push(':'); pair(c.second);
    out.append(" GMT");
    return out, true;
}

fn reason(status: i64) -> const u8[:] {
    return match status {
        200 => "OK", 400 => "Bad Request", 404 => "Not Found", 405 => "Method Not Allowed",
        408 => "Request Timeout", 413 => "Content Too Large", 414 => "URI Too Long",
        417 => "Expectation Failed", 431 => "Request Header Fields Too Large",
        500 => "Internal Server Error", 503 => "Service Unavailable", 504 => "Gateway Timeout",
        505 => "HTTP Version Not Supported", _ => "",
    };
}

// Suggested error response for a terminal parse failure. More and Done are
// not errors. Send an empty body when rejecting unsupported methods (HEAD).
fn error_status(state: State) -> i64 {
    return match state {
        More => 0, Done => 0, Method => 405, Version => 505, TargetLimit => 414,
        HeaderLimit => 431, FieldLimit => 431, Body => 413, Expectation => 417,
        BadLimits => 500, _ => 400,
    };
}

// Encode a single UTF-8 text response that fits net::write_all. No user
// bytes appear in headers. Failure always returns an empty array and false.
fn response(status: i64, body: const u8[:], at: datetime::Timestamp) -> u8[..4096], bool {
    return encode(status, body, at, false, if status == 405 { "GET" } else { "" });
}

// Only a validated method list may be inserted into Allow.
fn json_response(status: i64, body: const u8[:], at: datetime::Timestamp, allow: const u8[:] = "") -> u8[..4096], bool {
    return encode(status, body, at, true, allow);
}

fn encode(status: i64, body: const u8[:], at: datetime::Timestamp, json: bool, allow: const u8[:]) -> u8[..4096], bool {
    var out: u8[..4096] = [];
    if (status == 405) != (allow.len > 0) || allow.len > 48 { return out, false; }
    if allow.len > 0 {
        var start = 0;
        loop {
            let end = http1::token_end(allow, start);
            if end == start { return out, false; }
            if end == allow.len { break; }
            if allow[end] != ',' { return out, false; }
            start = http1::skip_space(allow, end + 1);
        }
    }
    let phrase = if json {
        match status {
            201 => "Created", 204 => "No Content", 409 => "Conflict", 415 => "Unsupported Media Type",
            _ => reason(status),
        }
    } else { reason(status) };
    if status == 204 && body.len != 0 { return out, false; }
    if phrase.len == 0 || body.len > max_body || !utf8::valid(body) { return out, false; }
    let date, valid = http_date(at);
    if !valid { return out, false; }
    out.append("HTTP/1.1 "); format_int(out, status); out.push(' '); out.append(phrase);
    out.append("\r\nDate: "); out.append(date);
    if status == 405 { out.append("\r\nAllow: "); out.append(allow); }
    out.append("\r\nConnection: close\r\n");
    if status == 204 { out.append("\r\n"); return out, true; }
    out.append(if json { "Content-Type: application/json\r\n" } else { "Content-Type: text/plain; charset=utf-8\r\n" });
    out.append("Content-Length: ");
    format_int(out, body.len);
    out.append("\r\n\r\n");
    out.append(body);
    return out, true;
}

// Incremental parsing of one HTTP/1.1 response to a GET. No network dependencies.
namespace http1;
import std;

enum State {
    More, Done, BadLimits, HeaderLimit, FieldLimit, BodyLimit, FramingLimit,
    BadStatus, BadHeader, BadLength, BadChunk, Unsupported, Truncated,
}
enum Phase { StatusLine, Headers, Fixed, CloseBody, ChunkSize, ChunkBody, ChunkCR, ChunkLF, Trailers }

// Octets on the wire, except fields (a count) and body_bytes (decoded content).
struct Limits {
    header_bytes:  i64 = 32768,
    fields:        i64 = 100,
    body_bytes:    i64 = 16777216,
    framing_bytes: i64 = 1048576,
}

struct Field { start: i64, colon: i64, value: i64, end: i64 }

// One owner for the header bytes, field offsets and body. No borrow into feed's input.
root struct Parser {
    limits:        Limits     = Limits {},
    state:         State      = State.More,
    status:        i64        = 0,
    consumed:      i64        = 0,
    body:          u8[>..]    = [],
    fields:        Field[>..] = [],
    text:          u8[>..]    = [],
    phase:         Phase      = Phase.StatusLine,
    start:         i64        = 0,
    cr:            bool       = false,
    header_bytes:  i64        = 0,
    field_count:   i64        = 0,
    framing_bytes: i64        = 0,
    remaining:     i64        = -1,
    chunked:       bool       = false,
}

// Fixed-capacity storage can live in an async frame. The text buffer holds
// ordinary fields and one temporary size line within the two byte budgets.
struct Bounded {
    limits:        Limits      = Limits { header_bytes: 8192, fields: 64, body_bytes: 8192, framing_bytes: 8192 },
    state:         State       = State.More,
    status:        i64         = 0,
    consumed:      i64         = 0,
    body:          u8[..8192]  = [],
    fields:        Field[..64] = [],
    text:          u8[..16384] = [],
    phase:         Phase       = Phase.StatusLine,
    start:         i64         = 0,
    cr:            bool        = false,
    header_bytes:  i64         = 0,
    field_count:   i64         = 0,
    framing_bytes: i64         = 0,
    remaining:     i64         = -1,
    chunked:       bool        = false,
}

fn equal_name(a: const u8[:], b: const u8[:]) -> bool {
    if a.len != b.len { return false; }
    for i in a.len {
        if a[i] == b[i] { continue; }
        if !ascii::is_alpha(a[i]) || (a[i] | 32) != (b[i] | 32) { return false; }
    }
    return true;
}

// Return the first matching field, excluding trailers. An empty value can be present.
// The returned view borrows the completed parser, not a caller's input fragment.
fn header(p: const Parser&, name: const u8[:]) -> const u8[:], bool {
    if p.state == State.Done {
        for f in p.fields {
            if equal_name(p.text[f.start..f.colon], name) {
                return p.text[f.value..f.end], true;
            }
        }
    }
    return "", false;
}

fn space(c: u8) -> bool { c == ' ' || c == '\t' }
fn visible(c: u8) -> bool { c == '\t' || (c >= 32 && c != 127) }
fn token(c: u8) -> bool {
    if ascii::is_alnum(c) { return true; }
    for b in "!#$%&'*+-.^_\x60|~" { if b == c { return true; } }
    return false;
}

fn status_line<P>(p: P&, line: const u8[:]) -> State {
    if line.len < 13 || line[..9] != "HTTP/1.1 " || line[12] != ' ' { return State.BadStatus; }
    var code: i64 = 0;
    for c in line[9..12] {
        if !ascii::is_digit(c) { return State.BadStatus; }
        code = code * 10 + (c - '0');
    }
    if code < 100 || code > 599 { return State.BadStatus; }
    for c in line[13..] { if !visible(c) { return State.BadStatus; } }
    if code == 101 { return State.Unsupported; }
    p.status = code;
    p.phase = Phase.Headers;
    return State.More;
}

// Parse an exact nonnegative signed-64-bit number without wrapping.
fn number(s: const u8[:], base: i64) -> i64 {
    if s.len == 0 { return -1; }
    var n: i64 = 0;
    for c in s {
        let digit = ascii::hex_value(c);
        if digit < 0 || digit >= base || n > (9223372036854775807 - digit) / base { return -1; }
        n = n * base + digit;
    }
    return n;
}

fn end_headers<P>(p: P&) -> State {
    if p.status < 200 || p.status == 204 {
        if p.chunked || p.remaining >= 0 { return State.BadLength; }
        return State.Done;
    }
    if p.status == 304 { return State.Done; }
    if p.chunked { p.phase = Phase.ChunkSize; }
    else if p.remaining < 0 { p.phase = Phase.CloseBody; }
    else if p.remaining == 0 { return State.Done; }
    else if p.status == 205 { return State.BadLength; }
    else if p.remaining > p.limits.body_bytes { return State.BodyLimit; }
    else { p.phase = Phase.Fixed; }
    return State.More;
}

// Parse one field without CRLF. Offsets are relative to this line. Message
// framing and the meaning of each field belong to the caller.
fn parse_field(line: const u8[:]) -> Field, bool {
    let colon = token_end(line, 0);
    if colon == 0 || colon == line.len || line[colon] != ':' { return Field { .. }, false; }
    var a = colon + 1;
    var b = line.len;
    while a < b && space(line[a]) { a += 1; }
    while a < b && space(line[b - 1]) { b -= 1; }
    for c in line[a..b] { if !visible(c) { return Field { .. }, false; } }
    return Field { 0, colon, a, b }, true;
}

fn field_line<P>(p: P&, line: const u8[:], trailer: bool) -> State {
    if line.len == 0 {
        if trailer { return State.Done; }
        return end_headers(p);
    }
    p.field_count += 1;
    let f, valid = parse_field(line);
    if !valid { return State.BadHeader; }
    let name = line[..f.colon];
    let value = line[f.value..f.end];
    if equal_name(name, "content-length") {
        if trailer || p.remaining >= 0 || p.chunked { return State.BadLength; }
        p.remaining = number(value, 10);
        if p.remaining < 0 { return State.BadLength; }
    } else if equal_name(name, "transfer-encoding") {
        if trailer || p.chunked || p.remaining >= 0 { return State.BadLength; }
        if !equal_name(value, "chunked") { return State.Unsupported; }
        p.chunked = true;
    } else if equal_name(name, "content-encoding") {
        if trailer { return State.BadHeader; }
        // A 304 can describe the cached representation without sending it.
        if p.status != 304 && !equal_name(value, "identity") { return State.Unsupported; }
    } else if trailer && equal_name(name, "upgrade") { return State.BadHeader; }
    // Upgrade can advertise a future choice, including on 426. Only 101
    // switches protocols, and is rejected at the status line.
    if !trailer { p.fields.push(Field { p.start, p.start + f.colon, p.start + f.value, p.start + f.end }); }
    return State.More;
}

fn skip_space(s: const u8[:], at: i64) -> i64 {
    var i = at;
    while i < s.len && space(s[i]) { i += 1; }
    return i;
}

fn token_end(s: const u8[:], at: i64) -> i64 {
    var i = at;
    while i < s.len && token(s[i]) { i += 1; }
    return i;
}

// RFC 9112 §7.1.1. Validate the extensions, including quoted pairs, then discard them.
fn extensions(s: const u8[:]) -> bool {
    var i: i64 = 0;
    while i < s.len {
        i = skip_space(s, i);
        if i == s.len || s[i] != ';' { return false; }
        let key = skip_space(s, i + 1);
        i = token_end(s, key);
        if i == key { return false; }
        let eq = skip_space(s, i);
        if eq == s.len || s[eq] != '=' { continue; }
        let at = skip_space(s, eq + 1);
        if at == s.len { return false; }
        if s[at] != '"' {
            i = token_end(s, at);
            if i == at { return false; }
            continue;
        }
        i = at + 1;
        while i < s.len && s[i] != '"' {
            if s[i] == '\\' { i += 1; }
            if i == s.len || !visible(s[i]) { return false; }
            i += 1;
        }
        if i == s.len { return false; }
        i += 1;
    }
    return true;
}

fn chunk_size(line: const u8[:]) -> i64 {
    var i: i64 = 0;
    while i < line.len && ascii::hex_value(line[i]) >= 0 { i += 1; }
    let size = number(line[..i], 16);
    return if size < 0 || !extensions(line[i..]) { -1 } else { size };
}

fn size_line<P>(p: P&, line: const u8[:]) -> State {
    let size = chunk_size(line);
    if size < 0 { return State.BadChunk; }
    if size > 0 && p.status == 205 { return State.BadLength; }
    if size > p.limits.body_bytes - p.body.len { return State.BodyLimit; }
    p.remaining = size;
    p.phase = if size == 0 { Phase.Trailers } else { Phase.ChunkBody };
    return State.More;
}

// Keep only ordinary header lines. The suffix of text doubles as scratch for
// status, chunk sizes and trailers. Offsets stay valid when text grows.
fn end_line<P>(p: P&) -> State {
    let before = p.phase;
    let line = p.text[p.start..];
    let result = match before {
        StatusLine => status_line(p, line),
        Headers => field_line(p, line, false),
        Trailers => field_line(p, line, true),
        _ => size_line(p, line),
    };
    if before == Phase.Headers { p.start = p.text.len; }
    else { p.text.resize(p.start, 0); }
    return result;
}

fn framing<P>(p: P&, c: u8) -> State {
    if p.phase == Phase.ChunkSize || p.phase == Phase.ChunkCR || p.phase == Phase.ChunkLF {
        if p.framing_bytes >= p.limits.framing_bytes { return State.FramingLimit; }
        p.framing_bytes += 1;
        if p.phase == Phase.ChunkCR {
            if c != '\r' { return State.BadChunk; }
            p.phase = Phase.ChunkLF;
            return State.More;
        }
        if p.phase == Phase.ChunkLF {
            if c != '\n' { return State.BadChunk; }
            p.phase = Phase.ChunkSize;
            return State.More;
        }
    } else {
        if p.header_bytes >= p.limits.header_bytes { return State.HeaderLimit; }
        // An empty terminating line is still legal at the field limit.
        // Stop before buffering any bytes of an excess field.
        if p.field_count >= p.limits.fields && p.phase != Phase.StatusLine &&
           p.start == p.text.len && !p.cr && c != '\r' && c != '\n' { return State.FieldLimit; }
        p.header_bytes += 1;
    }
    if p.cr && c == '\n' { p.cr = false; return end_line(p); }
    if p.cr || c == '\n' {
        if p.phase == Phase.ChunkSize { return State.BadChunk; }
        if p.phase == Phase.StatusLine { return State.BadStatus; }
        return State.BadHeader;
    }
    if c == '\r' { p.cr = true; }
    else { p.text.push(c); }
    return State.More;
}

fn valid_limits(l: Limits) -> bool {
    l.header_bytes >= 0 && l.fields >= 0 && l.body_bytes >= 0 && l.framing_bytes >= 0
}

// Consume at most one response. Pass the unused suffix to a fresh parser.
// Errors are terminal. A partial body must not be used unless state is Done.
fn feed(p: Parser&, data: const u8[:]) -> i64 { return consume(p, data); }
fn feed(p: Bounded&, data: const u8[:]) -> i64 { return consume(p, data); }
fn fits(p: const Parser&) -> bool { return valid_limits(p.limits); }
fn fits(p: const Bounded&) -> bool {
    let l = p.limits;
    return valid_limits(l) && l.header_bytes <= 8192 && l.fields <= 64 && l.body_bytes <= 8192 && l.framing_bytes <= 8192;
}
fn consume<P>(p: P&, data: const u8[:]) -> i64 {
    if p.state != State.More { return 0; }
    if !fits(p) {
        p.state = State.BadLimits;
        return 0;
    }
    var i: i64 = 0;
    while i < data.len && p.state == State.More {
        if p.phase == Phase.CloseBody {
            if p.status == 205 { p.state = State.BadLength; break; }
            let n = min(data.len - i, p.limits.body_bytes - p.body.len);
            p.body.append(data[i..i + n]);
            i += n;
            if i < data.len { p.state = State.BodyLimit; }
        } else if p.phase == Phase.Fixed || p.phase == Phase.ChunkBody {
            let n = min(data.len - i, p.remaining);
            p.body.append(data[i..i + n]);
            i += n;
            p.remaining -= n;
            if p.remaining == 0 {
                if p.phase == Phase.Fixed { p.state = State.Done; }
                else { p.phase = Phase.ChunkCR; }
            }
        } else {
            p.state = framing(p, data[i]);
            if p.state == State.HeaderLimit || p.state == State.FramingLimit || p.state == State.FieldLimit { break; }
            i += 1;
        }
    }
    p.consumed += i;
    return i;
}

// Signal normal end of the stream. Never call this to turn a transport error into EOF.
fn finish(p: Parser&) -> State { return finish_message(p); }
fn finish(p: Bounded&) -> State { return finish_message(p); }
fn finish_message<P>(p: P&) -> State {
    if p.state == State.More {
        if !fits(p) { p.state = State.BadLimits; }
        else { p.state = if p.phase == Phase.CloseBody { State.Done } else { State.Truncated }; }
    }
    return p.state;
}

// Start a new response after an informational one. A ninth interim response
// stops the decoder. The caller rejects excess hints and any trailing bytes.
fn reset<P>(p: P&) {
    p.state = State.More;
    p.status = 0;
    p.consumed = 0;
    p.body = [];
    p.fields = [];
    p.text = [];
    p.phase = Phase.StatusLine;
    p.start = 0;
    p.cr = false;
    p.header_bytes = 0;
    p.field_count = 0;
    p.framing_bytes = 0;
    p.remaining = -1;
    p.chunked = false;
}
const max_interim = 8;
fn feed_final<P>(p: P&, data: const u8[:], interim: i64&) -> i64 {
    var used = 0;
    while used < data.len && p.state == State.More {
        used += feed(p, data[used..]);
        if p.state == State.Done && p.status < 200 {
            interim += 1;
            if interim > max_interim { break; }
            reset(p);
        }
    }
    return used;
}

// Use only validated host/target bytes. Reject any field separators, even
// for callers with their own origin-form and DNS validation.
fn json_request(method: const u8[:], host: const u8[:], port: u16, target: const u8[:],
                body: const u8[:], authorization: const u8[:], keep: bool) -> u8[>..] {
    var out: u8[>..] = [];
    let write = method == "POST" || method == "PUT";
    if !write && (body.len != 0 || (method != "GET" && method != "DELETE")) { return out; }
    if host.len == 0 || port == 0 || target.len == 0 || target[0] != '/' { return out; }
    for s in [host, target] { for c in s { if c < 33 || c > 126 { return out; } } }
    for c in authorization { if c < 32 || c > 126 { return out; } }
    out.append(str(method, " ", target, " HTTP/1.1\r\nHost: ", host, ":", port,
                   "\r\nAccept: application/json\r\nAccept-Encoding: identity\r\n"));
    if authorization.len > 0 { out.append("Authorization: "); out.append(authorization); out.append("\r\n"); }
    if write { out.append(str("Content-Type: application/json\r\nContent-Length: ", body.len, "\r\n")); }
    out.append(if keep { "Connection: keep-alive\r\n\r\n" } else { "Connection: close\r\n\r\n" });
    out.append(body);
    return out;
}

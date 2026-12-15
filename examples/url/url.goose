// HTTP(S) references in ASCII. Split delimiters before decoding any component.
namespace url;
import std;
import net;

enum Kind { Ok, Scheme, Host, Port, Path, Query, Fragment, Escape }
struct Error { kind: Kind = Kind.Ok, at: i64 = -1 }

// All slices borrow the original input. Host excludes IPv6 brackets.
// The port number includes the scheme default. port_text preserves its spelling.
struct View {
    scheme:       const u8[:] = "",
    host:         const u8[:] = "",
    ipv6:         bool        = false,
    port_text:    const u8[:] = "",
    port:         u16         = 0,
    path:         const u8[:] = "",
    query:        const u8[:] = "",
    has_query:    bool        = false,
    fragment:     const u8[:] = "",
    has_fragment: bool        = false,
}

fn unreserved(c: u8) -> bool {
    return ascii::is_alnum(c) || c == '-' || c == '.' || c == '_' || c == '~';
}

// Encode one component as bytes. A literal '+' is never a space.
fn encode_component(bytes: const u8[:]) -> u8[>..] {
    let hex = "0123456789ABCDEF";
    var out: u8[>..] = [];
    for c in bytes {
        if unreserved(c) { out.push(c); }
        else {
            out.push('%');
            out.push(hex[c >> 4]);
            out.push(hex[c & 15]);
        }
    }
    return out;
}

fn escaped_byte(s: const u8[:], i: i64) -> i64 {
    if s.len - i < 3 { return -1; }
    let h = ascii::hex_value(s[i + 1]);
    let l = ascii::hex_value(s[i + 2]);
    if h < 0 || l < 0 { return -1; }
    return h * 16 + l;
}

// Decode once. On failure return no partial bytes and the offset of '%'.
fn decode(s: const u8[:]) -> u8[>..], Error {
    var out: u8[>..] = [];
    var i = 0;
    while i < s.len {
        if s[i] == '%' {
            let b = escaped_byte(s, i);
            if b < 0 { return [], Error { kind: Kind.Escape, at: i }; }
            out.push(b as u8);
            i += 3;
        } else { out.push(s[i]); i += 1; }
    }
    return out, Error {};
}

// Deliver raw fields in wire order, distinguishing "?key" from "?key=".
fn each_param<F>(query: const u8[:]) {
    if query.len == 0 { return; }
    each_split(query, '&') { part =>
        let name, value, equals = split_once(part, '=');
        F(name, value, equals);
    };
}

// Report a bad byte relative to the caller's full input.
fn check_bytes(s: const u8[:], start: i64, part: Kind) -> Error {
    var i = 0;
    while i < s.len {
        let c = s[i];
        if c == '%' {
            if escaped_byte(s, i) < 0 { return Error { kind: Kind.Escape, at: start + i }; }
            i += 3;
            continue;
        }
        if !unreserved(c) && position("!$&'()*+,;=:@/", c) < 0 && !(part != Kind.Path && c == '?') {
            return Error { kind: part, at: start + i };
        }
        i += 1;
    }
    return Error {};
}

// Validate an already encoded HTTP origin-form request, including leading "//".
fn check_target(s: const u8[:]) -> Error {
    if s.len == 0 || s[0] != '/' { return Error { kind: Kind.Path, at: 0 }; }
    let path, query, found = split_once(s, '?');
    let err = check_bytes(path, 0, Kind.Path);
    if err.kind != Kind.Ok || !found { return err; }
    return check_bytes(query, path.len + 1, Kind.Query);
}

// ASCII DNS labels, also used by the host argument of getjson.
fn check_name(s: const u8[:]) -> Error {
    var size = 0;
    for c, i in s {
        if i >= 253 { return Error { kind: Kind.Host, at: i }; }
        if c == '.' {
            if size == 0 { return Error { kind: Kind.Host, at: i }; }
            if s[i - 1] == '-' { return Error { kind: Kind.Host, at: i - 1 }; }
            size = 0;
        } else {
            if size >= 63 || (!ascii::is_alnum(c) && !(c == '-' && size > 0)) {
                return Error { kind: Kind.Host, at: i };
            }
            size += 1;
        }
    }
    if s.len == 0 { return Error { kind: Kind.Host, at: 0 }; }
    if size == 0 || s[s.len - 1] == '-' { return Error { kind: Kind.Host, at: s.len - 1 }; }
    return Error {};
}

fn authority(v: View&, s: const u8[:], start: i64) -> Error {
    var end = 0;
    if s.len > 0 && s[0] == '[' {
        let close = position(s, ']');
        if close < 0 { return Error { kind: Kind.Host, at: start + s.len }; }
        v.host = s[1..close];
        let zone = position(v.host, '%');
        if zone >= 0 { return Error { kind: Kind.Host, at: start + 1 + zone }; }
        let address, valid = net::parse_ip(v.host, 0);
        if !valid || address.family != 6 { return Error { kind: Kind.Host, at: start + 1 }; }
        v.ipv6 = true;
        end = close + 1;
    } else {
        while end < s.len && s[end] != ':' { end += 1; }
        v.host = s[..end];
        let err = check_name(v.host);
        if err.kind != Kind.Ok { return Error { kind: Kind.Host, at: start + err.at }; }
    }
    if end == s.len { return Error {}; }
    if s[end] != ':' { return Error { kind: Kind.Host, at: start + end }; }
    v.port_text = s[end + 1..];
    var port = 0;
    for c, i in v.port_text {
        if !ascii::is_digit(c) { return Error { kind: Kind.Port, at: start + end + 1 + i }; }
        port = port * 10 + (c as i64 - '0');
        if port > 65535 { return Error { kind: Kind.Port, at: start + end + 1 + i }; }
    }
    if port == 0 { return Error { kind: Kind.Port, at: start + end + 1 }; }
    v.port = port as u16;
    return Error {};
}

fn http_port(s: const u8[:]) -> u16 {
    if s.len != 4 && s.len != 5 { return 0; }
    for c, i in s {
        if (c | 32) != "https"[i] { return 0; }
    }
    return if s.len == 4 { 80 } else { 443 };
}

fn parse_parts(text: const u8[:], absolute: bool) -> View, Error {
    var v = View {};
    let head, fragment, has_fragment = split_once(text, '#');
    let main_part, query, has_query = split_once(head, '?');
    var at = 0;
    while at < main_part.len && main_part[at] != '/' && main_part[at] != ':' { at += 1; }
    if at < main_part.len && main_part[at] == ':' {
        v.scheme = main_part[..at];
        v.port = http_port(v.scheme);
        if v.port == 0 { return View {}, Error { kind: Kind.Scheme, at: 0 }; }
        at += 1;
        if !starts_with(main_part[at..], "//") { return View {}, Error { kind: Kind.Host, at: at }; }
    } else {
        if absolute { return View {}, Error { kind: Kind.Scheme, at: 0 }; }
        at = 0;
    }
    if starts_with(main_part[at..], "//") {
        at += 2;
        let start = at;
        while at < main_part.len && main_part[at] != '/' { at += 1; }
        let err = authority(v, main_part[start..at], start);
        if err.kind != Kind.Ok { return View {}, err; }
    }
    v.path = main_part[at..];
    v.query = query;
    v.has_query = has_query;
    v.fragment = fragment;
    v.has_fragment = has_fragment;
    let path_err = check_bytes(v.path, at, Kind.Path);
    if path_err.kind != Kind.Ok { return View {}, path_err; }
    let query_err = check_bytes(query, main_part.len + 1, Kind.Query);
    if query_err.kind != Kind.Ok { return View {}, query_err; }
    let frag_err = check_bytes(fragment, head.len + 1, Kind.Fragment);
    if frag_err.kind != Kind.Ok { return View {}, frag_err; }
    return v, Error {};
}

fn parse(text: const u8[:]) -> View, Error { return parse_parts(text, true); }

fn append_host(out: u8[>..]&, v: View) {
    out.append("://");
    if v.ipv6 { out.push('['); }
    out.append(v.host);
    if v.ipv6 { out.push(']'); }
    if v.port_text.len > 0 { out.push(':'); out.append(v.port_text); }
}

fn append_query(out: u8[>..]&, v: View) {
    if v.has_query { out.push('?'); out.append(v.query); }
}

fn append_fragment(out: u8[>..]&, v: View) {
    if v.has_fragment { out.push('#'); out.append(v.fragment); }
}

// Reproduce the original spelling of a successfully parsed absolute URL.
fn render(v: View) -> u8[>..] {
    var out: u8[>..] = [];
    out.append(v.scheme);
    append_host(out, v);
    out.append(v.path);
    append_query(out, v);
    append_fragment(out, v);
    return out;
}

// The leading slash is implicit. For the base, only segments ending
// in '/' belong to the merged directory. Preserve empty segments and
// let '..' pop across the join, but never into the authority.
fn append_segments(out: u8[>..]&, start: i64, path: const u8[:], directory: bool = false) {
    var at = 0;
    loop {
        let first = at;
        while at < path.len && path[at] != '/' { at += 1; }
        if directory && at == path.len { break; }
        let part = path[first..at];
        if part == "." || part == ".." {
            if part == ".." {
                while out.len > start {
                    let c = out.pop();
                    if c == '/' { break; }
                }
            }
            if at == path.len { out.push('/'); }
        } else {
            out.push('/');
            out.append(part);
        }
        if at == path.len { break; }
        at += 1;
    }
}

// Resolve against a parsed absolute base (RFC 3986 section 5.2).
// Errors point into the reference. Fragments are never inherited.
fn resolve(base: View, reference: const u8[:]) -> u8[>..], Error {
    let r, err = parse_parts(reference, false);
    var out: u8[>..] = [];
    if err.kind != Kind.Ok { return out, err; }
    if r.scheme.len > 0 { out.append(r.scheme); }
    else { out.append(base.scheme); }
    if r.host.len > 0 { append_host(out, r); }
    else { append_host(out, base); }
    let start = out.len;
    if r.host.len == 0 && r.path.len == 0 {
        out.append(base.path);
        if r.has_query { append_query(out, r); }
        else { append_query(out, base); }
    } else {
        if r.path.len > 0 {
            if r.path[0] == '/' { append_segments(out, start, r.path[1..]); }
            else {
                if base.path.len > 0 { append_segments(out, start, base.path[1..], true); }
                append_segments(out, start, r.path);
            }
        }
        append_query(out, r);
    }
    append_fragment(out, r);
    return out, Error {};
}

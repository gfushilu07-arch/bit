// Small static routing tables. Only the final segment can be a parameter.
// Store method and path literals in the caller. A Match owns all its data.
namespace httproute;
import std;
import url;

struct Rule { verb: const u8[:], path: const u8[:], handler: i64, capture: bool = false }
enum Kind { BadTarget, Missing, Method, Found, BadRules }
struct Match {
    kind:    Kind      = Kind.BadTarget,
    handler: i64       = 0,
    allow:   u8[..48]  = [],
    value:   u8[..256] = [],
    query:   bool      = false,
}

fn valid(rules: const Rule[:]) -> bool {
    for r, i in rules {
        if url::check_target(r.path).kind != url::Kind.Ok || position(r.path, '?') >= 0 { return false; }
        if r.capture && r.path[r.path.len - 1] != '/' { return false; }
        if r.verb != "GET" && r.verb != "POST" && r.verb != "PUT" && r.verb != "DELETE" { return false; }
        for earlier in rules[..i] {
            if earlier.path == r.path && earlier.capture == r.capture && earlier.verb == r.verb { return false; }
        }
    }
    return true;
}

// Match literals before captures, even when only the capture accepts this verb.
// The query is explicitly separated before applying any percent-decoding.
fn lookup(rules: const Rule[:], verb: const u8[:], target: const u8[:]) -> Match {
    if !valid(rules) { return Match { kind: Kind.BadRules }; }
    if url::check_target(target).kind != url::Kind.Ok { return Match {}; }
    let path, query, has_query = split_once(target, '?');
    var result = Match { kind: Kind.Missing, query: has_query };
    for capture in [false, true] {
        for r in rules {
            if r.capture != capture { continue; }
            if capture {
                if !starts_with(path, r.path) || path.len == r.path.len { continue; }
                let raw = path[r.path.len..];
                if position(raw, '/') >= 0 { continue; }
                if result.kind == Kind.Missing {
                    let text, error = url::decode(raw);
                    if error.kind != url::Kind.Ok || text.len > 256 || !utf8::valid(text) ||
                       text == "." || text == ".." { return Match {}; }
                    for b in text { if b < 32 || b == 127 || b == '/' || b == '\\' { return Match {}; } }
                    result.value.append(text);
                }
            } else if r.path != path { continue; }
            if result.kind == Kind.Missing { result.kind = Kind.Method; }
            if result.allow.len > 0 { result.allow.append(", "); }
            result.allow.append(r.verb);
            if verb == r.verb { result.handler = r.handler; result.kind = Kind.Found; }
        }
        if result.kind != Kind.Missing { break; }
    }
    return result;
}

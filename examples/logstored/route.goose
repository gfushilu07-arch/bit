// Synchronous routing. Retain no slices into the parser or the receive buffer.
namespace route;
import http1server;
import std;
import url;

enum Action { Bad, Missing, Health, All, Filter }
struct Request {
    action: Action                        = Action.Bad,
    level:  u8[..http1server::max_target] = [],
}

fn local(host: const u8[:], port: u16) -> bool {
    let name, service, found = split_once(host, ':');
    if !found || service != str(port) { return false; }
    if name == "127.0.0.1" { return true; }
    if name.len != "localhost".len { return false; }
    var lower: u8[9] = [0; 9];
    lower[..].move_from(name);
    to_lower(lower);
    return lower == "localhost";
}

fn parse(target: const u8[:], host: const u8[:], port: u16) -> Request {
    if !local(host, port) { return Request {}; }
    if target == "/health" { return Request { action: Action.Health }; }
    let path, query, has_query = split_once(target, '?');
    if path == "/health" { return Request {}; }
    if path != "/count" { return Request { action: Action.Missing }; }
    if !has_query { return Request { action: Action.All }; }
    // Require exactly one pair. Split before decoding so escaped delimiters
    // remain data. '+' is literal. An explicit empty value is a real filter.
    let key, raw, pair = split_once(query, '=');
    if !pair || position(query, '&') >= 0 { return Request {}; }
    let name, bad_key = url::decode(key);
    if bad_key.kind != url::Kind.Ok || name != "level" { return Request {}; }
    let value, bad_value = url::decode(raw);
    if bad_value.kind != url::Kind.Ok || !utf8::valid(value) || value.len > http1server::max_target {
        return Request {};
    }
    var result = Request { action: Action.Filter };
    result.level.append(value);
    return result;
}

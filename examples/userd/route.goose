namespace route;
import http1;
import http1server;
import httproute;
import json;
import std;
import userapi;

const rules = [
    httproute::Rule { verb: "GET", path: "/health", handler: 1 },
    httproute::Rule { verb: "GET", path: "/ready", handler: 6 },
    httproute::Rule { verb: "POST", path: "/users", handler: 2 },
    httproute::Rule { verb: "GET", path: "/users/", handler: 3, capture: true },
    httproute::Rule { verb: "PUT", path: "/users/", handler: 4, capture: true },
    httproute::Rule { verb: "DELETE", path: "/users/", handler: 5, capture: true },
];

// Only Ok may enter the storage adapter. Every other result is final.
struct Decision {
    result:  userapi::Result,
    command: userapi::Command = userapi::Command { action: userapi::Action.Health },
    allow:   u8[..48]         = [],
}

fn answer(result: userapi::Result) -> Decision { return Decision { result: result }; }

fn local(host: const u8[:], port: u16) -> bool {
    let name, service, found = split_once(host, ':');
    return found && service == str(port) && (name == "127.0.0.1" || http1::equal_name(name, "localhost"));
}

fn is_json(media: const u8[:]) -> bool {
    let kind, param, found = split_once(media, ';');
    return http1::equal_name(kind, "application/json") &&
           (!found || http1::equal_name(param[http1::skip_space(param, 0)..], "charset=utf-8"));
}

fn decode(action: userapi::Action, id: i64, data: const u8[:]) -> Decision {
    if data.len > userapi::max_body { return answer(userapi::Result.TooLarge); }
    if !utf8::valid(data) { return answer(userapi::Result.Invalid); }
    var doc:     json::Node[>..] = [];
    var decoded: u8[>..]         = [];
    let root, error = json::parse(data, doc, decoded);
    guard root else { return answer(userapi::Result.Invalid); }
    match root.val { Obj => {}, _ => { return answer(userapi::Result.Invalid); }, }
    let creating = action == userapi::Action.Create;
    let key = if creating { "id" } else { "version" };
    let number_error = if creating { userapi::Result.BadId } else { userapi::Result.BadVersion };
    var p = userapi::Profile { id: id };
    var seen_number = false;
    var item = root.first;
    while item {
        if item.key == key {
            let n, ok = json::as_i64(item);
            if seen_number || !ok || !userapi::number(n) { return answer(number_error); }
            if creating { p.id = n; } else { p.version = n; }
            seen_number = true;
        } else if item.key == "name" {
            let text, ok = json::as_string(item);
            if p.name.len != 0 || !ok || !userapi::valid_name(text) { return answer(userapi::Result.BadName); }
            p.name.append(text);
        } else { return answer(userapi::Result.Invalid); }
        item .= item.next;
    }
    if !seen_number { return answer(number_error); }
    if p.name.len == 0 { return answer(userapi::Result.BadName); }
    return Decision { result: userapi::Result.Ok, command: userapi::Command { action: action, profile: p } };
}

fn template(r: const http1server::Request&) -> const u8[:] {
    if r.state != http1server::State.Done { return ""; }
    let path, query, found = split_once(http1server::target(r.head), '?');
    if path == "/health" { return "/health"; }
    if path == "/ready" { return "/ready"; }
    if path == "/users" { return "/users"; }
    if starts_with(path, "/users/") { return "/users/{id}"; }
    return "";
}
fn dispatch(r: const http1server::Request&, port: u16, ready: bool = true) -> Decision {
    if r.state == http1server::State.Body || r.state == http1server::State.FramingLimit { return answer(userapi::Result.TooLarge); }
    if r.state != http1server::State.Done || !local(http1server::host(r.head), port) {
        return answer(userapi::Result.Invalid);
    }
    let m = httproute::lookup(rules, http1server::method(r), http1server::target(r.head));
    if m.query { return answer(userapi::Result.Invalid); }
    match m.kind {
        BadRules => { return answer(userapi::Result.Failure); },
        BadTarget => { return answer(userapi::Result.Invalid); },
        Missing => { return answer(userapi::Result.NotFound); },
        Method => { return Decision { result: userapi::Result.Method, allow: m.allow }; },
        Found => {},
    }
    if m.handler == 6 { return answer(if ready { userapi::Result.Healthy } else { userapi::Result.Busy }); }
    if m.handler == 1 { return answer(userapi::Result.Healthy); }
    var id = 0;
    if m.handler != 2 {
        let n, ok = parse_uint(m.value);
        if !ok || n == 0 || n > 2147483647 || m.value != str(n) { return answer(userapi::Result.BadId); }
        id = n as i64;
    }
    if m.handler == 3 || m.handler == 5 {
        let action = if m.handler == 3 { userapi::Action.Read } else { userapi::Action.Delete };
        return Decision { result: userapi::Result.Ok,
                          command: userapi::Command { action: action, profile: userapi::Profile { id: id } } };
    }
    if !is_json(http1server::content_type(r)) { return answer(userapi::Result.MediaType); }
    return decode(if m.handler == 2 { userapi::Action.Create } else { userapi::Action.Update }, id, r.body);
}

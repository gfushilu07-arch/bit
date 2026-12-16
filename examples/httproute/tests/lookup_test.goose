import httproute;
import task;

const rules = [
    httproute::Rule { verb: "PUT", path: "/items/", handler: 1, capture: true },
    httproute::Rule { verb: "GET", path: "/items/", handler: 2, capture: true },
    httproute::Rule { verb: "GET", path: "/items/latest", handler: 3 },
];

async fn copy() {
    var bytes: u8[..48] = [];
    bytes.append("/items/%25ab?x=%2F");
    let r = httproute::lookup(rules, "GET", bytes);
    for i in bytes.len { bytes[i] = 'x'; }
    await task::checkpoint();
    assert(r.kind == httproute::Kind.Found && r.handler == 2 && r.value == "%ab" && r.query);
}

fn main() {
    assert(httproute::valid(rules));
    assert(!httproute::valid([rules[0], rules[0]]));
    assert(httproute::lookup([rules[0], rules[0]], "PUT", "/items/x").kind == httproute::Kind.BadRules);
    assert(httproute::lookup(rules, "GET", "/items/latest").handler == 3);
    let wrong = httproute::lookup(rules, "PUT", "/items/latest");
    assert(wrong.kind == httproute::Kind.Method && wrong.allow == "GET");
    assert(httproute::lookup(rules, "POST", "/items/9").allow == "PUT, GET");
    for target in ["/other", "/items/", "/items/x/y"] {
        assert(httproute::lookup(rules, "GET", target).kind == httproute::Kind.Missing);
    }
    for target in ["/items/..", "/items/%2F", "/items/%ff", "/items/%00", "/items/%", "/items/%5C"] {
        assert(httproute::lookup(rules, "GET", target).kind == httproute::Kind.BadTarget);
    }
    match task::run(copy()) { Completed => {}, _ => { abort("capture lost after await"); }, }
}

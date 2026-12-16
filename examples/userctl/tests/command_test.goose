import httpclient;
import userctl;

fn main() {
    let create = userctl::parse(["userctl", "8123", "create", "7", "李\"一\\"]);
    assert(create.request.method == httpclient::Method.Post);
    assert(create.request.address == "http://127.0.0.1:8123/users");
    assert(create.request.body == "{\"id\":7,\"name\":\"李\\\"一\\\\\"}");
    let put = userctl::parse(["userctl", "8123", "update", "7", "1", "新用户"]);
    assert(put.expected == 200 && put.request.body == "{\"name\":\"新用户\",\"version\":1}");
    let get = userctl::parse(["userctl", "8123", "get", "7"]);
    assert(get.request.address == "http://127.0.0.1:8123/users/7");
    var reply = httpclient::Reply { status: 200 };
    reply.body.append("{\"id\":7,\"name\":\"新用户\",\"version\":2}");
    assert(userctl::valid(get, reply) && userctl::valid(put, reply));
    assert(!userctl::valid(create, reply));
    reply.body[6] = '8';
    assert(!userctl::valid(get, reply) && !userctl::valid(put, reply));
    for n in ["", "-1", "01", "0", "2147483648", "1x"] {
        assert(userctl::parse(["userctl", "8123", "get", n]).expected == 0);
        assert(userctl::parse(["userctl", "8123", "update", "1", n, "n"]).expected == 0);
    }
    assert(userctl::parse(["userctl", "65536", "health"]).expected == 0);
    assert(userctl::parse(["userctl", "8123", "create", "7", "\n"]).expected == 0);
    assert(userctl::parse(["userctl", "8123", "delete", "7", "x"]).expected == 0);
}

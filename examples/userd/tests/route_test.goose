import http1server;
import route;
import std;
import task;
import userapi;

fn ask(method: const u8[:], target: const u8[:], data: const u8[:] = "", media: const u8[:] = "application/json",
       host: const u8[:] = "localhost:8123") -> route::Decision {
    let head = str(method, " ", target, " HTTP/1.1\r\nHost: ", host, "\r\nContent-Type: ", media,
                   "\r\nContent-Length: ", data.len, "\r\n\r\n");
    var r = http1server::Request {};
    http1server::feed_request(r, head);
    http1server::feed_request(r, data);
    http1server::finish_request(r);
    return route::dispatch(r, 8123);
}

fn bad(data: const u8[:], expected: userapi::Result) {
    let d = ask("POST", "/users", data);
    if d.result != expected { print(data, " expected ", expected, " got ", d.result); abort("accepted bad payload"); }
}

async fn saved() {
    let d = ask("POST", "/users", "{\"n\\u0061me\":\"\\u674e\\\"一\",\"id\":7}", "Application/JSON; charset=UTF-8");
    await task::checkpoint();
    assert(d.result == userapi::Result.Ok && d.command.action == userapi::Action.Create);
    assert(d.command.profile.id == 7 && d.command.profile.name == "李\"一");
}

fn main() {
    match task::run(saved()) { Completed => {}, _ => { abort("request lost data"); }, }
    let put = ask("PUT", "/users/%37", "{\"name\":\"new\",\"version\":9}");
    assert(put.result == userapi::Result.Ok && put.command.action == userapi::Action.Update);
    assert(put.command.profile.id == 7 && put.command.profile.version == 9);
    assert(ask("GET", "/users/2147483647").command.action == userapi::Action.Read);
    assert(ask("DELETE", "/users/7").command.action == userapi::Action.Delete);
    assert(ask("GET", "/health").result == userapi::Result.Healthy);
    assert(ask("GET", "/health", "", "text/plain", "localhost:80").result == userapi::Result.Invalid);
    assert(ask("GET", "/other").result == userapi::Result.NotFound);
    assert(ask("GET", "/users/1?x").result == userapi::Result.Invalid);
    assert(ask("POST", "/users/1").allow == "GET, PUT, DELETE");
    assert(ask("GET", "/users").allow == "POST");
    assert(ask("PATCH", "/users/7").allow == "GET, PUT, DELETE");
    assert(ask("PATCH", "/unknown").result == userapi::Result.NotFound);
    assert(ask("HEAD", "/health").result == userapi::Result.Method);
    for id in ["0", "01", "+1", "2147483648", "%2537"] {
        assert(ask("GET", str("/users/", id)).result == userapi::Result.BadId);
    }
    assert(ask("POST", "/users", "{}", "text/plain").result == userapi::Result.MediaType);
    assert(ask("PUT", "/users/1", "{\"name\":\"joe\"}").result == userapi::Result.BadVersion);
    for data in ["{", "[]", "null", "{}{}", "{\"other\":1}", "\xff", "{\"id\":1,}"] {
        bad(data, userapi::Result.Invalid);
    }
    for number in ["true", "1.0", "1e0", "0", "-1", "null", "2147483648", "\"1\""] {
        bad(str("{\"id\":", number, ",\"name\":\"n\"}"), userapi::Result.BadId);
    }
    bad("{\"id\":1,\"\\u0069d\":2,\"name\":\"ok\"}", userapi::Result.BadId);
    bad("{\"id\":1,\"name\":\"n\",\"name\":\"m\"}", userapi::Result.BadName);
    for name in ["null", "[]", "\"\"", "\"\\u0000\"", "false"] {
        bad(str("{\"id\":1,\"name\":", name, "}"), userapi::Result.BadName);
    }
    var bytes: u8[4097] = ['x'; 4097];
    bad(str("{\"id\":1,\"name\":\"", bytes[..129], "\"}"), userapi::Result.BadName);
    bad(bytes, userapi::Result.TooLarge);
}

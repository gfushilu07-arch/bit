import getjson;

fn main() {
    assert(getjson::valid_host("localhost") && getjson::valid_host("my-test.example"));
    assert(!getjson::valid_host("name:80") && !getjson::valid_host("-host"));
    assert(!getjson::valid_host("a..b") && !getjson::valid_host("user@host"));
    assert(!getjson::valid_host("bad\r\nhost") && !getjson::valid_host("name-.example"));
    assert(getjson::valid_target("/") && getjson::valid_target("/v1?q=a%20b&lang=zh"));
    assert(!getjson::valid_target("https://example.org/") && !getjson::valid_target("/#part"));
    assert(!getjson::valid_target("/a b") && !getjson::valid_target("/a\r\nb"));
    assert(!getjson::valid_target("/%a") && !getjson::valid_target("/%zz"));
    assert(getjson::valid_target("//a%2Fb?x=1&x=2%26y?"));
    assert(!getjson::valid_target("/?x=1#frag"));
    var limit: u8[8193] = ['a'; 8193];
    limit[0] = '/';
    assert(getjson::valid_target(limit[..8192]) && !getjson::valid_target(limit));
    let req = getjson::request("localhost", 4433, "/v1");
    assert(req == "GET /v1 HTTP/1.1\r\nHost: localhost:4433\r\nAccept: application/json\r\nAccept-Encoding: identity\r\nConnection: close\r\n\r\n");
}

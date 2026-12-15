import url;

fn main() {
    let text = "hTTps://[2001:db8::1]:00443/a%2Fb?x=1&x=a%26b+c#part?";
    let v, err = url::parse(text);
    assert(err.kind == url::Kind.Ok && err.at == -1);
    assert(v.scheme == "hTTps" && v.host == "2001:db8::1" && v.ipv6);
    assert(v.port == 443 && v.port_text == "00443");
    assert(v.path == "/a%2Fb" && v.query == "x=1&x=a%26b+c" && v.fragment == "part?");
    assert(url::render(v) == text);
    let path, p = url::decode(v.path);
    assert(p.kind == url::Kind.Ok && path == "/a/b");
    var seen = 0;
    url::each_param(v.query) { key, value, equals =>
        assert(key == "x" && equals);
        let bytes, ok = url::decode(value);
        assert(ok.kind == url::Kind.Ok);
        if seen == 0 { assert(bytes == "1"); }
        else { assert(bytes == "a&b+c"); }
        seen += 1;
    };
    assert(seen == 2);
    assert(url::encode_component("中 +/?#") == "%E4%B8%AD%20%2B%2F%3F%23");
    var all: u8[256] = [0; 256];
    for i in 256 { all[i] = i as u8; }
    let back, valid = url::decode(url::encode_component(all));
    assert(valid.kind == url::Kind.Ok && back == all);
    let once, once_ok = url::decode("%252F+%26");
    assert(once_ok.kind == url::Kind.Ok && once == "%2F+&");
    let next, e = url::resolve(v, "../demo");
    assert(e.kind == url::Kind.Ok && next == "hTTps://[2001:db8::1]:00443/demo");
}

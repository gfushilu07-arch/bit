import url;

fn invalid(s: const u8[:], kind: url::Kind, at: i64) {
    let v, err = url::parse(s);
    assert(err.kind == kind && err.at == at && v.host.len == 0);
}

fn main() {
    invalid("ftp://a", url::Kind.Scheme, 0);
    invalid("http:site", url::Kind.Host, 5);
    invalid("https:///x", url::Kind.Host, 8);
    invalid("http://x@y", url::Kind.Host, 8);
    invalid("http://a..b", url::Kind.Host, 9);
    invalid("http://x-.example", url::Kind.Host, 8);
    invalid("http://x./path", url::Kind.Host, 8);
    invalid("http://x.-y", url::Kind.Host, 9);
    invalid("http://-a", url::Kind.Host, 7);
    invalid("http://x%2eo", url::Kind.Host, 8);
    invalid("http://[::1", url::Kind.Host, 11);
    invalid("http://[::1]x", url::Kind.Host, 12);
    invalid("http://[::1%25a]", url::Kind.Host, 11);
    invalid("http://[1::2::3]", url::Kind.Host, 8);
    invalid("http://[127.0.0.1]", url::Kind.Host, 8);
    invalid("http://a:", url::Kind.Port, 9);
    invalid("http://a:0", url::Kind.Port, 9);
    invalid("http://a:1x", url::Kind.Port, 10);
    invalid("http://a:65536", url::Kind.Port, 13);
    invalid("http://a/a b", url::Kind.Path, 10);
    invalid("http://a/\\b", url::Kind.Path, 9);
    invalid("http://a/?x=\n", url::Kind.Query, 12);
    invalid("http://a/#x#y", url::Kind.Fragment, 11);
    invalid("http://a/%", url::Kind.Escape, 9);
    invalid("http://a/%a?0", url::Kind.Escape, 9);
    invalid("http://a/?x=%3Z", url::Kind.Escape, 12);
    invalid("http://a/#%x0", url::Kind.Escape, 10);
    let bytes, err = url::decode("a%2f%a");
    assert(bytes.len == 0 && err.kind == url::Kind.Escape && err.at == 4);
    let b, e = url::parse("http://a");
    assert(e.kind == url::Kind.Ok && b.port == 80);
    let invalid_host, host_err = url::resolve(b, "//bad-./");
    assert(invalid_host.len == 0 && host_err.kind == url::Kind.Host && host_err.at == 5);
    let output, bad = url::resolve(b, "../x?%fe#%");
    assert(bad.kind == url::Kind.Escape && bad.at == 9 && output.len == 0);
}

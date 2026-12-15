import url;

fn pair(base: url::View, reference: const u8[:], expected: const u8[:]) {
    let result, err = url::resolve(base, reference);
    assert(err.kind == url::Kind.Ok && result == expected);
    let again, ok = url::parse(result);
    assert(ok.kind == url::Kind.Ok && url::render(again) == expected);
}

fn main() {
    let b, err = url::parse("http://a/b/c/d;p?q#old");
    assert(err.kind == url::Kind.Ok);
    pair(b, "", "http://a/b/c/d;p?q");
    pair(b, "?", "http://a/b/c/d;p?");
    pair(b, "#", "http://a/b/c/d;p?q#");
    pair(b, "?#", "http://a/b/c/d;p?#");
    pair(b, "x", "http://a/b/c/x");
    pair(b, "/x/..", "http://a/");
    pair(b, "../.", "http://a/b/");
    pair(b, "./", "http://a/b/c/");
    pair(b, "../../..", "http://a/");
    pair(b, "/../../x", "http://a/x");
    pair(b, ".//x//", "http://a/b/c//x//");
    pair(b, "./a:b", "http://a/b/c/a:b");
    pair(b, "./../x;z/../y", "http://a/b/y");
    pair(b, "x?q/../y#z/./w", "http://a/b/c/x?q/../y#z/./w");
    pair(b, "//other:65535", "http://other:65535");
    pair(b, "//[::1]/x/../y", "http://[::1]/y");
    pair(b, "HTTPS://Ex.org:443/a/./b?", "HTTPS://Ex.org:443/a/b?");
    pair(b, "%2E%2e/%2f", "http://a/b/c/%2E%2e/%2f");
    let origin, ok = url::parse("https://[::ffff:192.0.2.1]");
    assert(ok.kind == url::Kind.Ok && origin.port == 443);
    pair(origin, "x", "https://[::ffff:192.0.2.1]/x");
    pair(origin, "?x?", "https://[::ffff:192.0.2.1]?x?");
    let odd, parsed = url::parse("http://x/a/./b/../file");
    assert(parsed.kind == url::Kind.Ok);
    pair(odd, "", "http://x/a/./b/../file");
    pair(odd, "here", "http://x/a/here");
    let dirs, good = url::parse("https://x//a/./b/../");
    assert(good.kind == url::Kind.Ok);
    pair(dirs, ".", "https://x//a/");
    pair(dirs, "../c", "https://x//c");
    pair(dirs, "..//c/..", "https://x///");
    pair(dirs, "/./", "https://x/");
    pair(dirs, "//a", "https://a");
    pair(dirs, "//a/", "https://a/");
}

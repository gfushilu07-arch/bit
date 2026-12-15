import url;

fn main() {
    let base, parsed = url::parse("https://example.org/a/b?q#f");
    assert(parsed.kind == url::Kind.Ok);
    let text, err = url::resolve(base, "../x?k&k=&k=3#");
    assert(err.kind == url::Kind.Ok && text == "https://example.org/x?k&k=&k=3#");
    let result, ok = url::parse(text);
    assert(ok.kind == url::Kind.Ok && result.has_fragment && result.fragment.len == 0);
    var count = 0;
    url::each_param(result.query) { k, v, has_equals =>
        assert(k == "k" && has_equals == (count > 0));
        if count == 2 { assert(v == "3"); }
        else { assert(v.len == 0); }
        count += 1;
    };
    assert(count == 3);
}

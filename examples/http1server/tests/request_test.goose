import http1server;
import std;
import url;

// Every split, one byte at a time, and a final empty feed must agree.
fn check(wire: const u8[:], want: http1server::State, limits: http1server::Limits = http1server::Limits {},
         used: i64 = -1, target: const u8[:] = "", host: const u8[:] = "") {
    var count = used;
    for cut in wire.len + 2 {
        var p = http1server::Parser { limits: limits };
        var n = 0;
        if cut == wire.len + 1 {
            for i in wire.len { n += http1server::feed(p, wire[i..i + 1]); }
        } else {
            n = http1server::feed(p, wire[..cut]);
            if p.state == http1server::State.More {
                assert(n == cut && http1server::target(p) == "" && http1server::host(p) == "");
            }
            n += http1server::feed(p, wire[cut..]);
        }
        if http1server::finish(p) != want {
            print("cut ", cut, " expected ", want, " got ", p.state, " in ", wire);
            abort("unexpected request state");
        }
        if count < 0 { count = n; }
        assert(n == count && p.text.len == n && p.text == wire[..n]);
        assert(http1server::target(p) == target && http1server::host(p) == host);
        assert(http1server::feed(p, "") == 0 && http1server::feed(p, "next") == 0);
        assert(http1server::finish(p) == want);
    }
}

fn main() {
    invalid(); budgets();
    let health = "GET /health HTTP/1.1\r\nHost: localhost\r\n\r\n";
    let request = "GET /count?level=error HTTP/1.1\r\nhOsT:\t[::1]:9000 \t\r\nContent-Length: 00\r\nConnection: keep-alive\r\n\r\n";
    check(health, http1server::State.Done, http1server::Limits {}, health.len, "/health", "localhost");
    check(str(request, health), http1server::State.Done, http1server::Limits {}, request.len, "/count?level=error", "[::1]:9000");
    check(str(health, "\x00unexpected"), http1server::State.Done, http1server::Limits {}, health.len, "/health", "localhost");
    let options = "GET //a%2Fb?x=1&x HTTP/1.1\r\nHost: X:80\r\nConnection: Keep-Alive,\tCLOSE\r\n\r\n";
    check(options, http1server::State.Done, http1server::Limits {}, options.len, "//a%2Fb?x=1&x", "X:80");
    for i in health.len { check(health[..i], http1server::State.Truncated); }

    var p = http1server::Parser {};
    var scratch: u8[>..] = [];
    scratch.append("GET /count?level=a%26b+%2520 HTTP/1.1\r\nHost: 127.0.0.1:80\r\n\r\n");
    assert(http1server::feed(p, scratch) == scratch.len);
    for i in scratch.len { scratch[i] = 'x'; }
    assert(http1server::host(p) == "127.0.0.1:80");
    let path, query, found = split_once(http1server::target(p), '?');
    assert(found && path == "/count");
    var seen = 0;
    url::each_param(query) { name, value, equals =>
        let decoded, err = url::decode(value);
        assert(name == "level" && equals && err.kind == url::Kind.Ok && decoded == "a&b+%20");
        seen += 1;
    };
    assert(seen == 1);
}

fn invalid() {
    let first = "GET /health HTTP/1.1\r\n";
    let request = str(first, "Host: localhost\r\n");
    check(" GET / HTTP/1.1\r\n", http1server::State.BadLine);
    check("GET  / HTTP/1.1\r\n", http1server::State.BadLine);
    check("GET\t/ HTTP/1.1\r\n", http1server::State.BadLine);
    check("GET / HTTP/1.1\n", http1server::State.BadLine);
    check("GET / HTTP/1.1\rX", http1server::State.BadLine);
    check("GET / HTTP/1.1 extra\r\n", http1server::State.BadLine);
    check("GET / HTTP/1.0\r\n", http1server::State.Version);
    check("GET / HTTP/2.0\r\n", http1server::State.Version);
    for method in ["POST", "GETTING", "get", "HEAD", "CONNECT"] {
        check(str(method, " / HTTP/1.1\r\nHost: x\r\n\r\n"), http1server::State.Method);
    }
    for raw in ["*", "http://localhost/", "localhost:80", "abc", "/x#f", "/%a", "/%xz", "/?a=%", "/x\\y", "/x\x00", "/中文"] {
        check(str("GET ", raw, " HTTP/1.1\r\nHost: x\r\n\r\n"), http1server::State.BadTarget);
    }
    check(str(first, "\r\n"), http1server::State.BadHost);
    check(str(request, "hOSt: x\r\n\r\n"), http1server::State.BadHost);
    for host in ["", "  ", "local host", "user@localhost", "host:0", ":80", "x:", "x:65536", "x/", "[::1", "[x]", "a,b"] {
        check(str(first, "Host: ", host, "\r\n\r\n"), http1server::State.BadHost);
    }
    for line in ["Host : host", " Host: test", "\tx", ": x", "No-Colon", "X: a\x00", "X: b\x7f", "X: c\nd", "X: c\rd"] {
        check(str(request, line, "\r\n\r\n"), http1server::State.BadHeader);
    }
    for size in ["", "+0", "-0", "0,0", "0x0", "9223372036854775808", "0\r\ncOntent-lenGth: 0"] {
        check(str(request, "Content-Length: ", size, "\r\n\r\n"), http1server::State.BadLength);
    }
    check(str(request, "Content-Length: 1\r\n\r\nx"), http1server::State.Body);
    check(str(request, "Expect: 100-continue\r\n\r\n"), http1server::State.Expectation);
    for line in ["Transfer-Encoding: chunked", "Transfer-Encoding: identity", "Trailer: X-Test", "Upgrade: h2c",
                 "Connection: upgrade", "Connection: close,", "Content-Length: 0\r\nTransfer-Encoding: chunked"] {
        check(str(request, line, "\r\n\r\n"), http1server::State.Unsupported);
    }
}

fn budgets() {
    let head = "GET / HTTP/1.1\r\nHost: x\r\n\r\n";
    let exact = http1server::Limits { header_bytes: head.len, fields: 1, target_bytes: 1 };
    check(head, http1server::State.Done, exact, head.len, "/", "x");
    // A full buffer cannot accept even the final LF. Do not wait for EOF,
    // an extra byte or a timeout before returning the error.
    let short = http1server::Limits { header_bytes: head.len - 1 };
    check(head[..head.len - 1], http1server::State.HeaderLimit, short, head.len - 1);
    check("", http1server::State.HeaderLimit, http1server::Limits { header_bytes: 0 }, 0);
    check("GET / HTTP/1.1\n", http1server::State.BadLine, http1server::Limits { header_bytes: 15 }, 15);
    check(head, http1server::State.HeaderLimit, http1server::Limits { header_bytes: head.len - 1 }, head.len - 1);
    check(head, http1server::State.FieldLimit, http1server::Limits { fields: 0 }, "GET / HTTP/1.1\r\n".len);
    check(head, http1server::State.TargetLimit, http1server::Limits { target_bytes: 0 });
    check(head, http1server::State.BadLimits, http1server::Limits { fields: -1 }, 0);
    check(head, http1server::State.BadLimits, http1server::Limits { header_bytes: 16385 }, 0);
    check(head, http1server::State.BadLimits, http1server::Limits { target_bytes: 8193 }, 0);
    check("", http1server::State.BadLimits, http1server::Limits { header_bytes: -1 }, 0);

    var fields: u8[>..] = [];
    fields.append("GET / HTTP/1.1\r\nHost: x\r\n");
    for i in 63 { fields.append("X:\r\n"); }
    let full = str(fields, "\r\n");
    check(full, http1server::State.Done, http1server::Limits {}, full.len, "/", "x");
    check(str(fields, "Z: excess\r\n\r\n"), http1server::State.FieldLimit, http1server::Limits {}, fields.len);

    var path: u8[>..] = [];
    path.resize(http1server::max_target, 'x');
    path[0] = '/';
    let prefix = str("GET ", path, " HTTP/1.1\r\nHost: x\r\nX: ");
    var wire: u8[>..] = [];
    wire.append(prefix);
    wire.resize(http1server::max_header - 4, 'a');
    wire.append("\r\n\r\n");
    var p = http1server::Parser {};
    for i in wire.len { assert(http1server::feed(p, wire[i..i + 1]) == 1); }
    assert(p.state == http1server::State.Done && http1server::target(p) == path);
    var large = http1server::Parser {};
    let excess = str("GET ", path, "x HTTP/1.1\r\n");
    assert(http1server::feed(large, excess) == excess.len && large.state == http1server::State.TargetLimit);
    var long_head = http1server::Parser {};
    wire[wire.len - 1] = 'z';
    wire[wire.len - 2] = 'z';
    var filled = http1server::Parser {};
    assert(http1server::feed(filled, wire) == http1server::max_header);
    assert(filled.state == http1server::State.HeaderLimit);
    assert(http1server::feed(filled, "\r\n") == 0 && http1server::finish(filled) == filled.state);
    wire.append("\r\n\r\n");
    assert(http1server::feed(long_head, wire) == http1server::max_header);
    assert(long_head.state == http1server::State.HeaderLimit);
}

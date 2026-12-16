// Optional verified HTTPS transport. Reuse HTTP policy and framing, with
// one fresh TLS session per request including each explicitly followed hop.
namespace httpsclient;
import httpclient;
import task;
import tls;

fn one(r: httpclient::Request, roots: const u8[:], deadline: task::Instant) -> httpclient::Reply {
    let o = httpclient::origin(r);
    let data = httpclient::encode(r, false);
    if !o.secure || data.len == 0 { return httpclient::Reply { error: httpclient::Error.Invalid }; }
    var wire: u8[>..] = [];
    var code: i32     = 0;
    let reason = tls::roundtrip(o.host, o.port, roots, data, 98304, deadline, wire, code);
    if reason.len == 0 {
        let reply = httpclient::decode(wire);
        if reply.error != httpclient::Error.Ok { return httpclient::failure(reply.error, r.method); }
        return reply;
    }
    if code == -13 { return httpclient::Reply { error: httpclient::Error.Connect }; }
    if code == -4 || code == -5 || code == -6 || code == -8 {
        return httpclient::Reply { error: httpclient::Error.Certificate };
    }
    return httpclient::failure(httpclient::Error.Transport, r.method);
}
fn request(req: httpclient::Request, roots: const u8[:], policy: httpclient::Policy = httpclient::Policy {}) -> httpclient::Reply {
    return httpclient::follow(req, policy) { r, deadline => one(r, roots, deadline) };
}

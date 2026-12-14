// runtime-debug: one request spans three host blocks, then two adjacent frames.
import net;
import task;
import time;

async fn send(peer: linear net::Socket) -> bool {
    defer net::close(take peer);
    var payload: u8[8193] = [0; 8193];
    for i in payload.len { payload[i] = (i % 251) as u8; }
    match await net::write_all(peer, "") {
        Written n => { assert(n.count == 0); },
        _ => { return false; },
    }
    match await net::write_all(peer, payload) {
        InvalidSize => {},
        _ => { return false; },
    }
    match await net::write_all<u8[8193]>(peer, payload) {
        Written n => { assert(n.count == payload.len); },
        _ => { return false; },
    }
    match await net::write_all(peer, "abcdefghij") {
        Written n => { assert(n.count == 10); },
        _ => { return false; },
    }
    return await net::shutdown_write(peer) == 0;
}

async fn receive(peer: linear net::Socket) -> bool {
    defer net::close(take peer);
    let zero = await net::read_exact(peer, 0);
    assert(zero.count == 0 && zero.status == net::ExactStatus.Complete);
    let bad = await net::read_exact(peer, -1);
    assert(bad.count == 0 && bad.status == net::ExactStatus.InvalidSize);
    let large = await net::read_exact(peer, 4097);
    assert(large.count == 0 && large.status == net::ExactStatus.InvalidSize);
    let data = await net::read_exact<u8[8193]>(peer);
    assert(data.status == net::ExactStatus.Complete && data.count == 8193);
    for i in data.count { assert(data.bytes[i] == (i % 251) as u8); }
    let a = await net::read_exact<u8[4]>(peer);
    let b = await net::read_exact<u8[4]>(peer);
    assert(a.status == net::ExactStatus.Complete && a.bytes == "abcd");
    assert(b.status == net::ExactStatus.Complete && b.bytes == "efgh");
    let short = await net::read_exact<u8[4]>(peer);
    assert(short.status == net::ExactStatus.Truncated && short.count == 2 && short.bytes[..2] == "ij");
    let end = await net::read_exact<u8[4]>(peer);
    return end.status == net::ExactStatus.Eof && end.count == 0;
}

async fn transfer() -> bool {
    async scope g until time::after_ms(5000) {
        match await net::listen(net::loopback(0)) {
            Opened listener => {
                defer net::close(take listener);
                match await net::connect(net::local_addr(listener)) {
                    Opened peer => {
                        let job = g.spawn(send(take peer));
                        match await net::accept(listener) {
                            Opened accepted => {
                                let ok = await receive(take accepted);
                                let sent = await task::join(take job);
                                return ok && sent;
                            },
                            OpenError code => { task::fail(code); },
                        }
                    },
                    OpenError code => { task::fail(code); },
                }
            },
            OpenError code => { task::fail(code); },
        }
    }
    return false;
}

fn main() { print(task::run(transfer())); }

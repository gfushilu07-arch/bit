// A loopback time service sends a wall timestamp under a monotonic deadline.
import datetime;
import net;
import task;
import time;

async fn send(server: linear net::Socket, stamp: datetime::Timestamp) -> i64 {
    defer net::close(take server);
    let text, ok = datetime::format_rfc3339(stamp, 345);
    assert(ok);
    match await net::write_all<u8[35]>(server, text) {
        Written n => { assert(n.count == text.len); return n.count; },
        _ => { return -1; },
    }
}

async fn service() -> bool {
    async scope g until time::after_ms(5000) {
        match await net::listen(net::loopback(0)) {
            Opened listener => {
                defer net::close(take listener);
                match await net::connect(net::local_addr(listener)) {
                    Opened client => {
                        defer net::close(take client);
                        match await net::accept(listener) {
                            Opened server => {
                                let stamp = datetime::now();
                                let size = await send(take server, stamp);
                                if size <= 0 { return false; }
                                let reply = await net::read_exact<u8[35]>(client, size);
                                if reply.status != net::ExactStatus.Complete { return false; }
                                let value, valid = datetime::parse_rfc3339(reply.bytes[..reply.count]);
                                return valid && value == stamp;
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

fn main() { print(task::run(service())); }

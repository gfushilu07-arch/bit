// A virtual deadline advances before the next host poll, even for buffered bytes.
import net;
import task;
import time;

async fn send(addr: net::Address) -> bool {
    match await net::connect(addr) {
        Opened peer => {
            defer net::close(take peer);
            match await net::write_all(peer, "x") {
                Written n => { return n.count == 1; },
                _ => { return false; },
            }
        },
        OpenError code => { return false; },
    }
}

async fn pending() -> i64 {
    match await net::listen(net::loopback(0)) {
        Opened listener => {
            defer net::close(take listener);
            if !await send(net::local_addr(listener)) { return -1; }
            match await net::accept(listener) {
                Opened peer => {
                    defer net::close(take peer);
                    async scope g until time::after_ms(3000) {
                        match await net::read_some(peer) {
                            Data part => { return part.len; },
                            _ => { return -2; },
                        }
                    }
                    return -3;
                },
                OpenError code => { return -4; },
            }
        },
        OpenError code => { return -5; },
    }
}

fn main() {
    print(task::run_virtual(pending()));
    print(task::run(pending()));
}

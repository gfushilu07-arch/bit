import net;
import task;

enum Operation { Some, All, Read }

async fn transfer(peer: linear net::Socket, op: Operation) {
    defer net::close(take peer);
    defer print("closed");
    match op {
        Some => {
            match await net::write_some(peer, "abcd") {
                Written n => { print("written ", n.count); },
                WriteError e => { print("failure ", e.code, " ", e.progress); },
            }
        },
        All => {
            match await net::write_all(peer, "abcd") {
                Interrupted n => { print("interrupted ", n.count, " ", n.reason); },
                WriteError e => { print("failure ", e.code, " ", e.confirmed, " ", e.progress); },
                _ => { print("unexpected write"); },
            }
        },
        Read => {
            let reply = await net::read_exact<u8[4]>(peer);
            print("unexpected read ", reply.count);
        },
    }
    await task::checkpoint();
    print("unexpected continuation");
}

async fn attempt(early: bool, op: Operation) -> i64 {
    match await net::connect(net::loopback(0)) {
        Opened peer => {
            async scope g {
                let child = g.spawn(transfer(take peer, op));
                await task::checkpoint();
                if early { return 7; }
                task::request_cancel(child);
                await task::join(take child);
            }
        },
        OpenError e => { task::fail(e); },
    }
    return 0;
}

// The driver checks every submitted suffix, including after a short write.
// Use distinct messages so accidental resubmission fails immediately.
async fn script() -> bool {
    match await net::connect(net::loopback(1)) {
        Opened peer => {
            defer net::close(take peer);
            match await net::write_all(peer, "abcd") {
                Written n => { assert(n.count == 4); },
                _ => { return false; },
            }
            match await net::write_all(peer, "efgh") {
                WriteError e => {
                    assert(e.code == -51 && e.confirmed == 2);
                    match e.progress {
                        Known n => { assert(n.count == 2); },
                        Unknown => { return false; },
                    }
                },
                _ => { return false; },
            }
            match await net::write_all(peer, "ijkl") {
                NoProgress n => { assert(n.count == 1); },
                _ => { return false; },
            }
            match await net::write_all(peer, "mnop") {
                WriteError e => {
                    assert(e.code == -55 && e.confirmed == 2);
                    match e.progress {
                        Unknown => {},
                        Known => { return false; },
                    }
                },
                _ => { return false; },
            }
            let part = await net::read_exact<u8[4]>(peer);
            match part.status {
                ReadError e => { assert(e.code == -56 && part.count == 2 && part.bytes[..2] == "xy"); },
                _ => { return false; },
            }
            let invalid = await net::read_exact<u8[4]>(peer);
            match invalid.status {
                ReadError e => { assert(e.code < 0 && invalid.count == 2 && invalid.bytes[..2] == "xy"); },
                _ => { return false; },
            }
            match await net::read_some(peer) {
                ReadError e => { assert(e.code < 0); },
                _ => { return false; },
            }
            match await net::write_all(peer, "qrst") {
                WriteError e => { assert(e.code < 0 && e.confirmed == 2 && e.progress == net::Progress.Unknown); },
                _ => { return false; },
            }
            match await net::write_some(peer, "abcd") {
                WriteError e => { return e.code < 0 && e.progress == net::Progress.Unknown; },
                _ => { return false; },
            }
        },
        OpenError e => { task::fail(e); },
    }
    return false;
}

fn main() {
    print(task::run(script()));
    for op in [Operation.Some, Operation.All, Operation.Read] {
        print(task::run(attempt(false, op)));
        print(task::run(attempt(true, op)));
    }
}

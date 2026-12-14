// runtime-debug: retain only owned bytes across reads, including a failed read.
import net;
import io;
import task;
import time;
import records;

async fn send(peer: linear net::Socket) -> bool {
    defer net::close(take peer);
    match await net::write_all(peer, "abc\r\nlong\n\n\0z") {
        Written n => { assert(n.count == 13); },
        _ => { return false; },
    }
    return await net::shutdown_write(peer) == 0;
}

// A read error is not an EOF. Return the original code without finalizing.
fn consume(s: records::Scanner&, out: u8[:], seen: i64&, result: const io::ReadResult&) -> i64 {
    match result {
        ReadError e => { return e.code; },
        Data part => {
            assert(part.len == 1);
            let n, event = records::next(s, part.bytes[..part.len], out);
            assert(n == 1);
            match event {
                Record r => {
                    if seen == 0 { assert(out[..r.len] == "abc"); }
                    else { assert(seen == 2 && r.len == 0); }
                    seen += 1;
                },
                TooLong => { assert(seen == 1); seen += 1; },
                NeedMore => {},
                End => { abort("early EOF"); },
            }
        },
        Eof => {
            let n, event = records::next(s, "", out, true);
            match event {
                Record r => { assert(n == 0 && seen == 3 && out[..r.len] == "\0z"); },
                _ => { abort("lost final bytes"); },
            }
            let m, end = records::next(s, "", out, true);
            assert(m == 0 && end == records::Event.End);
            return 1;
        },
    }
    return 0;
}

async fn receive(peer: linear net::Socket) -> bool {
    defer net::close(take peer);
    var s = records::lines();
    var out:   u8[3] = [0; 3];
    var seen:  i64   = 0;
    var reads: i64   = 0;
    loop {
        if reads == 1 {
            let bad = await net::read_some(peer, 0);
            let code = consume(s, out, seen, bad);
            match bad {
                ReadError e => { assert(code == e.code && code < 0 && seen == 0); },
                _ => { abort("expected invalid read"); },
            }
        }
        let part = await net::read_some(peer, 1);
        let status = consume(s, out, seen, part);
        if status < 0 { task::fail(status); }
        if status == 1 { return reads == 13; }
        reads += 1;
    }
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

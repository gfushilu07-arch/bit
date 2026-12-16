// runtime-debug: progress is sticky, non-consuming and independent of thread exit.
import io;
import task;
import time;

struct Request { n: i64 }
struct Item { n: i64 }
struct Ready { n: i64 }

thread_fn worker() {
    var sent = 0;
    loop {
        let request, ok = qget<Request>(10000);
        assert(ok);
        if request.n == 0 { return; }
        for i in request.n {
            sent += 1;
            assert(qput(Item { n: sent }));
            assert(io::notify_progress());
        }
        assert(qput(Ready { n: sent }));
    }
}

thread_fn died() {
    let request, ok = qget<Request>(2000);
    assert(ok && request.n == 0);
    abort("contained");
}

async fn observe_abort(id: i64) -> i64 {
    async scope g {
        let observer = g.spawn(io::wait_progress(id));
        await task::checkpoint();
        assert(qput(Request { n: 0 }));
        return await task::join(take observer);
    }
}

async fn abandon(id: i64) {
    async scope g {
        let observer = g.spawn(io::wait_progress(id));
        await task::checkpoint();
        abort("observer stopped");
    }
}

thread_fn abandoned(id: i64) { task::run(abandon(id)); }

fn send(n: i64) { assert(qput(Request { n: n })); }
fn drain(start: i64, count: i64) {
    for i in count {
        let item, found = qpoll<Item>();
        assert(found && item.n == start + i);
    }
    let extra, found = qpoll<Item>();
    assert(!found);
}

async fn observe(id: i64) {
    // A burst completes before any registration. Neither observer steals it.
    assert(await io::wait_progress(id) == 3);
    assert(await io::wait_progress(id) == 3);
    drain(1, 3);
    async scope group {
        let done = group.spawn(io::wait_thread(id));
        let first = group.spawn(io::wait_progress(id, 3));
        let second = group.spawn(io::wait_progress(id, 3));
        let cancelled = group.spawn(io::wait_progress(id, 3));
        await task::checkpoint();
        task::request_cancel(cancelled);
        send(1);
        assert(await task::join(take first) == 4);
        assert(await task::join(take second) == 4);
        drain(4, 1);
        let ready, ok = qget<Ready>(2000);
        assert(ok && ready.n == 4);
        send(0);
        assert(await io::wait_progress(id, 4) == 0);
        assert(await task::join(take done));
    }
    assert(await io::wait_progress(id) == 0);
}

async fn races(id: i64) {
    for n in 64 {
        async scope g {
            let observer = g.spawn(io::wait_progress(id, n));
            if n % 2 == 0 { await task::checkpoint(); }
            send(1);
            task::request_cancel(observer);
        }
        assert(await io::wait_progress(id, n) == n + 1);
        drain(n + 1, 1);
        let ready, ok = qget<Ready>(2000);
        assert(ok && ready.n == n + 1);
    }
    send(0);
    assert(await io::wait_progress(id, 64) == 0);
}

fn main() {
    assert(!io::notify_progress());
    let id = thread_spawn(worker);
    for i in 4 {
        let observer = thread_spawn_contained(abandoned, id);
        var text: u8[>..] = [];
        assert(!thread_wait(observer, text) && text.len > 0);
    }
    send(3);
    let ready, ok = qget<Ready>(2000);
    assert(ok && ready.n == 3);
    print(task::run(io::wait_progress(-1)));
    print(task::run(io::wait_progress(id, -1)));
    print(task::run(io::wait_progress(id, 4)));
    print(task::run_virtual(io::wait_progress(id)));
    print(task::run(io::wait_progress(id), 1, 4, 0));
    print(task::run(observe(id)));
    let second = thread_spawn(worker);
    print(task::run(races(second), 1, 32, 1));
    let failed = thread_spawn_contained(died);
    print(task::run(observe_abort(failed)));
    var message: u8[>..] = [];
    assert(!thread_wait(failed, message) && message.len > 0);
}

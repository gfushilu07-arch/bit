// runtime-debug: observe a live worker across cancellation and task slot growth.
import io;
import task;
import time;

struct Target { id: i64 }
thread_fn self_wait() {
    let me = qget<Target>();
    match task::run(io::wait_thread(me.id)) {
        Failed e => { assert(e.code == task::CLOSED); },
        _ => { abort("self wait accepted"); },
    }
}

struct Release { n: i64 }
thread_fn blocked() {
    let gate = qget<Release>();
    assert(gate.n == 7);
}
thread_fn fail_work() { abort("worker error"); }

async fn fail_while_observing(id: i64) {
    async scope group {
        let observer = group.spawn(io::wait_thread(id));
        await task::checkpoint();
        abort("observer error");
    }
}
thread_fn fail_observer(id: i64) { task::run(fail_while_observing(id)); }

async fn stop_one(id: i64) {
    async scope g {
        let pending = g.spawn(io::wait_thread(id));
        await task::checkpoint();
        task::request_cancel(pending);
    }
}
async fn deadline(id: i64) {
    async scope g until time::after_ms(5) {
        let complete = await io::wait_thread(id);
        abort("unexpected completion");
    }
}
var seen = 0;
async fn more(id: i64) {
    let ok = await io::wait_thread(id);
    assert(ok);
    seen += 1;
}
async fn both(id: i64) -> bool {
    async scope g {
        let a = g.spawn(io::wait_thread(id));
        let b = g.spawn(io::wait_thread(id));
        let other = g.spawn(io::wait_thread(id));
        for i in 20 { g.launch(more(id)); }
        await task::checkpoint();
        task::request_cancel(other);
        assert(qput(Release { n: 7 }));
        let first = await task::join(take a);
        let second = await task::join(take b);
        assert(first && second);
    }
    return seen == 20;
}

async fn races() {
    for i in 64 {
        let id = thread_spawn(blocked);
        async scope group {
            let observer = group.spawn(io::wait_thread(id));
            await task::checkpoint();
            assert(qput(Release { n: 7 }));
            task::request_cancel(observer);
        }
        let ok = await io::wait_thread(id);
        assert(ok);
    }
}

async fn cancel_completed(id: i64) {
    async scope g {
        let waiter = g.spawn(more(id));
        await task::checkpoint();
        task::request_cancel(waiter);
    }
}

fn main() {
    let worker = thread_spawn(self_wait);
    assert(qput(Target { id: worker }) && thread_wait(worker));
    let id = thread_spawn(blocked);
    print(task::run(io::wait_thread(-1)));
    print(task::run_virtual(io::wait_thread(id)));
    print(task::run(io::wait_thread(id), 1, 4, 0));
    print(task::run(deadline(id)));
    for i in 8 {
        let observer = thread_spawn_contained(fail_observer, id);
        var message: u8[>..] = [];
        assert(!thread_wait(observer, message) && message.len > 0);
    }
    for i in 12 {
        match task::run(stop_one(id)) {
            Completed => {},
            _ => { abort("cancelling an observer failed"); },
        }
    }
    print(task::run(both(id)));
    print(task::run(io::wait_thread(id)));
    assert(thread_wait(id));
    match task::run(io::wait_thread(id), 1, 4, 0) {
        Failed e => { assert(e.code == task::CAPACITY); },
        _ => { abort("completed wait ignored the I/O limit"); },
    }
    match task::run(cancel_completed(id)) {
        Completed => { assert(seen == 20); },
        _ => { abort("completed wait skipped cancellation"); },
    }
    match task::run(races(), 1, 32, 1) {
        Completed => {},
        _ => { abort("observer race failed"); },
    }
    let failed = thread_spawn_contained(fail_work);
    assert(!thread_wait(failed));
    print(task::run(io::wait_thread(failed)));
    var reason: u8[>..] = [];
    assert(!thread_wait(failed, reason) && reason.len > 0);
    reason.clear();
    assert(!thread_wait(failed, reason) && reason.len == 0);
}

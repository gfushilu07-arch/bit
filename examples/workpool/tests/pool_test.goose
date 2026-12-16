import workpool;
import task;
import time;
import io;

struct Left {}
struct Right {}
struct Go { id: i64 }
struct Started { id: i64 }
thread_fn worker(right: bool) {
    loop {
        var t = workpool::Ticket {};
        var value = 0;
        if right {
            let m = workpool::receive(Right {}, 0);
            t = m.ticket;
            value = m.data;
        } else {
            let m = workpool::receive(Left {}, 0);
            t = m.ticket;
            value = m.data;
        }
        if t.id == 0 { return; }
        if value < 0 { abort("worker failed"); }
        if value == 0 {
            assert(qput(Started { id: t.id }));
            let token = qget<Go>();
            assert(token.id == t.id);
        }
        if right { workpool::publish(Right {}, t, value + 1); }
        else { workpool::publish(Left {}, t, value + 2); }
    }
}

var a = workpool::Pool {};
var b = workpool::Pool {};
async fn check() {
    let first = workpool::submit(a, 7);
    assert(workpool::same(workpool::dispatch(a, 0), first));
    workpool::send(Left {}, first, 0);
    let queued = workpool::submit(a, 8);
    assert(queued.id == 8 && workpool::submit(a, 9).id == 0);
    assert(workpool::cancel(a, queued) && !workpool::cancel(a, queued));
    let next = workpool::submit(a, 8);
    assert(next.slot == queued.slot && !workpool::cancel(a, queued));
    let other = workpool::submit(b, 7);
    assert(workpool::same(workpool::dispatch(b, 0), other));
    workpool::send(Right {}, other, 99);
    let done = await io::wait_progress(b.lanes[0].thread);
    let reply, ok = workpool::result(Right {}, 0);
    assert(ok && reply.data == 100 && workpool::complete(a, 0, reply.ticket, done) == workpool::Outcome.Stale);
    assert(workpool::complete(b, 0, reply.ticket, done) == workpool::Outcome.Delivered);
    let ready, present = qget<Started>(5000);
    assert(present && ready.id == 7);
    async scope group {
        let wait = group.spawn(io::wait_progress(a.lanes[0].thread));
        assert(await task::select(task::finished(wait), time::ready_at(time::after_ms(5))) == 1);
        task::request_cancel(wait);
        assert(workpool::cancel(a, first) && !workpool::cancel(a, first));
    }
    assert(workpool::dispatch(a, 0).id == 0 && workpool::submit(a, 10).id == 0);
    assert(qput(Go { id: 7 }));
    let generation = await io::wait_progress(a.lanes[0].thread);
    let late, found = workpool::result(Left {}, 0);
    assert(found && late.data == 2 && workpool::complete(a, 0, late.ticket, generation) == workpool::Outcome.Discarded);
    let fail = workpool::submit(a, 7);
    assert(workpool::same(next, workpool::dispatch(a, 0)));
    assert(workpool::complete(a, 0, late.ticket, generation) == workpool::Outcome.Stale);
    workpool::send(Left {}, next, 21);
    let cursor = await io::wait_progress(a.lanes[0].thread, generation);
    let current, valid = workpool::result(Left {}, 0);
    assert(valid && current.data == 23 && workpool::complete(a, 0, current.ticket, cursor) == workpool::Outcome.Delivered);
    assert(workpool::same(workpool::dispatch(a, 0), fail));
    workpool::send(Left {}, fail, -1);
    assert(await io::wait_progress(a.lanes[0].thread, cursor) == 0);
    assert(workpool::complete(a, 0, fail, 0) == workpool::Outcome.Delivered && !workpool::join(a, 0));
    workpool::attach(a, 0, thread_spawn_contained(worker, false));
    let last = workpool::submit(a, 9);
    assert(workpool::same(last, workpool::dispatch(a, 0)));
    workpool::send(Left {}, last, 11);
    assert(workpool::submit(a, 10).id == 10);
    workpool::close(a);
    workpool::close(a);
    assert(workpool::submit(a, 11).id == 0 && a.waiting == 0);
    let final = await io::wait_progress(a.lanes[0].thread);
    let discard, got = workpool::result(Left {}, 0);
    assert(got && discard.data == 13 && workpool::complete(a, 0, discard.ticket, final) == workpool::Outcome.Discarded);
    assert(a.discarded == 2 && a.accepted == 6);
}

fn main() {
    workpool::bound(Left {}, 0, 0);
    workpool::bound(Right {}, 0, 0);
    a = workpool::create(1, 1, 1);
    b = workpool::create(2, 1, 0);
    workpool::attach(a, 0, thread_spawn_contained(worker, false));
    workpool::attach(b, 0, thread_spawn_contained(worker, true));
    match task::run(check()) { Completed => {}, _ => { abort("observation failed"); }, }
    workpool::close(b);
    workpool::send(Left {}, workpool::Ticket {}, 0);
    workpool::send(Right {}, workpool::Ticket {}, 0);
    assert(workpool::join(a, 0) && workpool::join(b, 0));
    assert(workpool::drained(a) && workpool::drained(b));
}

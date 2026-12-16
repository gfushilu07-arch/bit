namespace stall;
import io;
import logstore;
import os;
import sqlite;
import task;
import time;

struct Locked { ok: bool }
struct Started { n: i64 }
struct Attempt { n: i64 }
struct Health { n: i64 }
struct Released { observed: bool }
struct Count { value: i64 }
const sqlite_busy = 5;

// A separate SQLite writer holds the lock until the ready task runs or
// the watchdog fires. All SQLite handles stay on their opening threads.
thread_fn holder() {
    let argv = args();
    let result = sqlite::with_database(argv[1], true) {
        let db = it;
        let start = sqlite::exec(db, "BEGIN EXCLUSIVE");
        assert(qput(Locked { ok: start.code == 0 }));
        assert(start.code == 0);
        let request, attempted = qget<Attempt>(5000);
        assert(attempted && request.n == 1);
        let health, observed = qget<Health>(500);
        let done = sqlite::exec(db, "ROLLBACK");
        assert(qput(Released { observed: observed && health.n == 1 }));
        done
    };
    assert(result.code == 0);
}

fn read_locked() -> i64 {
    let argv = args();
    var count = 0;
    let result = sqlite::with_database(argv[1], false) {
        let db = it;
        // Establish actual contention before allowing health() to run.
        // A start notification alone could release the lock before SQLite
        // had attempted to read the database even once.
        assert(sqlite::exec(db, "SELECT count(*) FROM logstore_events").code == sqlite_busy);
        assert(sqlite::exec(db, "PRAGMA busy_timeout=5000").code == 0);
        assert(qput(Attempt { n: 1 }));
        assert(qput(Started { n: 1 }));
        sqlite::with_statement(db, "SELECT count(*) FROM logstore_events WHERE level=?1") {
            logstore::read_count(it, true, "error", count)
        }
    };
    assert(result.code == 0);
    return count;
}

async fn health() {
    loop {
        let start, ok = qpoll<Started>();
        if ok { assert(qput(Health { n: start.n })); return; }
        await time::sleep_ms(1);
    }
}

async fn inline_query() -> i64 {
    async scope g {
        g.launch(health());
        let count = read_locked();
        await task::checkpoint();
        return count;
    }
}

fn check_inline() {
    let writer = thread_spawn(holder);
    let ready = qget<Locked>();
    assert(ready.ok);
    match task::run(inline_query()) {
        Completed c => { assert(c.value == 2); },
        _ => { abort("inline query failed"); },
    }
    assert(thread_wait(writer));
    let end = qget<Released>();
    assert(!end.observed);
    let health, ran = qpoll<Health>();
    assert(ran && health.n == 1);
    print("inline: health after release");
}

thread_fn lookup() { assert(qput(Count { value: read_locked() })); }

async fn offloaded(poll: bool) -> i64 {
    let id = thread_spawn_contained(lookup);
    async scope g {
        let ready = g.spawn(health());
        if poll {
            for i in 5000 {
                let value, found = qpoll<Count>();
                if found {
                    assert(thread_wait(id));
                    await task::join(take ready);
                    return value.value;
                }
                await time::sleep_ms(1);
            }
            abort("poll timed out");
        } else {
            let ok = await io::wait_thread(id);
            assert(ok);
            await task::join(take ready);
            let value, found = qpoll<Count>();
            assert(found);
            return value.value;
        }
    }
    return -1;
}

fn check_worker(poll: bool) {
    let writer = thread_spawn(holder);
    let ready = qget<Locked>();
    assert(ready.ok);
    match task::run(offloaded(poll)) {
        Completed c => { assert(c.value == 2); },
        _ => { abort("offloaded query failed"); },
    }
    assert(thread_wait(writer));
    let end = qget<Released>();
    assert(end.observed);
    print(if poll { "poll" } else { "event" }, ": health before release");
}

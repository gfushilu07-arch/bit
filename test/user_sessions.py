"""Insert two gates in an isolated copy. No timing switches in the shipped server."""
from contextlib import closing
import shutil
import sqlite3

from logstored_service import run
from release_target import standalone_environment
from user_contract import FLAGS
from user_ops import read_events

GATES = r'''
struct Arrived { id: i64 }
struct Resume { id: i64 }
fn gate(id: i64) {
    assert(qput(Arrived { id: id }));
    let resume, ok = qget<Resume>(10000);
    assert(ok && resume.id == id);
}
'''

PROGRAM = r'''
import os;
import events;
import settings;
import route;
import http1server;
import userapi;
import userstore;
import work;
import task;
import time;

fn create(id: i64) -> userapi::Command {
    var p = userapi::Profile { id: id };
    p.name.append("opaque");
    return userapi::Command { action: userapi::Action.Create, profile: p };
}
async fn barrier(id: i64) {
    loop {
        let event, ok = qpoll<work::Arrived>();
        if ok { assert(event.id == id); return; }
        await time::sleep_ms(1);
    }
}
async fn timed(id: i64) {
    let deadline = time::after_ms(if id == 2 { 100 } else { 800 });
    async scope request until deadline {
        events::begin(0, id, deadline.ns);
        defer events::finish(0, false);
        await work::respond(id, create(id), deadline.ns);
        abort("worker passed a closed gate");
    }
}
async fn exercise() {
    let until = clock_ns() + 15000000000;
    // Writer 1 is inside the transaction. Writer 2 is queued and never sent.
    async scope g {
        let active = g.spawn(work::respond(1, create(1), until));
        await barrier(1);
        async scope waiting {
            let queued = waiting.spawn(timed(2));
            await task::checkpoint();
            assert(work::pools[0].waiting == 1);
            await task::select(task::finished(queued));
        }
        await work::retire(2);
        assert(work::pools[0].waiting == 0 && work::started == 1);
        task::request_cancel(active);
    }
    assert(work::pools[0].running == 1 && work::reaped == 0);
    assert(qput(work::Resume { id: 1 }));
    await work::retire(1);
    assert(work::abandoned == 1 && work::started == work::reaped);
    // Writer 3 has committed but no reply or progress notification is visible.
    async scope g {
        let committed = g.spawn(timed(3));
        await barrier(3);
        await task::select(task::finished(committed));
    }
    assert(work::abandoned == 2 && work::reaped == 1);
    assert(qput(work::Resume { id: 3 }));
    await work::retire(3);
    let last = await work::respond(4, create(4), until);
    assert(last.result == userapi::Result.Created);
    for i in 4 {
        let cmd = userapi::Command { action: userapi::Action.Read, profile: userapi::Profile { id: i + 1 } };
        let r = await work::respond(i + 5, cmd, until);
        assert(r.result == (if i < 2 { userapi::Result.NotFound } else { userapi::Result.Ok }));
    }
}
fn main() {
    let argv = args();
    assert(userstore::init(argv[1]).code == 0);
    settings::config.log.append(argv[2]);
    assert(events::open(argv[1]));
    work::start();
    match task::run(exercise()) { Completed => {}, _ => { abort("session test failed"); }, }
    work::drain();
    work::drain();
    assert(work::started == 7 && work::reaped == 7 && work::abandoned == 2);
    print("drained");
}
'''


def make_probe(root):
    app = root / "session-probe"
    shutil.copytree(root / "userd", app)
    (app / "main.goose").write_text(PROGRAM, encoding="utf-8")
    worker = app / "work.goose"
    text = worker.read_text(encoding="utf-8")
    before = "revoked(m.ticket)"
    after = "workpool::publish(tag, m.ticket, reply);"
    assert text.count(before) == 1 and text.count(after) == 2
    text = text.replace(before, "if m.ticket.id == 1 { gate(1); } " + before)
    text = text.replace(after, "if m.ticket.id == 3 { gate(3); } " + after, 1)
    worker.write_text(text + GATES, encoding="utf-8")
    return app


def check_sessions(bit, probe, env, opt):
    app = probe.parent / ("sessions" + opt + bit.suffix)
    run([bit, "build", opt, *FLAGS, "-o", app], probe, env, building=True)
    for kind, cmd, settings in (("native", [app], standalone_environment()),
                                ("jit", [bit, "run", opt, *FLAGS, "--"], env)):
        db = probe / (kind + opt + ".sqlite")
        log = db.with_suffix(".jsonl")
        out = run([*cmd, db, log], probe, settings)
        events = read_events(log)
        assert [(e["event"], e["id"], e["database"]) for e in events] == [
            ("request", 2, "Effect.NotStarted"), ("settled", 1, "Effect.RolledBack"),
            ("request", 3, "Effect.Pending"), ("settled", 3, "Effect.Committed")], events
        assert all(events[i]["result"] == "timeout" and events[i]["status"] == 0 for i in (0, 2)), events
        assert events[0]["queue_ns"] > 0
        assert out.strip() == b"drained", out
        with closing(sqlite3.connect(db, timeout=0)) as con:
            con.execute("BEGIN EXCLUSIVE")
            assert con.execute("SELECT id FROM users ORDER BY id").fetchall() == [(3,), (4,)]
            assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        print(kind, opt, "queue, rollback, post-commit cancellation and reuse passed", flush=True)

// Synchronous hooks run only on the executor, never on a worker. No raw
// target, request headers, body or database error is accepted by a hook.
namespace events;
import datetime;
import file;
import io;
import json;
import os;
import settings;
import std;
import task;
import userstore;

const slots = 4;
struct Entry {
    id:     i64 = 0, started: i64 = 0, deadline: i64 = 0, queue_ns: i64 = 0,
    status: i64 = 0, route: u8[..24] = [], effect: userstore::Effect = userstore::Effect.None,
}
var entries: Entry[slots] = [Entry {}; slots];
var failed = false;
var stopping = false;
var volume: u64 = 0;
var index:  u64 = 0;

async fn create() -> bool {
    match await io::create_new(settings::config.log) {
        Created writer => { return file::close(take writer) == 0; },
        CreateError code => { return false; },
    }
}
fn open(database: const u8[:]) -> bool {
    if settings::config.log.len == 0 { return true; }
    match task::run(create()) { Completed ok => { if !ok.value { return false; } }, _ => { return false; }, }
    match file::identity(settings::config.log) {
        Regular f => { volume = f.volume; index = f.index; },
        _ => { return false; },
    }
    match file::identity(database) {
        Regular f => { if f.volume == volume && f.index == index { return false; } },
        Missing => {},
        _ => { return false; },
    }
    return true;
}
fn append(entry: const u8[:]) {
    if failed || settings::config.log.len == 0 { return; }
    let stamp, ok = datetime::format_rfc3339(datetime::now());
    var line = str("{\"at\":\"", stamp, "\",\"label\":");
    json::format_string(line, settings::config.label);
    line.append(entry);
    line.append("}\n");
    var same = false;
    match file::identity(settings::config.log) {
        Regular f => { same = volume == f.volume && index == f.index; },
        _ => {},
    }
    if !ok || !same || !append_file(settings::config.log, line) {
        failed = true;
        write_stderr("userd: log write failed\n");
    }
}
fn lifecycle(kind: const u8[:], pending: i64, waiting: i64) {
    if settings::config.log.len == 0 { return; }
    append(str(",\"event\":\"", kind, "\",\"running\":", pending, ",\"waiting\":", waiting));
}
fn begin(slot: i64, id: i64, deadline: i64) {
    entries[slot] = Entry { id: id, started: clock_ns(), deadline: deadline };
}
fn route(slot: i64, name: const u8[:]) { entries[slot].route.append(name); }
fn update(id: i64, wait_ns: i64, effect: userstore::Effect) {
    for i in slots {
        if entries[i].id != id { continue; }
        entries[i].queue_ns = wait_ns;
        entries[i].effect = effect;
        return;
    }
}
fn settled(id: i64, effect: userstore::Effect) {
    if settings::config.log.len == 0 { return; }
    append(str(",\"event\":\"settled\",\"id\":", id, ",\"database\":\"", effect, "\""));
}
fn finish(slot: i64, delivered: bool) {
    let e = entries[slot];
    if e.id == 0 { return; }
    entries[slot] = Entry {};
    if settings::config.log.len == 0 { return; }
    let now = clock_ns();
    let result = if delivered { "sent" } else if stopping { "stopped" }
                 else if now >= e.deadline { "timeout" } else { "disconnected" };
    append(str(",\"event\":\"request\",\"id\":", e.id, ",\"route\":\"", e.route,
               "\",\"status\":", e.status, ",\"elapsed_ns\":", now - e.started, ",\"queue_ns\":", e.queue_ns,
               ",\"result\":\"", result, "\",\"database\":\"", e.effect, "\""));
}

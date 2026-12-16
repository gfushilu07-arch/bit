// SQLite is optional. All native borrows end on the thread that opened them.
namespace userstore;
import sqlite;
import os;
import std;
import userapi;

const schema = "CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY CHECK(id BETWEEN 1 AND 2147483647), name TEXT NOT NULL CHECK(length(CAST(name AS BLOB)) BETWEEN 1 AND 128), version INTEGER NOT NULL CHECK(version BETWEEN 1 AND 2147483647))";
const select_sql = "SELECT name,version FROM users WHERE id=?1";
const create_sql = "INSERT INTO users(id,name,version) VALUES(?1,?2,1)";
const update_sql = "UPDATE users SET name=?2,version=version+1 WHERE id=?1 AND version=?3";
const delete_sql = "DELETE FROM users WHERE id=?1";

fn init(path: const u8[:]) -> sqlite::Status {
    return sqlite::with_database(path, true) {
        let db = it;
        sqlite::transaction(db) {
            sqlite::require_ok(sqlite::exec(db, schema));
            // Reject incompatible existing tables before advertising readiness.
            for sql in [select_sql, create_sql, update_sql, delete_sql] {
                sqlite::require_ok(sqlite::with_statement(db, sql) { sqlite::Status {} });
            }
            sqlite::Status {}
        }
    };
}

fn read_row(s: sqlite::Statement, id: i64, out: userapi::Reply&) -> sqlite::Status {
    var status = sqlite::bind_i64(s, 1, id);
    if status.code != 0 { return status; }
    let rc = sqlite::step(s);
    if rc == sqlite::done { out = userapi::Reply { result: userapi::Result.NotFound }; return status; }
    if rc != sqlite::row { return sqlite::checked(s.db, rc); }
    var name: u8[>..] = [];
    var missing = false;
    var p = userapi::Profile { id: id };
    status = sqlite::column_text(s, 0, name, missing, userapi::max_name);
    if status.code != 0 { return status; }
    if missing || !userapi::valid_name(name) { return sqlite::failure(20, "invalid stored name"); }
    p.name.append(name);
    status = sqlite::column_i64(s, 1, p.version, missing);
    if status.code != 0 { return status; }
    if missing || !userapi::number(p.version) { return sqlite::failure(20, "invalid stored version"); }
    status = sqlite::step_done(s);
    if status.code == 0 { out = userapi::Reply { result: userapi::Result.Ok, profile: p }; }
    return status;
}

fn lookup(db: sqlite::Database, id: i64, out: userapi::Reply&) -> sqlite::Status {
    return sqlite::with_statement(db, select_sql) { read_row(it, id, out) };
}

fn write(s: sqlite::Statement, command: userapi::Command) -> sqlite::Status {
    let p = command.profile;
    var status = sqlite::bind_i64(s, 1, p.id);
    if status.code != 0 { return status; }
    if command.action != userapi::Action.Delete {
        status = sqlite::bind_text(s, 2, p.name);
        if status.code != 0 { return status; }
    }
    if command.action == userapi::Action.Update {
        status = sqlite::bind_i64(s, 3, p.version);
        if status.code != 0 { return status; }
    }
    return sqlite::step_one_change(s);
}

// Called inside BEGIN IMMEDIATE. The precondition and the conditional write
// are protected by the same write transaction, including post-write checks.
fn change(db: sqlite::Database, command: userapi::Command, out: userapi::Reply&) -> sqlite::Status {
    let p = command.profile;
    var status = lookup(db, p.id, out);
    if status.code != 0 { return status; }
    let creating = command.action == userapi::Action.Create;
    let updating = command.action == userapi::Action.Update;
    if creating && out.result == userapi::Result.Ok {
        out = userapi::Reply { result: userapi::Result.Duplicate };
        return status;
    }
    if !creating && out.result == userapi::Result.NotFound { return status; }
    if updating && (out.profile.version != p.version || p.version == userapi::max_number) {
        out = userapi::Reply { result: userapi::Result.Conflict };
        return status;
    }
    let sql = if creating { create_sql } else if updating { update_sql } else { delete_sql };
    status = sqlite::with_statement(db, sql) { write(it, command) };
    if status.code != 0 { return status; }
    status = lookup(db, p.id, out);
    if status.code != 0 { return status; }
    if command.action == userapi::Action.Delete {
        if out.result != userapi::Result.NotFound { return sqlite::failure(1, "delete not applied"); }
        out.result = userapi::Result.Deleted;
    } else {
        let expected = if creating { 1 } else { p.version + 1 };
        if out.result != userapi::Result.Ok || out.profile.version != expected || out.profile.name != p.name {
            return sqlite::failure(1, "unexpected stored profile");
        }
        if creating { out.result = userapi::Result.Created; }
    }
    return status;
}

fn guarded<F>(db: sqlite::Database, command: userapi::Command, out: userapi::Reply&) -> sqlite::Status {
    out = userapi::Reply { result: userapi::Result.Failure };
    let p = command.profile;
    if command.action == userapi::Action.Health || !userapi::number(p.id) ||
       ((command.action == userapi::Action.Create || command.action == userapi::Action.Update) &&
        !userapi::valid_name(p.name)) ||
       (command.action == userapi::Action.Update && !userapi::number(p.version)) {
        return sqlite::failure(21, "invalid user command");
    }
    var pending = userapi::Reply { result: userapi::Result.Failure };
    let status = if command.action == userapi::Action.Read {
        lookup(db, p.id, pending)
    } else {
        sqlite::transaction(db) {
            let changed = change(db, command, pending);
            if changed.code == 0 && F() { sqlite::failure(9, "cancelled before commit") }
            else { changed }
        }
    };
    if status.code == 0 { out = pending; }
    else { out = failure(status); }
    return status;
}

fn apply(db: sqlite::Database, command: userapi::Command, out: userapi::Reply&) -> sqlite::Status {
    return guarded(db, command, out) { false };
}

// The connection can neither escape the closure nor move to another worker.
fn with_session<F>(path: const u8[:], writable: bool) -> bool {
    let status = sqlite::with_database(path, writable) { F(it); sqlite::Status {} };
    return status.code == 0;
}

// False means that the caller must leave the connection scope. Never reuse
// a connection on SQL errors or on an unconfirmed transaction boundary.
fn execute_until<F>(db: sqlite::Database, command: userapi::Command, deadline: i64, out: userapi::Reply&) -> bool {
    let now = clock_ns();
    if deadline <= now { out = userapi::Reply { result: userapi::Result.Unknown }; return true; }
    let ms = min(2500, (deadline - now) / 1000000);
    let setup = sqlite::exec(db, str("PRAGMA busy_timeout=", ms));
    if setup.code != 0 { out = failure(setup); return false; }
    let status = guarded(db, command, out) { clock_ns() >= deadline || F() };
    if !sqlite::autocommit(db) || status.code == 9 { out = userapi::Reply { result: userapi::Result.Unknown }; return false; }
    return status.code == 0;
}

fn failure(status: const sqlite::Status&) -> userapi::Reply {
    let result = if status.code == 5 { userapi::Result.Busy } else { userapi::Result.Failure };
    return userapi::Reply { result: result };
}

// Publish a write only after commit, statement finalization and close have succeeded.
fn execute(path: const u8[:], command: userapi::Command, wait_ms: i32 = 0) -> userapi::Reply, sqlite::Status {
    var out = userapi::Reply { result: userapi::Result.Failure };
    var committed = false;
    let writes = command.action != userapi::Action.Read;
    let status = sqlite::with_database(path, writes) {
        let db = it;
        if wait_ms > 0 { sqlite::require_ok(sqlite::exec(db, str("PRAGMA busy_timeout=", wait_ms))); }
        let result = apply(db, command, out);
        committed = writes && result.code == 0;
        result
    };
    if status.code != 0 {
        if committed { return userapi::Reply { result: userapi::Result.Unknown }, status; }
        return failure(status), status;
    }
    return out, status;
}

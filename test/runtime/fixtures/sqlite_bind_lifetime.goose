// Built as a consumer of the locked sqlite path package by sqlite_batch_cli.py.
import sqlite;
import os;
extern "sqlite3" {
    fn sqlite3_limit(db: u64, category: i32, value: i32) -> i32;
    fn sqlite3_next_stmt(db: u64, stmt: u64) -> u64;
    fn sqlite3_get_autocommit(db: u64) -> i32;
}
var saved: u8[>..] = [];
fn probe(s: sqlite::Statement) -> sqlite::Status {
    var input: u8[>..] = [];
    input.append("a\0b");
    let bound = sqlite::bind_blob(s, 1, input);
    assert(bound.code == 0);
    input[0] = 'x';
    assert(sqlite::step(s) == sqlite::row);
    var missing = true;
    let limited = sqlite::column_blob(s, 0, saved, missing, 2);
    assert(limited.code == 18 && saved.len == 0 && missing);
    let copied = sqlite::column_blob(s, 0, saved, missing, 3);
    assert(copied.code == 0 && !missing && saved == "a\0b");
    let alias = s;
    assert(sqlite::reset(s).code == 0);
    assert(sqlite::bind_null(s, 1).code == 0);
    // A copy of the statement cannot read the preceding row after rebind.
    missing = true;
    let stale = sqlite::column_blob(alias, 0, saved, missing, 3);
    assert(stale.code == 25 && missing && saved == "a\0b");
    assert(sqlite::step(s) == sqlite::row);
    let bad_column = sqlite::column_blob(alias, 1, saved, missing, 3);
    assert(bad_column.code == 25 && missing && saved == "a\0b");
    missing = false;
    let fresh = sqlite::column_blob(alias, 0, saved, missing, 3);
    assert(fresh.code == 0 && missing && saved == "a\0b");
    assert(sqlite::step(s) == sqlite::done);
    return fresh;
}
var events: i64 = 0;
fn mark(n: i64) { events = events * 10 + n; }
fn operation(n: i64) -> sqlite::Status {
    mark(n);
    if n == 2 { return sqlite::failure(19, "first failure"); }
    return sqlite::Status {};
}
fn abort_steps() -> sqlite::Status {
    return sqlite::steps() {
        defer mark(5);
        sqlite::require_ok(operation(1));
        defer mark(4);
        sqlite::require_ok(operation(2));
        operation(3)
    };
}

// Restrict SQL length after BEGIN so SQLite itself rejects ROLLBACK.
const sql_length: i32 = 1;
fn rollback_failure(db: sqlite::Database) {
    let limit = sqlite3_limit(db.owner.handle, sql_length, -1);
    // Even an outer steps block must receive the rollback failure.
    let result = sqlite::steps() {
        sqlite::transaction(db) {
            sqlite3_limit(db.owner.handle, sql_length, 1);
            sqlite::require_ok(operation(2));
            operation(3)
        }
    };
    sqlite3_limit(db.owner.handle, sql_length, limit);
    let prefix = "first failure; rollback: ";
    assert(result.code == 19 && starts_with(result.message, prefix) && result.message.len > prefix.len);
    assert(events == 2 && sqlite3_get_autocommit(db.owner.handle) == 0);
    let rolled = sqlite::rollback_open(db);
    assert(rolled.code == 0 && sqlite3_get_autocommit(db.owner.handle) == 1);
}
fn scope(db: sqlite::Database) -> sqlite::Status {
    let tail = sqlite::steps() { sqlite::failure(10, "tail") };
    assert(tail.code == 10 && tail.message == "tail");
    let first = sqlite::with_statement(db, "SELECT ?1") { probe(it) };
    assert(first.code == 0 && saved == "a\0b" && sqlite3_next_stmt(db.owner.handle, 0) == 0);
    let aborted = sqlite::transaction(db) {
        sqlite::with_statement(db, "SELECT 1") { abort_steps() }
    };
    assert(events == 1245 && aborted.code == 19 && aborted.message == "first failure");
    assert(sqlite3_next_stmt(db.owner.handle, 0) == 0 && sqlite3_get_autocommit(db.owner.handle) == 1);
    events = 0;
    let nested = sqlite::steps() {
        let status = sqlite::with_statement(db, "SELECT 1") {
            sqlite::require_ok(operation(2));
            operation(3)
        };
        assert(sqlite3_next_stmt(db.owner.handle, 0) == 0);
        mark(6);
        status
    };
    assert(nested.code == 19 && nested.message == "first failure" && events == 26);
    events = 0;
    rollback_failure(db);
    return sqlite::Status {};
}
var outstanding: u64 = 0;
fn hold_raw(db: sqlite::Database) -> sqlite::Status {
    let code = sqlite::sqlite3_prepare_v2(db.owner.handle, "SELECT 1"[0], 8, outstanding, 0);
    return sqlite::checked(db, code);
}
fn main() {
    let argv = args();
    let r = sqlite::with_database(argv[1], true) { scope(it) };
    assert(r.code == 0 && saved == "a\0b");
    let busy = sqlite::with_database(argv[1], false) { hold_raw(it) };
    assert(busy.code == 5 && outstanding != 0);
    assert(sqlite::sqlite3_finalize(outstanding) == 0);
    outstanding = 0;
    let both = sqlite::steps() {
        sqlite::with_database(argv[1], false) {
            sqlite::require_ok(hold_raw(it));
            sqlite::require_ok(sqlite::failure(19, "primary"));
            sqlite::Status {}
        }
    };
    assert(both.code == 19 && both.message == "primary; SQLite close failed (5)");
    assert(outstanding != 0 && sqlite::sqlite3_finalize(outstanding) == 0);
    print("bound bytes copied, statements finalized, transaction ended, connection closed");
}

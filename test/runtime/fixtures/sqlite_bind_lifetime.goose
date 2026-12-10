// Built as a consumer of the locked sqlite path package by sqlite_batch_cli.py.
import sqlite;
import os;
extern "sqlite3" {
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
    let copied = sqlite::column_blob(s, 0, saved, missing, 3);
    assert(!missing);
    return copied;
}
fn scope(db: sqlite::Database) -> sqlite::Status {
    let first = sqlite::with_statement(db, "SELECT ?1") { probe(it) };
    assert(first.code == 0 && saved == "a\0b" && sqlite3_next_stmt(db.handle, 0) == 0);
    let aborted = sqlite::transaction(db) {
        sqlite::with_statement(db, "SELECT 1") { sqlite::failure(19, "aborted") }
    };
    assert(aborted.code == 19 && sqlite3_next_stmt(db.handle, 0) == 0 && sqlite3_get_autocommit(db.handle) == 1);
    return sqlite::Status {};
}
var outstanding: u64 = 0;
fn hold_raw(db: sqlite::Database) -> sqlite::Status {
    let code = sqlite::sqlite3_prepare_v2(db.handle, "SELECT 1"[0], 8, outstanding, 0);
    return sqlite::checked(db, code);
}
fn main() {
    let argv = args();
    let r = sqlite::with_database(argv[1], true) { scope(it) };
    assert(r.code == 0 && saved == "a\0b");
    let busy = sqlite::with_database(argv[1], false) { hold_raw(it) };
    assert(busy.code == 5 && outstanding != 0);
    assert(sqlite::sqlite3_finalize(outstanding) == 0);
    print("bound bytes copied, statements finalized, transaction ended, connection closed");
}

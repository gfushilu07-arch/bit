// Run only with sqlite_scopes.c. Never pass these test inputs to a real DB.
import sqlite;
extern "sqlite3" { fn sunbit_scope_probe() -> i32; }

var saved: u8[>..] = [];
fn copy_rows(s: sqlite::Statement) -> sqlite::Status {
    let alias = s;
    var missing = true;
    assert(sqlite::column_blob(s, 0, saved, missing, 3).code == 25 && missing);
    assert(sqlite::step(s) == sqlite::row);
    assert(sqlite::column_blob(s, -1, saved, missing, 3).code == 25);
    assert(sqlite::column_blob(s, 1, saved, missing, 3).code == 25);
    assert(sqlite::column_blob(s, 0, saved, missing, 3).code == 0 && !missing);
    assert(sqlite::reset(s).code == 0);
    assert(sqlite::bind_null(s, 1).code == 0);
    assert(sqlite::column_blob(alias, 0, saved, missing, 3).code == 25 && saved == "old");
    assert(sqlite::step(s) == sqlite::row);
    assert(sqlite::column_blob(alias, 0, saved, missing, 3).code == 0);
    assert(sqlite::step(s) == sqlite::done);
    assert(sqlite::column_blob(s, 0, saved, missing, 3).code == 25);
    return sqlite::Status {};
}

fn early(stop: bool) -> sqlite::Status {
    return sqlite::with_database("ok", true) {
        sqlite::with_statement(it, "SELECT") {
            if stop { return sqlite::failure(19, "early") from early; }
            sqlite::Status {}
        }
    };
}
fn main() {
    assert(sunbit_scope_probe() == 1);
    let normal = sqlite::with_database("ok", true) {
        sqlite::with_statement(it, "SELECT") { copy_rows(it) }
    };
    assert(normal.code == 0 && saved == "oldnew");
    let left = early(true);
    assert(left.code == 19 && left.message == "early");
    let oom = sqlite::with_database("oom", true) { sqlite::Status {} };
    assert(oom.code == 7);
    let denied = sqlite::with_database("denied", true) { sqlite::Status {} };
    assert(denied.code == 14 && denied.message == "fixture error");
    let invalid = sqlite::with_database("ok", true) {
        sqlite::with_statement(it, "!") { sqlite::Status {} }
    };
    assert(invalid.code == 1 && invalid.message == "fixture error");
    let empty = sqlite::with_database("ok", true) {
        sqlite::with_statement(it, " ") { sqlite::Status {} }
    };
    assert(empty.code == 21);
    let rollback = sqlite::with_database("ok", true) {
        let db = it;
        sqlite::transaction(db) {
            sqlite::with_statement(db, "INSERT") { sqlite::failure(19, "rollback") }
        }
    };
    assert(rollback.code == 19 && rollback.message == "rollback");
}

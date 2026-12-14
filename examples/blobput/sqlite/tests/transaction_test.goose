import sqlite;

fn insert(db: sqlite::Database, key: const u8[:], value: const u8[:]) -> sqlite::Status {
    return sqlite::with_statement(db, "INSERT INTO records VALUES (?1, ?2)") {
        let s = it;
        sqlite::steps() {
            sqlite::require_ok(sqlite::bind_text(s, 1, key));
            sqlite::require_ok(sqlite::bind_blob(s, 2, value));
            sqlite::step_done(s)
        }
    };
}

fn check_rows(db: sqlite::Database) -> sqlite::Status {
    let key = "O'Brien";
    let data = "a\0b";
    return sqlite::steps() {
        sqlite::require_ok(sqlite::exec(db, "CREATE TABLE records(k TEXT PRIMARY KEY, v BLOB)"));
        sqlite::require_ok(sqlite::transaction(db) { insert(db, key, data) });
        let failed = sqlite::transaction(db) {
            sqlite::steps() {
                sqlite::require_ok(insert(db, "temporary", ""));
                insert(db, key, "duplicate")
            }
        };
        assert(failed.code == 19);
        sqlite::with_statement(db, "SELECT v FROM records") {
            let s = it;
            assert(sqlite::step(s) == sqlite::row);
            var bytes: u8[>..] = [];
            var missing = true;
            let result = sqlite::column_blob(s, 0, bytes, missing, 3);
            assert(result.code == 0 && !missing && bytes == data);
            assert(sqlite::step(s) == sqlite::done);
            result
        }
    };
}

fn main() {
    let first = sqlite::with_memory() { check_rows(it) };
    assert(first.code == 0);
    let fresh = sqlite::with_memory() { sqlite::exec(it, "CREATE TABLE records(k TEXT PRIMARY KEY)") };
    assert(fresh.code == 0);
    let invalid = sqlite::with_database("", true) { sqlite::Status {} };
    assert(invalid.code == 21);
}

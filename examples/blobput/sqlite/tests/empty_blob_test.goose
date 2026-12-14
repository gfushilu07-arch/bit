import sqlite;

fn main() {
    let result = sqlite::with_memory() {
        sqlite::with_statement(it, "SELECT ?1, ?2") {
            let s = it;
            sqlite::steps() {
                sqlite::require_ok(sqlite::bind_blob(s, 1, ""));
                sqlite::require_ok(sqlite::bind_null(s, 2));
                assert(sqlite::step(s) == sqlite::row);
                var bytes: u8[>..] = [];
                var missing = true;
                sqlite::require_ok(sqlite::column_blob(s, 0, bytes, missing, 0));
                assert(!missing && bytes.len == 0);
                sqlite::require_ok(sqlite::column_blob(s, 1, bytes, missing, 0));
                assert(missing);
                sqlite::Status {}
            }
        }
    };
    assert(result.code == 0);
}

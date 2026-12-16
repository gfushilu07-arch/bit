import logstore;
import records;
import sqlite;

fn main() {
    assert(logstore::query_with_wait("", false, "", -1).status.code == 21);
    var count = 0;
    var saved: u8[>..] = [];
    var level: u8[>..] = [];
    let first = "{\"level\":\"雪\\u0000\"}";
    let result = sqlite::with_memory() {
        let db = it;
        sqlite::steps() {
            sqlite::require_ok(sqlite::exec(db, logstore::schema));
            sqlite::require_ok(sqlite::with_statement(db, logstore::insert_sql) {
                let s = it;
                var scan = records::lines();
                var line: u8[64] = [0; 64];
                sqlite::steps() {
                    sqlite::require_ok(logstore::consume_chunk(s, scan, line, first, false, count));
                    sqlite::require_ok(logstore::consume_chunk(s, scan, line, "\r", false, count));
                    assert(count == 0);
                    sqlite::require_ok(logstore::consume_chunk(s, scan, line, "\n{}", false, count));
                    assert(count == 1);
                    logstore::consume_chunk(s, scan, line, "", true, count)
                }
            });
            assert(count == 2);
            sqlite::with_statement(db, "SELECT record, level FROM logstore_events ORDER BY rowid") {
                let s = it;
                var missing = false;
                assert(sqlite::step(s) == sqlite::row);
                assert(sqlite::column_text(s, 0, saved, missing, 64).code == 0 && !missing);
                assert(sqlite::column_blob(s, 1, level, missing, 4).code == 0 && !missing);
                assert(sqlite::step(s) == sqlite::row);
                assert(sqlite::column_blob(s, 1, level, missing, 4).code == 0 && missing);
                assert(sqlite::step(s) == sqlite::done);
                sqlite::Status {}
            }
        }
    };
    assert(result.code == 0 && saved == first && level == "雪\0");
}

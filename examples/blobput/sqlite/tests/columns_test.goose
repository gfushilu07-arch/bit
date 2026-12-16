import sqlite;

fn main() {
    var saved: u8[>..] = [];
    var number = 42;
    var missing = false;
    let sql = "SELECT -9007199254740993, '雪', '', NULL, CAST(x'610062' AS TEXT), 1.5, x'61'";
    let result = sqlite::with_memory() {
        sqlite::with_statement(it, sql) {
            let s = it;
            let before = sqlite::column_i64(s, 0, number, missing);
            assert(before.code == 25 && before.message == "no current row");
            assert(sqlite::step(s) == sqlite::row);
            let outside = sqlite::column_text(s, 7, saved, missing, 8);
            assert(outside.code == 25 && outside.message == "column index out of range");
            assert(sqlite::column_i64(s, -1, number, missing).code == 25);
            assert(sqlite::column_i64(s, 5, number, missing).code == 20);
            assert(sqlite::column_i64(s, 1, number, missing).code == 20);
            assert(sqlite::column_text(s, 6, saved, missing, 8).code == 20);
            assert(number == 42 && !missing && saved.len == 0);
            assert(sqlite::column_i64(s, 3, number, missing).code == 0 && missing && number == 42);
            assert(sqlite::column_i64(s, 0, number, missing).code == 0 && !missing);
            assert(sqlite::column_text(s, 3, saved, missing, 0).code == 0 && missing);
            assert(sqlite::column_text(s, 1, saved, missing, 2).code == 18 && missing && saved.len == 0);
            assert(sqlite::column_text(s, 2, saved, missing, 0).code == 0 && !missing && saved.len == 0);
            assert(sqlite::column_text(s, 1, saved, missing, 3).code == 0 && !missing);
            assert(sqlite::column_text(s, 4, saved, missing, 3).code == 0 && !missing);
            assert(sqlite::step(s) == sqlite::done);
            assert(sqlite::column_text(s, 1, saved, missing, 3).code == 25);
            assert(sqlite::reset(s).code == 0);
            assert(sqlite::column_i64(s, 0, number, missing).code == 25);
            sqlite::Status {}
        }
    };
    assert(result.code == 0 && !missing);
    assert(number == -9007199254740993 && saved == "雪a\0b");
}

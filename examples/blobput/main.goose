import os;
import sqlite;

const usage = "usage: blobput DATABASE KEY FILE_OR_--null [KEY FILE_OR_--null ...]\n";
const insert_sql = "INSERT INTO blobs(name, value) VALUES (?1, ?2)";
fn insert_rows(s: sqlite::Statement) -> sqlite::Status {
    let argv = args();
    var pos = 2;
    while pos < argv.len {
        var result = sqlite::bind_text(s, 1, argv[pos]);
        if result.code != 0 { return result; }
        if argv[pos + 1] == "--null" { result = sqlite::bind_null(s, 2); }
        else {
            var bytes: u8[>..] = [];
            let n = read_file(argv[pos + 1], 0, 16777217, bytes);
            if n < 0 || n > 16777216 { return sqlite::failure(10, "cannot read blob (limit 16 MiB)"); }
            result = sqlite::bind_blob(s, 2, bytes);
        }
        if result.code != 0 { return result; }
        let rc = sqlite::step(s);
        if rc != sqlite::done { return sqlite::checked(s.db, rc); }
        result = sqlite::reset(s);
        if result.code != 0 { return result; }
        pos += 2;
    }
    return sqlite::Status {};
}
fn batch(db: sqlite::Database) -> sqlite::Status {
    let created = sqlite::exec(db, "CREATE TABLE IF NOT EXISTS blobs(name TEXT NOT NULL PRIMARY KEY, value BLOB)");
    if created.code != 0 { return created; }
    return sqlite::with_statement(db, insert_sql) { insert_rows(it) };
}
fn write_batch(db: sqlite::Database) -> sqlite::Status {
    return sqlite::transaction(db) { batch(db) };
}
fn main() {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" { write_stdout(usage); return; }
    if argv.len < 4 || argv.len % 2 != 0 { write_stderr(usage); exit(2); }
    let result = sqlite::with_database(argv[1], true) { write_batch(it) };
    if result.code != 0 { write_stderr(str("blobput: SQLite ", result.code, ": ", result.message, "\n")); exit(1); }
    print((argv.len - 2) / 2);
    if !flush_stdout_checked() { exit(1); }
}

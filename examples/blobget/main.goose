import base64;
import os;
import sqlite;

const usage = "usage: blobget DATABASE KEY\n";
var bytes: u8[>..] = [];
var is_null = false;
var found = false;
fn read_row(s: sqlite::Statement) -> sqlite::Status {
    let argv = args();
    let bound = sqlite::bind_text(s, 1, argv[2]);
    if bound.code != 0 { return bound; }
    let rc = sqlite::step(s);
    if rc == sqlite::done { return sqlite::Status {}; }
    if rc != sqlite::row { return sqlite::checked(s.db, rc); }
    found = true;
    return sqlite::column_blob(s, 0, bytes, is_null, 16777216);
}
fn lookup(db: sqlite::Database) -> sqlite::Status {
    return sqlite::with_statement(db, "SELECT value FROM blobs WHERE name = ?1") { read_row(it) };
}
fn main() {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" { write_stdout(usage); return; }
    if argv.len != 3 { write_stderr(usage); exit(2); }
    let result = sqlite::with_database(argv[1], false) { lookup(it) };
    if result.code != 0 { write_stderr(str("blobget: SQLite ", result.code, ": ", result.message, "\n")); exit(1); }
    if !found { write_stderr("blobget: key not found\n"); exit(3); }
    if is_null { print("null"); }
    else {
        var out: u8[>..] = [];
        out.append("blob "); base64::encode(out, bytes); out.push(10);
        write_stdout(out);
    }
    if !flush_stdout_checked() { exit(1); }
}

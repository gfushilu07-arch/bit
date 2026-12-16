namespace logstore;
import file;
import json;
import records;
import sqlite;
import std;

struct Result { count: i64 = 0, status: sqlite::Status }

const max_line = 1048576;
const schema = "CREATE TABLE IF NOT EXISTS logstore_events(level BLOB, record TEXT NOT NULL); CREATE INDEX IF NOT EXISTS logstore_by_level ON logstore_events(level)";
const insert_sql = "INSERT INTO logstore_events(level, record) VALUES (?1, ?2)";

fn insert_line(s: sqlite::Statement, line: u8[:]) -> sqlite::Status {
    if !utf8::valid(line) { return sqlite::failure(1, "invalid UTF-8"); }
    var doc:     json::Node[>..] = [];
    var decoded: u8[>..]         = [];
    let root, error = json::parse(line, doc, decoded);
    guard root else { return sqlite::failure(1, error); }
    match root.val {
        Obj => {},
        _ => { return sqlite::failure(1, "expected a JSON object"); },
    }
    // Match logq's first member, without SQL text conversion or collation.
    let level, found = json::as_string(json::member(root, "level"));
    return sqlite::steps() {
        if found { sqlite::require_ok(sqlite::bind_blob(s, 1, level)); }
        else { sqlite::require_ok(sqlite::bind_null(s, 1)); }
        sqlite::require_ok(sqlite::bind_text(s, 2, line));
        sqlite::require_ok(sqlite::step_one_change(s));
        sqlite::reset(s)
    };
}

fn consume_chunk(s: sqlite::Statement, scanner: records::Scanner&, line: u8[:], chunk: const u8[:], eof: bool, count: i64&) -> sqlite::Status {
    var pos = 0;
    while pos < chunk.len || eof {
        let used, event = records::next(scanner, chunk[pos..], line, eof);
        pos += used;
        match event {
            Record record => {
                let result = insert_line(s, line[..record.len]);
                if result.code != 0 { return result; }
                count += 1;
            },
            TooLong => { return sqlite::failure(18, "record exceeds 1 MiB"); },
            NeedMore => { break; },
            End => { break; },
        }
    }
    return sqlite::Status {};
}

fn read_source(s: sqlite::Statement, source: const u8[:], count: i64&) -> sqlite::Status {
    match file::open_reader(source) {
        OpenError error => { return sqlite::failure(10, str("cannot open input (", error, ")")); },
        Opened reader => {
            var scanner = records::lines();
            var line: u8[>..] = [];
            line.resize(max_line, 0);
            var chunk: u8[>..] = [];
            var result = sqlite::Status {};
            while result.code == 0 {
                chunk.clear();
                match file::read_into_checked(reader, chunk) {
                    Data => { result = consume_chunk(s, scanner, line, chunk, false, count); },
                    Eof => { result = consume_chunk(s, scanner, line, chunk, true, count); break; },
                    ReadError error => { result = sqlite::failure(10, str("read failed (", error.code, ")")); },
                    _ => { result = sqlite::failure(10, "invalid read limit"); },
                }
            }
            let closed = file::close(take reader);
            if closed != 0 {
                if result.code == 0 { result = sqlite::failure(10, "input close failed"); }
                else { result.message.append("; input close failed"); }
                result.message.append(str(" (", closed, ")"));
            }
            return result;
        },
    }
}

fn load(db: sqlite::Database, source: const u8[:], count: i64&) -> sqlite::Status {
    var result = sqlite::exec(db, schema);
    if result.code != 0 { return result; }
    result = sqlite::with_statement(db, insert_sql) { read_source(it, source, count) };
    if result.code != 0 {
        let message = str(source, ":", count + 1, ": ", result.message);
        result.message = copy(message);
    }
    return result;
}

fn regular(entry: file::Identity) -> bool {
    match entry { Regular => { return true; }, _ => { return false; }, }
}

// SQLite may remove or overwrite a rollback journal or WAL even on failure.
// Check before opening the database, including aliases of the input.
fn check_paths(path: const u8[:], source: const u8[:]) -> sqlite::Status {
    let input = file::identity(source);
    let db = file::identity(path);
    if path == source || (regular(input) && input == db) {
        return sqlite::failure(21, "input and database must be different files");
    }
    if !regular(input) { return sqlite::failure(10, str(source, ": cannot open input as a regular file")); }
    if db != file::Identity.Missing && !regular(db) { return sqlite::failure(14, "expected a regular database file"); }
    let suffixes = ["-journal", "-wal", "-shm"];
    for suffix in suffixes {
        let sidecar = str(path, suffix);
        let entry = file::identity(sidecar);
        if entry == file::Identity.Missing { continue; }
        if !regular(entry) || entry == input || entry == db || db == file::Identity.Missing {
            return sqlite::failure(21, str("conflicting SQLite sidecar ", sidecar));
        }
    }
    return sqlite::Status {};
}

// Append one complete file in a single transaction. Publish the count only on success.
fn import_file(path: const u8[:], source: const u8[:]) -> Result {
    var count = 0;
    var result = Result { status: check_paths(path, source) };
    if result.status.code != 0 { return result; }
    result.status = sqlite::with_database(path, true) {
        let db = it;
        sqlite::transaction(db) { load(db, source, count) }
    };
    if result.status.code == 0 { result.count = count; }
    return result;
}

fn read_count(s: sqlite::Statement, filter: bool, level: const u8[:], count: i64&) -> sqlite::Status {
    if filter {
        let bound = sqlite::bind_blob(s, 1, level);
        if bound.code != 0 { return bound; }
    }
    let rc = sqlite::step(s);
    if rc == sqlite::done { return sqlite::failure(1, "missing count row"); }
    if rc != sqlite::row { return sqlite::checked(s.db, rc); }
    var missing = false;
    let result = sqlite::column_i64(s, 0, count, missing);
    if missing { return sqlite::failure(1, "unexpected NULL count"); }
    return result;
}

// Count all objects by default. An explicit empty string matches only an empty level.
fn count(path: const u8[:]) -> Result { return query(path, false, ""); }
fn count(path: const u8[:], level: const u8[:]) -> Result { return query(path, true, level); }

fn query(path: const u8[:], filter: bool, level: const u8[:]) -> Result {
    return query_with_wait(path, filter, level, 0);
}

// Only this read connection waits for a lock. The timeout applies to
// SQLite's busy handler, not to the total duration of the query.
fn query_with_wait(path: const u8[:], filter: bool, level: const u8[:], busy_ms: i32) -> Result {
    var total = 0;
    var result = Result { status: sqlite::Status {} };
    result.status = with_count_statement(path, filter, busy_ms) { read_count(it, filter, level, total) };
    if result.status.code == 0 { result.count = total; }
    return result;
}

// Prepare the stricter query to resolve both the table and its level column.
// Do not step the statement or scan existing rows at service startup.
fn check_counts(path: const u8[:]) -> sqlite::Status {
    return with_count_statement(path, true, 0) { sqlite::Status {} };
}

fn with_count_statement<F>(path: const u8[:], filter: bool, busy_ms: i32) -> sqlite::Status {
    if busy_ms < 0 { return sqlite::failure(21, "negative busy timeout"); }
    if !regular(file::identity(path)) { return sqlite::failure(14, "expected an existing regular database file"); }
    let sql = if filter { "SELECT count(*) FROM logstore_events WHERE level = ?1" } else { "SELECT count(*) FROM logstore_events" };
    return sqlite::with_database(path, false) {
        let db = it;
        if busy_ms > 0 { sqlite::require_ok(sqlite::exec(db, str("PRAGMA busy_timeout=", busy_ms))); }
        sqlite::with_statement(db, sql) { F(it) }
    };
}

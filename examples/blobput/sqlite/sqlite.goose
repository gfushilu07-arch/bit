// Scoped SQLite 3 connections and prepared statements for 64-bit Sunbit targets.
namespace sqlite;
import ffi;
import std;

extern "sqlite3" {
    fn sqlite3_open_v2(path: const u8&, db: u64&, flags: i32, vfs: u64) -> i32;
    fn sqlite3_errmsg(db: u64) -> u64;
    fn sqlite3_errcode(db: u64) -> i32;
    fn sqlite3_close(db: u64) -> i32;
    fn sqlite3_close_v2(db: u64) -> i32;
    fn sqlite3_exec(db: u64, sql: const u8&, callback: u64, arg: u64, error: u64) -> i32;
    fn sqlite3_get_autocommit(db: u64) -> i32;
    fn sqlite3_prepare_v2(db: u64, sql: const u8&, n: i32, stmt: u64&, tail: u64) -> i32;
    fn sqlite3_bind_text(stmt: u64, i: i32, p: const u8&, n: i32, destructor: u64) -> i32;
    fn sqlite3_bind_blob(stmt: u64, i: i32, p: const u8&, n: i32, destructor: u64) -> i32;
    fn sqlite3_bind_null(stmt: u64, i: i32) -> i32;
    fn sqlite3_bind_zeroblob(stmt: u64, i: i32, n: i32) -> i32;
    fn sqlite3_reset(stmt: u64) -> i32;
    fn sqlite3_clear_bindings(stmt: u64) -> i32;
    fn sqlite3_step(stmt: u64) -> i32;
    fn sqlite3_column_type(stmt: u64, i: i32) -> i32;
    fn sqlite3_column_blob(stmt: u64, i: i32) -> u64;
    fn sqlite3_column_bytes(stmt: u64, i: i32) -> i32;
    fn sqlite3_finalize(stmt: u64) -> i32;
}

struct Database { handle: u64 }
struct Statement { handle: u64, db: Database }
struct Status { code: i32 = 0, message: u8[>..] = [] }
const row: i32 = 100;
const done: i32 = 101;
const transient: u64 = 0xffffffffffffffff;
fn failure(code: i32, message: const u8[:]) -> Status {
    var s = Status { code: code };
    s.message.append(message);
    return s;
}
fn checked(db: Database, code: i32) -> Status {
    if code == 0 { return Status {}; }
    if db.handle == 0 { return failure(code, "SQLite could not allocate a connection"); }
    var s = Status { code: code };
    ffi::cstr(sqlite3_errmsg(db.handle), s.message);
    return s;
}
// Catch require_ok inside each resource callback so a wider steps block
// cannot bypass the status checks after finalize, rollback or close.
fn steps<F>() -> Status {
    return F();
}
fn require_ok(result: Status) {
    if result.code != 0 { return result from steps; }
}

fn has_zero(text: const u8[:]) -> bool { for c in text { if c == 0 { return true; } } return false; }

fn close_connection(h: u64) -> i32 {
    let code = sqlite3_close(h);
    // A raw FFI consumer may still own a statement. Report BUSY and ask
    // SQLite to release the connection when that last statement is finalized.
    if code == 5 { sqlite3_close_v2(h); }
    return code;
}

// The callback borrows the connection until it returns. Preserve the first
// error before finalize, rollback or close changes the SQLite error buffer.
fn with_database<F>(path: const u8[:], writable: bool) -> Status {
    if path.len == 0 || has_zero(path) { return failure(21, "invalid database path"); }
    var name: u8[>..] = [];
    if path == ":memory:" || starts_with(path, "file:") { name.append("./"); }
    name.append(path); name.push(0);
    var h: u64 = 0;
    let opened = sqlite3_open_v2(name[0], h, if writable { 6 } else { 1 }, 0);
    let db = Database { handle: h };
    var result = checked(db, opened);
    var closed: i32 = 0;
    if h != 0 {
        defer closed = close_connection(h);
        if opened == 0 { result = steps() { F(db) }; }
    }
    if closed != 0 {
        if result.code == 0 { return failure(closed, "closing SQLite connection"); }
        result.message.append(str("; SQLite close failed (", closed, ")"));
    }
    return result;
}

fn with_statement<F>(db: Database, sql: const u8[:]) -> Status {
    if sql.len == 0 || sql.len > 2147483647 || has_zero(sql) { return failure(21, "invalid SQL"); }
    var h: u64 = 0;
    let prepared = sqlite3_prepare_v2(db.handle, sql[0], sql.len as i32, h, 0);
    if prepared != 0 { return checked(db, prepared); }
    if h == 0 { return failure(21, "expected an SQL statement"); }
    var finalized: i32 = 0;
    var result = Status {};
    {
        defer finalized = sqlite3_finalize(h);
        result = steps() { F(Statement { handle: h, db: db }) };
    }
    if finalized != 0 && result.code == 0 { return checked(db, finalized); }
    return result;
}

// SQL text here belongs to the program. Bind application values separately.
fn exec(db: Database, sql: const u8[:]) -> Status {
    if has_zero(sql) { return failure(21, "invalid SQL"); }
    var text: u8[>..] = [];
    text.append(sql); text.push(0);
    return checked(db, sqlite3_exec(db.handle, text[0], 0, 0, 0));
}
fn rollback_open(db: Database) -> Status {
    if sqlite3_get_autocommit(db.handle) != 0 { return Status {}; }
    return exec(db, "ROLLBACK");
}
fn transaction<F>(db: Database) -> Status {
    var result = exec(db, "BEGIN IMMEDIATE");
    if result.code != 0 { return result; }
    var rollback = Status {};
    {
        defer rollback = rollback_open(db);
        result = steps(F);
        if result.code == 0 { result = exec(db, "COMMIT"); }
    }
    if rollback.code != 0 {
        if result.code == 0 { result.code = rollback.code; }
        else { result.message.append("; rollback: "); }
        result.message.append(rollback.message);
    }
    return result;
}

fn bind_text(s: Statement, i: i32, value: const u8[:]) -> Status {
    if value.len > 2147483647 { return failure(18, "text exceeds SQLite size limit"); }
    if value.len == 0 { return checked(s.db, sqlite3_bind_text(s.handle, i, "\0"[0], 0, transient)); }
    return checked(s.db, sqlite3_bind_text(s.handle, i, value[0], value.len as i32, transient));
}
fn bind_blob(s: Statement, i: i32, value: const u8[:]) -> Status {
    if value.len > 2147483647 { return failure(18, "blob exceeds SQLite size limit"); }
    if value.len == 0 { return checked(s.db, sqlite3_bind_zeroblob(s.handle, i, 0)); }
    return checked(s.db, sqlite3_bind_blob(s.handle, i, value[0], value.len as i32, transient));
}
fn bind_null(s: Statement, i: i32) -> Status { return checked(s.db, sqlite3_bind_null(s.handle, i)); }
fn step(s: Statement) -> i32 { return sqlite3_step(s.handle); }
fn step_done(s: Statement) -> Status {
    let rc = step(s);
    if rc == done { return Status {}; }
    return checked(s.db, rc);
}
fn reset(s: Statement) -> Status {
    let code = sqlite3_reset(s.handle);
    if code != 0 { return checked(s.db, code); }
    return checked(s.db, sqlite3_clear_bindings(s.handle));
}
fn column_blob(s: Statement, i: i32, output: u8[>..]&, is_null: bool&, max: i64) -> Status {
    let kind = sqlite3_column_type(s.handle, i);
    is_null = kind == 5;
    if is_null { return Status {}; }
    if kind != 4 { return failure(20, "expected a BLOB or NULL"); }
    let ptr = sqlite3_column_blob(s.handle, i);
    let n = sqlite3_column_bytes(s.handle, i);
    if n > max { return failure(18, "blob exceeds the requested limit"); }
    if ptr == 0 && sqlite3_errcode(s.db.handle) == 7 { return checked(s.db, 7); }
    if n > 0 && !ffi::bytes(ptr, n, output) { return failure(7, "cannot copy SQLite blob"); }
    return Status {};
}

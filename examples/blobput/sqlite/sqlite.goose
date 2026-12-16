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
    fn sqlite3_bind_int64(stmt: u64, i: i32, value: i64) -> i32;
    fn sqlite3_bind_text(stmt: u64, i: i32, p: const u8&, n: i32, destructor: u64) -> i32;
    fn sqlite3_bind_blob(stmt: u64, i: i32, p: const u8&, n: i32, destructor: u64) -> i32;
    fn sqlite3_bind_null(stmt: u64, i: i32) -> i32;
    fn sqlite3_bind_zeroblob(stmt: u64, i: i32, n: i32) -> i32;
    fn sqlite3_reset(stmt: u64) -> i32;
    fn sqlite3_clear_bindings(stmt: u64) -> i32;
    fn sqlite3_step(stmt: u64) -> i32;
    fn sqlite3_changes(db: u64) -> i32;
    fn sqlite3_data_count(stmt: u64) -> i32;
    fn sqlite3_column_type(stmt: u64, i: i32) -> i32;
    fn sqlite3_column_int64(stmt: u64, i: i32) -> i64;
    fn sqlite3_column_text(stmt: u64, i: i32) -> u64;
    fn sqlite3_column_blob(stmt: u64, i: i32) -> u64;
    fn sqlite3_column_bytes(stmt: u64, i: i32) -> i32;
    fn sqlite3_finalize(stmt: u64) -> i32;
}

// Only the local owners are linear. Copies of a callback argument still
// borrow the same owner's storage, so they cannot outlive the callback.
struct ConnectionOwner { handle: u64 }
struct StatementOwner { handle: u64 }
struct Database { owner: const ConnectionOwner& }
struct Statement { owner: const StatementOwner&, db: Database }
struct Status { code: i32 = 0, message: u8[>..] = [] }
const row:       i32 = 100;
const done:      i32 = 101;
const transient: u64 = 0xffffffffffffffff;
fn failure(code: i32, message: const u8[:]) -> Status {
    var s = Status { code: code };
    s.message.append(message);
    return s;
}
fn checked(db: Database, code: i32) -> Status {
    if code == 0 { return Status {}; }
    var s = Status { code: code };
    ffi::cstr(sqlite3_errmsg(db.owner.handle), s.message);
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

trusted fn finalize_statement(owner: linear StatementOwner) -> i32 {
    return sqlite3_finalize(owner.handle);
}
trusted fn close_connection(owner: linear ConnectionOwner) -> i32 {
    let h = owner.handle;
    let code = sqlite3_close(h);
    // A raw FFI consumer may still own a statement. Report BUSY and ask
    // SQLite to release the connection when that last statement is finalized.
    if code == 5 { sqlite3_close_v2(h); }
    return code;
}

enum OpenMode { ReadOnly, ReadWrite, Memory, ReadWriteExisting }

// Open a literal file path for the duration of the callback. Writable opens
// create missing files. Use with_memory for a private in-memory database.
fn with_database<F>(path: const u8[:], writable: bool) -> Status {
    return with_connection(path, if writable { OpenMode.ReadWrite } else { OpenMode.ReadOnly }, F);
}

// Open a fresh in-memory database and close it when the callback returns.
// ```sunbit
// import sqlite;
// fn main() {
//     let result = sqlite::with_memory() {
//         sqlite::exec(it, "CREATE TABLE notes(body TEXT)")
//     };
//     assert(result.code == 0);
//     print("ok");
// }
// ```
fn with_memory<F>() -> Status {
    return with_connection("", OpenMode.Memory, F);
}

// Preserve the first error before finalize, rollback or close changes the
// SQLite error buffer. Only memory mode may pass a special name to SQLite.
fn with_connection<F>(path: const u8[:], mode: OpenMode) -> Status {
    trusted fn adopt_connection(h: u64) -> linear ConnectionOwner { return ConnectionOwner { handle: h }; }
    var name: u8[>..] = [];
    if mode == OpenMode.Memory {
        name.append(":memory:");
    } else {
        if path.len == 0 || has_zero(path) { return failure(21, "invalid database path"); }
        if path == ":memory:" || starts_with(path, "file:") { name.append("./"); }
        name.append(path);
    }
    name.push(0);
    var h: u64 = 0;
    let flags: i32 = if mode == OpenMode.ReadOnly { 1 } else if mode == OpenMode.ReadWriteExisting { 2 } else { 6 };
    let opened = sqlite3_open_v2(name[0], h, flags, 0);
    if h == 0 { return failure(if opened == 0 { 7 } else { opened }, "SQLite could not allocate a connection"); }
    var result = Status {};
    var closed: i32 = 0;
    {
        let connection_owner = adopt_connection(h);
        defer closed = close_connection(connection_owner);
        let db = Database { owner: connection_owner };
        if opened != 0 { result = checked(db, opened); }
        else { result = steps() { F(db) }; }
    }
    if closed != 0 {
        if result.code == 0 { return failure(closed, "closing SQLite connection"); }
        result.message.append(str("; SQLite close failed (", closed, ")"));
    }
    return result;
}

fn with_statement<F>(db: Database, sql: const u8[:]) -> Status {
    trusted fn adopt_statement(h: u64) -> linear StatementOwner { return StatementOwner { handle: h }; }
    if sql.len == 0 || sql.len > 2147483647 || has_zero(sql) { return failure(21, "invalid SQL"); }
    var h: u64 = 0;
    let prepared = sqlite3_prepare_v2(db.owner.handle, sql[0], sql.len as i32, h, 0);
    if prepared != 0 { return checked(db, prepared); }
    if h == 0 { return failure(21, "expected an SQL statement"); }
    var finalized: i32 = 0;
    var result = Status {};
    {
        let statement_owner = adopt_statement(h);
        defer finalized = finalize_statement(statement_owner);
        let statement = Statement { owner: statement_owner, db: db };
        result = steps() { F(statement) };
    }
    if finalized != 0 {
        // Finalize can repeat the last step error. Keep distinct callback
        // failures first, even when they use the same numeric code.
        let last = checked(db, finalized);
        if result.code == 0 { return last; }
        if result.code != last.code || result.message != last.message {
            result.message.append(str("; finalize (", last.code, "): ", last.message));
        }
    }
    return result;
}

// SQL text here belongs to the program. Bind application values separately.
fn exec(db: Database, sql: const u8[:]) -> Status {
    if has_zero(sql) { return failure(21, "invalid SQL"); }
    var text: u8[>..] = [];
    text.append(sql); text.push(0);
    return checked(db, sqlite3_exec(db.owner.handle, text[0], 0, 0, 0));
}
fn autocommit(db: Database) -> bool { return sqlite3_get_autocommit(db.owner.handle) != 0; }
fn rollback_open(db: Database) -> Status {
    if autocommit(db) { return Status {}; }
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

fn bind_i64(s: Statement, i: i32, value: i64) -> Status {
    return checked(s.db, sqlite3_bind_int64(s.owner.handle, i, value));
}
fn bind_text(s: Statement, i: i32, value: const u8[:]) -> Status {
    if value.len > 2147483647 { return failure(18, "text exceeds SQLite size limit"); }
    if value.len == 0 { return checked(s.db, sqlite3_bind_text(s.owner.handle, i, "\0"[0], 0, transient)); }
    return checked(s.db, sqlite3_bind_text(s.owner.handle, i, value[0], value.len as i32, transient));
}
fn bind_blob(s: Statement, i: i32, value: const u8[:]) -> Status {
    if value.len > 2147483647 { return failure(18, "blob exceeds SQLite size limit"); }
    if value.len == 0 { return checked(s.db, sqlite3_bind_zeroblob(s.owner.handle, i, 0)); }
    return checked(s.db, sqlite3_bind_blob(s.owner.handle, i, value[0], value.len as i32, transient));
}
fn bind_null(s: Statement, i: i32) -> Status { return checked(s.db, sqlite3_bind_null(s.owner.handle, i)); }
fn step(s: Statement) -> i32 { return sqlite3_step(s.owner.handle); }
fn step_done(s: Statement) -> Status {
    let rc = step(s);
    if rc == done { return Status {}; }
    return checked(s.db, rc);
}
// Use for a single-row write that must not be silently ignored by a trigger.
fn step_one_change(s: Statement) -> Status {
    let result = step_done(s);
    if result.code != 0 { return result; }
    if sqlite3_changes(s.db.owner.handle) != 1 { return failure(1, "expected one changed row"); }
    return Status {};
}
fn reset(s: Statement) -> Status {
    let code = sqlite3_reset(s.owner.handle);
    if code != 0 { return checked(s.db, code); }
    return checked(s.db, sqlite3_clear_bindings(s.owner.handle));
}
fn column_kind(s: Statement, i: i32) -> i32 {
    // sqlite3_column_* requires both an active row and a valid column.
    // Ask SQLite itself so reset/rebind through any alias invalidates the row.
    if i < 0 { return -1; }
    let count = sqlite3_data_count(s.owner.handle);
    if count == 0 { return 0; }
    if i >= count { return -1; }
    return sqlite3_column_type(s.owner.handle, i);
}
fn column_error(kind: i32, reason: const u8[:]) -> Status {
    if kind == 0 { return failure(25, "no current row"); }
    if kind < 0 { return failure(25, "column index out of range"); }
    return failure(20, reason);
}
fn column_i64(s: Statement, i: i32, output: i64&, is_null: bool&) -> Status {
    let kind = column_kind(s, i);
    if kind == 5 { is_null = true; return Status {}; }
    if kind != 1 { return column_error(kind, "expected an INTEGER or NULL"); }
    output = sqlite3_column_int64(s.owner.handle, i);
    is_null = false;
    return Status {};
}
// Append exactly the UTF-8 bytes reported by SQLite, including embedded zeros.
fn column_text(s: Statement, i: i32, output: u8[>..]&, is_null: bool&, max: i64) -> Status {
    let kind = column_kind(s, i);
    if kind == 5 { is_null = true; return Status {}; }
    if kind != 3 { return column_error(kind, "expected TEXT or NULL"); }
    let ptr = sqlite3_column_text(s.owner.handle, i);
    if ptr == 0 { return checked(s.db, 7); }
    let n = sqlite3_column_bytes(s.owner.handle, i);
    if n > max { return failure(18, "text exceeds the requested limit"); }
    if n > 0 && !ffi::bytes(ptr, n, output) { return failure(7, "cannot copy SQLite text"); }
    is_null = false;
    return Status {};
}
fn column_blob(s: Statement, i: i32, output: u8[>..]&, is_null: bool&, max: i64) -> Status {
    let kind = column_kind(s, i);
    if kind == 5 { is_null = true; return Status {}; }
    if kind != 4 { return column_error(kind, "expected a BLOB or NULL"); }
    let ptr = sqlite3_column_blob(s.owner.handle, i);
    // A zero-length BLOB can also return a null pointer. Inspect the error
    // before another SQLite call can replace it.
    if ptr == 0 && sqlite3_errcode(s.db.owner.handle) == 7 { return checked(s.db, 7); }
    let n = sqlite3_column_bytes(s.owner.handle, i);
    if n > max { return failure(18, "blob exceeds the requested limit"); }
    if n > 0 && !ffi::bytes(ptr, n, output) { return failure(7, "cannot copy SQLite blob"); }
    is_null = false;
    return Status {};
}

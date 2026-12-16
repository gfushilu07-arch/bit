# SQLite for Sunbit

Requires a 64-bit target and system SQLite 3. Run from the library root with Sunbit 0.1 and a C compiler.

```sh
bit test --locked --offline --jit
bit test --locked --offline --native
bit doc with_memory
```

Use `sqlite::bind_i64(statement, index, value)` for exact signed 64-bit integers. Parameter indices start at 1. Check the returned Status before stepping the statement.

Create a project with `bit init notes`. Replace `notes/main.goose` with this example before adding the package.

```sunbit
import sqlite;
fn main() {
    let result = sqlite::with_memory() {
        sqlite::exec(it, "CREATE TABLE notes(body TEXT)")
    };
    assert(result.code == 0);
    print("ok");
}
```

Use the URL and full commit ID of the Git repository containing this library at its root.

```sh
cd notes
bit add sqlite --git "$SQLITE_URL" --rev "$SQLITE_COMMIT"
bit doc --package sqlite with_memory
bit run --locked --offline
```

Each call starts with an empty database. For persistent data use `with_database(path, writable)`, which treats the path literally. Copy bytes out with `column_blob` before stepping again. Keep the connection and statement inside their callbacks. See [the transaction test](tests/transaction_test.goose) for bound parameters, commit, rollback and reading binary data.

Commit both `bit.project` and `bit.lock` in the application. From a cold cache run `bit fetch --locked` with access to the Git repository, then `bit build --locked --offline -o notes` using the same cache. The native sidecar `sqlite.build` requires a full Git checkout. `bit vendor` cannot include it or the system library. On the target, provide `libsqlite3.so.0` on Linux, `/usr/lib/libsqlite3.dylib` on macOS or `winsqlite3.dll` on Windows. Run the program there to verify loading.

### Reading typed columns

After `step(s) == sqlite::row`, use a zero-based index. `column_i64(s, i, number, is_null)` reads an INTEGER without conversion through a floating-point number. `column_text(s, i, bytes, is_null, max)` appends the bytes returned by SQLite for TEXT, including embedded zero bytes. The limit applies to the new value in bytes. It does not bound SQLite's internal allocations. Validate the bytes separately if the producer might store malformed UTF-8. The caller keeps the copied values after reset, finalize and close.

SQL NULL sets `is_null` to true and leaves the value alone. An empty string sets it to false and appends nothing. A mismatched storage class returns 20 and an oversized value returns 18. A missing current row and an invalid index both return 25 with distinct messages. On error both outputs keep their previous values. See [the column tests](tests/columns_test.goose).

For single-row INSERT, UPDATE or DELETE operations that must affect one row directly, use `step_one_change(s)`. It checks `sqlite3_changes` immediately after completion. Use `step_done(s)` when zero or multiple changes are expected.

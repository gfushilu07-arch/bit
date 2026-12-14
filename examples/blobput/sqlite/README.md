# SQLite for Sunbit

Requires a 64-bit target and system SQLite 3. Run from the library root with Sunbit 0.1 and a C compiler.

```sh
bit test --locked --offline --jit
bit test --locked --offline --native
bit doc with_memory
```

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

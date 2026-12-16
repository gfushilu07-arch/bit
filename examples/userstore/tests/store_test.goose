import sqlite;
import os;
import userapi;
import userstore;

fn main() {
    let status = sqlite::with_memory() {
        let db = it;
        sqlite::require_ok(sqlite::exec(db, userstore::schema));
        var p = userapi::Profile { id: 7 };
        p.name.append("O'Brien 的记录");
        var cmd = userapi::Command { action: userapi::Action.Create, profile: p };
        var out = userapi::Reply { result: userapi::Result.Failure };
        var called = false;
        assert(!userstore::execute_until(db, cmd, clock_ns() + 5000000000, out) {
            called = !sqlite::autocommit(db);
            true
        });
        assert(called && out.result == userapi::Result.Unknown && sqlite::autocommit(db));
        called = false;
        assert(userstore::execute_until(db, cmd, clock_ns(), out) { called = true; true });
        assert(!called);
        assert(out.result == userapi::Result.Unknown);
        sqlite::require_ok(userstore::apply(db, cmd, out));
        assert(out.result == userapi::Result.Created && out.profile.version == 1 && out.profile.name == p.name);
        sqlite::require_ok(userstore::apply(db, cmd, out));
        assert(out.result == userapi::Result.Duplicate);
        cmd.action = userapi::Action.Update;
        cmd.profile.version = 1;
        cmd.profile.name.push('!');
        sqlite::require_ok(userstore::apply(db, cmd, out));
        assert(out.result == userapi::Result.Ok && out.profile.version == 2);
        sqlite::require_ok(userstore::apply(db, cmd, out));
        assert(out.result == userapi::Result.Conflict);
        cmd.profile.version = 2;
        sqlite::require_ok(sqlite::exec(db, "CREATE TRIGGER skip BEFORE UPDATE ON users BEGIN SELECT RAISE(IGNORE); END"));
        let error = userstore::apply(db, cmd, out);
        assert(error.code != 0 && out.result == userapi::Result.Failure && out.profile.id == 0);
        cmd.action = userapi::Action.Delete;
        sqlite::require_ok(userstore::apply(db, cmd, out));
        assert(out.result == userapi::Result.Deleted);
        sqlite::require_ok(userstore::apply(db, cmd, out));
        assert(out.result == userapi::Result.NotFound);
        sqlite::with_statement(db, "SELECT ?1") {
            let s = it;
            var value = 0;
            var missing = false;
            assert(sqlite::bind_i64(s, 2, 1).code == 25);
            sqlite::require_ok(sqlite::bind_i64(s, 1, -9007199254740993));
            assert(sqlite::step(s) == sqlite::row);
            sqlite::require_ok(sqlite::column_i64(s, 0, value, missing));
            assert(!missing && value == -9007199254740993);
            sqlite::Status {}
        }
    };
    if status.code != 0 { print(status.code, " ", status.message); abort("storage failed"); }
}

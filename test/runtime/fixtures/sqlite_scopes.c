/* SQLite ABI double. Handles are integers, never addresses. Row storage stays
   allocated and is overwritten on rebind. A repeated release or an invalid
   column call fails the probe without touching external resources. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API
#endif

API int32_t sunbit_scope_probe(void) { return 1; }

static int connected, prepared, in_transaction, on_row;
static char bytes[4];
static void check(int ok) { if (!ok) abort(); }
static void database(uint64_t h) { check(connected && h == 41); }
static void statement(uint64_t h) { check(connected && prepared && h == 42); }

API int32_t sqlite3_open_v2(const char *path, uint64_t *out, int32_t flags, uint64_t vfs) {
    check(!connected && !prepared && !in_transaction && flags == 6 && !vfs);
    putchar('O');
    if (!strcmp(path, "oom")) { *out = 0; puts(""); return 7; }
    *out = 41;
    connected = 1;
    return !strcmp(path, "denied") ? 14 : 0;
}
API uint64_t sqlite3_errmsg(uint64_t h) { database(h); return (uintptr_t)"fixture error"; }
API int32_t sqlite3_errcode(uint64_t h) { database(h); return 0; }
API int32_t sqlite3_close(uint64_t h) {
    database(h);
    check(!prepared && !in_transaction);
    connected = 0;
    puts("C");
    fflush(stdout);
    return 0;
}
API int32_t sqlite3_close_v2(uint64_t h) { database(h); abort(); }

API int32_t sqlite3_prepare_v2(uint64_t db, const char *sql, int32_t n, uint64_t *out, uint64_t tail) {
    database(db);
    check(!prepared && n > 0 && !tail);
    putchar('P');
    if (*sql == '!') { *out = 0; return 1; }
    if (*sql == ' ') { *out = 0; return 0; }
    *out = 42;
    prepared = 1;
    memcpy(bytes, "old", 4);
    return 0;
}
API int32_t sqlite3_finalize(uint64_t h) {
    statement(h);
    putchar('F');
    prepared = on_row = 0;
    memcpy(bytes, "end", 4);
    return 0;
}
API int32_t sqlite3_get_autocommit(uint64_t db) { database(db); return !in_transaction; }
API int32_t sqlite3_exec(uint64_t db, const char *sql, uint64_t cb, uint64_t arg, uint64_t err) {
    database(db);
    check(!cb && !arg && !err && !prepared);
    if (!strcmp(sql, "BEGIN IMMEDIATE")) {
        check(!in_transaction);
        in_transaction = 1;
        putchar('T');
    } else {
        check(in_transaction && !strcmp(sql, "ROLLBACK"));
        in_transaction = 0;
        putchar('R');
    }
    return 0;
}

API int32_t sqlite3_step(uint64_t h) {
    statement(h);
    on_row = !on_row;
    return on_row ? 100 : 101;
}
API int32_t sqlite3_reset(uint64_t h) { statement(h); on_row = 0; return 0; }
API int32_t sqlite3_clear_bindings(uint64_t h) { statement(h); return 0; }
API int32_t sqlite3_bind_null(uint64_t h, int32_t i) {
    statement(h);
    check(i == 1 && !on_row);
    memcpy(bytes, "new", 4);
    putchar('B');
    return 0;
}
API int32_t sqlite3_data_count(uint64_t h) { statement(h); putchar('D'); return on_row; }
API int32_t sqlite3_column_type(uint64_t h, int32_t i) {
    statement(h);
    check(on_row && i == 0);
    putchar('V');
    return 4;
}
API uint64_t sqlite3_column_blob(uint64_t h, int32_t i) {
    statement(h);
    check(on_row && i == 0);
    return (uintptr_t)bytes;
}
API int32_t sqlite3_column_bytes(uint64_t h, int32_t i) {
    statement(h);
    check(on_row && i == 0);
    return 3;
}

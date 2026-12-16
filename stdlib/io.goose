// Positioned I/O on owned files. A direct await borrows its handle.
namespace io;
import file;
import task;

enum ReadResult { Data { len: i64, bytes: u8[4096] }, Eof, ReadError { code: i64 } }

extern fn file_errno(code: i64) -> i64 = "gs_uv_file_errno";

// Use the code from an async file error. Write progress is carried separately.
fn error_kind(code: i64) -> file::ErrorKind { return file::error_kind(file_errno(code)); }

// Opt into process stop events for this real-clock executor. Negative values are errors.
// The positive mask names the installed interrupt and platform stop sources.
const STOP_INTERRUPT: i64 = 1;  // SIGINT or Ctrl+C
const STOP_TERMINATE: i64 = 2;  // SIGTERM or Ctrl+Break
// A stop stays ready until the executor leaves. At most one pending wait is supported.
extern fn stop_backend() -> u64 = "gs_uv_stop_token";
extern fn arm_stop(driver: u64) -> i64 = "gs_io_stop_enable";
extern fn submit_stop(driver: u64) = "gs_io_stop_begin";
extern fn finish_wait() -> i64 = "gs_io_wait_result";
fn enable_stop() -> i64 { return arm_stop(stop_backend()); }
async fn wait_stop() -> i64 {
    submit_stop(stop_backend());
    await task::io_wait();
    return finish_wait();
}

extern fn thread_backend() -> u64 = "gs_uv_thread_token";
extern fn submit_thread(driver: u64, id: i64) -> bool = "gs_io_thread_begin";

// Suspend until a worker returns (true) or aborts under containment (false).
// Cancellation drops only this observation. It never stops the worker or
// takes its abort message. Invalid IDs and virtual clocks fail with CLOSED.
async fn wait_thread(id: i64) -> bool {
    if submit_thread(thread_backend(), id) {
        await task::checkpoint();
    } else {
        await task::io_wait();
        finish_wait();
    }
    return thread_wait(id);
}

// Publish after a successful qput. Only a live worker can advance its own
// cursor. This never wakes a caller waiting exclusively for thread exit.
extern fn publish_progress() -> bool = "gs_io_notify_progress";
fn notify_progress() -> bool { return publish_progress(); }
extern fn submit_progress(driver: u64, id: i64, seen: i64) -> bool = "gs_io_progress_begin";
extern fn progress_value(id: i64) -> i64 = "gs_io_progress_value";

// Start with seen = 0. The next positive cursor may cover several messages.
// Zero signals exit. In either case drain the queue after reading the cursor.
async fn wait_progress(id: i64, seen: i64 = 0) -> i64 {
    if submit_progress(thread_backend(), id, seen) {
        await task::checkpoint();
    } else {
        await task::io_wait();
        finish_wait();
    }
    return progress_value(id);
}

extern fn backend() -> u64 = "gs_uv_backend_token";
extern fn submit(driver: u64, token: u64, offset: i64, max: i64) = "gs_io_read_begin";
extern fn collect(bytes: u8[4096]&) -> i64 = "gs_io_read_take";

async fn reading(token: u64, offset: i64, max: i64) -> ReadResult {
    submit(backend(), token, offset, max);
    await task::io_wait();
    var bytes: u8[4096] = [0; 4096];
    let n = collect(bytes);
    if n < 0 { return ReadResult.ReadError { code: n }; }
    if n == 0 { return ReadResult.Eof; }
    return ReadResult.Data { len: n, bytes: bytes };
}
fn read_at(reader: const file::Reader&, offset: i64, max: i64 = 4096) {
    return reading(reader.token, offset, max);
}

// A cold open snapshots the path before the calling expression ends.
struct Path { size: i64, bytes: u8[4096] = [0; 4096] }
extern fn submit_open(driver: u64, bytes: const u8[:], size: i64) = "gs_io_open_begin";
extern fn open_error() -> i64 = "gs_io_open_error";

async fn opening(path: Path) -> i64 {
    submit_open(backend(), path.bytes, path.size);
    await task::io_wait();
    return open_error();
}

fn snapshot_path(path: const u8[:]) -> Path {
    var saved = Path { size: path.len };
    if path.len < 4096 { for i in path.len { saved.bytes[i] = path[i]; } }
    return saved;
}

fn open_reader(path: const u8[:]) { return opening(snapshot_path(path)); }

extern fn submit_create(driver: u64, bytes: const u8[:], size: i64) = "gs_io_create_begin";
async fn creating(path: Path) -> i64 {
    submit_create(backend(), path.bytes, path.size);
    await task::io_wait();
    return open_error();
}
fn create_new(path: const u8[:]) { return creating(snapshot_path(path)); }

enum Progress { Known { count: i64 }, Unknown }
enum WriteResult { Written { count: i64 }, WriteError { code: i64, progress: Progress } }
struct Payload { size: i64, bytes: u8[4096] = [0; 4096] }
extern fn submit_write(driver: u64, token: u64, offset: i64, bytes: const u8[:], size: i64) = "gs_io_write_begin";
extern fn finish_write(unknown: u8&) -> i64 = "gs_io_write_take";
extern fn write_delivered() = "gs_io_write_delivered";

async fn writing(token: u64, offset: i64, payload: Payload) -> WriteResult {
    submit_write(backend(), token, offset, payload.bytes, payload.size);
    await task::io_wait();
    var unknown: u8 = 0;
    let n = finish_write(unknown);
    if n > 0 { return WriteResult.Written { count: n }; }
    if unknown != 0 { return WriteResult.WriteError { code: n, progress: Progress.Unknown }; }
    return WriteResult.WriteError { code: n, progress: Progress.Known { count: 0 } };
}
fn write_at(writer: const file::Writer&, offset: i64, bytes: const u8[:]) {
    var payload = Payload { size: bytes.len };
    if bytes.len <= 4096 { for i in bytes.len { payload.bytes[i] = bytes[i]; } }
    return writing(writer.token, offset, payload);
}

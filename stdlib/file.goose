// File resources. The compiler recognizes these declarations by their standard
// library identity. The native token only crosses the module's private bridge.
namespace file;

struct Reader { token: u64 }
struct Writer { token: u64 }
enum CreateResult { Created { value: linear Writer }, CreateError { code: i64 } }
enum OpenResult { Opened { value: linear Reader }, OpenError { code: i64 } }
enum ReadResult { Data { len: i64 }, Eof, ZeroLimit, InvalidLimit, ReadError { code: i64 } }

enum ErrorKind { Other, NotFound, AlreadyExists, PermissionDenied }

enum Identity { Missing, Regular { volume: u64, index: u64 }, Other, Error }
extern fn native_identity(path: const u8[:], volume: u64&, index: u64&) -> i64 = "gs_file_identity";

// Inspect the final entry without following a link. Compare two Regular
// snapshots for aliases only while the files remain in place.
fn identity(path: const u8[:]) -> Identity {
    var volume: u64 = 0;
    var index:  u64 = 0;
    let kind = native_identity(path, volume, index);
    if kind == 0 { return Identity.Missing; }
    if kind == 1 { return Identity.Regular { volume: volume, index: index }; }
    if kind == 2 { return Identity.Other; }
    return Identity.Error;
}

extern fn errno_kind(code: i64) -> i64 = "gs_file_errno_kind";

// Classify a synchronous open, checked read or close error. read_into's -1 carries no errno.
fn error_kind(code: i64) -> ErrorKind {
    let kind = errno_kind(code);
    if kind == 1 { return ErrorKind.NotFound; }
    if kind == 2 { return ErrorKind.AlreadyExists; }
    if kind == 3 { return ErrorKind.PermissionDenied; }
    return ErrorKind.Other;
}

extern fn native_open(path: const u8[:], error: i64&) -> u64 = "gs_file_reader_open";
extern fn native_read(token: u64, max: i64, out: u8[>..]&) -> i64 = "gs_file_reader_read";
extern fn native_read_checked(token: u64, max: i64, out: u8[>..]&, error: i64&) -> i64 = "gs_file_reader_read_checked";
extern fn native_close(token: u64) -> i64 = "gs_file_reader_close";

// Opens a binary file for reading. Match the result to receive the reader or the host error code.
fn open_reader(path: const u8[:]) -> OpenResult {
    var error: i64 = 0;
    let token = native_open(path, error);
    if token == 0 { return OpenResult.OpenError { code: error }; }
    return OpenResult.Opened { value: Reader { token: token } };
}

// Generated after an async open has crossed its caller's cancellation checkpoint.
extern fn take_opened() -> u64 = "gs_io_open_take";
fn finish_open(error: i64) -> OpenResult {
    let token = take_opened();
    if token == 0 { return OpenResult.OpenError { code: error }; }
    return OpenResult.Opened { value: Reader { token: token } };
}

// Returns the appended count, zero at EOF or for max == 0, or -1 on failure.
fn read_into(reader: const Reader&, out: u8[>..]&, max: i64 = 65536) -> i64 {
    return native_read(reader.token, max, out);
}

// Only Data changes out. ReadError carries the host errno (zero if unavailable).
// A later read starts at the stream's current position, which may have advanced.
fn read_into_checked(reader: const Reader&, out: u8[>..]&, max: i64 = 65536) -> ReadResult {
    if max < 0 { return ReadResult.InvalidLimit; }
    if max == 0 { return ReadResult.ZeroLimit; }
    var error: i64 = 0;
    let n = native_read_checked(reader.token, max, out, error);
    if n < 0 { return ReadResult.ReadError { code: error }; }
    if n == 0 { return ReadResult.Eof; }
    return ReadResult.Data { len: n };
}

// Consumes the reader even if closing fails. Returns zero on success or a host error code.
fn close(reader: linear Reader) -> i64 { return native_close(reader.token); }

fn finish_create(error: i64) -> CreateResult {
    let token = take_opened();
    if token == 0 { return CreateResult.CreateError { code: error }; }
    return CreateResult.Created { value: Writer { token: token } };
}

fn close(writer: linear Writer) -> i64 { return native_close(writer.token); }

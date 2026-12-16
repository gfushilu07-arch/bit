import file;

// error: the native file resource bridge is private
extern fn raw_kind(code: i64) -> i64 = "gs_file_errno_kind";

// error: the native file resource bridge is private
extern fn checked(token: u64, max: i64, out: u8[>..]&, error: i64&) -> i64 = "gs_file_reader_read_checked";

// error: the native file resource bridge is private
extern fn raw_identity(path: const u8[:], device: u64&, index: u64&) -> i64 = "gs_file_identity";

fn main() { print(raw_kind(0)); }

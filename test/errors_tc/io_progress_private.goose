import io;

// error: the asynchronous I/O driver is private
extern fn raw(token: u64, id: i64, seen: i64) -> bool = "gs_io_progress_begin";

// error: the asynchronous I/O driver is private
fn start() { io::submit_progress(0, 0, 0); }

// error: the asynchronous I/O driver is private
fn read() { io::progress_value(1); }

fn main() { raw(0, 0, 0); start(); read(); }

import io;

// error: the asynchronous I/O driver is private
extern fn driver() -> u64 = "gs_uv_thread_token";

// error: the asynchronous I/O driver is private
extern fn raw(driver: u64, id: i64) -> bool = "gs_io_thread_begin";

// error: the asynchronous I/O driver is private
fn internal() { io::submit_thread(0, 1); }

fn main() { raw(driver(), 1); internal(); }

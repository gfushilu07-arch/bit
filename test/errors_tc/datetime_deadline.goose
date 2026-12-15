import datetime;
import task;
import time;

// error: the deadline after until must have type task::Instant
async fn wall_deadline() {
    async scope g until datetime::now() { await time::sleep_ms(1); }
}

// error: no matching overload for call to datetime::format_rfc3339
fn log_deadline() {
    let text, ok = datetime::format_rfc3339(time::after_ms(10));
}

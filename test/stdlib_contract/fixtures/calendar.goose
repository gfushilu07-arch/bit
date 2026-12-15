// A service stamps requests with wall time. The response budget is monotonic.
import datetime;
import task;
import time;

async fn request(delay: i64) -> bool {
    let arrived = datetime::now();
    let logged, ok = datetime::format_rfc3339(arrived);
    let deadline = time::after_ms(3);
    async scope g until deadline {
        await time::sleep_ms(delay);
        assert(time::now_ns() == delay * 1000000);
        let parsed, valid = datetime::parse_rfc3339(logged);
        return ok && valid && parsed == arrived && arrived.seconds > 0;
    }
    return false;
}

fn main() {
    let t, ok = datetime::parse_rfc3339("1970-01-01T07:59:59.999999999+08:00");
    let ns, fits = datetime::to_unix_ns(t);
    assert(ok && fits && ns == -1);
    match task::run_virtual(request(1)) {
        Completed r => { assert(r.value); },
        _ => { abort("unexpected timeout"); },
    }
    match task::run_virtual(request(4)) {
        Cancelled => {},
        _ => { abort("missed deadline"); },
    }
    print("calendar ok");
}

import net;
import task;
import time;

extern fn release_late() = "sunbit_test_release_lookup";

async fn lookup(name: u8[..16]) -> i64 {
    match await net::connect(name, 80) {
        Opened s => { net::close(take s); return 0; },
        OpenError e => { return e; },
    }
}

async fn expires() -> i64 {
    async scope g until time::after_ms(50) {
        return await lookup("late.test");
    }
    return 1;
}

fn main() {
    match task::run(expires()) {
        Cancelled => { print("deadline"); },
        _ => { abort("expected a cancelled lookup"); },
    }
    match task::run(lookup("missing.test")) {
        Completed r => { assert(r.value < 0); },
        _ => { abort("next request did not complete"); },
    }
    match task::run(lookup("x\0y")) {
        Completed r => { assert(r.value < 0); },
        _ => { abort("invalid input did not return an open error"); },
    }
    release_late();
    print("late result released");
}

// C keeps the callback and its context. Only tickets and copies cross threads.
extern "./callback" {
    fn cb_open(fail: i32) -> u64;
    fn cb_emit(ticket: u64, byte: u8, pause: i32) -> i32;
    fn cb_read(ticket: u64, epoch: u64, out: u8&) -> i32;
    fn cb_wait(ticket: u64) -> i32;
    fn cb_cancel(ticket: u64) -> i32;
    fn cb_drain(ticket: u64) -> i32;
    fn cb_release(ticket: u64) -> i32;
    fn cb_acquired() -> i32;
    fn cb_released() -> i32;
    fn cb_calls() -> i32;
    fn cb_reentries() -> i32;
}

thread_fn deliver(ticket: u64, byte: u8, pause: i32, expected: i32) {
    assert(cb_emit(ticket, byte, pause) == expected);
}

fn cycle(old: u64) -> u64 {
    let before = cb_released();
    assert(cb_open(1) == 0 && cb_released() == before + 1);
    let ticket = cb_open(0);
    assert(ticket != 0 && ticket != old);
    assert(cb_emit(ticket, 10, 0) == -3);
    assert(cb_release(ticket) == -2 && cb_drain(ticket) == -1);
    var first:     u8 = 0;
    var second:    u8 = 0;
    var untouched: u8 = 99;
    assert(thread_wait(thread_spawn(deliver, old, 13, 0, -1)));
    assert(thread_wait(thread_spawn(deliver, ticket, 41, 0, 1)));
    assert(cb_read(old, 1, untouched) == -1 && untouched == 99);
    assert(cb_cancel(old) == -1 && cb_release(old) == -1);
    assert(cb_read(ticket, 1, first) == 1 && first == 41);
    assert(thread_wait(thread_spawn(deliver, ticket, 42, 0, 1)));
    assert(cb_read(ticket, 1, untouched) == -1 && untouched == 99);
    assert(cb_read(ticket, 2, second) == 1 && second == 42);

    // Hold the third callback inside C until the owner has revoked the ticket.
    let worker = thread_spawn(deliver, ticket, 43, 1, 0);
    assert(cb_wait(ticket) == 1);
    assert(cb_cancel(ticket) == 1);
    assert(cb_cancel(ticket) == -1 && cb_open(0) == 0);
    assert(cb_read(ticket, 2, untouched) == -1);
    assert(cb_release(ticket) == -2 && cb_released() == before + 1);
    assert(thread_wait(thread_spawn(deliver, ticket, 44, 0, -1)));
    assert(cb_drain(ticket) == 1);
    assert(thread_wait(worker));
    assert(cb_release(ticket) == 1 && cb_release(ticket) == -1);
    assert(cb_read(ticket, 2, untouched) == -1 && untouched == 99);
    assert(thread_wait(thread_spawn(deliver, ticket, 45, 0, -1)));
    assert(first == 41 && second == 42);
    print(first, " ", second, " ", cb_acquired(), " ", cb_released(), " ", cb_calls(), " ", cb_reentries());
    return ticket;
}

fn main() {
    let old = cycle(0);
    cycle(old);
}

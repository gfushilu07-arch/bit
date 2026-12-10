import ffi;

extern fn open_message() -> u64 = "lifetime_open";
extern fn address(epoch: u64) -> u64 = "lifetime_address";
extern fn advance() -> u64 = "lifetime_advance";
extern fn close_message() = "lifetime_close";
extern fn acquired() -> i64 = "lifetime_acquired";
extern fn released() -> i64 = "lifetime_released";
extern fn refused() -> i64 = "lifetime_refused";

fn main() {
    let first = open_message();
    assert(first != 0);
    let saved = ffi::cstr(address(first));
    let second = advance();
    var stale: u8[>..] = [];
    assert(!ffi::cstr(address(first), stale) && stale.len == 0);
    let current = ffi::cstr(address(second));
    close_message();
    assert(address(second) == 0);
    print(saved, " ", current, " ", acquired(), " ", released(), " ", refused());
}

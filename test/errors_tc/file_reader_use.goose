import file;

// error: use take r to transfer ownership
fn copy(r: linear file::Reader) {
    let alias = r;
    file::close(take alias);
    file::close(take r);
}

// error: an owned result must be consumed
fn discard() { file::open_reader("unused"); }

// error: cannot move a reader while the same call borrows it
fn overlap(r: linear file::Reader) {
    var bytes: u8[>..] = [];
    file::read_into(r, bytes, { file::close(take r); 1 });
}

// error: cannot move a reader while the same call borrows it
fn checked_overlap(r: linear file::Reader) {
    var bytes: u8[>..] = [];
    file::read_into_checked(r, bytes, { file::close(take r); 1 });
}

fn finish(r: linear file::Reader, n: i64) { file::close(take r); }
fn escape() -> i64 { return 2 from parent; }
// error: evaluate this possibly nonlocal call before transferring the resource
fn parent(r: linear file::Reader) -> i64 {
    finish(take r, escape());
    return 0;
}

// error: ordinary references cannot borrow this handle
fn ordinary_borrow(r: const file::Reader&) {}

// error: the representation of an owned file reader is private
fn raw(r: linear file::Reader) { print(r.token); file::close(take r); }

// error: the native file resource bridge is private
fn bridge() { file::native_close(0); }

fn duplicate<T>(value: T) -> T { return value; }
// error: resource value leaves its scope without being consumed or closed
fn generic(r: linear file::Reader) { file::close(duplicate(take r)); }

// error: cannot overwrite a live resource
fn overwrite(a: linear file::Reader, b: linear file::Reader) {
    var slot = take a;
    slot = take b;
    file::close(take slot);
}

type OwnedReader = linear file::Reader;
// error: file resources can only be constructed by file::open_reader
trusted fn forge() -> OwnedReader { return OwnedReader { token: 1 }; }

fn main() {}

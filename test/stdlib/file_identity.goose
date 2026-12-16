// runtime-debug: metadata only. Never read, write or unlink the inspected source.
import file;

fn main() {
    assert(file::identity("") == file::Identity.Error);
    assert(file::identity("bad\0path") == file::Identity.Error);
    assert(file::identity(".") == file::Identity.Other);
    assert(file::identity("sunbit-no-such-identity-32e5") == file::Identity.Missing);
    print("identity ok");
}

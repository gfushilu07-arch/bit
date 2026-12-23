import levels;

fn main() {
    assert(levels::starts_with("ERROR disk", "ERROR "));
    assert(!levels::starts_with("ERR", "ERROR "));
    assert(!levels::starts_with("INFO ERROR", "ERROR "));
}

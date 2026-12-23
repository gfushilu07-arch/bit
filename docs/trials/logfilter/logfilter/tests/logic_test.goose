import logic;

fn main() {
    assert(logic::keep("ERROR disk"));
    assert(!logic::keep("ERRORISH retry"));
    assert(!logic::keep("INFO ERROR"));
}

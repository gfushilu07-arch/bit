import std;

fn main() {
    let line = "  host = bit.mbu.ltd  ";
    let parts = split(line, '=');
    print(trim(parts[1]));
}

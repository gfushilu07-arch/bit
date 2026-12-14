// error: returning a reference rooted in local, which dies with this function
import path;

fn escape() -> const u8[:] {
    var local: u8[3] = ['a', '/', 'b'];
    let name, ok = path::file_name(local);
    return name;
}

fn main() { print(escape()); }

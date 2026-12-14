import getjson;

fn main() {
    let code = getjson::command();
    if code != 0 { exit(code); }
}

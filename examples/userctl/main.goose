import os;
import userctl;

fn main() {
    let argv = args();
    let code = userctl::command(argv);
    if code != 0 { exit(code); }
}

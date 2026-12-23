import logic;
import os;

fn main() {
    var line: u8[>..] = [];
    loop {
        let status = read_line_status(line);
        if status < 0 { write_stderr("cannot read stdin\n"); exit(1); }
        if status == 0 { break; }
        if logic::keep(line) { write_stdout(line); write_stdout("\n"); }
        line.clear();
    }
    if !flush_stdout_checked() { exit(1); }
}

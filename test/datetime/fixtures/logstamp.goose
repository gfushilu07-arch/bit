// Normalize the leading timestamp of each log entry without touching its message.
import datetime;
import os;
import std;

fn main() {
    loop {
        var line: u8[>..] = [];
        let status = read_line_status(line, 256);
        if status == 0 { break; }
        if status < 0 { exit(1); }
        let field, message, found = split_once(line, ' ');
        let t, ok = datetime::parse_rfc3339(field);
        if !found || !ok { exit(2); }
        let utc, valid = datetime::format_rfc3339(t);
        if !valid { exit(3); }
        print(utc, " ", t.seconds, " ", t.nanosecond, " ", message);
    }
}

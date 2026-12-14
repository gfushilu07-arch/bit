// Alternative logq entry used with the original query and file reader.
// Count level=warn records, allowing at most 65535 payload bytes per line.
import records;
import input;
import query;
import os;

fn main() {
    let argv = args();
    let path = argv[1];
    let single = argv[2] == "byte";
    var s = records::lines();
    var out: u8[65535] = [0; 65535];
    var number, matches = 0, 0;
    fn feed(chunk: const u8[:], eof: bool) -> bool {
        var pos = 0;
        loop {
            let n, event = records::next(s, chunk[pos..], out, eof);
            pos += n;
            match event {
                NeedMore => { return true; },
                End => { return true; },
                TooLong => {
                    write_stderr(str(path, ":", number + 1, ": record too long\n"));
                    return false;
                },
                Record r => {
                    number += 1;
                    let matched = query_line(out[..r.len], path, number, true, "warn", true);
                    if matched < 0 { return false; }
                    matches += matched;
                },
            }
        }
    }
    fn part(chunk: const u8[:]) -> bool {
        if !single { return feed(chunk, false); }
        for i in chunk.len {
            if !feed(chunk[i..i + 1], false) { return false; }
        }
        return true;
    }
    let ok = each_file_chunk(path) { part(it) };
    if !ok { exit(1); }
    if !feed("", true) { exit(1); }
    print(matches);
}

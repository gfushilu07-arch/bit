// runtime-debug: compare each chunk size with a whole-input reference search.
import records;
import std;

fn compare(data: const u8[:], delimiter: const u8[:], lines: bool) {
    let raw, valid = records::split(delimiter);
    assert(valid);
    let initial = if lines { records::lines() } else { raw };
    for limit in 0..9 {
        for step in 1..data.len + 2 {
            for last in 0..2 {
                var s = initial;
                var out: u8[8] = [0; 8];
                var start, pos = 0, 0;
                // Drain a block before reading the next one. A record ending
                // halfway through must not move the next read boundary.
                var end = min(data.len, step);
                loop {
                    let eof = pos == data.len || (last == 1 && end == data.len);
                    let n, event = records::next(s, data[pos..end], out[..limit], eof);
                    assert(n >= 0 && n <= end - pos);
                    pos += n;
                    let at = find(data[start..], delimiter);
                    let stop = if at < 0 { data.len } else { start + at };
                    let next_pos = if at < 0 { stop } else { stop + delimiter.len };
                    let cr = lines && at > 0 && data[stop - 1] == '\r';
                    let payload = data[start..stop - (if cr { 1 } else { 0 })];
                    match event {
                        NeedMore => {
                            assert(!eof && pos == end && (at < 0 || next_pos > pos));
                            let empty, pause = records::next(s, "", out[..limit]);
                            assert(empty == 0 && pause == records::Event.NeedMore);
                            end = min(data.len, end + step);
                            continue;
                        },
                        End => {
                            assert(eof && start == data.len && n == 0);
                            break;
                        },
                        TooLong => { assert(payload.len > limit); },
                        Record r => {
                            assert(payload.len <= limit && r.len == payload.len && out[..r.len] == payload);
                        },
                    }
                    assert(start < data.len && pos == next_pos && (at >= 0 || eof));
                    start = pos;
                }
            }
        }
    }
}

fn main() {
    compare("", "\n", true);
    compare("\r\n\nx\r\ry\r\n\0a\r\nb\r", "\n", true);
    compare("a\n0123456789abcd\r\n\0x\r\ny\nlonger than eight bytes\nok", "\n", true);
    compare("12345678\r\n123456789\r\nok\n", "\n", true);
    compare("a\r\n\rb\n", "\n", false);
    compare("a\0\0b\0c", "\0", false);
    compare("aaaaabaaabaabaabaaab", "aab", false);
    compare("ababababacaababacaababa", "ababaca", false);
    compare("................................................................................\r\nx", "\n", true);
    compare("abcdefgh0123456789abcdef0123456789abcdefx", "0123456789abcdef0123456789abcdef", false);
    // A saturated count must still resolve a split 32-byte delimiter, then
    // preserve the suffix of the same block and the second delimiter.
    compare("........................................0123456789abcdef0123456789abcdefx0123456789abcdef0123456789abcdef", "0123456789abcdef0123456789abcdef", false);
    let a, empty = records::split("");
    let b, wide = records::split("0123456789abcdef0123456789abcdef!");
    assert(!empty && !wide);

    var sep:   u8[2] = ['a', 'b'];
    var chunk: u8[2] = [0xff, 'a'];
    var s, ok = records::split(sep);
    assert(ok);
    sep[1] = '!';
    var out: u8[1] = [0];
    let n, first = records::next(s, chunk, out);
    assert(n == 2 && first == records::Event.NeedMore);
    chunk[0] = 0;
    let m, second = records::next(s, "b", out);
    match second {
        Record r => { assert(m == 1 && r.len == 1 && out[0] == 0xff); },
        _ => { abort("lost record"); },
    }
    print("records ok");
}

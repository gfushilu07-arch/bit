// Bounded byte records across arbitrary file or socket reads. No I/O or allocation.
namespace records;
import std;

// Owns the delimiter and the scan position. Keep the same output buffer between calls.
struct Scanner {
    sep:      u8[32] = [0; 32],
    fallback: u8[32] = [0; 32],
    width:    i64    = 1,
    matched:  i64    = 0,
    lines:    bool   = false,
    last_cr:  bool   = false,
    limit:    i64    = 0,
    used:     i64    = 0,
    excess:   i64    = 0,
}

// Accept LF and CRLF. A CR without a following LF belongs to the payload.
fn lines() -> Scanner {
    var s = Scanner { lines: true, .. };
    s.sep[0] = '\n';
    return s;
}

// Match a literal delimiter of 1 to 32 bytes, left to right without overlap.
// Returns false for an invalid delimiter. A literal LF leaves any CR intact.
fn split(delimiter: const u8[:]) -> Scanner, bool {
    var s = Scanner { .. };
    if delimiter.len == 0 || delimiter.len > s.sep.len { return s, false; }
    s.width = delimiter.len;
    s.sep[..s.width].move_from(delimiter);
    // Longest proper prefix that also ends here, for overlapping candidates.
    var k = 0;
    for i in 1..s.width {
        while k > 0 && s.sep[k] != s.sep[i] { k = s.fallback[k - 1]; }
        if s.sep[k] == s.sep[i] { k += 1; }
        s.fallback[i] = k as u8;
    }
    return s, true;
}

// Only Record exposes output. TooLong consumes one whole record through its boundary.
enum Event { NeedMore, Record { len: i64 }, TooLong, End }

// Share the standard library's block search across scanners. Tiny feeds
// bypass the runtime call. Only the line scanner folds CRLF.
let lf = byte_set("\n");

// Find the first boundary. Only the matched prefix length survives a chunk.
fn boundary(s: Scanner&, chunk: const u8[:]) -> i64 {
    if s.width == 1 {
        if chunk.len >= 16 && s.lines { return find_any(chunk, lf) + 1; }
        for byte, i in chunk {
            if byte == s.sep[0] { return i + 1; }
        }
    } else {
        var k = s.matched;
        for byte, i in chunk {
            while k > 0 && s.sep[k] != byte { k = s.fallback[k - 1]; }
            if s.sep[k] == byte { k += 1; }
            if k == s.width { s.matched = 0; return i + 1; }
        }
        s.matched = k;
    }
    return 0;
}

// Returns bytes consumed and one event. Pass the remaining suffix again after
// Record or TooLong. Set eof only on a clean end of input, never on an I/O error.
// out.len limits payload bytes, excluding the delimiter. Do not overlap chunk and out.
fn next(s: Scanner&, chunk: const u8[:], out: u8[:], eof: bool = false) -> i64, Event {
    if s.used == 0 && s.excess == 0 { s.limit = out.len; }
    else if out.len != s.limit { abort("record buffer size changed mid-record"); }
    // With single-byte reads, an ordinary payload byte needs neither
    // a delimiter search nor slice copies.
    if chunk.len == 1 && !eof && s.width == 1 && chunk[0] != s.sep[0] && s.used < out.len {
        out[s.used] = chunk[0];
        s.used += 1;
        s.last_cr = chunk[0] == '\r';
        return 1, Event.NeedMore;
    }
    let end = boundary(s, chunk);
    let n = if end == 0 { chunk.len } else { end };
    // Count even a partial delimiter. Saturate beyond the longest possible
    // terminator so an arbitrarily long discarded record cannot wrap a counter.
    let copy = min(n, out.len - s.used);
    if copy > 0 {
        out[s.used..s.used + copy].move_from(chunk[..copy]);
        s.used += copy;
    }
    if n > copy {
        let cap = s.sep.len + 1;
        s.excess = min(cap, s.excess + min(cap, n - copy));
    }
    var trim = s.width;
    if end == 0 {
        if !eof {
            if n > 0 { s.last_cr = chunk[n - 1] == '\r'; }
            return n, Event.NeedMore;
        }
        if s.used == 0 && s.excess == 0 { return n, Event.End; }
        s.matched = 0;
        trim = 0;
    } else if s.lines && (if end == 1 { s.last_cr } else { chunk[end - 2] == '\r' }) {
        trim = 2;
    }
    let used, excess = s.used, s.excess;
    s.used = 0;
    s.excess = 0;
    s.last_cr = false;
    if excess > trim { return n, Event.TooLong; }
    return n, Event.Record { len: used - (trim - excess) };
}

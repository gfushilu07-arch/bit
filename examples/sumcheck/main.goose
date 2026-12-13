// Verify the unescaped, flat SHA256SUMS records produced by Sunbit releases.
import file;
import os;
import sha256;

let usage = "usage: sumcheck [--jobs N] [--only NAME] [MANIFEST]\n";
const max_jobs = 64;
const record_limit = 8192;
let newline = byte_set("\n");

fn reserved_device(name: const u8[:]) -> bool {
    var end = 0;
    while end < name.len && name[end] != '.' { end += 1; }
    while end > 0 && name[end - 1] == ' ' { end -= 1; }
    if end < 3 || end > 7 { return false; }
    var stem: u8[7] = [0; 7];
    stem[..end].move_from(name[..end]);
    to_lower(stem[..end]);
    let base = stem[..end];
    if base == "nul" || base == "prn" || base == "con" || base == "aux" ||
       base == "conin$" || base == "conout$" { return true; }
    if base[..3] != "com" && base[..3] != "lpt" { return false; }
    let digit = base[3..];
    return (digit.len == 1 && digit[0] >= '1' && digit[0] <= '9') ||
           digit == "¹" || digit == "²" || digit == "³";
}

let forbidden = byte_set("<>:\"/\\|?*");
fn valid_name(name: const u8[:]) -> bool {
    if name.len == 0 || name.len > record_limit - 66 { return false; }
    let last = name[name.len - 1];
    if last == '.' || last == ' ' || find_any(name, forbidden) >= 0 { return false; }
    var ascii_only = true;
    for c in name {
        if c < 32 || c == 127 { return false; }
        if c >= 128 { ascii_only = false; }
    }
    if !ascii_only {
        // A real U+FFFD round-trips. An invalid byte sequence does not.
        var encoded: u8[>..] = [];
        each_utf8(name) { push_utf8(encoded, it); };
        if encoded != name { return false; }
    }
    return !reserved_device(name);
}

fn decode_record(line: const u8[:], expected: u8[32]&) -> bool {
    if line.len <= 66 || line[64] != ' ' || (line[65] != ' ' && line[65] != '*') { return false; }
    if !valid_name(line[66..]) { return false; }
    for i in 32 {
        let hi = ascii::hex_value(line[2 * i]);
        let lo = ascii::hex_value(line[2 * i + 1]);
        if hi < 0 || lo < 0 { return false; }
        expected[i] = (hi * 16 + lo) as u8;
    }
    return true;
}

enum Verdict {
    Verified, Mismatch, OpenError { code: i64 },
    ReadError { code: i64, close_code: i64 }, CloseError { code: i64 },
}
struct Work { slot: i64, expected: u8[32], path: u8[] }
struct Finished { slot: i64, verdict: Verdict }

// Both loops use fixed positive limits. Keep the failure separate from its
// code, since a host can report a read error without supplying errno.
fn read_count(result: file::ReadResult) -> i64, i64 {
    match result {
        Data part => { return part.len, 0; },
        Eof => { return 0, 0; },
        ReadError error => { return -1, error.code; },
        ZeroLimit => { return -1, 0; },
        InvalidLimit => { return -1, 0; },
    }
}

fn hash_file(path: const u8[:], expected: u8[32]) -> Verdict {
    match file::open_reader(path) {
        OpenError error => { return Verdict.OpenError { code: error }; },
        Opened reader => {
            var state = sha256::init();
            var bytes: u8[>..] = [];
            var n = 0;
            var code = 0;
            loop {
                bytes.resize(0, 0);
                n, code = read_count(file::read_into_checked(reader, bytes, 65536));
                if n <= 0 { break; }
                sha256::update(state, bytes);
            }
            let closed = file::close(take reader);
            if n < 0 { return Verdict.ReadError { code: code, close_code: closed }; }
            if closed != 0 { return Verdict.CloseError { code: closed }; }
            if sha256::digest(state) == expected { return Verdict.Verified; }
            return Verdict.Mismatch;
        },
    }
}

fn report(name: const u8[:], verdict: Verdict) -> i64 {
    match verdict {
        Verified => { write_stdout(str(name, ": OK\n")); return 0; },
        Mismatch => {},
        OpenError error => { write_stderr(str("sumcheck: ", name, ": cannot open (", error.code, ")\n")); },
        ReadError error => {
            write_stderr(str("sumcheck: ", name, ": read failed (", error.code, ")\n"));
            if error.close_code != 0 { write_stderr(str("sumcheck: ", name, ": close failed (", error.close_code, ")\n")); }
        },
        CloseError error => { write_stderr(str("sumcheck: ", name, ": close failed (", error.code, ")\n")); },
    }
    write_stdout(str(name, ": FAILED\n"));
    return 1;
}

thread_fn hash_worker() {
    loop {
        let work = qget<Work>();
        if work.slot < 0 { return; }
        let result = hash_file(work.path, work.expected);
        qput(Finished { slot: work.slot, verdict: result });
    }
}

// A slot is reused only after the main thread reports it in manifest order.
struct Slot { ready: bool, verdict: Verdict, length: i64, name: u8[record_limit - 66] }

fn check_manifest(reader: linear file::Reader, manifest: const u8[:], directory: const u8[:], only: const u8[:], jobs: i64) -> i64 {
    var bytes: u8[>..] = [];
    var line:  u8[>..] = [];
    var number = 1;
    var status = 0;
    var found = false;
    var selected: u8[32] = [0; 32];

    var slots: Slot[>..] = [];
    var workers: i64[>..] = [];
    var head = 0;
    var pending = 0;

    fn receive() {
        let done = qget<Finished>();
        slots[done.slot].verdict = done.verdict;
        slots[done.slot].ready = true;
        while pending > 0 && slots[head].ready {
            let value = report(slots[head].name[..slots[head].length], slots[head].verdict);
            status = max(status, value);
            slots[head].ready = false;
            head = (head + 1) % jobs;
            pending--;
        }
    }
    fn drain() { while pending > 0 { receive(); } }
    fn submit(name: const u8[:], expected: u8[32]) {
        if jobs == 1 {
            let result = hash_file(str(directory, name), expected);
            status = max(status, report(name, result));
            return;
        }
        while pending == jobs { receive(); }
        if workers.len <= pending { workers.push(thread_spawn(hash_worker)); }
        let tail = (head + pending) % jobs;
        // Grow the ring on first use of each index; a short manifest needs
        // only its actual slots even if the caller requested a large pool.
        if tail == slots.len { slots.push(default<Slot>()); }
        slots[tail].length = name.len;
        copy_from(slots[tail].name[..name.len], name);
        qput(Work { slot: tail, expected: expected, path: str(directory, name) });
        pending++;
    }

    fn check_line(record: const u8[:]) {
        var expected: u8[32] = [0; 32];
        if record.len > record_limit || !decode_record(record, expected) {
            drain();
            write_stderr(str("sumcheck: ", manifest, ":", number, ": invalid checksum record\n"));
            status = 2; return;
        }
        let name = record[66..];
        if only.len == 0 { submit(name, expected); return; }
        if name == only {
            if found {
                write_stderr(str("sumcheck: ", manifest, ":", number, ": duplicate entry for ", only, "\n"));
                status = 2; return;
            }
            selected = expected;
            found = true;
        }
    }

    loop {
        bytes.resize(0, 0);
        let n, code = read_count(file::read_into_checked(reader, bytes, 8192));
        if n < 0 {
            drain();
            write_stderr(str("sumcheck: ", manifest, ": read failed (", code, ")\n"));
            status = 2;
            break;
        }
        if n == 0 {
            if line.len != 0 { check_line(line); }
            else if number == 1 { write_stderr(str("sumcheck: ", manifest, ": empty manifest\n")); status = 2; }
            break;
        }
        var at = 0;
        while at < n {
            let lf = find_any(bytes[at..], newline);
            let count = if lf < 0 { n - at } else { lf };
            // Keep room for CRLF and one byte to distinguish an overlong record.
            let keep = min(count, record_limit + 2 - line.len);
            line.append(bytes[at..at + keep]);
            if lf < 0 { break; }
            var end = line.len;
            if end > 0 && line[end - 1] == '\r' { end -= 1; }
            check_line(line[..end]);
            line.resize(0, 0);
            number += 1;
            at += lf + 1;
        }
    }
    drain();
    for _ in workers { qput(Work { slot: -1, expected: [0; 32], path: "" }); }
    for id in workers { thread_wait(id); }
    let closed = file::close(take reader);
    if closed != 0 { write_stderr(str("sumcheck: ", manifest, ": close failed (", closed, ")\n")); return 2; }
    if only.len == 0 || status != 0 { return status; }
    if !found { write_stderr(str("sumcheck: ", manifest, ": no entry for ", only, "\n")); return 1; }
    return report(only, hash_file(str(directory, only), selected));
}

fn verify(manifest: const u8[:], only: const u8[:], jobs: i64) -> i64 {
    // Accept portable slash paths and Windows separators for the manifest argument.
    var path: u8[>..] = [];
    var prefix = 0;
    for c in manifest {
        if c == '/' || c == '\\' { path.push('/'); prefix = path.len; }
        else { path.push(c); }
    }
    if path.len >= 2 && ascii::is_alpha(path[0]) && path[1] == ':' && (path.len == 2 || path[2] != '/') {
        write_stderr(str("sumcheck: ", manifest, ": use an absolute drive path\n"));
        return 2;
    }
    match file::open_reader(path) {
        OpenError error => { write_stderr(str("sumcheck: ", manifest, ": cannot open (", error, ")\n")); return 2; },
        Opened reader => { return check_manifest(take reader, manifest, path[..prefix], only, jobs); },
    }
}

fn run() -> i64 {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" { write_stdout(usage); return 0; }
    var jobs = 1;
    var have_jobs = false;
    var only_arg = 0;
    var i = 1;
    while i < argv.len {
        if argv[i] == "--jobs" {
            if have_jobs || i + 1 >= argv.len { write_stderr(usage); return 2; }
            let n, ok = parse_uint(argv[i + 1]);
            if !ok || n < 1 || n > max_jobs { write_stderr(usage); return 2; }
            jobs = n as i64;
            have_jobs = true;
        } else if argv[i] == "--only" {
            if only_arg != 0 || i + 1 >= argv.len || !valid_name(argv[i + 1]) { write_stderr(usage); return 2; }
            only_arg = i + 1;
        } else { break; }
        i += 2;
    }
    if argv.len - i > 1 { write_stderr(usage); return 2; }
    let manifest: const u8[:] = if i < argv.len { argv[i] } else { "SHA256SUMS" };
    let only: const u8[:] = if only_arg != 0 { argv[only_arg] } else { "" };
    return verify(manifest, only, jobs);
}

fn main() {
    var status = run();
    if !flush_stdout_checked() { write_stderr("sumcheck: cannot write stdout\n"); status = 2; }
    if status != 0 { exit(status); }
}

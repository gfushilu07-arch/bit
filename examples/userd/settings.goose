// Parse and validate all input before creating the log or opening SQLite.
namespace settings;
import file;
import json;
import os;
import path;
import std;

struct Options {
    clients:    i64        = 4, requests: i64 = 16, idle_ms: i64 = 1000,
    request_ms: i64        = 4000, connection_ms: i64 = 30000,
    limit:      i64        = 0, trace: bool = false, stats: bool = false,
    log:        u8[..4095] = [], label: u8[..64] = [],
}
var config = Options {};
const names = ["clients", "requests", "idle_ms", "request_ms", "connection_ms", "log", "label"];
const flags = ["--clients", "--requests", "--idle-ms", "--request-ms", "--connection-ms", "--log", "--label"];
fn invalid(field: const u8[:]) {
    write_stderr(str("userd: invalid ", field, "\n"));
    exit(2);
}
fn valid_path(s: const u8[:], existing: bool) -> bool {
    if s.len == 0 || s.len > 4095 || !utf8::valid(s) || path::root_end(path::native(), s) < 0 ||
       path::separator(path::native(), s[s.len - 1]) || starts_with(s, "file:") || s == ":memory:" { return false; }
    for c in s { if c < 32 || c == 127 { return false; } }
    let parent, name, valid = path::split(path::native(), s);
    if !valid || name == "." || name == ".." || (parent.len > 0 && !is_dir(parent)) { return false; }
    if path::native() == path::Style.Windows {
        if ends_with(name, ".") || ends_with(name, " ") { return false; }
        for c in name { if position("<>\"|?*", c) >= 0 { return false; } }
    }
    match file::identity(s) {
        Regular => { return true; },
        Missing => { return !existing; },
        _ => { return false; },
    }
}
fn number(k: i64, n: i64) {
    if n <= 0 || n > 60000 || (k == 0 && n > 4) || (k == 1 && n > 16) { invalid(names[k]); }
    if k == 0 { config.clients = n; }
    else if k == 1 { config.requests = n; }
    else if k == 2 { config.idle_ms = n; }
    else if k == 3 { config.request_ms = n; }
    else { config.connection_ms = n; }
}
fn text(k: i64, value: const u8[:]) {
    if k == 5 {
        if !valid_path(value, false) || !ends_with(value, ".jsonl") { invalid("log"); }
        config.log = [];
        config.log.append(value);
    } else {
        if value.len > 64 || !utf8::valid(value) { invalid("label"); }
        config.label = [];
        config.label.append(value);
    }
}
fn load(name: const u8[:]) {
    if !valid_path(name, true) { invalid("config"); }
    var bytes: u8[>..] = [];
    let n = read_file(name, 0, 16385, bytes);
    if n <= 0 || n > 16384 || !utf8::valid(bytes) { invalid("config"); }
    var doc:     json::Node[>..] = [];
    var decoded: u8[>..]         = [];
    let root, error = json::parse(bytes, doc, decoded);
    guard root else { invalid("config"); return; }
    match root.val { Obj => {}, _ => { invalid("config"); return; }, }
    var seen: bool[7] = [false; 7];
    var item = root.first;
    while item {
        var k = -1;
        for i in names.len { if item.key == names[i] { k = i; break; } }
        if k < 0 {
            var key: u8[>..] = [];
            if item.key.len > 64 { invalid("config key (too long)"); return; }
            json::format_string(key, item.key);
            invalid(str("config key ", key));
            return;
        }
        if seen[k] { invalid(names[k]); }
        seen[k] = true;
        if k < 5 {
            let value, ok = json::as_i64(item);
            if !ok { invalid(names[k]); }
            number(k, value);
        } else {
            let value, ok = json::as_string(item);
            if !ok { invalid(names[k]); }
            text(k, value);
        }
        item .= item.next;
    }
}
fn parse() {
    let a = args();
    if a.len < 2 || starts_with(a[1], "--") || !valid_path(a[1], false) { invalid("database"); return; }
    var seen: i64[7] = [0; 7];
    var loaded = false;
    var i = 2;
    while i < a.len {
        let key = a[i];
        i += 1;
        if key == "--config" {
            if loaded || i == a.len { invalid("config"); }
            load(a[i]);
            loaded = true;
            i += 1;
        } else if key == "--trace" && !config.trace { config.trace = true; }
        else if key == "--db-stats" && !config.stats { config.stats = true; }
        else if starts_with(key, "--") {
            var k = -1;
            for j in flags.len { if key == flags[j] { k = j; break; } }
            if k < 0 { invalid("option"); return; }
            if i == a.len || seen[k] != 0 { invalid(names[k]); }
            seen[k] = i;
            i += 1;
        } else {
            let n, ok = parse_uint(key);
            if !ok || n == 0 || n > 2147483647 || config.limit != 0 { invalid("connection-count"); }
            config.limit = n as i64;
        }
    }
    for k in seen.len {
        if seen[k] == 0 { continue; }
        let arg = a[seen[k]];
        if k >= 5 { text(k, arg); continue; }
        let n, ok = parse_uint(arg);
        if !ok || n > 60000 { invalid(names[k]); }
        number(k, n as i64);
    }
    if config.log.len > 0 && (file_exists(config.log) || config.log == a[1]) { invalid("log"); }
}

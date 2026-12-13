import os;
import json;
import base64;
import process;

fn join_path(dir: const u8[:], name: const u8[:]) -> u8[>..] {
    if dir.len == 0 { return str(name); }
    if dir[dir.len - 1] == '/' { return str(dir, name); }
    return str(dir, "/", name);
}

// Collect paths before invoking any tests. Appending a directory to the end of
// this queue visits siblings in each_dir_entry order without recursive calls.
fn find_projects(root: const u8[:], manifests: u8[>..]&) -> bool {
    var dirs: u8[>..] = [0];
    var at = 0;
    var ok = true;
    while at < dirs.len {
        var end = at;
        while dirs[end] != 0 { end += 1; }
        let dir = dirs[at..end];
        let directory = join_path(root, dir);
        let scanned = each_dir_entry(directory) {
            match it.kind {
                File => {
                    if it.name == "bit.project" {
                        manifests.append(join_path(dir, it.name));
                        manifests.push(0);
                    }
                },
                Directory => {
                    dirs.append(join_path(dir, it.name));
                    dirs.push(0);
                },
                _ => {},
            }
        };
        if !scanned {
            write_stderr(str("projtest: could not enumerate ", directory, "\n"));
            ok = false;
        }
        at = end + 1;
    }
    return ok;
}

fn utf8_text(s: const u8[:]) -> bool {
    for b in s {
        if b >= 128 {
            var encoded: u8[>..] = [];
            each_utf8(s) { push_utf8(encoded, it); };
            return encoded == s;
        }
    }
    return true;
}

// Match bit test's rerunnable tests/NAME_test.goose paths in either encoding.
fn test_path(path: const u8[:]) -> bool {
    let prefix = "tests/";
    if !starts_with(path, prefix) || !ends_with(path, "_test.goose") { return false; }
    for b in path[prefix.len..] {
        if b == 0 || b == '/' || b == '\\' { return false; }
    }
    return true;
}

// Reports are forwarded verbatim. Reject ambiguous fields even if the
// first value is valid, since another reader may use the last one.
fn required_member(item: json::Node&, key: u8[:]) -> json::Node? {
    let first = json::member(item, key);
    guard first else { return null; }
    var field = first.next;
    while field {
        if field.key == key { return null; }
        field .= field.next;
    }
    return first;
}

fn valid_test_path(item: json::Node&) -> bool {
    let path = required_member(item, "path");
    guard path else { return false; }
    match path.val {
        Str text => { return !json::member(item, "path_bytes") && test_path(text.s) && utf8_text(text.s); },
        Null => {},
        _ => { return false; },
    }
    let raw = required_member(item, "path_bytes");
    guard raw else { return false; }
    match raw.val {
        Arr => {},
        _ => { return false; },
    }
    var bytes: u8[>..] = [];
    var entry = raw.first;
    while entry {
        let b, integer = json::as_i64(entry);
        if !integer || b < 0 || b > 255 { return false; }
        bytes.push(b as u8);
        entry .= entry.next;
    }
    return test_path(bytes) && !utf8_text(bytes);
}

fn valid_report(bytes: u8[:], code: i64) -> bool {
    if !utf8_text(bytes) { return false; }
    var nodes: json::Node[>..] = [];
    var decoded: u8[>..] = [];
    let root, message = json::parse(bytes, nodes, decoded);
    if !root { return false; }
    let version, v = json::as_i64(required_member(root, "format"));
    let mode, m = json::as_string(required_member(root, "mode"));
    let passed, p = json::as_i64(required_member(root, "passed"));
    let failed, f = json::as_i64(required_member(root, "failed"));
    if !v || version != 1 || !m || mode != "run" || !p || !f || passed < 0 || failed < 0 { return false; }
    let tests = required_member(root, "tests");
    guard tests else { return false; }
    match tests.val {
        Arr arr => { if passed > arr.count || failed != arr.count - passed { return false; } },
        _ => { return false; },
    }
    var successes = 0;
    var item = tests.first;
    while item {
        let status, has_status = json::as_string(required_member(item, "status"));
        let exit_code, has_code = json::as_i64(required_member(item, "exit_code"));
        if !has_status || !has_code || !valid_test_path(item) { return false; }
        if exit_code == 0 {
            successes += 1;
            if status != "passed" { return false; }
        } else if status != "failed" { return false; }
        item .= item.next;
    }
    return successes == passed && (code == 0) == (failed == 0);
}

fn status_name(status: process::Status) -> const u8[:] {
    match status {
        Exited => { return "exited"; },
        Signaled => { return "signaled"; },
        StartError => { return "start_error"; },
        TimedOut => { return "timed_out"; },
        OutputLimit => { return "output_limit"; },
        IoError => { return "io_error"; },
        Invalid => { return "invalid"; },
    }
}

fn run_project(root: const u8[:], bit: const u8[:], path: const u8[:],
               timeout_ms: i64, out: u8[:], err: u8[:]) -> bool {
    let manifest = join_path(root, path);
    var command: (const u8[:])[>..] = ["test", "--locked", "--offline", "--json", "--project"];
    command.push(manifest);
    let result = process::run_managed(bit, command, "", timeout_ms, out, err);
    let status = status_name(result.status);
    let report = out[..result.stdout_len];
    let valid = status == "exited" && valid_report(report, result.code);
    var header: u8[>..] = [];
    header.append("{\"project\":");
    if utf8_text(path) { json::format_string(header, path); }
    else {
        header.append("null,\"project_base64\":\"");
        base64::encode(header, path);
        header.push('"');
    }
    format(header, ",\"status\":\"", status, "\",\"code\":", result.code, ",\"report\":");
    write_stdout(header);
    if valid { write_stdout(report); } else { write_stdout("null"); }
    write_stdout("}");
    let ok = valid && result.code == 0;
    if !ok || result.stderr_len > 0 {
        write_stderr(str("projtest: ", path, " (", status, " ", result.code, ")\n"));
        write_stderr(err[..result.stderr_len]);
        if !valid { write_stderr("projtest: no complete format-1 test report\n"); }
    }
    return ok;
}

fn main() {
    let argv = args();
    if (argv.len != 3 && argv.len != 5) || argv[1].len == 0 || (argv.len == 5 && argv[3] != "--timeout-ms") {
        write_stderr("usage: projtest ROOT ABSOLUTE_BIT [--timeout-ms N]\n");
        exit(2);
    }
    var timeout_ms = 300000;
    if argv.len == 5 {
        let value, valid = parse_int(argv[4]);
        if !valid || value < 1 || value > 2147483647 || argv[4][0] == '+' {
            write_stderr("projtest: --timeout-ms expects one integer in 1..2147483647\n");
            exit(2);
        }
        timeout_ms = value;
    }
    var paths: u8[>..] = [];
    var ok = find_projects(argv[1], paths);
    var out: u8[>..] = [];
    var err: u8[>..] = [];
    out.resize(4 * 1024 * 1024, 0);
    err.resize(1024 * 1024, 0);
    write_stdout("[");
    var at = 0;
    for c, i in paths {
        if c == 0 {
            if at != 0 { write_stdout(",\n"); }
            if !run_project(argv[1], argv[2], paths[at..i], timeout_ms, out, err) { ok = false; }
            at = i + 1;
        }
    }
    write_stdout("]\n");
    if !flush_stdout_checked() { write_stderr("projtest: cannot write stdout\n"); ok = false; }
    if !ok { exit(1); }
}

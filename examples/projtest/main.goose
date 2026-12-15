import os;
import json;
import base64;
import process;
import path;
import timed;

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
        let directory, valid = path::join(root, dir);
        if !valid {
            write_stderr(str("projtest: invalid directory path ", root, "\n"));
            return false;
        }
        let scanned = each_dir_entry(directory) {
            // Report and queue names use slash-separated bytes on all hosts.
            let folder = it.kind == DirEntryKind.Directory;
            if folder || (it.kind == DirEntryKind.File && it.name == "bit.project") {
                let child, joined = path::join(path::Style.Posix, dir, it.name);
                if !joined {
                    write_stderr(str("projtest: invalid entry in ", directory, "\n"));
                    ok = false;
                } else if folder {
                    dirs.append(child);
                    dirs.push(0);
                } else {
                    manifests.append(child);
                    manifests.push(0);
                }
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

fn read_test_path(item: json::Node&, bytes: u8[>..]&) -> bool {
    bytes.clear();
    let path = required_member(item, "path");
    guard path else { return false; }
    match path.val {
        Str text => {
            if json::member(item, "path_bytes") || !test_path(text.s) || !utf8::valid(text.s) { return false; }
            bytes.append(text.s);
            return true;
        },
        Null => {},
        _ => { return false; },
    }
    let raw = required_member(item, "path_bytes");
    guard raw else { return false; }
    match raw.val {
        Arr => {},
        _ => { return false; },
    }
    var entry = raw.first;
    while entry {
        let b, integer = json::as_i64(entry);
        if !integer || b < 0 || b > 255 { return false; }
        bytes.push(b as u8);
        entry .= entry.next;
    }
    return test_path(bytes) && !utf8::valid(bytes);
}

// A selected run must describe exactly the requested file. Its producer
// has no timer of its own, so only the supervisor can report a timeout.
fn valid_report(bytes: u8[:], code: i64, selected: const u8[:]) -> bool, i64 {
    if !utf8::valid(bytes) { return false, 0; }
    var nodes:   json::Node[>..] = [];
    var decoded: u8[>..]         = [];
    let root, message = json::parse(bytes, nodes, decoded);
    if !root { return false, 0; }
    let version, v = json::as_i64(required_member(root, "format"));
    let mode, m = json::as_string(required_member(root, "mode"));
    let passed, p = json::as_i64(required_member(root, "passed"));
    let failed, f = json::as_i64(required_member(root, "failed"));
    let expected = if selected.len == 0 { 1 } else { 2 };
    if !v || version != expected || !m || mode != "run" || !p || !f || passed < 0 || failed < 0 { return false, 0; }
    let tests = required_member(root, "tests");
    guard tests else { return false, 0; }
    match tests.val {
        Arr arr => {
            if passed > arr.count || failed != arr.count - passed { return false, 0; }
            if selected.len > 0 && (arr.count != 1 || code != failed) { return false, 0; }
        },
        _ => { return false, 0; },
    }
    var name: u8[>..] = [];
    var worker_code = 0;
    var successes = 0;
    var item = tests.first;
    while item {
        let status, has_status = json::as_string(required_member(item, "status"));
        let exit_code, has_code = json::as_i64(required_member(item, "exit_code"));
        if !has_status || !has_code || !read_test_path(item, name) { return false, 0; }
        if selected.len > 0 {
            if name != selected || json::member(item, "timeout_ms") { return false, 0; }
            worker_code = exit_code;
        }
        if exit_code == 0 {
            successes += 1;
            if status != "passed" { return false, 0; }
        } else if status != "failed" { return false, 0; }
        item .= item.next;
    }
    return successes == passed && (code == 0) == (failed == 0), worker_code;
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

fn run_project(manifest: const u8[:], bit: const u8[:], path: const u8[:],
               timeout_ms: i64, file_ms: i64, out: u8[:], err: u8[:]) -> bool {
    if file_ms > 0 {
        var summary: u8[>..] = [];
        let result, valid = run_files(manifest, bit, timeout_ms, file_ms, out, err, summary);
        return write_project(path, result, valid, summary, err, 2);
    }
    var command: (const u8[:])[>..] = ["test", "--locked", "--offline", "--json", "--project"];
    command.push(manifest);
    let result = process::run_managed(bit, command, "", timeout_ms, out, err);
    let report = out[..result.stdout_len];
    if result.status != process::Status.Exited { return write_project(path, result, false, "", err, 1); }
    let valid, unused = valid_report(report, result.code, "");
    return write_project(path, result, valid, report, err, 1);
}

fn write_project(path: const u8[:], result: process::Result, valid: bool, report: const u8[:],
                 err: u8[:], version: i64) -> bool {
    let status = status_name(result.status);
    var header: u8[>..] = [];
    header.append("{\"project\":");
    if utf8::valid(path) { json::format_string(header, path); }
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
        if !valid { write_stderr(str("projtest: no complete format-", version, " test report\n")); }
    }
    return ok;
}

fn usage() {
    write_stderr("usage: projtest ROOT ABSOLUTE_BIT [--timeout-ms N] [--file-timeout-ms N]\n");
    exit(2);
}

fn main() {
    let argv = args();
    if argv.len < 3 || argv[1].len == 0 { usage(); }
    var timeout_ms = 0;
    var file_ms = 0;
    var i = 3;
    while i < argv.len {
        let key = argv[i];
        if i + 1 >= argv.len || (key != "--timeout-ms" && key != "--file-timeout-ms") { usage(); }
        let value, valid = parse_int(argv[i + 1]);
        if !valid || value < 1 || value > 2147483647 || argv[i + 1][0] == '+' {
            write_stderr(str("projtest: ", key, " expects one integer in 1..2147483647\n"));
            exit(2);
        }
        if key == "--timeout-ms" {
            if timeout_ms != 0 { usage(); }
            timeout_ms = value;
        } else {
            if file_ms != 0 { usage(); }
            file_ms = value;
        }
        i += 2;
    }
    if timeout_ms == 0 { timeout_ms = 300000; }
    var paths: u8[>..] = [];
    var ok = find_projects(argv[1], paths);
    var out: u8[>..] = [];
    var err: u8[>..] = [];
    out.resize(4 * 1024 * 1024, 0);
    err.resize(1024 * 1024, 0);
    write_stdout("[");
    var at = 0;
    var first = true;
    for c, i in paths {
        if c == 0 {
            let relative = paths[at..i];
            at = i + 1;
            let manifest, joined = path::join(argv[1], relative);
            if !joined {
                write_stderr(str("projtest: invalid manifest path ", relative, "\n"));
                ok = false;
                continue;
            }
            if !first { write_stdout(",\n"); }
            first = false;
            if !run_project(manifest, argv[2], relative, timeout_ms, file_ms, out, err) { ok = false; }
        }
    }
    write_stdout("]\n");
    if !flush_stdout_checked() { write_stderr("projtest: cannot write stdout\n"); ok = false; }
    if !ok { exit(1); }
}

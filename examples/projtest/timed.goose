// Keep a single process group per invocation. A nested bit test --timeout-ms
// would give its worker another POSIX group, outside the project timer.
fn listed_paths(bytes: u8[:], paths: u8[>..]&) -> bool {
    if !utf8::valid(bytes) { return false; }
    var nodes:   json::Node[>..] = [];
    var decoded: u8[>..]         = [];
    let root, message = json::parse(bytes, nodes, decoded);
    guard root else { return false; }
    let version, v = json::as_i64(required_member(root, "format"));
    let mode, m = json::as_string(required_member(root, "mode"));
    if !v || version != 2 || !m || mode != "list" { return false; }
    if json::member(root, "passed") || json::member(root, "failed") { return false; }
    let tests = required_member(root, "tests");
    guard tests else { return false; }
    match tests.val { Arr => {}, _ => { return false; }, }
    var name: u8[>..] = [];
    var previous = 0;
    var item = tests.first;
    while item {
        if !read_test_path(item, name) { return false; }
        if json::member(item, "status") || json::member(item, "exit_code") || json::member(item, "timeout_ms") {
            return false;
        }
        // Discovery promises byte order and a unique entry per file.
        if paths.len > 0 && compare(paths[previous..paths.len - 1], name) >= 0 { return false; }
        previous = paths.len;
        paths.append(name);
        paths.push(0);
        item .= item.next;
    }
    return true;
}

fn append_result(summary: u8[>..]&, name: u8[:], timed_out: bool, file_ms: i64, code: i64) {
    summary.append("{\"path\":");
    if utf8::valid(name) { json::format_string(summary, name); }
    else {
        summary.append("null,\"path_bytes\":[");
        for c, i in name {
            if i > 0 { summary.push(','); }
            format(summary, c as i64);
        }
        summary.push(']');
    }
    if timed_out {
        format(summary, ",\"status\":\"timeout\",\"exit_code\":null,\"timeout_ms\":", file_ms, "}");
    } else {
        let status = if code == 0 { "passed" } else { "failed" };
        format(summary, ",\"status\":\"", status, "\",\"exit_code\":", code, "}");
    }
}

// Snapshot reads run in the supervisor. Never open a pipe or follow a
// replacement link here. Recheck after each child, including timed-out ones.
fn regular_inputs(parent: const u8[:]) -> bool {
    var project = false;
    var lock = false;
    let scanned = each_dir_entry(parent) {
        if it.name == "bit.project" { project = it.kind == DirEntryKind.File; }
        if it.name == "bit.lock" { lock = it.kind == DirEntryKind.File; }
    };
    return scanned && project && lock;
}

fn same_file(path: const u8[:], before: u8[:]) -> bool {
    var after: u8[>..] = [];
    return read_file(path, 0, before.len + 1, after) == before.len && after == before;
}

fn stopped(status: process::Status, used: i64) -> process::Result {
    let code = if status == process::Status.Exited { 1 } else { 0 };
    return process::Result { status: status, code: code, stdout_len: 0, stderr_len: used };
}

fn run_files(manifest: const u8[:], bit: const u8[:], project_ms: i64, file_ms: i64,
             out: u8[:], err: u8[:], summary: u8[>..]&) -> process::Result, bool {
    let start = clock_ns();
    fn remaining_ms() -> i64 { return project_ms - (clock_ns() - start) / 1000000; }
    let parent, found = path::parent(manifest);
    let lock, joined = path::join(parent, "bit.lock");
    var before: u8[>..] = [];
    var locked: u8[>..] = [];
    if !found || !joined || !regular_inputs(parent) || !read_file(manifest, before) || !read_file(lock, locked) {
        write_stderr("projtest: file deadlines require bit.project and bit.lock to be readable regular files\n");
        return stopped(process::Status.Exited, 0), false;
    }
    fn unchanged() -> bool {
        return regular_inputs(parent) && same_file(manifest, before) && same_file(lock, locked);
    }
    var command: (const u8[:])[7] = ["test", "--locked", "--offline", "--json=2", "--project", manifest, "--list"];
    let discovery_ms = remaining_ms();
    if discovery_ms <= 0 { return stopped(process::Status.TimedOut, 0), false; }
    var result = process::run_managed(bit, command, "", discovery_ms, out, err);
    if result.status != process::Status.Exited { return result, false; }
    var paths: u8[>..] = [];
    if result.code != 0 || !listed_paths(out[..result.stdout_len], paths) {
        if result.code == 0 || result.stderr_len == 0 || find(err[..result.stderr_len], "--json=2") >= 0 {
            write_stderr("projtest: --file-timeout-ms requires a successful bit test --list --json=2. If unsupported, upgrade bit or omit --file-timeout-ms.\n");
        }
        return result, false;
    }
    if !unchanged() {
        write_stderr("projtest: could not verify manifest and lock after discovery\n");
        return stopped(process::Status.Exited, result.stderr_len), false;
    }
    summary.append("{\"format\":2,\"mode\":\"run\",\"tests\":[");
    var at = 0;
    var passed = 0;
    var failed = 0;
    for c, i in paths {
        if c != 0 { continue; }
        let name = paths[at..i];
        let remaining = remaining_ms();
        if remaining <= 0 { return stopped(process::Status.TimedOut, result.stderr_len), false; }
        command[command.len - 1] = name;
        let used = result.stderr_len;
        result = process::run_managed(bit, command, "", min(file_ms, remaining), out, err[used..]);
        result.stderr_len += used;
        let timed_out = result.status == process::Status.TimedOut;
        if timed_out {
            // When limits tie, the project cannot produce a complete report.
            if remaining <= file_ms { return result, false; }
        } else if result.status != process::Status.Exited { return result, false; }
        if !unchanged() {
            write_stderr("projtest: manifest or lock changed during the suite\n");
            return stopped(process::Status.Exited, result.stderr_len), false;
        }
        var code = 0;
        if !timed_out {
            let valid, worker_code = valid_report(out[..result.stdout_len], result.code, name);
            if !valid { return result, false; }
            code = worker_code;
        }
        if at > 0 { summary.push(','); }
        append_result(summary, name, timed_out, file_ms, code);
        if summary.len > out.len { return stopped(process::Status.OutputLimit, result.stderr_len), false; }
        if timed_out || code != 0 { failed++; } else { passed++; }
        at = i + 1;
    }
    format(summary, "],\"passed\":", passed, ",\"failed\":", failed, "}");
    if summary.len > out.len { return stopped(process::Status.OutputLimit, result.stderr_len), false; }
    if remaining_ms() <= 0 { return stopped(process::Status.TimedOut, result.stderr_len), false; }
    result.status = process::Status.Exited;
    result.code = if failed > 0 { 1 } else { 0 };
    result.stdout_len = summary.len;
    return result, true;
}

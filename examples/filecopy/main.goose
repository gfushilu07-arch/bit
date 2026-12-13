// Copy into a newly created file. A failed copy leaves its confirmed prefix.
import file;
import io;
import os;
import task;

const usage = "usage: filecopy SOURCE NEW_TARGET\n";
var source: u8[>..] = [];
var target: u8[>..] = [];
var confirmed: i64 = 0;
var unconfirmed: i64 = 0;

fn path_detail(code: i64) -> const u8[:] {
    match io::error_kind(code) {
        NotFound => { return ": not found"; },
        AlreadyExists => { return ": already exists"; },
        PermissionDenied => { return ": permission denied"; },
        Other => { return ""; },
    }
}

// Account for this completion before the next suspension, even on failure.
fn record_write(result: io::WriteResult, done: i64&, length: i64) -> i64 {
    match result {
        Written written => {
            done += written.count;
            confirmed += written.count;
            return 0;
        },
        WriteError error => {
            match error.progress {
                Known progress => { confirmed += progress.count; },
                Unknown => { unconfirmed = length - done; },
            }
            return error.code;
        },
    }
}

async fn copy() -> i64 {
    var close_status: i64 = 0;
    match await io::open_reader(source) {
        OpenError code => { write_stderr(str("filecopy: cannot open ", source, path_detail(code), "\n")); return code; },
        Opened reader => {
            defer file::close(take reader);
            match await io::create_new(target) {
                CreateError code => { write_stderr(str("filecopy: cannot create ", target, path_detail(code), "\n")); return code; },
                Created writer => {
                    defer close_status = file::close(take writer);
                    loop {
                        match await io::read_at(reader, confirmed) {
                            Eof => { break; },
                            ReadError error => { return error.code; },
                            Data part => {
                                var done: i64 = 0;
                                while done < part.len {
                                    let result = await io::write_at(writer, confirmed, part.bytes[done..part.len]);
                                    let code = record_write(result, done, part.len);
                                    if code != 0 { return code; }
                                }
                            },
                        }
                    }
                },
            }
        },
    }
    if close_status != 0 { write_stderr(str("filecopy: cannot close ", target, "\n")); }
    return close_status;
}
fn main() {
    let argv = args();
    if argv.len == 2 && argv[1] == "--help" { write_stdout(usage); return; }
    if argv.len != 3 { write_stderr(usage); exit(2); }
    source.append(argv[1]);
    target.append(argv[2]);
    var status: i64 = 0;
    match task::run(copy()) {
        Completed result => { status = result.value; },
        Failed error => { status = error.code; },
        Cancelled => { write_stderr("filecopy: cancelled\n"); status = 1; },
    }
    if status != 0 {
        write_stderr(str("filecopy: error ", status, ", confirmed ", confirmed, " bytes\n"));
        if unconfirmed > 0 { write_stderr(str("filecopy: next ", unconfirmed, " bytes have unknown progress\n")); }
        exit(1);
    }
}

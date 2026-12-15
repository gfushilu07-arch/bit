// Resolve one reference offline. With a key, print each matching raw field.
import os;
import std;
import url;

fn report(input: const u8[:], err: url::Error) {
    write_stderr(str("urlresolve: ", input, " ", err.kind, " at byte ", err.at, "\n"));
    exit(1);
}

fn main() {
    let argv = args();
    if argv.len < 3 || argv.len > 4 {
        write_stderr("usage: urlresolve BASE REFERENCE [QUERY_KEY]\n");
        exit(2);
    }
    let base, first = url::parse(argv[1]);
    if first.kind != url::Kind.Ok { report("base", first); }
    let text, second = url::resolve(base, argv[2]);
    if second.kind != url::Kind.Ok { report("reference", second); }
    if argv.len == 3 { print(text); }
    else {
        let result, err = url::parse(text);
        if err.kind != url::Kind.Ok { report("result", err); }
        url::each_param(result.query) { raw, value, equals =>
            let name, status = url::decode(raw);
            if status.kind == url::Kind.Ok && name == argv[3] {
                if equals { print(raw, "=", value); }
                else { print(raw); }
            }
        };
    }
    if !flush_stdout_checked() { exit(1); }
}

import os;

fn visit(path: const u8[:]) -> bool {
    let ok = each_dir_entry(path) {
        let entry = it;
        var kind: u8 = 'o';
        match entry.kind {
            File => {
                kind = 'f';
                var bytes: u8[>..] = [];
                assert(read_file(str(path, "/", entry.name), bytes) && bytes == "payload");
            },
            Directory => {
                kind = 'd';
                var nested = 0;
                let scanned = each_dir_entry(str(path, "/", entry.name)) { nested += 1; };
                assert(scanned && nested == 0);
            },
            Link => { kind = 'l'; },
            Other => {}
        }
        write_stdout([kind]);
        write_stdout(entry.name);
        write_stdout([0]);
    };
    return ok;
}

fn main() {
    let argv = args();
    if !visit(argv[1]) { exit(1); }
}

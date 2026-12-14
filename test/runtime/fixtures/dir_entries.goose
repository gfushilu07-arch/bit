import os;
import path;

fn visit(dir: const u8[:]) -> bool {
    let ok = each_dir_entry(dir) {
        let entry = it;
        let child, joined = path::join(dir, entry.name);
        let leaf, named = path::file_name(child);
        assert(joined && named && leaf == entry.name);
        var kind: u8 = 'o';
        match entry.kind {
            File => {
                kind = 'f';
                var bytes: u8[>..] = [];
                assert(read_file(child, bytes) && bytes == "payload");
            },
            Directory => {
                kind = 'd';
                var nested = 0;
                let scanned = each_dir_entry(child) { nested += 1; };
                assert(scanned && nested == 0);
            },
            Link => { kind = 'l'; },
            Other => {},
        }
        write_stdout([kind]);
        write_stdout(entry.name);
        write_stdout([0]);
    };
    return ok;
}

fn main() {
    let argv = args();
    assert((path::native() == path::Style.Windows) == (argv[2] == "nt"));
    if !visit(argv[1]) { exit(1); }
}

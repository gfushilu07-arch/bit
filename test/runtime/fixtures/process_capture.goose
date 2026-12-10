import os;
import process;

fn status_name(s: process::Status) -> const u8[:] {
    match s {
        Exited => { return "exited"; },
        Signaled => { return "signaled"; },
        StartError => { return "start"; },
        TimedOut => { return "timeout"; },
        OutputLimit => { return "limit"; },
        IoError => { return "io"; },
        Invalid => { return "invalid"; },
    }
}

fn main() {
    let av = args();
    if av[1] == "--repeat" {
        var out: u8[4096] = [0; 4096];
        var err: u8[4096] = [0; 4096];
        for i in 0..8 {
            let r = process::run(av[2], ["version"], "", 5000, out, err);
            assert(status_name(r.status) == "exited" && r.code == 0 && r.stdout_len > 0 && r.stderr_len == 0);
            let missing = process::run(str(av[2], ".absent"), [], "", 5000, out, err);
            assert(status_name(missing.status) == "start" && missing.code < 0);
        }
        let nul = process::run(av[2], ["a\0b"], "", 5000, out, err);
        let overlap = process::run(av[2], ["version"], "", 5000, out[..4], out[3..6]);
        assert(status_name(nul.status) == "invalid" && status_name(overlap.status) == "invalid");
        return;
    }
    let ms, a = parse_int(av[4]);
    let limit, b = parse_int(av[5]);
    assert(a && b);
    var out: u8[131072] = [0; 131072];
    var err: u8[131072] = [0; 131072];
    let r = process::run(av[2], av[6..], av[3], ms, out[..limit], err[..limit]);
    assert(write_file(str(av[1], "/stdout.bin"), out[..r.stdout_len]));
    assert(write_file(str(av[1], "/stderr.bin"), err[..r.stderr_len]));
    print(status_name(r.status), " ", r.code);
}

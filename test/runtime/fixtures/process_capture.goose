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
    var flag: u8[>..] = [];
    let managed = env("SUNBIT_FIXTURE_MANAGED", flag);
    if av[1] == "--repeat" {
        var out: u8[4096] = [0; 4096];
        var err: u8[4096] = [0; 4096];
        for i in 0..8 {
            let r = if managed {
                process::run_managed(av[2], ["version"], "", 5000, out, err)
            } else { process::run(av[2], ["version"], "", 5000, out, err) };
            assert(status_name(r.status) == "exited" && r.code == 0 && r.stdout_len > 0 && r.stderr_len == 0);
            let absent = str(av[2], ".absent");
            let missing = if managed {
                process::run_managed(absent, [], "", 5000, out, err)
            } else { process::run(absent, [], "", 5000, out, err) };
            assert(status_name(missing.status) == "start" && missing.code < 0);
            if av.len == 4 && (i == 0 || i == 7) {
                let ready = str("ready", i);
                assert(write_file(ready, "1"));
                while !file_exists(str("next", i)) { sleep_ms(10); }
            }
        }
        let nul = process::run(av[2], ["a\0b"], "", 5000, out, err);
        let overlap = process::run(av[2], ["version"], "", 5000, out[..4], out[3..6]);
        assert(status_name(nul.status) == "invalid" && status_name(overlap.status) == "invalid");
        let bad = process::run_managed(av[2], ["a\0b"], "", 5000, out, err);
        let alias = process::run_managed(av[2], [], "", 5000, out[..4], out[3..6]);
        assert(status_name(bad.status) == "invalid" && status_name(alias.status) == "invalid");
        return;
    }
    let ms, a = parse_int(av[4]);
    let limit, b = parse_int(av[5]);
    assert(a && b);
    var out: u8[131072] = [0; 131072];
    var err: u8[131072] = [0; 131072];
    let start = clock_ns();
    let r = if managed {
        process::run_managed(av[2], av[6..], av[3], ms, out[..limit], err[..limit])
    } else { process::run(av[2], av[6..], av[3], ms, out[..limit], err[..limit]) };
    let elapsed = clock_ns() - start;
    assert(write_file(str(av[1], "/stdout.bin"), out[..r.stdout_len]));
    assert(write_file(str(av[1], "/stderr.bin"), err[..r.stderr_len]));
    print(status_name(r.status), " ", r.code, " ", elapsed);
}

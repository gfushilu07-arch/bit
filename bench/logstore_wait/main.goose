import dispatch;
import os;
import progress;
import stall;
import task;

fn main() {
    let argv = args();
    if argv.len < 3 { write_stderr("usage: logstore_wait DATABASE FILE [measure|reverse|progress]\n"); exit(2); }
    if argv.len == 4 && argv[3] == "progress" { progress::run(); return; }
    dispatch::configure();
    if argv.len == 3 {
        stall::check_inline();
        stall::check_worker(true);
        stall::check_worker(false);
        print(task::run(dispatch::lifecycle()));
    } else {
        let first = argv[3] == "measure";
        for kind in [dispatch::Work.Count, dispatch::Work.Read] {
            for poll in [first, !first] {
                match task::run(dispatch::measure(kind, poll)) {
                    Completed => {},
                    _ => { abort("benchmark task failed"); },
                }
            }
        }
    }
}

import command;
import logstore;
import os;

fn main() {
    let argv = args();
    let action = command::parse(argv);
    if action == command::Action.Invalid { write_stderr(command::usage); exit(2); }
    if action == command::Action.Help { write_stdout(command::usage); }
    else {
        let result = if action == command::Action.Import { logstore::import_file(argv[2], argv[3]) }
            else if action == command::Action.Filter { logstore::count(argv[2], argv[4]) }
            else { logstore::count(argv[2]) };
        if result.status.code != 0 {
            write_stderr(str("logstore: ", argv[2], ": ", result.status.message, " (", result.status.code, ")\n"));
            exit(1);
        }
        print(result.count);
    }
    if !flush_stdout_checked() {
        if action == command::Action.Import { write_stderr("logstore: import committed, cannot write output\n"); }
        else { write_stderr("logstore: cannot write output\n"); }
        exit(1);
    }
}

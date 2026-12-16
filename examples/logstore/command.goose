namespace command;

const usage = "usage: logstore import DATABASE FILE\n       logstore count DATABASE [--level VALUE]\n";
enum Action { Help, Import, Count, Filter, Invalid }

fn parse<T>(argv: T[:]) -> Action {
    if argv.len == 2 && argv[1] == "--help" { return Action.Help; }
    if argv.len == 4 && argv[1] == "import" { return Action.Import; }
    if argv.len == 3 && argv[1] == "count" { return Action.Count; }
    if argv.len == 5 && argv[1] == "count" && argv[3] == "--level" { return Action.Filter; }
    return Action.Invalid;
}

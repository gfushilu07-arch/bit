import command;

fn main() {
    assert(command::parse(["logstore"]) == command::Action.Invalid);
    assert(command::parse(["logstore", "--help"]) == command::Action.Help);
    assert(command::parse(["logstore", "import", "data.db", "logs"]) == command::Action.Import);
    assert(command::parse(["logstore", "count", "data.db"]) == command::Action.Count);
    assert(command::parse(["logstore", "count", "data.db", "--level", ""]) == command::Action.Filter);
    assert(command::parse(["logstore", "count", "data.db", "--level"]) == command::Action.Invalid);
    assert(command::parse(["logstore", "count", "data.db", "--other", "error"]) == command::Action.Invalid);
}

import query;

fn main() {
    let record = "{\"level\":\"warn\",\"level\":\"info\"}";
    assert(query_line(record, "stdin", 1, true, "warn", true) == 1);
    assert(query_line(record, "stdin", 1, true, "info", true) == 0);
}

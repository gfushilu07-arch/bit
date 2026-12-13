// Replaces only filecopy's entry point. Wait for an actual submitted write.
extern fn write_pending() -> i64 = "sunbit_test_file_write_pending";

async fn cancel_copy() -> i64 {
    async scope g {
        let child = g.spawn(copy());
        while write_pending() == 0 { await task::checkpoint(); }
        task::request_cancel(child);
        return await task::join(take child);
    }
    return 0;
}

fn main() {
    source.append("input");
    target.append("output");
    print(task::run(cancel_copy()));
    print(confirmed, " ", unconfirmed);
}

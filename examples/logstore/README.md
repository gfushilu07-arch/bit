# 用 logstore 导入和查询 JSON Lines

先在仓库根目录或解包目录准备一个新数据库名。需要 64 位平台、系统 SQLite 3 和可用的 `bit`。下面的命令使用提交的工程锁，不联网。

```sh
printf '%s\n' '{"level":"error","msg":"磁盘"}' '{}' '{"level":"info"}' > input.jsonl
bit run --project examples/logstore/bit.project --locked --offline -- import logs.db input.jsonl
bit run --project examples/logstore/bit.project --locked --offline -- count logs.db
bit run --project examples/logstore/bit.project --locked --offline -- count logs.db --level error
bit run --project examples/logq/bit.project --locked --offline -- --level error --count input.jsonl
```

预期依次输出 `3`、`3`、`1`、`1`。也可以用 `bit build --project examples/logstore/bit.project --locked --offline -O2 -o logstore` 构建独立命令。Windows 下输出文件名用 `logstore.exe`。

- `logstore import DATABASE FILE` 向专用数据库追加一整个文件，打印本次写入行数。重复导入会重复计数。请用两个不同的普通文件。数据库可以新建。导入和查询拒绝末级链接与特殊文件。请给 SQLite 保留数据库同名加 `-journal`、`-wal` 和 `-shm` 的文件名。每条记录必须是 UTF-8 JSON 对象，最多 1 MiB，分隔符 LF 或 CRLF 不计入长度。允许空文件和最后一行没有换行符，空白行是错误。
- `logstore count DATABASE` 只读打开已有库，打印累计行数。加 `--level VALUE` 时按第一个同名字段解码后的字符串逐字节匹配，区分大小写。缺失、null 和非字符串只计入总数。`--level ""` 只匹配空字符串。
- 参数错误退出 2，操作失败退出 1。坏行或单行写入失败会在标准错误中给出文件、从 1 开始的行号和原因。回滚包含本次建表和插入，首次失败时可能留下空数据库文件。若提交成功后写标准输出失败，已提交的数据仍然存在，重试前请先查库。

更新此示例时请一起更新编译器和标准库。路径检查依赖 `file::identity`，检查到打开期间请勿替换文件。

## 复用导入和查询库

[命令行工程](bit.project)的入口只导入 [logstore 库](store/logstore.goose) 和命令解析、系统模块。工程清单给出 `logstore` 和 `sqlite` 两个路径，锁中的依赖链为 `logstore_cli → logstore → sqlite`。复制示例时保留相邻的 [SQLite 包](../blobput/sqlite/README.md)。

```sunbit
import logstore;
fn main() {
    let result = logstore::count("logs.db", "error");
    if result.status.code != 0 { print(result.status.message); return; }
    print(result.count);
}
```

`logstore::import_file(database, source)`、`logstore::count(database)` 和 `logstore::count(database, level)` 都返回 `Result`。先检查 `status.code`，成功时 `count` 为 64 位整数。可以单独运行 `bit test --project examples/logstore/store/bit.project --locked --offline` 验证库。

同一个数据库也能由 [logstored 回环 HTTP 服务](../logstored/README.md)只读查询。原命令和 `count` 保留遇锁立即返回的行为。需要在工作线程中等锁时，使用 `logstore::query_with_wait(path, filter, level, busy_ms)`。末项为非负的 `i32` 毫秒数，0 关闭等待，负值返回错误码 21。它仅设置本次只读连接的 SQLite 等锁时间，整个查询的期限由调用方另行控制。

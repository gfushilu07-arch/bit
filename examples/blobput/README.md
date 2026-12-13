# blobput 批量写入 SQLite

`blobput DATABASE KEY FILE_OR_--null [KEY FILE_OR_--null ...]` 在一笔事务里写入一批带名字的数据。键按 UTF-8 文本绑定，值为文件原始字节或 SQL NULL。空文件写成长度为零的 BLOB。每个文件最多 16 MiB。需要写入名为 `--null` 的文件时可传 `./--null`。成功后输出提交的行数。

在仓库根目录用下列命令写入两行并重新读取。Windows 可用 `[IO.File]::WriteAllBytes("$PWD/data.bin", [byte[]](0,255))` 创建同样的文件。

```sh
printf '\000\377' > data.bin
bit run --project examples/blobput/bit.project --locked --offline -- notes.db 附件 data.bin 空值 --null
bit run --project examples/blobget/bit.project --locked --offline -- notes.db 附件
bit run --project examples/blobget/bit.project --locked --offline -- notes.db 空值
```

三次分别输出 `2`、`blob AP8=` 和 `null`。重复的键、文件读取错误或提交时的锁冲突会使整笔回滚。第一笔失败时，在事务中创建的表也会回滚。程序使用 `BEGIN IMMEDIATE`，遇到其他写者立即报告 SQLite 的错误码 5。持共享读锁也可能使 COMMIT 返回 5，原连接释放锁后可重新运行命令。

## 共用的路径包

写入器和[独立读取器](../blobget/README.md)分别使用自己的清单和锁，都通过路径依赖引用本目录的 [sqlite 模块](sqlite/sqlite.goose)。按执行顺序，`with_database` 打开数据库，`transaction` 管理一笔写入，`with_statement` 准备第一条 SQL 语句并将语句借给回调。回调返回 `Status`，包在 finalize 或其他 SQLite 调用覆盖错误消息之前保存错误文本。提前退出也执行已登记的清理。回调的数据库和语句只在作用域内有效，原生句柄的有效期由 FFI 调用者保证。若外部 C 调用仍持有语句，关闭报告 BUSY 并请求 SQLite 在最后一个语句释放后回收连接。

[写入循环](main.goose)在语句回调内部使用 `sqlite::steps`。把每个要检查的操作传给 `sqlite::require_ok`，首次失败就把原始状态交还语句回调，后续操作不再求值。回调结束后仍能报告回滚和关闭失败。每层回调都有自己的错误返回边界，外层要检查内层的 `Status` 或将其作为最后一个表达式直接返回。查询用 `sqlite::step` 区分行与结束，写入用 `sqlite::step_done` 检查语句已执行完毕。

连接和语句都借用回调所在作用域的线性所有者。编译器会拒绝把它们保存在全局数组中。升级时保留工程锁，同步更新路径包并重新编译。原先直接使用 `db.handle` 或 `s.handle` 的 C 调用方可在回调内使用 `db.owner.handle` 或 `s.owner.handle`。取出的整数不再携带借用信息，不能在作用域外继续使用。

写入使用 `sqlite3_bind_text`、`sqlite3_bind_blob` 和 `SQLITE_TRANSIENT`，SQLite 在绑定调用结束前复制缓冲区。每行结束后执行 reset 与 clear_bindings。空 BLOB 用 `sqlite3_bind_zeroblob(..., 0)` 绑定。读取先检查列类型，在语句还有效时拷贝二进制结果。实现使用当前四个 64 位工具链的指针 ABI，加载 Windows 的 `winsqlite3.dll`、Linux 的 `libsqlite3.so.0` 或 macOS 的系统 SQLite。[SQLite 绑定](https://www.sqlite.org/c3ref/bind_blob.html) · [列值的生命周期](https://www.sqlite.org/c3ref/column_blob.html) · [事务](https://www.sqlite.org/lang_transaction.html) · [rusqlite 的语句接口](https://github.com/rusqlite/rusqlite/blob/master/src/statement.rs) · [SUNB-40](https://multica.ai/sunbit/issues/01a25f16-b6e5-795d-9f7c-16479bc85d86)

`python3 test/sqlite_batch_cli.py --exe build/bit` 从空缓存按原锁构建。Python 的独立连接核对存储类型与字节、持读锁或写锁、并在事务失败后检查行数。另一个消费程序在 bind 后改写原缓冲区，在 finalize 后读取副本，并通过 SQLite API 确认语句已释放、事务已退出。[验收脚本](../../test/sqlite_batch_cli.py)

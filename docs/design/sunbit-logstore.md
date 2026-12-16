# logstore 导入与查询的约定

[Multica SUNB-91](https://multica.ai/sunbit/issues/01a278bc-60bd-79c3-9c43-38a500671d93) · 2026-12-16 · Sunbit 0.1 源码 · macOS arm64 系统 SQLite 3.50.6

## 从日志到可重复的查询

[logq](../../examples/logq/query.goose) 适合对输入扫描一次。需要重启后多次查同一批日志时，用 [logstore](../../examples/logstore/README.md) 导入。命令行负责参数、退出码和输出。独立 [store 工程](../../examples/logstore/store/bit.project) 拥有输入规则、固定表结构、事务和计数查询。系统 SQLite 的加载、绑定和作用域清理由 [sqlite 包](../../examples/blobput/sqlite/sqlite.goose) 负责，包仍能单独锁定和测试。

[Simon Willison 的日志导入实例](https://til.simonwillison.net/cloudrun/tailing-cloud-run-request-logs)和 [sqlite-utils 3.38](https://github.com/simonw/sqlite-utils/blob/3.38/sqlite_utils/cli.py#L1051)展示了按行导入、批量插入和按数据选择列的做法。这里仅查询 `level`，采用固定列和一条重复使用的 INSERT。任意新增字段不触发表结构变化。这样可以原样保留重复键，避免 Python、SQLite JSON 扩展及动态建列的依赖。

[Champagne Gareau 和 Lemire 的 VLDB 2026 论文](https://www.jaelgareau.com/en/publication/gareau_lemire-vldb26/)研究了连续 JSON 文档的并行解析。本例需要准确定位第一个错误并按源顺序提交。先使用标准库 [records](../../stdlib/records.goose) 分隔和 [json](../../stdlib/json.goose) 解析。文件按 64 KiB 读取，复用 1 MiB 的行缓冲区，另有单行解析树、解码字符串和 SQLite 占用。上限适用于行内容，不代表进程内存上限。超长行、空行、无效 UTF-8、非对象和 JSON 语法错误都使本次导入失败。

## 为什么按字节存储级别

`logstore_events.record` 以 TEXT 保存去掉 LF 或 CRLF 的原始行。仅第一个 `level` 成员为字符串时，把解码字节存入 `level` BLOB 并建立索引。空字符串对应零长度 BLOB，缺失和其他类型对应 NULL。查询使用相同的 BLOB 绑定。即使解码后含零字节，`error\u0000tail` 也不会匹配 `error`。SQLite 对包含零字节的 TEXT 表达式有[未定义行为限制](https://www.sqlite.org/c3ref/bind_blob.html)。命令行参数不能携带零字节，库的切片参数可以。总数用 `count(*)`，保证缺失值也被统计。

## 写入与清理

1. `BEGIN IMMEDIATE` 后建表、建索引并准备 INSERT。等待慢输入时持续占用写事务，适用于本地文件和单写者。打开前进行下述文件检查。
2. 对每个对象绑定两列，执行并检查直接变更行数，然后重置语句和绑定。触发器 [RAISE(IGNORE)](https://www.sqlite.org/lang_createtrigger.html#the_raise_function) 可能使语句完成但跳过该行。用 [sqlite3_changes](https://www.sqlite.org/c3ref/changes.html) 检查单行 INSERT，零行也按失败回滚。该数值不包含触发器内部的附带改写，应使用本应用管理的表。
3. 先关闭输入、释放语句，再尝试提交。[SQLite 提交失败](https://www.sqlite.org/lang_transaction.html)后若事务仍打开，由现有 `transaction` 回滚。关闭数据库后向调用方返回结果。读入或写入失败时保留首次错误。输出失败发生在提交之后，不能撤销事务。

## 文件别名与 SQLite 辅助文件

2026-12-16 审计在 4dca2944 复现了两种输入丢失。把空文件用不同路径或硬链接同时传给两项参数，会将输入变成数据库。若把输入命名为数据库名加 `-journal` 或 `-wal`，即使导入失败，SQLite 也可能已经移除了该文件。[SQLite 辅助文件规则](https://www.sqlite.org/tempfiles.html)与 [3.50.4 pager](https://github.com/sqlite/sqlite/blob/version-3.50.4/src/pager.c)说明了这些名字的用途。

参照 [CPython 3.14 的同文件与管道检查](https://github.com/python/cpython/blob/v3.14.0/Lib/shutil.py)和 [Go 1.25 的 SameFile](https://github.com/golang/go/blob/go1.25.0/src/os/types.go)，在创建或打开数据库前比较普通文件身份。末级链接、管道、目录和检查错误均拒绝。导入检查数据库与 `-journal`、`-wal`、`-shm`，新库已有辅助文件时停止。既有库允许 SQLite 恢复自己的辅助文件。只读查询要求数据库为现有普通文件。使用 [POSIX 不跟随末级链接的元数据](https://pubs.opengroup.org/onlinepubs/9799919799/functions/lstat.html)及 [Windows 文件标识](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/ns-fileapi-by_handle_file_information)，ReFS 标识可能保守误判。检查与打开分步执行，要求调用方保证期间路径稳定。原锁可用，需同时更新 `bit` 和标准库。

## 读取结果的边界

[rusqlite 0.40.2 的 ValueRef](https://github.com/rusqlite/rusqlite/blob/v0.40.2/src/types/value_ref.rs#L37)以借用区分存储类型，[CPython 3.14 的游标](https://github.com/python/cpython/blob/v3.14.0/Modules/_sqlite/cursor.c#L375)把列转为调用方可持有的值。Sunbit 的 Statement 只在回调内有效，输出整数和字节独立保存。每次通过 [sqlite3_data_count](https://www.sqlite.org/c3ref/data_count.html) 检查有无当前行，再核对列索引与存储类型。按 [SQLite 列访问顺序](https://www.sqlite.org/c3ref/column_blob.html)取 TEXT 指针和字节数，在下一次 step、reset 或 finalize 之前完成限长复制。空串、NULL、类型错误、越界、无行和超限的行为见[包接口](../../examples/blobput/sqlite/README.md#reading-typed-columns)。BLOB 的范围错误仍为 25，诊断区分无行与越界。

## 复验

```sh
python3 test/logstore_cli.py --exe build/bit
python3 test/sqlite_package.py --exe build/bit
python3 test/sqlite_batch_cli.py --exe build/bit
python3 test/logq_cli.py --exe build/bit
```

第一条命令在临时目录重建五份锁、逐字节比对，并用 `projtest` 测试应用和库。JIT 与原生的 `-O0` 和 `-O2` 均用独立进程重查，对照 `logq` 和 Python SQLite 的原始行。注入坏行、触发器拒写和静默跳过、共享读锁导致的提交失败，再开排他事务验证原数据。给脚本加 `--examples /path/to/package/examples` 并使用同包的 `bit` 可以验证解包后的源码。后面三条命令复验 Git 包、旧消费者、语句与连接回收、原有日志查询行为。

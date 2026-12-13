# blobget 读取 SQLite BLOB

`blobget DATABASE KEY` 以只读模式重新打开数据库，按参数化文本键读取一行。SQL NULL 输出 `null`，BLOB 输出 `blob ` 和标准 Base64 编码。空 BLOB 的前缀后面直接换行。找不到键时退出 3。数据库错误、非 BLOB 列值或超过 16 MiB 的值退出 1。数据库不存在时保留原路径状态。

在仓库根目录运行 `bit build --project examples/blobget/bit.project --locked --offline -O2 -o blobget` 可生成独立程序。工程锁中的路径指向写入工程下的共享包，单独复制两个工程时保留它们的相对目录位置。[写入、重试与端到端示例](../blobput/README.md) · [SQLite 包源码](../blobput/sqlite/sqlite.goose)

[查询函数](main.goose)只在 step 返回 `sqlite::row` 后调用 `column_blob`，将这一列复制到调用者的缓冲区。语句释放、连接关闭之后仍能对副本做 Base64 编码。没有当前行或列号越界时，读取返回 25。重置并重新绑定后，须等下一次 step 返回新行才可读列。

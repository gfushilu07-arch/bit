# userstore

[Sunbit 0.1 · SUNB-100](https://multica.ai/sunbit/issues/SUNB-100) 的独立 SQLite 资料库，依赖同版 userapi 和 blobput/sqlite。使用 64 位目标、系统 SQLite 3 和配套工具链。使用单独的本机测试数据库，勿指定已有业务库。

先调用 userstore::init(path) 并验证返回的状态。该函数在事务中创建 users 表并准备读写语句，已有表缺列时启动失败。这里没有自动迁移和完整性检查。userstore::execute(path, command, wait_ms) 每次在调用线程打开连接，返回业务回复和独立的 SQLite 状态。需要复用连接时，在 sqlite::with_database 的作用域内使用 userstore::apply(db, command, out)。只使用状态码为零的结果。连接、语句和 SQLite 返回的地址不进入消息队列。

读取按 ID 查询。创建、修改、删除在 BEGIN IMMEDIATE 内依次检查前置条件、绑定参数、写入、核实实际影响和回读结果。版本只在成功更新时加一，溢出和旧版本均产生冲突。写入被触发器忽略或改写时回滚。操作失败、提交失败或清理失败时不交付暂存的成功结果。锁等待只限制 SQLite 的忙处理时间，应用仍需单独控制总期限和回收。

从仓库根目录运行以下命令。

~~~sh
bit test --locked --offline --project examples/userstore/bit.project
python3 test/user_store.py --exe build/bit
python3 test/sqlite_batch_cli.py --exe build/bit
python3 test/sqlite_package.py --exe build/bit
~~~

独立客户端用同一个版本争写，检查一项成功和一项冲突。事务故障用持有写锁与持有读锁区分开始失败和提交失败。另测 Unicode、引号、真实落库类型、触发器干预、重启和删除。

[SQLite 事务](https://www.sqlite.org/lang_transaction.html)和[直接变更计数](https://www.sqlite.org/c3ref/changes.html)说明了写入者的限制及触发器副作用的计数范围。对照 [SQLx 0.8.6 的 SQLite 工作线程](https://github.com/launchbadge/sqlx/blob/v0.8.6/sqlx-sqlite/src/connection/worker.rs)，保留线程内访问和显式事务边界。现有 SQLite 包只增加有符号整数参数绑定，旧工程按原锁复验。

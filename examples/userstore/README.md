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

## 线程内复用连接

[SUNB-104](https://multica.ai/sunbit/issues/SUNB-104) · 对照 [SQLx 0.8.6 的工作线程](https://github.com/launchbadge/sqlx/blob/v0.8.6/sqlx-sqlite/src/connection/worker.rs)、[SQLite 的忙处理](https://www.sqlite.org/c3ref/busy_timeout.html)和[事务状态](https://www.sqlite.org/c3ref/get_autocommit.html)。在 `with_session` 回调内调用 `execute_until`。返回值表示这个连接是否可以继续借出，业务结果从输出参数读取。SQL 失败或无法确认自动提交状态时必须退出连接作用域，随后用新连接继续服务。工作线程只传递值，数据库借用一直留在所属线程。

[服务](../userd/work.goose)从接收请求开始使用绝对单调期限。排队和打开连接花掉的时间从余量中扣除，SQLite 每次忙等待至多 2500 毫秒。已过期的任务不执行 SQL。写操作在事务内检查期限和取消消息，收到取消即回滚。取消若发生在这一检查之后，提交仍可能成功。忙等待限制和协程取消都无法强行中断已经进入的宿主调用。直到实际返回才释放线程；停机时等待连接作用域退出。

`python3 test/user_service.py --exe build/bit` 在隔离副本中加入两个有界同步屏障。队列中取消的编号 2 没有被送入工作线程，提交前取消的编号 1 回滚，提交后放弃应答的编号 3 与后续编号 4 均可查到。另一个进程通过触发器令一次更新失败。写线程借用 4 次、打开并关闭 2 次、弃用 1 次，只读线程借用 2 次、只打开并关闭 1 次。最终独立读取数据库，并验证排他锁与完整性。

### 读写会话和锁

[SUNB-107](https://multica.ai/sunbit/issues/SUNB-107) 的争锁复验中，macOS arm64 在同一进程混用只读和读写描述符时，观测到对只读描述符的 `F_OFD_SETLK` 写锁失败，系统返回 EBADF，SQLite 返回 [3850 SQLITE_IOERR_LOCK](https://www.sqlite.org/rescode.html#ioerr_lock)。不能将它当作一般忙等待或直接重发写入。

服务先完成初始化。常驻会话统一用 [SQLITE_OPEN_READWRITE](https://www.sqlite.org/c3ref/open.html) 打开已有库，不自动新建。读会话借出前设置并读回 [PRAGMA query_only](https://www.sqlite.org/pragma.html#pragma_query_only)，未生效时拒绝借出。这个开关约束受信任应用的普通 SQL 写入，不是操作系统只读权限。单独用 `sqlite::with_database(path, false)` 打开只读文件的行为保持不变。`test/user_store.py` 验证数据库缺失时不开新文件、读会话 DELETE 被拒绝。服务争锁测试同时验证写入顺序和读请求进度。

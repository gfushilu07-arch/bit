# userd 本机用户资料服务

[Sunbit 0.1 · SUNB-101](https://multica.ai/sunbit/issues/SUNB-101) · [接口和数据边界](../userapi/README.md)

使用虚构用户验证一个可写的后端。服务仅绑定 IPv4 回环地址。同机程序可以读写和删除记录。没有身份认证、访问隔离或 TLS，请勿转发端口、导入真实用户资料或使用已有业务库。网络请求不能选择数据库路径。

## 运行

需要 64 位目标、系统 SQLite 3、同版 Sunbit 工具链及构建原生程序的 C 编译器。从仓库根目录构建并指定一个独立的测试数据库。

~~~sh
bit test --project examples/userd/bit.project --locked --offline
bit build --project examples/userd/bit.project --locked --offline -O2 -o userd
./userd users-test.sqlite
~~~

只有建表、准备 SQL 和监听全部成功才打印 READY 与端口。将下面的端口改为实际输出，在另一个终端试用。

~~~sh
base=http://127.0.0.1:8123
curl -i "$base/health"
curl -i -H 'Content-Type: application/json' -d '{"id":7,"name":"李明"}' "$base/users"
curl -i "$base/users/7"
curl -i -X PUT -H 'Content-Type: application/json' -d '{"name":"李华","version":1}' "$base/users/7"
curl -i -X DELETE "$base/users/7"
~~~

也可以使用独立的 [userctl](../userctl/README.md) 执行这些操作，并检查版本冲突和写入结果未知时的退出码。

每次创建指定 ID，重复创建会拒绝。修改时提交上一次读取的版本，冲突时重新读取。收不到响应时用同一个编号查询，写入可能已经提交。DELETE 无正文，成功返回 204。

## 运行边界和复验

默认顺序处理 HTTP/1.1 请求。每条连接最多 16 次，空闲上限 1 秒，连接寿命 30 秒，客户端可显式请求关闭。POST、PUT 接收定长或[分块正文](../http1server/README.md)。最多同时处理 4 个客户端。[工作池](../workpool/README.md)用一个写线程和一个只读线程，每个线程独占一条按需打开的 SQLite 连接和一个排队位置。同类请求占满两个位置后继续提交会返回 503。健康检查不占数据库名额。执行器只接收有界的结果。从请求首字节起的期限为 4000 毫秒，数据库忙等待上限为 2500 毫秒。超时只取消观察，工作线程真正完成本项调用后才归还名额。底层调用若始终阻塞，停机可能等待该调用。

Ctrl+C、POSIX SIGTERM 或 Windows 控制台 Ctrl+Break 请求停止。也可在数据库路径后指定正整数连接数，用于有限测试。可选 --trace 向标准错误输出数据库任务的 START 和 QUEUE 编号。--db-stats 在退出时为各线程输出 DB、线程编号（0 写、1 读）、打开、借用、归还、弃用、关闭次数。建表检查的短连接独立于这组计数。STOP 后七个数字依次为已接受连接、已结束处理、已启动任务、已回收任务、丢弃结果、峰值处理数、峰值在途任务。进程退出前核对启动和回收数。

~~~sh
python3 test/user_contract.py --exe build/bit
python3 test/user_store.py --exe build/bit
python3 test/user_service.py --exe build/bit
~~~

[协议测试](../../test/user_contract.py)固定预期 HTTP 字节和数据库变化。[存储测试](../../test/user_store.py)用独立事务制造争写和提交错误。[服务测试](../../test/user_service.py)用真实回环 HTTP 跨进程重启、持锁阻塞、检查健康和过载，再主动放弃读取写入结果并复查数据库。三者都使用临时目录。另见[短连接测量](../../bench/userd/README.md)。

### 数据库线程异常退出

[SUNB-118](https://multica.ai/sunbit/issues/01a29293-815b-7844-bc72-0acfbe8e72a0) 修复了替代线程执行旧命令的问题。在 `b8ef46bc` 的临时副本中让首个写线程在取件前中止，创建 91 号用户返回 504，再创建 92 号用户时连接断开，数据库中却出现了 91 号用户。进程内的类型队列在工作线程退出后仍然存在。

现在执行器观察到退出后，先检查已入队的回复，再结清票据。若没有回复，返回 504 和 `outcome_unknown`，日志记录 `Effect.Unknown`。执行器用[工作池的类型化回收接口](../workpool/README.md#异常退出和替换)移除未读取的请求和停止标记，随后才允许新线程接单。读写线程分别清理，均不自动重放旧请求。应用仍须查询写入结果，线程退出前已经提交的事务可能有效。

停机时，`--db-stats` 只包含正常交回统计的末代线程。若有线程中止，服务回收两条通道，日志可写时以 `worker_failed` 结束，退出码为 1，不输出成功标记 `STOP`。工作线程在持有原生资源时中止可能绕过回调清理，服务不能据此确认连接已关闭或事务已回滚。

复验用 `test/user_service.py`。测试在隔离副本中替换首代线程，验证写入 91 未生效、92 只写一次、读取恢复和停机事件。另一组在提交并发布回复后、通知进度前退出，验证客户端仍收到 201。运行 `python3 -I test/user_packages.py --exe build/bit` 可用离线 Git 包重复验证。更新时一起升级 `userd` 和 `workpool`，路径依赖的锁和数据库结构不变。回退时先停服并核对结果未知的请求，恢复成套源码和锁。旧版仍有重放风险。

## 配置与观察

[SUNB-107](https://multica.ai/sunbit/issues/SUNB-107) · 使用自己可控的临时目录。先准备 UTF-8 JSON 对象（最多 16 KiB），例如保存为 demo.json。

~~~json
{"clients":2,"requests":8,"idle_ms":1000,"request_ms":4000,"connection_ms":30000,"label":"本机试用","log":"first.jsonl"}
~~~

~~~sh
./userd users-test.sqlite --requests 4 --config demo.json
~~~

命令行覆盖文件，文件覆盖默认值。上例每条连接最多四次。选项为 `--clients`（1–4）、`--requests`（1–16）、`--idle-ms`、`--request-ms`、`--connection-ms`（均为 1–60000 毫秒）、`--label`（最多 64 个 UTF-8 字节）、`--log`。相对路径从运行目录解析。字段未知、重复、越界或路径无效会在监听和初始化数据库前报错，退出码 2。连接和本次请求中较早的期限也约束数据库工作。

默认标签为空，日志关闭。启用日志必须指定新的 .jsonl 文件，重新启动时请换名。执行器同步追加一行一个 JSON 对象，每次核对文件身份。仅适合可信目录和低负载，核对和追加之间仍可能发生路径替换。日志失败会停止服务，等待工作线程回收后以非零状态退出。已经提交的更改仍然有效。

- `GET /health` 检查 HTTP 服务是否存活。`GET /ready` 在有数据库任务排队时返回 503，不发起 SQL 探测。
- 参考 [tower-http 0.6.6 的请求编号](https://github.com/tower-rs/tower-http/blob/tower-http-0.6.6/tower-http/src/request_id.rs)，每个进程从 1 生成新的 `X-Request-Id`，忽略客户端同名字段。按日志文件和 id 关联事件。
- `request` 记录 UTC 时间、标签、路由模板、状态码（尚未生成时为 0）、单调耗时与排队纳秒数、交付结果和数据库状态。日志不收集请求正文、原始路径或凭据。请勿在标签中放入私密信息。
- `Effect.Pending` 表示工作尚未返回。超时或停止后，用同一 id 的 `settled` 核实最终提交或回滚。未知状态需重新查询。信号停机时 `stopping` 报告执行和等待数，两个工作线程正常退出后记录 `drained`。异常退出见[数据库线程异常退出](#数据库线程异常退出)。

运行上文的服务测试可复验这些行为，包括并发、写锁、提交后超时、日志被替换和停止通知。故障屏障只插入临时副本。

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

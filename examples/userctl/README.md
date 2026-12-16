# userctl 本机用户资料客户端

[SUNB-108](https://multica.ai/sunbit/issues/SUNB-108) · 独立的 Sunbit 工程。直接依赖 [userapi](../userapi/README.md) 和 [httpclient](../httpclient/README.md)，后者带入 HTTP/1.1 与 URL 两个包。构建客户端无需 SQLite 和 TLS。仅使用合成资料。调用目标固定为本机 IPv4 回环地址，端口不预设。

在仓库根目录用同一套工具链编译，在第一个终端启动服务。需要系统 SQLite 3 和可供 bit 使用的 C 编译器。为数据库和日志选用干净的可写目录。

~~~sh
bit build --project examples/userctl/bit.project --locked --offline -O2 -o userctl
bit build --project examples/userd/bit.project --locked --offline -O2 -o userd
./userd trial.sqlite --log trial.jsonl
~~~

将下例中的 8123 换成 READY 行的端口。另一个终端执行以下命令。

~~~sh
./userctl 8123 health
./userctl 8123 ready
./userctl 8123 create 7 李明
./userctl 8123 get 7
./userctl 8123 update 7 1 李华
./userctl 8123 update 7 1 李明
./userctl 8123 delete 7
~~~

创建返回 `201 {"id":7,"name":"李明","version":1}`。第一次更新得到版本 2，第二次使用旧版本返回 `409 {"error":"version_conflict"}`。删除只输出 204。停止服务用 Ctrl+C。重启可沿用数据库路径，日志文件名需要换新。

| 退出码 | 含义 |
| --- | --- |
| 0 | 状态和规范响应字节验证通过 |
| 1 | 请求失败、服务拒绝、读取结果无效或输出失败 |
| 2 | 本地参数无效，请求未发送 |
| 3 | 写入结果无法确认。先按原 ID 查询，核对内容和版本 |

每次调用最多一个请求，默认期限五秒，不自动重定向和重试。标准输出为状态码和可选的紧凑 JSON，错误说明送标准错误。仅接收[协议](../userapi/README.md)规定的字段顺序、转义方式和响应格式。参考 [GitHub CLI v2.82.1 的 API 命令](https://github.com/cli/cli/blob/v2.82.1/pkg/cmd/api/api.go)分开处理 HTTP 状态和命令退出结果。本工具只实现上述本机操作，HTTP 传输由源码包负责。

## 仓库外复验

~~~sh
bit test --project examples/userctl/bit.project --locked --offline
python3 test/user_packages.py --exe build/bit
~~~

[联调脚本](../../test/user_packages.py)参考 [Cargo 1.90 的 Git 修订与锁文件](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/doc/src/guide/cargo-toml-vs-cargo-lock.md)，使用临时作者仓库和精确提交。三个工程各用一个空缓存。给客户端换成删除请求接口的修订，检查失败后还原清单和锁，移走作者仓库并禁用 Git 传输。随后验证检查、测试、文档、定义跳转、JIT 和原生构建。

[客户端测试](../../test/user_client.py)分别连接真实服务和 Python 对照端。正常和业务拒绝场景通过 userctl 发送。损坏的 JSON、过长请求、错误媒体类型和不允许的方法由单独的 Sunbit 探针发送，它只依赖 HTTP 客户端及其传递依赖。对照端核对请求字节，还会丢弃写应答和送回错误编号。用独立 SQLite 连接检查重启、版本冲突和过载后的内容。执行器取消与停机见[服务测试](../../test/user_service.py)，同机对照见[测量记录](../../bench/userd/README.md)。

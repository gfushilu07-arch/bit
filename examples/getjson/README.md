# getjson 从 HTTPS 响应取一个 JSON 字段

```text
getjson HOST PORT CA.pem /PATH[?QUERY] FIELD [DEADLINE_MS]
```

对指定主机发起一次 GET。服务应返回 UTF-8 JSON 对象，并在响应后发出 TLS 关闭通知。成功时标准输出为顶层字段对应的 JSON 值，保留数值拼写、字符串引号、转义和容器内部空白，末尾另加一个换行。只在整个对象验证通过后输出。比如输入 `{"id":9007199254740993,"meta":{"ok":true}}`，查询 `id` 会输出 `9007199254740993`，查询 `meta` 会输出 `{"ok":true}`。

| 参数 | 约定 |
| --- | --- |
| HOST、PORT | 分别传入 ASCII 主机名和端口 1–65535。域名标签允许字母、数字和内部连字符。可用 localhost。暂不接收带方括号的 IPv6 字面量。 |
| CA.pem | 显式 PEM 信任根，最多 1 MiB。证书链、有效期和主机名必须验证通过。 |
| /PATH[?QUERY] | 以斜线起始的已编码路径及可选查询串，最多 8192 字节。非 ASCII 字符使用百分号编码。完整 URL、片段、空格和非法转义会报错。 |
| FIELD | 顶层键名，按解码后的字节精确匹配，不解释点路径。不区分转义后的同名键，选中键有多个匹配时报错。 |
| DEADLINE_MS | 默认 5000，范围 1–60000。参数通过后设置一次单调截止时间，涵盖读取 CA、解析主机、连接、握手、收发、关闭和解析。同步读文件和计算在阶段边界检查时间，不能抢占阻塞中的文件读取。写标准输出不受该期限控制。 |

正常返回 0，参数错误返回 2，其他失败返回 1，原因写到标准错误。不会自动跟随重定向或重试。收完正常结束的 TLS 响应后，最多跳过 8 条临时响应，要求恰好一条最终响应、2xx 状态、有正文、无多余字节。客户端从不请求字节范围，因此拒绝 [206 Partial Content](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.3.7)，即使片段碰巧是合法 JSON 也不会输出字段。按实际内容检查 JSON，未强制匹配 Content-Type。

TLS 明文总长上限为 1,114,112 字节，含全部 HTTP 元数据及临时响应。每条 HTTP 消息的头部和尾字段共限 32 KiB、100 个字段，分块开销另限 32 KiB，去除传输封装后的正文限 1 MiB。支持定长、分块和正常关闭结束。不解压缩，不复用连接。服务端若保持连接不关闭，即便已发足声明长度也会超时。这是[单次 TLS 请求包](../tlsecho/tls/README.md)的当前交付条件。

## 离线构建与运行

从仓库或解包根目录操作，保留 `examples/getjson`、`examples/http1`、`examples/url`、`examples/tlsecho/tls` 的相对位置。升级时一并替换清单和锁文件。[URL 包](../url/README.md) 校验主机和请求目标，发送时保留输入的转义和参数次序。应用和 [HTTP 解析器](../http1/README.md) 全部用 Sunbit 实现。标准库由同版 `bit` 提供。路径锁只固定目录，复制时需保留提交对应的源码。额外的本机依赖是 TLS 包的共享库。

使用本机 C 编译器、CMake 3.22 以上和已下载的 Mbed TLS 4.1.2 官方归档。配置步骤按[固定摘要](../tlsecho/tls/backend/CMakeLists.txt)校验。将第一行的归档路径换成本机绝对路径。移除该参数会让 CMake 联网下载。

```sh
cmake -S examples/tlsecho/tls/backend -B build/getjson-tls -DCMAKE_BUILD_TYPE=Release -DSUNBIT_MBEDTLS_ARCHIVE=/absolute/path/mbedtls-4.1.2.tar.bz2
cmake --build build/getjson-tls --config Release --target sunbit_tls --parallel 4
cmake --install build/getjson-tls --config Release --component client --prefix examples/getjson
bit check --locked --offline --project examples/getjson/bit.project
bit test --locked --offline --project examples/getjson/bit.project
bit build --locked --offline --project examples/getjson/bit.project -O2 -o examples/getjson/getjson
```

JIT 运行时将 `lib/` 放在应用入口旁，原生部署时将它放在可执行文件旁。macOS 使用 `libsunbit_tls.dylib`，Linux 使用 `libsunbit_tls.so`，Windows 使用 `sunbit_tls.dll`，应用文件名加 `.exe`。`--offline` 用于离线解析工程依赖，执行 GET 仍需连接服务。

假设本机 4433 端口提供测试服务，其证书由 `ca.pem` 签发，并包含 localhost 名称。以下两条命令查询同一字段。

```sh
bit run --locked --offline --project examples/getjson/bit.project -- localhost 4433 ca.pem '/value?q=a%20b' id 5000
examples/getjson/getjson localhost 4433 ca.pem '/value?q=a%20b' id 5000
```

## 自动复验与依据

源码仓库的测试使用 Python 标准库和 `cryptography>=42` 生成临时证书、启动独立回环服务，不要求已有服务或公网连接。以下以 macOS 为例。

```sh
python3 test/getjson_cli.py --exe build/bit --backend examples/getjson/lib/libsunbit_tls.dylib
python3 bench/getjson/measure.py --exe build/bit --backend examples/getjson/lib/libsunbit_tls.dylib
```

[请求目标和 Host](https://www.rfc-editor.org/rfc/rfc9112.html#section-3.2)采用直接访问源站的格式。[Go 1.25 Client.Timeout](https://github.com/golang/go/blob/go1.25.0/src/net/http/client.go#L83)、[reqwest 0.12.24](https://github.com/seanmonstar/reqwest/blob/v0.12.24/src/async_impl/client.rs#L1271) 和 [Go HTTP 超时说明](https://blog.cloudflare.com/the-complete-guide-to-golang-net-http-timeouts/)提供了跨阶段总期限的参照。这里使用 Sunbit 执行器的 `task::Instant`，沿用 Mbed TLS 后端。

[RFC 8259](https://www.rfc-editor.org/rfc/rfc8259.html#section-4)说明了重复键的互操作问题。参考 [On-Demand JSON 预印本](https://arxiv.org/abs/2312.17149)讨论的按需提取方式，应用使用标准库 `json::reader` 跳过并验证每个值，只保存选中字段值的起止偏移，避免建立整棵节点树。仍需在内存中保存有界的响应及正文。解析器使用多个动态数组，放在同步阶段，避免跨暂停点保存借用。

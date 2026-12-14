# TLS 单次请求包

[tlsecho](../README.md) 发送带长度的回显请求，[tlsprobe](../../tlsprobe/README.md) 直接发送文件。[getjson](../../getjson/README.md) 用单个截止时间完成 HTTPS 取数和 JSON 字段提取。三个工程把本目录作为名为 `tls` 的路径依赖，并使用同一份 [平台映射](tls.build)。移交时保留目录布局和对应工程锁。锁只记录路径，固定源码需要同时记录仓库提交。普通 TCP 工程无需安装 TLS 后端。

## 建立和结束一次请求

1. 调用 `let client = tls::open(host, roots, bytes, limit);`，紧接着登记 `defer tls::close(client);`，包括打开失败的路径。`client.error` 为零表示成功。后端复制主机名和请求，解析 PEM 根证书，收到明文后按需扩展响应缓冲，初次至多 4096 字节，之后按倍数增长并在 `limit` 截止。每次请求与响应分别最多 16 MiB 加 4 字节。主机名为 1–254 字节，PEM 文件最多 1 MiB，两者均不接受内嵌 NUL。
2. 在持有者作用域内执行 `task::run(tls::request(client, port, timeout_ms))` 或将任务放进其中的异步作用域。每个会话只能启动一次，连接、握手、写、读和关闭共用 1–60,000 毫秒的单调期限。已有绝对期限的应用可改用 `tls::request_until(client, port, deadline)`，其中 `deadline` 为同一单调时钟上的 `task::Instant`，由调用方设定。超时后可用 `tls::timeout_reason(client)` 查看阶段。验证使用显式根证书、有效期和主机名，握手设置 SNI。未接入系统信任库、客户端证书、CRL 或 OCSP。
3. 区分任务取消、执行器失败和正常返回的 `Result`。返回值中 `code == 0` 才代表成功，错误用 `tls::reason(code)` 解释。`transport` 保留底层 TCP 错误码，`unknown` 表示失败写入可能已交付部分密文。调用方不能据此自动重发。
4. 通过 `tls::response(client, out)` 追加完整响应。对端需发送 TLS 关闭通知，本地也要成功发出关闭通知。超限、截断或取消均不交付部分内容。此接口适用于发送完整请求后读到连接关闭的协议，尚不支持连接复用和流式双向传输。
5. 任务排空后再释放会话。取消后仍可在释放前查 `tls::progress(client)`，阶段 0–4 分别代表连接前或连接中、握手、发送、接收、关闭。`sent` 为 TLS 接受的明文字节，`received` 为已保存的明文字节。超限时保留到上限为止的进度，与 TLS 记录切分无关。即使计数达到上限，失败时也不能取出部分响应。两个计数都不能证明远端应用已处理请求。

[可运行示例](../../tlsprobe/main.goose)展示了错误和生命周期处理。仅在调用方持有线性所有者期间借用 `Client`。原始外部函数、票号和进度计数器的 C 布局是实现细节。使用 `bit doc --locked --offline --project examples/tlsprobe/bit.project --package tls request` 可查看接口。

## 单独构建后端

使用包含 SUNB-68 与 SUNB-69 的工具链、CMake 3.22 或更高版本、本机 C 编译器和 [Mbed TLS 4.1.2 官方归档](https://github.com/Mbed-TLS/mbedtls/releases/tag/mbedtls-4.1.2)。[构建文件](backend/CMakeLists.txt) 将加密实现静态链接到可选的共享库，校验归档 SHA-256 为 `392215e5e4846df04e2f4c4516079303bd73edde837d8f3e68fb4d4d7ddf0126`。以下命令从仓库或解包根目录离线构建，归档路径需换成本机绝对路径。省略该参数时 CMake 联网取得归档。`bit --offline` 只约束 Sunbit 工程依赖。

```sh
cmake -S examples/tlsecho/tls/backend -B build/tls -DCMAKE_BUILD_TYPE=Release -DSUNBIT_MBEDTLS_ARCHIVE=/absolute/path/mbedtls-4.1.2.tar.bz2
cmake --build build/tls --config Release --target sunbit_tls --parallel 4
cmake --install build/tls --config Release --component client --prefix examples/tlsecho
cmake --install build/tls --config Release --component client --prefix examples/tlsprobe
```

| 目标 | 使用的同步原语 | 相对部署位置 |
| --- | --- | --- |
| macOS arm64 或 x64 | pthread | `lib/libsunbit_tls.dylib` |
| Linux x64 | pthread | `lib/libsunbit_tls.so` |
| Windows x64，MSVC | SRWLOCK | `lib/sunbit_tls.dll` |

`bit check` 和编译时可以没有后端。运行遇到 `cannot load tls` 时，按诊断中显示的路径安装同架构库并核对其依赖。JIT 以应用入口目录为准，原生运行以可执行文件目录为准。遇到缺少 `sunbit_tls_*` 符号时，使用与当前源码配套的后端重新构建和安装。早期回显示例的共享库与本版接口不兼容。

## 隔离和清理

[Go 1.25 的 Conn](https://github.com/golang/go/blob/go1.25.0/src/crypto/tls/conn.go) 将连接状态放在实例内。[OpenSSL 3.5 的内存 BIO](https://docs.openssl.org/3.5/man3/BIO_s_mem/) 可以分离网络 I/O，但写入普通内存 BIO 时缓冲可增长。这里沿用 [Mbed TLS 4.1.2 的非阻塞接口](https://github.com/Mbed-TLS/mbedtls/blob/mbedtls-4.1.2/include/mbedtls/ssl.h)，每次连接拥有两个 4 KiB 密文缓冲。重试写入时保留参数和明文位置，只有接受了明文才推进。最后一段请求被加密库接受后立即释放本地请求副本。

[适配器](backend/client.c) 用单调票号识别会话，短期持锁访问会话表和加密库。多连接可在等待网络时交错推进，加密操作串行执行。TCP 句柄由异步任务关闭，之后 `tls::close` 释放会话、配置、证书和缓冲。按上游归档内 `tf-psa-crypto/include/psa/crypto_extra.h` 的约束，首次打开时初始化 PSA，最后一个会话释放时才清理共享密钥槽。动态库保留到进程结束，资源释放不依赖卸载回调。不要在连接仍存活时卸载或替换库。

[自动复验](../README.md#自动复验)同时运行两个应用。独立服务端在第一个连接关闭后才发完第二份响应，并在三个超时场景核对进程退出前的清理。用一条记录或两条记录发送同样的 6 字节时，4 字节上限均报告已收 4 字节，零容量时报告 0。调用方原有输出保持不变。[SUNB-69](https://multica.ai/sunbit/issues/01a26e9e-b6c6-79fc-9ed6-e2ddc932db03)

# tlsecho 验证 TLS 回显客户端

`tlsecho HOST PORT CA.pem INPUT DEADLINE_MS` 通过主机名建立 TCP 连接，验证服务器证书链、有效期和主机名，再发送文件。应用协议先发送四字节大端文件长度，再发送原始字节。服务端回送文件内容并发送 TLS 关闭通知。客户端核对全部字节和结束标记后输出十进制字节数。空文件有效，上限为 16 MiB。连接、握手、加密写入、读取和关闭共用 1–60,000 毫秒的单调时钟期限。协议或验证失败退出 1，参数错误退出 2。

## 从源码构建

当前工程与 [tlsprobe](../tlsprobe/README.md) 共享 [TLS 路径包](tls/README.md)。升级时保留该子目录和新锁，并重新构建共享库。需要包含 SUNB-68 和 SUNB-69 的 `bit`、CMake、C 编译器和官方 Mbed TLS 4.1.2 发布归档。下列命令在仓库根目录运行。CMake 会下载并校验归档；已有原件时，在配置命令后加上 `-DSUNBIT_MBEDTLS_ARCHIVE=/absolute/path/mbedtls-4.1.2.tar.bz2`，后续构建和测试均可离线进行。验证的 SHA-256 为 `392215e5e4846df04e2f4c4516079303bd73edde837d8f3e68fb4d4d7ddf0126`。[上游发布及摘要](https://github.com/Mbed-TLS/mbedtls/releases/tag/mbedtls-4.1.2)

```sh
cmake -S examples/tlsecho/backend -B build/tls-pilot -DCMAKE_BUILD_TYPE=Release
cmake --build build/tls-pilot --config Release --target sunbit_tls --parallel 4
cmake --install build/tls-pilot --config Release --component client --prefix examples/tlsecho
bit run --project examples/tlsecho/bit.project --locked --offline -- localhost 4433 ca.pem input.bin 5000
bit build --project examples/tlsecho/bit.project --locked --offline -O2 -o examples/tlsecho/tlsecho
```

`4433` 指向讲上述回显协议的 TLS 服务，`ca.pem` 是该服务的信任根。Windows 可用 Visual Studio 2022 的 x64 生成器，原生产物名写作 `examples/tlsecho/tlsecho.exe`。工程的 `lib/` 随 JIT 源码放置，部署原生程序时将同一目录放到可执行文件旁。三平台的共享库名分别为 `sunbit_tls.dll`、`libsunbit_tls.so` 和 `libsunbit_tls.dylib`。加密库静态链接进这个可选后端，Sunbit 编译器和其他工程均可独立构建。

## 信任与资源

命令接受最多 1 MiB 的 PEM 根证书文件，每次只信任显式提供的证书。Sunbit 执行器持有 TCP 套接字；Mbed TLS 的发送和接收回调仅操作各 4 KiB 的密文缓冲区。握手前设置必需验证和目标主机名，后者同时用于 SNI 和证书验证。收到 `WANT_READ` 时先处理已缓存的数据，再等待套接字。取消或错误会先关闭套接字，再释放 TLS 会话、配置和证书链。这个客户端的本地验证范围是服务端身份、证书有效期和签名链；系统信任库、客户端证书、OCSP 及 CRL 均未接入。

这个试点选用 Mbed TLS 4.1.2 的非阻塞回调接口和官方归档。对照过 OpenSSL 3.5 的内存 BIO 和主机名验证，它同样能与现有 TCP 执行器配合，但需要为每个平台匹配 SSL 与 Crypto 的库及头文件。rustls-ffi 还需要 Rust 后端构建工具。在三平台实测中，Mbed TLS 只需要一份验证过的源码归档和本机 C 工具链。调用者的网络期限、资源移动和取消继续使用 Sunbit 已有的 `net` 与 `task`。[Mbed TLS 客户端 API](https://github.com/Mbed-TLS/mbedtls/blob/mbedtls-4.1.2/include/mbedtls/ssl.h) · [OpenSSL 内存 BIO](https://docs.openssl.org/3.5/man3/BIO_s_mem/) · [OpenSSL 主机名验证](https://docs.openssl.org/3.5/man3/SSL_set1_host/) · [rustls-ffi](https://github.com/rustls/rustls-ffi) · [curl 8.14.1 的 CA 来源](https://github.com/curl/curl/blob/curl-8_14_1/docs/SSLCERTS.md) · [SUNB-39](https://multica.ai/sunbit/issues/01a25f16-afe5-7cfa-b191-7ea086979f6a)

## 自动复验

测试端需要带 `ssl` 的 Python 及 `cryptography>=42` 来生成临时 CA、私钥和证书。测试在回环地址上启动独立 TLS 服务，并逐一核对未知 CA、过期、名称不符、无关闭通知的截断、额外字节及三种超时。JIT 和原生各执行 `-O0/-O2`。另用无长度头的二进制请求验证独立消费者，交错运行两个会话，取消其中一个后检查另一个仍能收完响应。最后让原生产物在命令返回后等待标准输入，独立服务必须在进程仍活着时看到连接关闭。macOS 的命令如下，其他平台替换后端文件名。[测试脚本](../../test/tlsecho_cli.py)

```sh
python3 -m pip install 'cryptography>=42'
python3 test/tlsecho_cli.py --exe build/bit --backend examples/tlsecho/lib/libsunbit_tls.dylib
```

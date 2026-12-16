# 可选 HTTPS 客户端

[Sunbit 0.1 · SUNB-106](https://multica.ai/sunbit/issues/SUNB-106) · 复用 [HTTP 消息和重定向规则](../httpclient/README.md)，额外依赖 [tls](../tlsecho/tls/README.md) 与其 Mbed TLS 4.1.2 后端。编译共享库后按 TLS 包说明将其放在消费工程的 lib 目录。

`httpsclient::request(req, roots, policy)` 在执行器外调用。req 来自 `httpclient::make`，地址须使用 https。roots 是 PEM 信任根字节，policy 可省略。每次建立独立的校验证书和主机名的 TLS 会话。服务端需要正常发送 TLS 关闭通知。总明文输入上限 98304 字节。当前不跨请求复用 TLS 会话，纯 HTTP 的同源批处理只用于 HTTP。校验失败不发送请求，禁止切换协议。写入后出错的结果应由调用者复核。

在根目录运行 `python3 test/httpclient_cli.py --exe build/bit --backend /path/to/libsunbit_tls.dylib`，按平台替换共享库路径。测试使用 cryptography 生成临时 CA，验证受信任、本机名不符、不受信任、截断和读超时。原有 getjson 仍然使用独立的一次性 TLS 请求，保留单独的输入上限、字段选择和错误输出。

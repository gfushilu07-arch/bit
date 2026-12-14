# tlsprobe 原始 TLS 请求

`tlsprobe HOST PORT CA.pem INPUT` 把文件原样发送给服务端，收到完整响应后把字节写到标准输出。输入、响应和 PEM 根证书文件各限 1 MiB，网络总期限为 5 秒。服务端需自行识别请求边界，并在回复后发送 TLS 关闭通知。示例不会添加长度头或 HTTP 请求头。失败退出 1，参数错误退出 2。

从仓库或解包根目录按 [TLS 包的构建步骤](../tlsecho/tls/README.md#单独构建后端) 安装本机共享库。将下面的端口和文件换为真实测试服务的配置。

```sh
bit check --locked --offline --project examples/tlsprobe/bit.project
bit run --locked --offline --project examples/tlsprobe/bit.project -- localhost 4433 ca.pem request.bin
bit build -O2 --locked --offline --project examples/tlsprobe/bit.project -o examples/tlsprobe/tlsprobe
```

本工程和 [tlsecho](../tlsecho/README.md) 共用 `../tlsecho/tls`。原生部署时将 `lib/` 放在程序旁。Windows 可在输出路径加 `.exe`。

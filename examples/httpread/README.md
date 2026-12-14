# httpread 离线读取 HTTP/1.1 响应

从文件读取一条 GET 响应。首行输出十进制状态码、空格、已消费的协议字节数和换行，随后原样写出正文。单个文件最大 4 MiB。文件内有多条响应时只读取第一条，可根据消费量定位剩余内容。程序将文件结束当作正常 EOF。参数错误退出 2，读取、解析或输出失败退出 1。非 2xx 状态码仍然可以成功解析。

在仓库或解包根目录使用包含 SUNB-70 示例的源码和工具链。以下命令在 POSIX shell 运行。

```sh
printf 'HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\ntestnext' > response.http
bit run --locked --offline --project examples/httpread/bit.project -- response.http
bit build --locked --offline --project examples/httpread/bit.project -O2 -o httpread
./httpread response.http
```

两个程序都输出首行 `200 42`，再输出四字节 `test`，不会输出 `next`。保留同级 [http1](../http1/README.md) 目录以及两份清单和锁。原生程序没有 HTTP、TLS 或网络库的额外安装要求。

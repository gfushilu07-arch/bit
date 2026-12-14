# getjson 首次请求测量

2026-12-14 · Apple M1，macOS arm64 · [SUNB-71](https://multica.ai/sunbit/issues/01a26e9e-6302-7649-9dad-5c6bb38012b0)

按 [getjson 的构建说明](../../examples/getjson/README.md) 安装可选的 Mbed TLS 4.1.2 后端。测量使用 Sunbit 0.1.0 Release、运行时 `61e1c269807b`，原生和 JIT 均选 `-O2`。在仓库根目录运行以下命令，其他系统替换共享库文件名。

```sh
python3 bench/getjson/measure.py --exe build/bit --backend examples/getjson/lib/libsunbit_tls.dylib --runs 7
```

每次新建一个客户端进程并完成一次回环 HTTPS 请求，按轮交换后端顺序。相同的 59 字节 JSON 对象含转义键和超出双精度整数精确范围的值。逐次核对输出、错误和退出码。计时从启动客户端到退出，包含进程启动、解析 localhost、握手、接收、关闭、解析和写输出。JIT 含当次编译，原生不计事先构建。临时 CA、服务端准备和安装后端在计时外。

| 响应 | 执行方式 | 每次 HTTP 字节 | 首次请求中位数 | 进程 RSS 峰值 |
| --- | --- | ---: | ---: | ---: |
| 定长 | 原生 | 130 | 22.18 ms | 3.50 MiB |
| 定长 | JIT | 130 | 174.87 ms | 33.50 MiB |
| 分块 | 原生 | 175 | 16.04 ms | 3.52 MiB |
| 分块 | JIT | 175 | 130.51 ms | 33.45 MiB |

峰值取每组七次的最大值。进程不共享会话，文件系统和解析器缓存可能已热。样本量和本地调度差异不足以据此比较两种 HTTP 封装的速度。实际公网时间还取决于 DNS、网络和服务端。

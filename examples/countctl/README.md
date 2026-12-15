# countctl 文件字节计数客户端

`countctl PORT FILE` 把一个二进制文件发给本机 IPv4 回环地址上的 [countd](../countd/README.md)。也可以用 `countctl --address IP PORT FILE` 指定讲同一协议的 IPv4 或 IPv6 对端。服务端回复的字节数与文件一致、且回复恰好在四字节后结束时，客户端才打印十进制计数并以 0 退出。输入文件可以为空，最大为 65,536 字节。标准输出可直接用于脚本。

## 用两个终端试运行

当前源码使用 [定长读和完整写](../../docs/stdlib.md#tcp-frame-transfers)，请用同一检出的编译器和标准库构建。使用旧候选 `snapshot-10d9ee0` 时，请运行包内自带的 `examples`。该候选首次在四个平台验收了 `net::parse_ip` 和 `--address`。[候选下载](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267)

在第一个终端启动一次性服务。

```sh
bit run --project examples/countd/bit.project --locked --offline -- 1
```

在第二个终端创建三字节文件，将下例的 `12345` 换成服务端输出的 `READY` 端口。

```sh
printf abc > request.bin
bit run --project examples/countctl/bit.project --locked --offline -- 12345 request.bin
```

Windows PowerShell 可用 `[IO.File]::WriteAllBytes("$PWD/request.bin", [byte[]](97,98,99))` 创建相同文件，再执行同一条 `bit run` 命令。客户端应打印 `3`，服务端应打印 `STOP 1 0`。需要独立可执行文件时，运行 `bit build --project examples/countctl/bit.project --locked --offline -O2 -o countctl`，Windows 输出名用 `countctl.exe`。

若服务端监听 IPv6 回环地址，第二个命令末尾改为 `--address ::1 12345 request.bin`。仓库自带的 `countd` 默认监听 `127.0.0.1`。IP 与十进制端口分别传入。

从 SUNB-38 源码构建工具链和客户端后，同一个请求也可以写成 `countctl --host localhost 12345 request.bin`。系统解析器按本机配置返回候选，客户端依序连接；某个连接报错就尝试下一个。这个选项首次出现在 `snapshot-10d9ee0` 之后的开发源码中。

## 输入、输出和错误

- 客户端在连接前读取并关闭输入文件，读到第 65,537 个字节即拒绝。读取失败或文件超限不会占用服务端的连接名额。
- 每块最多 4,096 字节，`write_all` 在已知短写后继续发送余下字节。进度未知时报告已确认的前缀并停止。发送结束后只关闭写端，继续读取四字节大端计数，允许回复分段到达。服务端返回拒绝标记、错误计数、多余字节或提前关闭时，命令向标准错误报告原因并以 1 退出。
- 整个网络操作共用五秒期限，包括名称解析、所有候选地址的连接以及等待回复结束。期限耗尽退出 1。开始发送文件后发生错误，客户端会退出，避免重复发送。文件读取发生在计时之前。参数无效退出 2。`--help` 退出 0。

## 设计和复验

[SUNB-26](https://multica.ai/sunbit/issues/01a25aea-b8d1-77c1-9396-f52e1b53b5d5) 沿用 [OpenBSD 7.7 nc 的 `-N` 行为](https://man.openbsd.org/OpenBSD-7.7/nc.1)，让服务端从写半关闭识别请求边界。[Go 1.25 的 `io.ReadFull`](https://github.com/golang/go/blob/go1.25.0/src/io/io.go) 将定长数据收齐与传输分片分开。countd 协议还要求四字节后紧接 EOF，因此客户端会多读一次，并对整个交换设置期限。实现只依赖 Sunbit 的标准库。

[SUNB-32](https://multica.ai/sunbit/issues/01a25efd-6f0c-73ec-ad15-ada295b640c4) 采用严格十进制 IPv4 和网络字节序的 IPv6，覆盖压缩和末尾的 IPv4。Go 的 netip 也区分数值解析与名称解析，Rust 的 SocketAddrV6 支持数字 scope ID。libuv 的 IPv6 转换会跳过 zone 后缀；Sunbit 在标准库里显式校验并保留这个字段，解析过程无需创建执行器或加载宿主网络库。[Go 1.25 netip](https://github.com/golang/go/blob/go1.25.0/src/net/netip/netip.go) · [Rust 1.90 地址解析](https://github.com/rust-lang/rust/blob/1.90.0/library/core/src/net/parser.rs) · [libuv 1.53.0 inet](https://github.com/libuv/libuv/blob/v1.53.0/src/inet.c)

在仓库根目录运行 `python3 test/countctl_cli.py --exe /path/to/bit`。测试从空缓存离线构建独立客户端和服务端，并用另一个可控制回复的 TCP 对端检查载荷字节、分段、截断、多余字节、拒绝标记和超时。

收到第 5 个字节时，客户端已经能判定回复过长。测试对端发出 5 字节、重复的 4 字节计数或分段的多余字节后保持连接打开，要求客户端自行报错并退出。这样也避免了客户端带着未读数据关闭时，[Linux 6.12 发送复位](https://github.com/torvalds/linux/blob/v6.12/net/ipv4/tcp.c#L3089-L3095)与对端再次调用 [shutdown](https://man7.org/linux/man-pages/man2/shutdown.2.html) 的时序冲突。恰好 4 字节仍需等到 EOF 才能成功，缺少 EOF 的超时用例仍检查五秒期限。

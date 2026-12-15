# Sunbit 0.1 能用于哪些工程

[Multica SUNB-21](https://multica.ai/sunbit/issues/01a25a5b-7a62-7061-957a-339982f03333) 用独立客户端与原锁工程检验 0.1 的开发范围。以下记录区分源码回归、下载工具链实测和仍需验证的生产需求。2026-12-09 维护者决定继续 0.1，暂不进入 v1 稳定化。

## 源码与下载件的能力对照

2026-12-15 · [SUNB-63](https://multica.ai/sunbit/issues/01a26e9d-9a0c-7635-bfe5-ce7982a1acd6) · 当前候选为 [`snapshot-54c07c9`](sunbit-v1-review.md#snapshot-54c07c9-四平台验收)，本轮升级前的基线为 [`snapshot-039c79b`](sunbit-v1-review.md#snapshot-039c79b-四平台验收)。四个平台均已从下载件完成原锁工程升级和回退。归档内的文档保留打包提交时的状态，下载后的验收结果见本表和[平台日志](sunbit-v1-review.md#snapshot-54c07c9-四平台验收)。

| 场景 | `snapshot-039c79b` | `snapshot-54c07c9` 的变化与验证范围 |
| --- | --- | --- |
| 建库与查接口 | 旧工具链可以消费已锁依赖，没有 `bit doc` | [工程模式](../packages.md)支持 `bit init --lib`。建库与独立消费者通过源码 CI 和 macOS arm64 下载件加测。四平台下载件验证了标准库声明和原锁兼容。用 `bit doc` 查本工程或依赖，用 `bit doc --std path` 等命令离线查[标准包](sunbit-standard-packages.md)。[records](sunbit-records.md) 处理有界字节记录，[datetime](sunbit-datetime.md) 处理时间戳与固定偏移 |
| 网络取数 | 旧候选已验证回环 TCP 和 TLS | [TCP 定长读写](sunbit-tcp-transfers.md) 支持分块传输。[getjson](../../examples/getjson/README.md) 在一个截止时间内取回 HTTPS 响应并选取顶层字段。它与 urlresolve 共用独立的 [URL 源码包](sunbit-url.md)，四平台下载件已通过带 TLS 后端的回环测试 |
| Git 包索引 | 工程可按锁离线重建 | 源码 CI 验证 `bit search` 和 `bit info` 查询指定索引。Windows 下载件另通过长路径缓存实测。[四工程交付试验](sunbit-registry-delivery.md)用本地服务模拟主站和副本。索引只保存元数据，包源码由客户端从作者仓库获取 |
| CLI 和文件处理 | 原锁 `logq`、`packidx` 可离线升级和回退。`filecopy` 排他创建目标 | [同步 Reader](../sunbit-spec.md) 区分 EOF、零上限和读取失败，失败时保留原缓冲区。[filecopy](sunbit-error-propagation.md) 在短写、失败和取消后报告已确认的进度 |
| 测试与自动化 | `bit test --json` 输出格式 1，旧版 `projtest` 要求测试路径为字符串 | [新版 projtest](../../examples/projtest/README.md) 支持格式 1 的原始路径字节。[逐文件超时](../packages.md#testing-an-application) 配合 `--json=2` 可区分超时与程序主动退出 124。四平台新旧工具交叉复验了格式 1。两版 `projtest` 均只读取格式 1 |
| 借用与清理 | 已覆盖组合句柄解包、等待和取消 | [具名函数返回](../../test/lifetimes/named_return_roots.goose) 可借用调用方持有的切片，递归中改用局部存储仍会报错。[两个 Reader 的移交](sunbit-host-bundles-and-package-scopes.md#双-reader-的冷态移交与隐式等待) 保留先解包、逐项移交的规则 |
| C 库与 SQLite | [dbtables](../../examples/dbtables/README.md) 覆盖只读查询，`blobput` 和 `blobget` 共享路径包 | [SQLite 回调](sunbit-sqlite-scopes.md) 限制连接和语句的借用范围，分别保留操作和清理错误。[C 包生命周期](jit_backend.md#native-package-lifetime) 的验证支持显式初始化和释放，依赖头文件构造器的程序应使用原生构建 |
| 依赖交付 | 支持格式 3 的测试依赖、签名索引、显式升级和 [vendor 离线交接](sunbit-vendor.md#sunb-50-候选验收) | [六组双路径约束实验](sunbit-dependency-cache.md#两条依赖路径的复验) 完成，继续由根清单选版。精确版本 `1.4.0` 不会因另一条路径要求 `^1.6.0` 被替换。[注册表离线恢复](sunbit-registry-recovery.md) 已验证密钥交接、撤回历史、缺失源码和原锁重建，公共服务尚未部署 |
| 常驻 TCP 服务 | [countd](../../examples/countd/README.md) 覆盖有界并发、请求超时、超限输入和在途停机。TLS 另有 [tlsecho](../../examples/tlsecho/README.md) 示例 | [SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) 单独跟踪固定构建的 48 小时实机长测。短时回归和加速负载均不计作连续 48 小时，示例 TLS 客户端也不代表 countd 提供 TLS 服务 |

## 候选如何复验

[Go 1.25 的 distpack](https://github.com/golang/go/blob/go1.25.0/src/cmd/distpack/test.go) 在写出归档前检查必要成员和意外文件。[Go 工具链复现说明](https://go.dev/blog/rebuild) 还区分了功能验证与重新构建出逐字节相同的工具链。Sunbit 当前核对下载摘要、架构、原锁及程序输出，未承诺编译器可逐字节复现。

生成清单时，命名错误的归档也能得到有效摘要。参考 [Rust 1.90 的发行清单](https://github.com/rust-lang/rust/blob/1.90.0/src/tools/build-manifest/src/main.rs)按目标关联文件和摘要，Sunbit 在四台机器分别运行程序前，先在一台机器上[联合核验八份下载件](../../test/release_inventory.py)。沿用原来的 `SHA256SUMS` 格式，工作流摘要另列运行链接、提交和各目标的两个摘要。

逐个读取 ZIP 和 tar.gz 中的 `bit`、`goose`、`logq`、`packidx`。四个程序各出现一次，Unix 程序须有执行权限。读取 ELF、PE 或 [Mach-O 单架构头](https://github.com/golang/go/blob/go1.25.0/src/debug/macho/macho.go)，在 macOS 实际运行前另用 `lipo` 复核。按[打包规则](../../scripts/package_release.py)比对两个驱动的内容，并核对包内外的 `logq`。这些检查不执行下载的代码。版本自报、离线构建和跨版本行为仍由目标机实测。

先用 [`snapshot-039c79b` 的原始下载件](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464)复验，四个归档摘要均与仓库固定值一致。将 x64 下载件改名充当 arm64 并重算清单，原有摘要检查通过，联合检查拒绝。另用[回归用例](../../test/release_rollback.py)单独替换一个程序的 CPU 类型，验证错误能定位到归档里的文件。

[候选工作流](../../.github/workflows/release.yml) 用 [download-artifact v4](https://github.com/actions/download-artifact/blob/v4/README.md) 按运行编号取回旧包，再按平台核对仓库中固定的 SHA-256。启用 `compare_previous` 后缺少旧归档即失败。[重放命令](../testing.md#running-the-suite) 中的 `--require-reliability` 会从解包目录构建工具，并用两版 `bit` 和各自随包的 `projtest` 交叉验证同一工程。原锁、回退、报告、超时、进程清理、句柄、SQLite 和离线恢复均有独立断言。省略旧包只验证当前工具链，不能据此确认升级和回退。

## countd 的设计取舍

[libuv v1.53.0 TCP 示例](https://github.com/libuv/libuv/blob/v1.53.0/docs/code/tcp-echo-server/main.c) 展示按连接处理 EOF、写入完成和关闭回调。Sunbit 已封装同版本的 libuv，本例只使用公开的 `net` 和 `task` 接口，以 `defer` 登记资源清理。[Tokio mini-redis 的 server.rs](https://github.com/tokio-rs/mini-redis/blob/3d93b42bc363220f85af4fc9e1bebd35b588a4a3/src/server.rs) 独立管理监听、每个连接及关闭通知。[Tokio 的停机说明](https://tokio.rs/tokio/topics/shutdown) 把接收停止条件、通知任务、等待任务结束分开。这次在独立客户端测试中分别观察请求清理和进程退出，无需为工程增加第三方依赖。

每个已接受的 socket 明确移交给一个子任务。父任务同时等待子任务和三秒定时器，超时便取消子任务，等待作用域清理后再接受新连接。大小限制只控制计数，内存不随请求总长增长。超限时继续读取到 EOF，使正常半关闭的客户端仍能收到完整错误回复。监听句柄在服务退出时释放，主程序在执行器返回后才打印正常停机结果。

## 如何复验以及第一个运维缺口

先用[示例说明](../../examples/countd/README.md)启动本机回环服务。自动用例用同一个进程处理七个独立连接，检查每次四字节回复和 EOF、超时关闭、最后的成功请求以及退出码。它还校验原锁未改变。原生程序在清空工具路径的环境中运行。可用 `--target` 验证产物架构。

同一份工程另配已验收的 `snapshot-97d00b2`，用 macOS arm64、macOS x64（Rosetta）、Windows x64（RTX 3060 实机，MSVC 19.44）和 Linux x64（Ubuntu 22.04，WSL2，GCC 11.4）四份工具链验证。每个目标的 JIT 与原生均通过 `-O0`、`-O2`，本机源码构建也通过。独立客户端均收到预期回复和关闭，服务正常打印 `STOP 7 3`，退出 0，编译产物架构与锁文件均已核对。这是旧候选运行新项目的结果，本次没有生成新候选。

旧版服务在 macOS 和 Linux 接收 SIGTERM 后退出 -15，未打印正常路径上的 `STOP`。这个实测缺口由 [SUNB-22](https://multica.ai/sunbit/issues/01a25a77-d45c-73b1-882b-804acb2d8e47) 开发。新源码的空闲和在途停机分别要求 `STOP 0 0` 和 `STOP 2 1`，已接受请求的资源清理后才退出。[新接口、覆盖平台及复验方法](sunbit-stop-notifications.md)。

串行服务还有一个可复验的延迟问题。在 macOS arm64 原生服务上，先让一个已接受的连接不发送 EOF，再让第二个连接发送 4 字节并半关闭。第二个客户端等了 3.003 秒才收到计数，服务最终正常输出 `STOP 2 1`。[SUNB-24](https://multica.ai/sunbit/issues/01a25a9f-a400-7264-8fe4-0078062c23d8) 已实现四个连接的并发上限，慢请求未结束时其他客户端可以完成。[选择依据与实测](countd-bounded-concurrency.md)。

## Sunbit 客户端与服务端的互操作

[SUNB-26](https://multica.ai/sunbit/issues/01a25aea-b8d1-77c1-9396-f52e1b53b5d5) 增加了 [countctl](../../examples/countctl/README.md)。以下数据对应提交 `9ce3c45d` 的回环版客户端，使用 `snapshot-cad2e06` 随附的编译器和标准库离线重建客户端和服务端。Windows x64 实机、Ubuntu 22.04 / WSL2、macOS arm64 及 Rosetta 上的 macOS x64 均通过了 JIT 与原生的 `-O0`、`-O2`。每组都向同一服务进程提交空文件、5 字节二进制文件和 65,536 字节的满长文件，客户端分别打印 `0`、`5`、`65536`，服务端输出 `STOP 3 0`。独立对端还逐字节核对了请求内容，并验证客户端拒绝截断、额外数据、错误计数和缺少 EOF 的回复。原锁保持不变。`snapshot-cad2e06` 归档未随附这个客户端。

2026-12-10，源码提交 `4f5479ec` 增加了 `countctl --address IP PORT FILE`。这个版本需要带 `net::parse_ip` 的编译器和标准库。macOS arm64、macOS x64（Rosetta）及 Linux x64（WSL2）已实测 IPv4 和 IPv6 双向收发。Windows x64 实机已验证地址解析、IPv4 收发和 IPv6 连接错误。该机上的 Python 对照程序连接 `::1` 同样返回 `WinError 10013`，随后托管 Windows x64 在新候选中完成了 IPv6 成功收发，四个平台均通过包内回归。[Windows 验收记录](https://multica.ai/sunbit/issues/01a25efd-6f0c-73ec-ad15-ada295b640c4) · [归档摘要与升级回退](sunbit-v1-review.md#snapshot-10d9ee0-四平台验收)

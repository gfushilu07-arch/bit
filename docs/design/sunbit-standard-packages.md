# Sunbit 0.1 标准包的交付边界

2026-12-14 · [SUNB-83](https://multica.ai/sunbit/issues/01a272ee-311e-7520-b821-cf88c50aac11) · [接口手册](../stdlib.md) · [导入规则](../goose_spec.md#111-modules-and-globals)

用户要先判断两个问题。新工程离线运行 `bit check` 需要哪些源码？换一版编译器或本机后端时，哪些依赖需要单独验证？下面按实际交付方式回答。开发顺序与状态以 [Multica](https://multica.ai/sunbit/projects/7634060e-9eb7-403a-939a-b561f0a35fe2?tab=issues) 为准。

## 随工具链升级

当前 [stdlib/](../../stdlib) 有 27 份源码。以下分类说明模块来源，0.1 仍允许经说明的破坏性变更。内部桥接函数和存储布局不承诺稳定。

| 用途 | 模块 | 调用方要知道的边界 |
| --- | --- | --- |
| 字节、文本和容器 | `std`、`dictionary`、`slot_pool`、`slice_pool`、`regex` | 当前 UTF-8 和 ASCII 操作随 std 交付。实现辅助模块 `slice_pool_internal` 由 slice_pool 导入，应用应使用公开入口。 |
| 数学 | `math`、`vec`、`mat`、`quat` | 向量计算可以独立使用，图形后端单独选择。 |
| 编解码与摘要 | `binary`、`base64`、`csv`、`json`、`sha256` | 保留字节输入、跨块处理和错误位置的独立测试。 |
| 主机与文件 | `os`、`path`、`file`、`process` | 区分本机路径和协议文本，声明借用、资源归还、错误与平台差异。 |
| 任务和 I/O | `task`、`time`、`channel`、`stream`、`io`、`net` | 单调时钟、执行器、线性句柄及 TCP 与编译器和运行时共同验证。libuv 随工具链构建。 |
| 语言支持 | `exception`、`ffi` | 外部库和 C ABI 仍由绑定方说明。 |

标准模块使用 `import net;` 这类已有语法，本身无需单独选版。配套使用同一发行物内的 `bit`、标准库和运行时。锁文件不替代工具链版本记录。例如新 TCP 接口需要编译器识别借用与交付时机，仅拷贝 `net.goose` 不能升级旧候选。

## 单独选择与锁定

| 来源 | 例子 | 用户如何复现 |
| --- | --- | --- |
| 预选的上游包 | [src/blessed.txt](../../src/blessed.txt) 的 `gfx`、`audio`、`ui`、`physics` | 查构建配置和固定上游来源。可编入特定工具链，不能据此假定所有离线安装都含这些原生库。 |
| 独立的官方源码包 | SQLite 绑定、[TLS 客户端](../../examples/tlsecho/tls/README.md)、[HTTP/1.1 响应解析](../../examples/http1/README.md) | 先用清单中的路径依赖验证两个应用，再使用 Git 修订独立交付。精确提交、测试和变更说明一起升级。 |
| 应用 | `blobput`、`blobget`、`countctl`、`tlsecho`、`tlsprobe`、`httpread`、`getjson` | 文件大小、命令行输出、回显帧头与回复规则由应用决定，库只处理通用传输或数据契约。 |

[blobput](../../examples/blobput/bit.project) 和 [blobget](../../examples/blobget/bit.project) 使用同一个 SQLite 包。[tlsecho](../../examples/tlsecho/bit.project) 和 [tlsprobe](../../examples/tlsprobe/bit.project) 共用一个 TLS 包，各自定义传输内容。[httpread](../../examples/httpread/README.md) 使用纯 Sunbit 的 HTTP 解析包，无需安装 TLS 后端。[getjson](../../examples/getjson/README.md) 同时使用这两个路径包和标准库 json，运行时显式提供 CA。路径锁只记录相对位置，移交目录时需保留对应源码。Git 依赖用完整提交固定后，使用 `bit fetch --locked` 备齐源码，再运行 `bit check --locked --offline` 和测试。系统 SQLite 库或可选 TLS 共享库需另行提供。后端平台、构建选项、归档摘要、装载目录和释放顺序也属于可复现条件。仅使用文件、JSON 或 TCP 的项目应在没有这些可选库的环境中工作。

## 新接口如何归类

- 先检查既有接口和两个具体消费者。若能力必须与编译器检查、运行时 ABI、宿主差异一起交付，或已成为多类程序共同依赖的轻量基础，评审放入标准库。独立协议、第三方原生依赖、需要独立更新的实现优先用显式包。
- 评审需比较依赖树、离线体积、编译开销和错误可观察性。给出接口文档、可运行样例、边界负例、JIT 与原生结果。更新候选时核对归档和平台；对破坏性变更记录前后写法、最低工具链和回退组合。
- 独立包进入标准库前先检查同名导入与旧锁。退出时保留旧工具链的复现说明，提供显式依赖替代、调用修改和验证方法。版本号或版本范围不能证明替代实现兼容，升级需保留旧锁并实测。

### 取舍依据

[Rust 1.90 的 std::net](https://github.com/rust-lang/rust/blob/1.90.0/library/std/src/net/mod.rs) 提供套接字原语。[Go 1.25 crypto/tls](https://github.com/golang/go/blob/go1.25.0/src/crypto/tls/conn.go) 将 TLS 随语言分发，连接状态归属单个 Conn。Sunbit 借鉴每连接独立状态，现阶段让依赖 Mbed TLS 的客户端随包迭代。这样无需为普通 CLI 引入额外后端。[PEP 594](https://peps.python.org/pep-0594/) 记录标准库长期维护与移除的成本。[Go 团队的模块兼容性说明](https://go.dev/blog/module-compatibility)讨论导出接口变化如何影响已有调用方。[跨十个生态的依赖放大研究](https://arxiv.org/abs/2512.14739)为预印本，支持同时清点直接与间接依赖，不能代替 Sunbit 自身的测量。

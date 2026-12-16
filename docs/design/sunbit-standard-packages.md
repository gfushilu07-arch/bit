# Sunbit 0.1 标准包的交付边界

2026-12-14 · [SUNB-83](https://multica.ai/sunbit/issues/01a272ee-311e-7520-b821-cf88c50aac11) · [接口手册](../stdlib.md) · [导入规则](../goose_spec.md#111-modules-and-globals)

用户要先判断两个问题。新工程离线运行 `bit check` 需要哪些源码？换一版编译器或本机后端时，哪些依赖需要单独验证？下面按实际交付方式回答。开发顺序与状态以 [Multica](https://multica.ai/sunbit/projects/7634060e-9eb7-403a-939a-b561f0a35fe2?tab=issues) 为准。

## 随工具链升级

当前 [stdlib/](../../stdlib) 有 29 份源码。以下分类说明模块来源，0.1 仍允许经说明的破坏性变更。内部桥接函数和存储布局不承诺稳定。

| 用途 | 模块 | 调用方要知道的边界 |
| --- | --- | --- |
| 字节、文本和容器 | `std`、`dictionary`、`slot_pool`、`slice_pool`、`regex`、`records` | 当前 UTF-8 和 ASCII 操作随 std 交付。实现辅助模块 `slice_pool_internal` 由 slice_pool 导入，应用应使用公开入口。 |
| 数学 | `math`、`vec`、`mat`、`quat` | 向量计算可以独立使用，图形后端单独选择。 |
| 编解码与摘要 | `binary`、`base64`、`csv`、`json`、`sha256` | 保留字节输入、跨块处理和错误位置的独立测试。 |
| 主机与文件 | `os`、`path`、`file`、`process` | 区分本机路径和协议文本，声明借用、资源归还、错误与平台差异。 |
| 日历时间 | `datetime` | 宿主时间戳、固定 UTC 偏移和 RFC 3339。协程期限沿用 `time`。 |
| 任务和 I/O | `task`、`time`、`channel`、`stream`、`io`、`net` | 单调时钟、执行器、线性句柄及 TCP 与编译器和运行时共同验证。libuv 随工具链构建。 |
| 语言支持 | `exception`、`ffi` | 外部库和 C ABI 仍由绑定方说明。 |

标准模块使用 `import net;` 这类已有语法，本身无需单独选版。配套使用同一发行物内的 `bit`、标准库和运行时。锁文件不替代工具链版本记录。例如新 TCP 接口需要编译器识别借用与交付时机，仅拷贝 `net.goose` 不能升级旧候选。

## 单独选择与锁定

| 来源 | 例子 | 用户如何复现 |
| --- | --- | --- |
| 预选的上游包 | [src/blessed.txt](../../src/blessed.txt) 的 `gfx`、`audio`、`ui`、`physics` | 查构建配置和固定上游来源。可编入特定工具链，不能据此假定所有离线安装都含这些原生库。 |
| 独立的官方源码包 | SQLite 绑定、[TLS 客户端](../../examples/tlsecho/tls/README.md)、[HTTP/1.1 响应解析](../../examples/http1/README.md)、[GET 请求解析与响应编码](../../examples/http1server/README.md)、[URL](../../examples/url/README.md) | 先用清单中的路径依赖验证两个应用，再使用 Git 修订独立交付。精确提交、测试和变更说明一起升级。 |
| 应用 | `blobput`、`blobget`、`countctl`、`tlsecho`、`tlsprobe`、`httpread`、`getjson`、`urlresolve` | 文件大小、命令行输出、回显帧头与回复规则由应用决定，库只处理通用传输或数据契约。 |

[blobput](../../examples/blobput/bit.project) 和 [blobget](../../examples/blobget/bit.project) 使用同一个 SQLite 包。[tlsecho](../../examples/tlsecho/bit.project) 和 [tlsprobe](../../examples/tlsprobe/bit.project) 共用一个 TLS 包，各自定义传输内容。[httpread](../../examples/httpread/README.md) 使用纯 Sunbit 的 HTTP 解析包，无需安装 TLS 后端。[getjson](../../examples/getjson/README.md) 使用 TLS、HTTP 和 URL 三个路径包及标准库 json，运行时显式提供 CA。[urlresolve](../../examples/urlresolve/README.md) 独立使用同一个 URL 包，不引入 TLS。[URL 解析与 Git 升降级验证](sunbit-url.md) 说明独立交付的依据。路径锁只记录相对位置，移交目录时需保留对应源码。Git 依赖用完整提交固定后，使用 `bit fetch --locked` 备齐源码，再运行 `bit check --locked --offline` 和测试。系统 SQLite 库或可选 TLS 共享库需另行提供。后端平台、构建选项、归档摘要、装载目录和释放顺序也属于可复现条件。仅使用文件、JSON 或 TCP 的项目应在没有这些可选库的环境中工作。

2026-12-16 · [SUNB-93](https://multica.ai/sunbit/issues/01a278bc-6f9e-712b-9aa7-09f6c4a7856d) 在源码中加入 `http1server`。它复用 `http1` 的字段解析和 `url` 的主机与目标校验，应用负责连接和查询。原有 `httpread` 与 `getjson` 的锁不变。只解析请求和编码响应的独立工程不需要 TLS 或 SQLite。

## 新接口如何归类

- 先检查既有接口和两个具体消费者。若能力必须与编译器检查、运行时 ABI、宿主差异一起交付，或已成为多类程序共同依赖的轻量基础，评审放入标准库。独立协议、第三方原生依赖、需要独立更新的实现优先用显式包。
- 评审需比较依赖树、离线体积、编译开销和错误可观察性。给出接口文档、可运行样例、边界负例、JIT 与原生结果。更新候选时核对归档和平台；对破坏性变更记录前后写法、最低工具链和回退组合。
- 独立包进入标准库前先检查同名导入与旧锁。退出时保留旧工具链的复现说明，提供显式依赖替代、调用修改和验证方法。版本号或版本范围不能证明替代实现兼容，升级需保留旧锁并实测。

### 取舍依据

[Rust 1.90 的 std::net](https://github.com/rust-lang/rust/blob/1.90.0/library/std/src/net/mod.rs) 提供套接字原语。[Go 1.25 crypto/tls](https://github.com/golang/go/blob/go1.25.0/src/crypto/tls/conn.go) 将 TLS 随语言分发，连接状态归属单个 Conn。Sunbit 借鉴每连接独立状态，现阶段让依赖 Mbed TLS 的客户端随包迭代。这样无需为普通 CLI 引入额外后端。[PEP 594](https://peps.python.org/pep-0594/) 记录标准库长期维护与移除的成本。[Go 团队的模块兼容性说明](https://go.dev/blog/module-compatibility)讨论导出接口变化如何影响已有调用方。[跨十个生态的依赖放大研究](https://arxiv.org/abs/2512.14739)为预印本，支持同时清点直接与间接依赖，不能代替 Sunbit 自身的测量。

## 标准模块的公开接口与升级

2026-12-14 · [SUNB-84](https://multica.ai/sunbit/issues/01a272ee-3c38-7eee-984b-ecd8cbce8c6c)

`bit doc --std` 按编译器内的公开名称表（源码仓库 `src/stdlib_api.h`）选择限定名、字段和枚举分支。同一函数名保留所有可见重载。查 `slice_pool` 可以看到 `items`，查不到管理空闲段的 `nodes`、`tree` 和 `slice_pool_internal`。查询未收录的模块或隐藏符号返回 1，标准输出为空。工程、依赖和源码导入规则沿用原行为。旧脚本若用 `bit doc` 清点所有实现声明，应改为直接分析源码。应用解码 JSON 字符串请使用 `json::reader`、`json::read_string` 和 `json::finish`，避免依赖内部的 `decode_string`。

[逐模块目录](../stdlib-modules.tsv)记录每份 `stdlib/<模块名>.goose` 的直接原生依赖、公开声明条数和签名摘要。目标为 Linux x64、Windows x64、macOS arm64 和 x64。所有模块共用 Sunbit 运行时，JIT 使用同包的 TinyCC，原生构建使用本机 C 工具链。目录中的 `source` 表示模块自身不声明原生函数，仍可间接使用其他模块。比如 `slice_pool` 依赖 `slice_pool_internal` 的运行时分配器，`time` 和 `stream` 依赖 `task`。`libm` 表示主机数学函数，`libuv` 表示随工具链交付的异步后端。`ffi` 的外部调用仍由绑定方负责。普通工程无需安装 SQLite、Mbed TLS 或图形后端。

### 从 snapshot-039c79b 升级

2026-12-15，四个目标分别用 [`snapshot-54c07c9` 的解包件](sunbit-v1-review.md#snapshot-54c07c9-四平台验收) 和原配标准库完成以下声明对照与样例检查。共用工程在两版使用同一份锁。使用新增模块的工程回退时要恢复旧源码。

[上一候选](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464)没有 `bit doc`。用当前查询器读取它的原配源码，固定首次核准的 759 条声明摘要。新版包含 28 个公开模块、1 个内部模块和 839 条公开声明。下表计入重载、字段、枚举分支和分支字段。两版共有的接口没有检测到声明删除或签名变化。

| 模块 | 增量 | 升级与回退 |
| --- | ---: | --- |
| `path` | 11 | 新增词法路径操作。旧候选在解析导入时即报缺少模块。回退时保留原项目的路径处理。 |
| [`datetime`](sunbit-datetime.md) | 19 | 时间戳与固定偏移日历转换。回退时保留原日志代码，单调期限接口不变。 |
| [`records`](sunbit-records.md) | 10 | 文件与 TCP 共享有界字节切分。旧工具链缺少该模块时，保留原分块读取循环。 |
| `file` | 9 | 要区分零预算、EOF 和读取错误时用 `read_into_checked`，已有 `read_into` 继续可用。 |
| `net` | 28 | 定长帧可改用 `read_exact`、`write_all` 和对应结果类型。旧版仍需使用分段读写循环。 |
| `process` | 2 | 需要受管子进程时显式选择 `run_managed`。保留旧版 `run` 调用时应核对退出与清理要求。 |
| `std` | 1 | `utf8::valid` 提供严格校验。回退时保留旧校验逻辑。 |

本地 macOS arm64 使用 SHA-256 为 `33d5be6d20b9efa6f676bad23b78804a54cd4bde32c7d80c25b883e34782e82f` 的旧归档。共用工程保留旧锁，分别在新旧工具链离线检查，以 JIT 和原生的 `-O0`、`-O2` 输出 `core ok`。新接口工程用新版生成锁，旧版报 `cannot find the module path`，新版输出 `current ok`。有界记录工程在旧版报 `cannot find the module records`，新版两后端在两个优化级别均输出 `bounded ok`。日历工程在旧版报 `cannot find the module datetime`，新版输出 `calendar ok`。升级时配套替换编译器、标准库和运行时，回退时恢复旧源码与原锁。[复验命令](../testing.md)适用于后续候选，比较时应指定相应的上一版归档。

### 对照方法

参考 [Go 1.25.0 的 API 比较器](https://github.com/golang/go/blob/go1.25.0/src/cmd/api/main_test.go)按目标核对公开条目，以及 [cargo-semver-checks 0.40.0](https://github.com/obi1kenobi/cargo-semver-checks/blob/v0.40.0/README.md)比较基线与候选的做法。这里复用 `bit doc --json` 和 Python 标准库，按模块比较声明种类、限定名和签名，保留同名重载的数量，忽略注释、行号及独立声明的先后。默认表达式、推断返回类型、ABI 和行为变化无法完全由该摘要判断。[Go 团队的兼容性实践](https://go.dev/blog/module-compatibility)解释了新增接口和修改旧接口对调用方的不同影响。[CratesBump 预印本](https://arxiv.org/abs/2611.23664)研究版本增量和代码变化。本项目采用原锁和相同样例实测，版本号只用于标明比较对象。

2026-12-14 复审时，交换 `vec2<T>` 的 `x` 和 `y` 后，`float2 { 1.0, 2.0 }.x` 从 1.0 变成 2.0。原先把所有条目排序再散列，无法发现这类变化。依据 [Sunbit 的位置初始化及枚举标签规则](../goose_spec.md)和 [Cargo 对公开字段重排的说明](https://doc.rust-lang.org/cargo/reference/semver.html)，摘要现在保留每个类型内公开字段、枚举分支及分支载荷字段的相对次序，也计入显式 C 导入和导出名。这里的序号只统计可见成员，不能据此推断私有布局。旧归档先用原算法复核，再按新算法重新固定摘要，声明数与增量未变。该调整只改变验收报告和随包目录，不要求修改项目源码或锁文件。

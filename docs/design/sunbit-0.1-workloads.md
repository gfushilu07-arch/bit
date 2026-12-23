# Sunbit 0.1 能用于哪些工程

[Multica SUNB-21](https://multica.ai/sunbit/issues/01a25a5b-7a62-7061-957a-339982f03333) 用独立客户端与原锁工程检验 0.1 的开发范围。以下记录区分源码回归、下载工具链实测和仍需验证的生产需求。2026-12-09 维护者决定继续 0.1，暂不进入 v1 稳定化。

## 源码与下载件的能力对照

2026-12-23 · [SUNB-119](https://multica.ai/sunbit/issues/SUNB-119) · [snapshot-49df6ca 四平台结果](sunbit-v1-review.md#snapshot-49df6ca-四平台验收)

当前候选支持带测试模板、文件监听、源码调试和 `dev-fast`、`small`。在四个平台用 `snapshot-949caaa` 原件重建只读和可写服务。三轮只读查询均返回 2。旧版建记录，新版更新并拒绝过期写，回退后旧版读到版本 2。旧版缺少新模板、预设和调试入口，保留旧项目与原锁。调试后端见[命令手册](../command_line.md#bit-debug)。连续 48 小时长测独立验收。

### 上一批下载件的能力

2026-12-16 · [SUNB-109](https://multica.ai/sunbit/issues/01a27d3a-0afe-7a12-b70c-bff36a64c6fb) · 当时的候选为 [`snapshot-949caaa`](sunbit-v1-review.md#snapshot-949caaa-四平台验收)，回退版本为 [`snapshot-bf7427e`](sunbit-v1-review.md#snapshot-bf7427e-四平台验收)。

| 场景 | [源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690666) | [四平台候选](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542) | 使用边界 |
| --- | --- | --- | --- |
| 建库与接口查询 | 检查建库、测试、CLI 和 LSP 的结果 | 在仓库外运行 `bit init --lib`，两个路径工程和一个锁定 Git 修订的工程使用同一库。可离线查询标准库、本工程、依赖和交接目录 | 已做自动试用，尚无独立团队长期维护的证据 |
| SQLite 升级 | 验证两个应用从空缓存取得固定修订并执行事务 | 旧版生成原锁。精确版本保持 1.4.0，显式放宽范围后采纳 1.4.1，拒绝改变空 BLOB 语义的 1.6.0。恢复原锁后两版均可离线测试 | 版本号来自测试索引。真实升级应保留应用自己的数据语义测试 |
| 路径与网络取数 | 对照路径操作、TCP 分块收发、URL 解析及 HTTPS 回环 | 带 TLS 后端时，每平台的 JIT、原生在 `-O0` 和 `-O2` 各通过 27 个 HTTPS 用例。无后端时，URL 解析可独立运行，`getjson` 明确报告缺库 | TLS 库需另行构建。回环结果不覆盖公网部署、代理或长期可用性 |
| 只读 HTTP 查询 | 核对线程诊断、SQLite 事务和等待逻辑 | `logstore` 和 `logstored` 在 JIT 与原生的两档优化下每组核对 11 次计数，覆盖争用、超时、过载和重启 | 只监听回环地址，需要系统 SQLite |
| 可写 REST 服务 | 检查请求解析、常驻线程、事务、过载、取消和重启 | 移走源码仓库后离线重建服务、客户端和探测程序。JIT 和原生各通过 14 组 HTTP 对照 | 仅 IPv4 回环，使用合成数据，无身份认证 |
| 工程回退 | 检查同版对照、损坏归档和错误诊断会被拒绝 | 标准库保持 29 个模块，公开声明从 848 条增加至 850 条。`logq`、`packidx`、`projtest`、`countd`、`urlresolve` 和 `getjson` 经升级与回退均保留原锁 | 保留旧工具链和原工程。依赖升级后须另验数据兼容性 |
| Git 包索引 | 在隔离 Git 仓库覆盖签名投稿、查包和按锁离线重建 | [随包演练](sunbit-registry-delivery.md#四平台候选复验)通过镜像切换、撤回后按锁冷取和断网重建。每个平台五种来源、三个阶段，清单、锁与交付文件保持不变 | 仅使用临时回环服务。索引和两个副本只保存元数据，未开通公共站点 |

0.1 可继续用于这些场景的试用。是否扩大生产范围仍需考察 [SUNB-41 连续运行结果](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd)、实际下游需求和[稳定接口的维护范围](sunbit-v1-review.md#与-rust-对照优先补什么)。本次验收不改变 v1 决策。

### 可写服务与独立客户端

2026-12-20 · [SUNB-121](https://multica.ai/sunbit/issues/01a29329-6790-791c-9020-db854c847ee7) · 本地复验分两条路径，当时的已验收候选为 `snapshot-949caaa`。

| 验证对象 | 工程和工具链 | 通过条件 |
| --- | --- | --- |
| [当前服务](../../test/user_service.py) | 当前 `userd`、依赖和故障探针。JIT 和原生分别运行 `-O0`、`-O2` | 已发布的回复只结算一次，未领取的旧请求不重放。事务内失去写线程时，第二单保持 `NotStarted`，服务异常退出且不打印 STOP。退出后可立即取得独占锁，数据库通过完整性检查。另复验超限上传的 413 和有界关闭 |
| [工具链回退](../../test/release_rest.py) | 固定 `snapshot-949caaa` 原工程、八个依赖和全部锁。旧版、对照版、旧版使用各自的空缓存，离线构建原生 `-O2` | 同一临时库中新建用户 23，更新到版本 2，过期版本写入返回 409，回退后仍读到 `after` 和版本 2。每次停止后检查数据库和原文件。只读 `logstore` 及 `logstored` 另用冻结副本 |

两条路径均在 macOS arm64、macOS x64（Rosetta）、Windows x64 和 Linux x64（Ubuntu 22.04，WSL 2）实测。macOS 使用本地 `b95739fd` 编译器和本轮重新打包的示例。Windows 和 Linux 使用已校验的本地 `421544c0` 工具链和本轮示例副本。两份本地构建的编译器与标准库源码一致，运行时均为 `fc8df77b0efe`。本次只在 macOS 重打归档，未触发托管发行。[复验步骤](../testing.md#running-the-suite)

2026-12-16 · [SUNB-96](https://multica.ai/sunbit/issues/01a27d37-bedb-7687-907f-e3dde250eb42) · [SUNB-109](https://multica.ai/sunbit/issues/01a27d3a-0afe-7a12-b70c-bff36a64c6fb)。首次随包验收通过的版本为 [`snapshot-949caaa`](sunbit-v1-review.md#snapshot-949caaa-四平台验收)。四个平台均从原锁重建服务和客户端，并用 D07 原有的 CLI 和 HTTP 服务复核同一数据库。升级前、升级后、回退后两种查询都返回 2，锁与数据库副本逐字节不变。

此前四平台本地构建使用 `421544c0` 的应用源码，关闭预选包，随包加入本轮的复验脚本。macOS 两种架构另用 `4687e068` 验证了全部预选包。

| 使用场景 | 工具链和依赖 | 实测结果 |
| --- | --- | --- |
| [userd](../../examples/userd/README.md) | 常驻[工作池](../../examples/workpool/README.md)需要从 `aba92d20` 起配套的编译器、标准库和运行时。本批运行时为 `fc8df77b0efe`。原生构建需 C 编译器和系统 SQLite 3 | 在 macOS arm64 用上批工具链检查时，两个进度通知接口都缺失。四个目标各保留原有 29 个模块和 848 条公开声明，新增两个 io 接口，共 850 条 |
| [userctl](../../examples/userctl/README.md) | 独立工程从 `421544c0` 提供。依赖协议、HTTP 与 URL 源码包，无 SQLite 和 TLS 依赖 | macOS arm64 以上批工具链也能按原锁通过 JIT 测试和原生构建。写入结果不明时退出码为 3，按原编号查询，不自动重发 |
| [HTTP 客户端](../../examples/httpclient/README.md) | 明文请求使用独立包。HTTPS 另需[客户端后端](../../examples/tlsecho/tls/backend/CMakeLists.txt)，本轮使用 Mbed TLS 4.1.2 | macOS arm64 和 x64（Rosetta）的 JIT 和原生在 `-O0`、`-O2` 均通过[明文和 TLS 回环复验](../testing.md#replay-the-http-clients)，`getjson` 每种组合通过 27 例和三项期限检查 |

在解包目录执行 `python3 -I -B test/user_packages.py --exe ./bit`。需要 Python、Git、原生 C 工具链和系统 SQLite。脚本在不同缓存建立三个锁定到本地 Git 修订的工程，移走作者仓库后检查编译、测试、文档和定义跳转。服务只监听 IPv4 回环地址，无鉴权或入站 TLS。请使用虚构资料和临时数据库。工作线程遇到底层调用长期阻塞时，停机仍可能等待。[同机短测与适用范围](../../bench/userd/README.md)

本地解包覆盖 Windows x64、Linux x64（Ubuntu 22.04，WSL）、macOS arm64 和 macOS x64（Rosetta）。每个目标按原锁重建客户端和服务，另在 JIT 与原生模式下各运行 14 组 HTTP 对照，检查冲突、过载、取消、提交后丢失响应及重启。上批工具链在 Windows 和 Linux 用 `b90e0194` 构建，在 macOS 用 `e1967480` 构建，两者的编译器、标准库和示例源码相同，运行时均为 `c5cb2536196b`。使用上批原工程，按旧版、本批、旧版依次离线构建，`logstore` 和 `logstored` 每次均查得 2，锁文件与数据库副本字节保持不变。托管候选的回退检查使用 `snapshot-bf7427e` 的原始工程。[复验步骤](../testing.md#running-the-suite)

在 macOS 两份完整归档中，`bit toolchain` 均列出 physics、gfx、audio、ui。隔离原构建目录和预选包缓存后，每份归档核对了 151 项构建输入，按原锁重建三个消费工程，33 个示例均通过 JIT 和原生运行。客户端复验使用 `229a3881` 的测试脚本，逐次比对首次请求、重试和重定向的绝对截止时间，再独立检查超时后的连接关闭。此脚本从源码仓库运行。

SUNB-109 复审时，给 macOS arm64 包换入 x64 的 `sunbit-io.a` 或 Linux 的任一链接参数文件并重新计算摘要，旧清单检查均会通过。[归档检查](../../test/release_inventory.py)现逐个核对静态库内目标文件的名称、唯一性、格式和架构，并按系统检查两份链接参数的内容与顺序。Linux x64 必须包含 37 个目标文件，其余三个目标各 39 个。三种混包均已被拒绝。核对架构只能识别平台错配，同架构文件的来源还需对照构建作业记录的摘要，并在目标系统实际链接和运行。

### logstore 与测试工具的版本要求

2026-12-16 · [SUNB-95](https://multica.ai/sunbit/issues/01a278bc-7e7c-7f16-a919-366b5f597b90) · 首个验收通过的下载件为 [`snapshot-bf7427e`](sunbit-v1-review.md#snapshot-bf7427e-四平台验收)，对照包 C10 为 `snapshot-6196c60`。下文的本地测量使用源码 `e1967480`，未启用全部预选包。单独复制新标准库文件到 C10 无法补齐运行时支持。

| 能力 | C10 的适用范围 | 本批实现和复验入口 |
| --- | --- | --- |
| 线程参数与队列 | 已拒绝不能复制的字段 | 编译器从 `ed8f74d6` 起定位到具体字段。[诊断回归](../../test/thread_diagnostics.py)核对 19 个错误、修正后的程序，以及 CLI、JSON、LSP 的位置 |
| 工程测试 | 随包 `projtest` 默认读格式 1。C10 的 `bit test` 已能生成格式 2 | [新版工具](sunbit-projtest-timeouts.md)从 `c74ee8d4` 支持 `--file-timeout-ms`，建议使用含 `4c66117a` 快照检查的源码。可配 C10 编译器，工程锁格式不变 |
| SQLite 导入和计数 | 用 C10 检查当前工程会在 `file::Identity` 处失败 | [查询包](sunbit-logstore.md)负责数据格式与事务。文件身份检查需要 `56f25d26` 新增的标准库和运行时接口。回退时保留原工具链配套的应用源码 |
| 本机 HTTP 服务 | C10 能检查独立的 [HTTP 请求包](../../examples/http1server/README.md)，缺少线程退出通知 | [等待接口](sunbit-thread-wait.md)始于 `8979db85`，`78c19fe5` 修正观察者清理。[服务](../../examples/logstored/README.md)使用含就绪和停机修复的 `e1967480`。路由、限流、锁重试和请求期限都在应用或独立包中实现 |

macOS arm64 上，29 个标准库模块保留原有 839 条公开声明，新增 9 条，合计 848 条。以 C10 的原工程分别用旧、新、旧编译器离线构建，`logq` 两次查询输出 1、0，`packidx` 两个样本输出 12、439。`projtest` 的源码、清单、锁和格式 1 结果在三次构建中一致。新工具调用两版编译器均能读取格式 2，区分文件超时、工程超时和普通退出 124。

在解包根目录执行 `python3 test/logstore_wait.py --exe ./bit --measure` 可重做[阻塞任务短测](sunbit-thread-wait.md#本机复验)。本机 arm64 原生 `-O2` 每种组合交替跑四轮，每轮 200 次，800 个任务全部回收。表中唤醒数是空闲 100 毫秒的中位数。数据只覆盖串行提交的本地工作线程，不能推算 HTTP 并发吞吐或长期可用性。

| 负载与等待方式 | 空唤醒 | 操作/秒 | P95 毫秒 | P99 毫秒 |
| --- | ---: | ---: | ---: | ---: |
| SQLite 轮询 | 79.5 | 704.2 | 4.293 | 6.610 |
| SQLite 退出通知 | 0 | 2824.1 | 1.491 | 2.428 |
| 文件轮询 | 80 | 723.6 | 3.294 | 7.433 |
| 文件退出通知 | 0 | 5552.3 | 0.726 | 1.083 |

### 第一批候选的能力变化

2026-12-15 · [SUNB-63](https://multica.ai/sunbit/issues/01a26e9d-9a0c-7635-bfe5-ce7982a1acd6) · 下表保留从 [`snapshot-039c79b`](sunbit-v1-review.md#snapshot-039c79b-四平台验收) 升级到 [`snapshot-54c07c9`](sunbit-v1-review.md#snapshot-54c07c9-四平台验收) 时的验证范围。归档内的文档保留打包提交时的状态。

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

复审 SUNB-95 的 `517b4b02` 时，原有 48 项校验漏掉了被替换的 `stdlib/json.goose`、额外的服务测试和空对象形式的后端元数据。对照 [Go 1.25 的归档成员检查](https://github.com/golang/go/blob/go1.25.0/src/cmd/distpack/test.go)和 [Cargo 0.91 的解包验证](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/cargo_package/verify.rs)，[复验命令](../testing.md#running-the-suite)改用 `--logstore-source .` 递归核对标准库、所选工程、依赖和测试，含两份配套脚本共 84 个输入。新增构建输入会自动加入对照，包中多出的测试会被拒绝。异步后端的版本、源码摘要和许可文件与仓库中的 libuv 对照，静态库和两个链接参数文件均须存在且非空。[反例](../../test/release_rollback.py)每次重算外层摘要。

目标机用 `--require-logstore` 核对接口、诊断、超时和服务行为。只取验收脚本与夹具，所有待验证工程和标准库都来自归档。三阶段回退和超时报告检查共用严格 JSON 对照，重复字段、布尔值冒充计数及错误的数字类型都会失败。Rosetta 上曾有一次后续工程返回空报告，保留 1500 毫秒时限重跑未复现。失败时保留命令、报告和标准错误，现有证据不足以判断原因。

逐个读取 ZIP 和 tar.gz 中的 `bit`、`goose`、`logq`、`packidx`。四个程序各出现一次，Unix 程序须有执行权限。读取 ELF、PE 或 [Mach-O 单架构头](https://github.com/golang/go/blob/go1.25.0/src/debug/macho/macho.go)，在 macOS 实际运行前另用 `lipo` 复核。按[打包规则](../../scripts/package_release.py)比对两个驱动的内容，并核对包内外的 `logq`。这些检查不执行下载的代码。版本自报、离线构建和跨版本行为仍由目标机实测。

先用 [`snapshot-039c79b` 的原始下载件](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464)复验，四个归档摘要均与仓库固定值一致。将 x64 下载件改名充当 arm64 并重算清单，原有摘要检查通过，联合检查拒绝。另用[回归用例](../../test/release_rollback.py)单独替换一个程序的 CPU 类型，验证错误能定位到归档里的文件。

[候选工作流](../../.github/workflows/release.yml) 用 [download-artifact v4](https://github.com/actions/download-artifact/blob/v4/README.md) 按运行编号取回旧包，再按平台核对仓库中固定的 SHA-256。启用 `compare_previous` 后缺少旧归档即失败。[重放命令](../testing.md#running-the-suite) 中的 `--require-reliability` 会从解包目录构建工具，并用两版 `bit` 和各自随包的 `projtest` 交叉验证同一工程。原锁、回退、报告、超时、进程清理、句柄、SQLite 和离线恢复均有独立断言。省略旧包只验证当前工具链，不能据此确认升级和回退。

### 本地打包与回退记录

2026-12-21 · [SUNB-122](https://multica.ai/sunbit/issues/01a29329-81c9-7531-8e42-e317a6e63440) · 两个 macOS 归档来自同一干净提交 `a3013465e6b08077be232250aa58b273774e401f`，版本 `snapshot-a301346`，运行时 `fc8df77b0efe`。沿用 Release 配置和全部预选包。用本地缓存中核对过提交和子模块的 gfx v5（`73c71224`）及 physics（`805ad869`）构建。下表是本次产物的 SHA-256。

| 实测环境 | 工具链归档 | 独立 logq |
| --- | --- | --- |
| macOS arm64 | `2e33f43d1c12c46e93b5591041c0b2fed4817d958bf8681497e1af1ba114d941` | `3996d42ae1fc6801c301d2cc9ca3e3f194d97d74dac84242e3bf011479e83791` |
| macOS x64（Rosetta） | `262fe2c50d2084e8beac13bed66407fe3dcacb65d3e16d1cf3f1cf5bc32fb403` | `afc60a34aa74184a371adbec6b1978baf400f58c7b9d011866daaa529c9488c7` |

按[本地复验步骤](../testing.md#rehearse-one-local-build)移开源码和构建目录，在仓库外从空缓存开始。清单和工程检查只更新了 `release_inventory.py`、`release_project.py` 两个验收脚本。前者逐包核对 153 个输入和 libuv 1.53.0，再移除对照目录。后者按 [project 作业](../../.github/workflows/release.yml) 的 68 条规则取出 97 个文件，另从 `8bf32123` 导出 15 个历史工程文件。当前示例和标准库只能从解包目录读取。

- 两个平台分别用 [snapshot-949caaa](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542) 同架构原件跑升级和回退。工作池显式复制和线程未取件即退出的恢复用例在 JIT 和原生均通过。只读查询各返回 2。用新工具链将用户 23 更新为 `after`、版本 2，过期写入返回 409，旧工具链仍读到新记录，原锁不变。旧版和本版都通过 29 个标准模块、850 条公开声明的对照。
- 另用源码中的 [C 回调夹具](../../test/safety_boundaries.py)和解包的 `bit` 在两个架构上分别复验。JIT 和原生的 `-O0`、`-O2` 均通过，覆盖 9 处诊断和 8 个程序。源码 CI 与发行构建作业包含此项，解包后的工程作业不带这组源文件。
- 只有显式指定 `--local-pair` 才允许单平台两项清单。分别翻转归档的一位、换入另一架构的 `packidx`、移除 `restart_test.goose` 或 `userd/bit.lock` 均被拒绝，后三项已重算外层摘要。默认模式拒绝两项清单，复核旧候选四平台八个文件和各自的 151 个输入通过。

arm64 首轮完整通过。x64 首轮在[编译与执行共用时限](../../test/project_test_timeout.py)的用例中收到 1600 毫秒超时报告，但标准错误中没有预期的 `running`，无法确认已进入执行阶段。用同一归档和原时限单独复验通过，再从空缓存完整复跑也通过。保留原断言，首次失败原因未确定。

本轮沿用旧候选 Linux 作业的 vendor 交接包（SHA-256 为 `73783b3a54917ae90562dc3a67ce4d26f4cd4b91e234e0473ba4d552bc24c2cc`）。未重新构建 Linux x64、Windows x64，未在 Intel Mac 上运行，也未触发托管工作流。已验收候选保持 `snapshot-949caaa`。

## 仓库外的建库、升级与网络取数

[SUNB-72](https://multica.ai/sunbit/issues/01a26e9f-7136-731d-95ab-3989da610d04) 将归档成员检查和实际使用分开。[Go 1.25 的归档规则](https://github.com/golang/go/blob/go1.25.0/src/cmd/distpack/test.go#L133-L171)能发现漏装文件。[Cargo 0.91.0 的验证流程](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/cargo_package/verify.rs#L34-L78)还会把打好的包解到独立目录再编译。Sunbit 沿用现有 Git、SQLite 与 Python 测试环境，验收目录只取测试脚本和固定夹具。标准库、SQLite 安装脚本和示例由下载件提供，防止源码目录里恰好存在的文件掩盖漏装。

[应用验收](../../test/release_applications.py)用新工具链建库、运行测试、查询接口，分别从两个路径工程和一个锁定 Git 修订的工程消费。比较两版时，用旧版生成 SQLite 原锁，验证精确版本不漂移，再显式放宽范围并试用 1.4.1。测试用的 1.6.0 把空 BLOB 写成 NULL，JIT 和原生测试均须拒绝这次升级，已采用的锁保持不变。恢复 1.4.0 的原锁后，两版都要通过离线测试。同一版本的两个副本不能用来证明升级或回退。

网络检查分两次进行。打包后在解包目录外构建可选 TLS 库，用回环服务验证 HTTPS 取数、超时与重试。下载后保留默认的无后端环境。对旧工程依次用旧版、新版、旧版重建，每次使用独立缓存和输出目录。`urlresolve` 必须保留查询串的原始编码，`getjson` 必须退出 1、标准输出为空，并指明对应平台的 TLS 库。普通连接失败不能通过这项检查。[复验命令与历史版本选项](../testing.md#running-the-suite)

| 2026-12-15 验证范围 | 已观察到的结果 |
| --- | --- |
| 从 `snapshot-54c07c9` 到本地 `local-b8cd6e68` 再回退，macOS arm64 | 两版各 29 个标准模块、839 条公开声明。建库、接口查询、SQLite 升级与恢复、URL 和无后端诊断通过。单独移除安装脚本或 `datetime` 后检查失败 |
| macOS arm64 本地解包工具链另配 TLS 库 | JIT 和原生的 `-O0`、`-O2` 各通过 27 个 HTTPS 用例。URL 检查覆盖 4,674 个引用和全部 256 个字节值 |
| 仅用 `snapshot-54c07c9` 下载件复验新增检查 | Windows x64、WSL Linux x64、macOS arm64 和 Rosetta 下的 macOS x64 均通过单版本检查 |
| 托管 `snapshot-54c07c9` → `snapshot-69be123` → `snapshot-54c07c9` | 四个目标均通过独立工程检查，macOS arm64 另从下载件完成全程复验。见[编译器版本、摘要和平台日志](sunbit-v1-review.md#snapshot-69be123-四平台验收) |

## logstored 的只读查询

2026-12-16 · [SUNB-94](https://multica.ai/sunbit/issues/01a278bc-770b-77f7-972e-adc42c3370f3) · 此处记录本地源码复验。旧版 `snapshot-6196c60` 未包含这两个工程。

[导入命令](../../examples/logstore/README.md)和[本机 HTTP 服务](../../examples/logstored/README.md)在独立工程中使用同一份 logstore 路径包。CLI 保持原来的遇锁立即返回行为。服务沿用 [countd 的四个处理名额](countd-bounded-concurrency.md)和[工作线程完成通知](sunbit-thread-wait.md)。标准库无需了解 SQLite。新增的锁等待选项只存在于查询包。路由、并发预算、请求期限及停机策略由应用负责。

- [SQLx 0.8.6 的 SQLite 连接线程](https://github.com/launchbadge/sqlx/blob/v0.8.6/sqlx-sqlite/src/connection/worker.rs#L96-L110)用有界队列串行操作一个连接。这里每次查询独占线程和连接，最多两份，只复制参数和带编号的结果，避免跨线程保留 SQLite 借用。代价是每次查询都要创建线程和打开数据库。
- [Tower 0.5.2 的 LoadShed](https://github.com/tower-rs/tower/blob/tower-0.5.2/tower/src/load_shed/mod.rs#L40-L59)与 [David Yanacek 的过载处理经验](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)强调在工作积压前拒绝超量请求。[NSDI 2025 的 Rajomon](https://www.usenix.org/conference/nsdi25/presentation/xing)研究多服务调用路径的准入控制。单进程示例只借鉴区分请求成本的思路，查询满载就回 503，让仍有连接名额的健康检查绕开数据库。
- [Tokio 1.48 对阻塞调用的说明](https://github.com/tokio-rs/tokio/blob/tokio-1.48.0/tokio/src/task/blocking.rs#L103-L118)与 [SQLite 的忙等待契约](https://sqlite.org/c3ref/busy_timeout.html)给出了取消边界。HTTP 超时和线程退出分别计数。确认线程退出、结果归属和请求是否仍在等待后，才能复用该位置。停机时先关闭网络再收回尚在执行的线程。

[自动复验](../../test/logstored_service.py)在回滚日志模式下持有 [SQLite 排他锁](https://www.sqlite.org/lockingv3.html)。以查询真实返回 SQLITE_BUSY、客户端收到 504 和第二个查询再次遇锁为同步条件，避免用固定延时猜测操作顺序。macOS arm64 上 JIT 和原生的 `-O0`、`-O2` 均通过 11 组计数、回滚、锁冲突、连接满载、在途停机及重启验收，8 份工程锁保持不变。

在 WSL 2 镜像网络中，单独检查新连接是否被拒绝，连续 20 次未能区分已关闭的监听端口。在 Linux 上改为按 [socket(7) 的地址复用规则](https://man7.org/linux/man-pages/man7/socket.7.html)使用与 [libuv 1.53.0](https://github.com/libuv/libuv/blob/v1.53.0/src/unix/tcp.c) 相同的 `SO_REUSEADDR`。在第二个名额用完前，同址绑定必须报 `EADDRINUSE`，用完后必须能绑定，且首个连接仍能查询。用 `e1967480` 修复前的服务源码作反例，20 次均被拒绝，当前实现 20 次均通过。Windows 与 macOS 仍检查连接拒绝。

### 服务就绪和停止接收

复审 `179dda88` 时，用只有 record 列的表启动，旧版全表计数成功，筛选请求却返回 500。根据 [SQLite 的准备阶段](https://sqlite.org/c3ref/prepare.html)和[执行阶段](https://sqlite.org/c3ref/step.html)，启动检查现在复用实际筛选语句，只准备并释放语句，未解析出 level 列就退出。独立 CLI 的不筛选计数保持原行为。

旧版有限模式在到达连接上限后继续监听，后来的客户端能建立连接却得不到处理。对照 [Go 1.25 的 Shutdown](https://github.com/golang/go/blob/go1.25.0/src/net/http/server.go#L2986) 和 [axum 0.8.6 的关闭顺序](https://github.com/tokio-rs/axum/blob/axum-v0.8.6/axum/src/serve/mod.rs#L282)，把监听句柄的作用域放进任务组。回归先保留第一个连接，在第二个连接得到响应后发起第三次连接，同时用第一个连接查库。要求查询成功，且第三次连接明确收到拒绝。Windows 实机回环探测约 2 秒才报告拒绝，异步探测让这段等待不占用在途请求的 4 秒时限。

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

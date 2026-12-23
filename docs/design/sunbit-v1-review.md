# bit lang 0.1 版本范围与 v1 差距评估

2026-12-23 · [对标 Rust 的能力盘点](bit-rust-roadmap.md)把编译到交付的成本、运行表现和安全边界纳入同一套工程对照。扩大试用的 0.2 仍是候选方向。[SUNB-174](https://multica.ai/sunbit/issues/01a2a20a-f53c-76df-989a-ca0665a06fbb) 收集独立工程、升级与回退证据，[SUNB-13](https://multica.ai/sunbit/issues/01a25588-e266-7810-975b-1ed8c29f5c61) 保留 v1 的范围和维护责任评审。以下旧版名称按验收时的版本保留。

2026-12-09，维护者在 [Multica SUNB-12](https://multica.ai/sunbit/issues/01a25588-dccb-7991-906a-d3d2be2ec6c7) 的四平台验收通过后决定进入 **0.1**，暂不进入 v1 稳定化。维护者希望等 Sunbit 足以承担完整的开发需求后再评议 v1。CLI、解析器和文件处理是 0.1 已有证据的起点，不作为缩小 v1 目标的决定。

源码的默认产品版本为 `0.1.0`。进入 0.1 阶段时验收的候选为 `snapshot-97d00b2`。当前通过四平台验收的候选为 [`snapshot-49df6ca`](#snapshot-49df6ca-四平台验收)。没有创建 `v0.1.0` 标签或正式 Release。全新 CMake 配置采用新的默认值；从旧源码复用构建目录且未自定义版本时，可以用 `cmake -S . -B build -U SUNBIT_VERSION` 清除旧缓存值，再构建 `bit`。

| 范围 | 本轮可复验的行为 | 需要维护者界定的边界 |
| --- | --- | --- |
| 源码和标准库 | 旧版 `logq` 和 `packidx` 继续使用原源码。两个文件句柄可以组装、转交，在 `await` 前拆开并各自登记关闭。测试覆盖取得失败、提前返回、恢复与取消 | 列出首个稳定子集的类型、借用、`linear`、`take`、`defer` 和公开标准库接口。标出实验性 API、错误语义及 C 互操作的调用者义务 |
| 存储与并发 | 标准库区分宿主句柄、任务及队列。JIT 与原生对同一清理程序核对输出和退出码 | 分别说明编译器会拒绝什么、运行时检查什么，以及外部代码需要保证什么。内部帧布局、线程调度次序、资源占用和通用二进制 ABI 不在本次承诺内 |
| 工程和包 | 工程清单格式 1 与格式 3 有回归，旧应用的原锁离线可用。路径、Git 和注册表已有各自的规则 | 分别定义旧清单的读取范围、锁格式如何升级、依赖更新与撤回如何通知、能否回退。注册表服务的运营保障另行界定 |
| CLI 和 LSP | `bit` 是产品命令。独立进程同时检查 CLI JSON 和 LSP 在 UTF-8、UTF-16 下对清单、旧锁、资源移动的诊断位置。并行 `sumcheck` 保留清单顺序和退出码 | 区分命令、退出码、结构化字段和可能改善的诊断文案。机器接口的兼容策略应独立于编辑器插件 |
| 平台和交付 | 候选面向 Windows x64、Linux x64、macOS arm64/x64，各自从下载件用原生工具链离线重建 | 公布支持的 OS 和 C 工具链下限、测试频率、支持期及修复流程。跨架构编译、裸机、嵌入式、移动端和更低 OS 版本不从四个下载件推断 |

## 源码升级与回退边界

[0.1 能力对照](sunbit-0.1-workloads.md#源码与下载件的能力对照)区分已验收的下载件、本轮源码和独立长测。升级时将 `bit` 与同包标准库一起切换，保留上一套工具链、应用源码及原锁。采用新接口的工程回退时应恢复相应的源码版本。

- 通用自动化可继续使用 `bit test --json`。无法解码为 UTF-8 的路径需要能读取 `path_bytes` 的消费者。要区分超时与普通失败，直接使用 `bit test --timeout-ms 5000 --json=2`，并让接收方显式识别格式 2。[报告契约](../packages.md#reading-a-json-test-report)
- 依赖 `file::read_into_checked` 或 `process::run_managed` 的程序使用新版标准库。迁移 SQLite 示例时一起更新 [blobput、blobget 和共享路径包](sunbit-sqlite-scopes.md)，连接和语句只在各自回调内使用。
- 用 [候选重放命令](../testing.md#running-the-suite) 核对已锁工程。保留旧版编译器和同一份锁，依次运行旧版、升级版和旧版，分别比对 `logq`、`packidx` 和有限请求版 `countd`。

**本地验证范围。** 2026-12-13 在 macOS arm64 解包 `c1595519` 的本地构建，与已验收的 `snapshot-039c79b` 交叉运行。三个阶段的 `logq` 输出 1、0，`packidx` 输出 12、439，有限版 `countd` 回复 0、16、257 并打印 `STOP 3 0`，原锁均未变。两版消费者均能保留普通失败的退出码 124，均拒绝格式 2。格式 1 的字节路径由新消费者保留，旧消费者拒绝。本地构建未启用音频、图形、物理和 UI 模块。当时尚未完成四平台候选验收。

**2026-12-15 本地复验。** 在 macOS arm64 用 `1d2c1567` 构建 `local-1d2c1567`，启用全部内建包，清空编译时标准库和 TinyCC 路径。用解包件与 `snapshot-039c79b` 交叉重建，三个原锁工程的输出和锁摘要与上次一致。两种格式的 vendor 交接工程均通过离线 JIT、原生和故障恢复，未启动 Git。另用[标准库契约检查](sunbit-standard-packages.md)对照旧版 26 个模块、759 条声明和本地版 29 个模块、839 条声明。新增模块为 `path`、`records`、`datetime`。本次四平台[归档核对](sunbit-0.1-workloads.md#候选如何复验)用的是旧候选下载件。

常规编译器的基线通过后，另用全部内建模块的工具链补跑 41 个音频、图形、物理和 UI 用例，全部通过。解包件 33 个样例分别通过 JIT 和原生执行。本机 C 与 Objective-C 编译器默认的最低系统版本不同，重打包时将 SDL 的 Objective-C 目标设为本机的 macOS 27.0，两个驱动的字节均未变化。此结果只覆盖当前主机。

### logstore 本地升级和回退

2026-12-16 · [SUNB-95](https://multica.ai/sunbit/issues/01a278bc-7e7c-7f16-a919-366b5f597b90) · 使用 Apple Clang 21.0.0 构建 `local-e1967480`，清空编译时标准库和 TinyCC 路径，关闭预选内建包。macOS arm64 和 x64（Rosetta）分别解包后，核对了 48 个输入文件、异步后端和程序架构。与原始 C10 归档交叉重建 `logq`、`packidx`、`projtest`，三阶段输出和原锁一致。C10 未包含 `logstored`，也无法编译当前服务源码。要继续使用这个服务须保留新工具链，详见[版本要求和本地测量](sunbit-0.1-workloads.md#logstore-与测试工具的版本要求)。

两个目标的本地包均通过 CLI、JSON 与 LSP 诊断、两级超时及 JIT 与原生 `-O0`、`-O2` 的服务测试。每组对照 11 次计数，8 份锁保持不变。以上只记录本地预检。托管结果及下载件摘要见下文。

## snapshot-49df6ca 四平台验收

2026-12-23 · [SUNB-119](https://multica.ai/sunbit/issues/SUNB-119) · [49df6caf](https://github.com/gfushilu07-arch/bit/commit/49df6caf6bb70518ec424a0cd65c39a259ce45be) · [源码 CI](https://github.com/gfushilu07-arch/bit/actions/runs/51296584439) · [下载及回退](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716)

同一提交通过五项源码作业、四项构建与解包、汇总校验和四项工程验收。使用 `compare_previous=true`，跳过 Publish。旧版使用 [snapshot-949caaa 原包](#snapshot-949caaa-四平台验收)。本批编译器报告 `bit lang`，运行时标识为 `fc8df77b0efe`。标准库保持 29 个模块、850 条公开声明。归档文件仍以 `sunbit-` 开头。

| 平台 | C 编译器 | SQLite 版本整数 | 内层工具链归档 SHA-256 | 复验日志 |
| --- | --- | --- | --- | --- |
| linux-x64 | GNU 11.4.0 | 3037002 | `3e1be1581356051de1caa6ecab0783b2d5946f0b6b84363e0c62d0f5b79b63d1` | [解包](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716/job/158540419023) · [工程与回退](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716/job/158540421390) |
| windows-x64 | MSVC 19.44.35230.0 | 3053004 | `7cc58d3331a498f4637f07d84e662915704041d93842890896ef487d0dd12c60` | [解包](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716/job/158540498245) · [工程与回退](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716/job/158540420207) |
| macos-x64 | AppleClang 17.0.0.17000013 | 3043002 | `b401c3091d4e586d16668d2cc3dd85557366c0ae9adabf7cccb438c5110e4bcf` | [解包](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716/job/158540513062) · [工程与回退](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716/job/158540419718) |
| macos-arm64 | AppleClang 17.0.0.17000013 | 3043002 | `980076eef3f995a3a8abbf16984afb9e8f5e69012b8cf7524e4e9a93e805fd2f` | [解包](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716/job/158540419528) · [工程与回退](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716/job/158540417722) |

已复核六项 GitHub 产物的来源、大小和外层 SHA-256。`SHA256SUMS` 自身摘要为 `eff8c0eeadb6fc9ea6c5d36e583d0053a00cdb02e86f77f1ff47652cca56a344`，记录四份工具链与四份独立 `logq`。各工具链核对架构、独立程序与包内副本、153 项日志与 REST 输入及 349 个同修订文件。跨平台供应包摘要为 `86eb1d3842ba520e4d88a017b4c98200e98d71f9b90f6811abfbd4d50d1e9672`。

```text
1fbd18106d83a8420eff4618396913d29023f00fe52e37e5ce047af97c1bc442  logq-snapshot-49df6ca-linux-x64
5f5bf086bdff87b291b7903f051cbb2384c38634998be84a28c495e5f442ddf3  logq-snapshot-49df6ca-macos-arm64
c3da0cee287c0636625df65a724d797be4522317692c123de56a11f5a04548cb  logq-snapshot-49df6ca-macos-x64
1410963028f2cc78c4c69bd9725503065cfdf4eb2c8fd410e42092e031669464  logq-snapshot-49df6ca-windows-x64.exe
```

用旧版原工程和锁按旧、新、旧运行。`logstore` 与 `logstored` 均读出 2，锁和数据库副本不变。`userd` 用同一个 SQLite 文件，旧版建记录并返回 201，新版读写返回 200、200，过期写返回 409。退回旧版后返回 200，读到 `(23, 'after', 2)`。每次停机后独立核对行、独占锁与完整性。详见[复验步骤](../testing.md)与[版本边界](sunbit-0.1-workloads.md#源码与下载件的能力对照)。

四份下载件在仓库外复跑首个工程、诊断、离线测试、监听、LSP 和两种原生预设。开发机覆盖 macOS arm64、Rosetta x64、WSL2 Linux x64、Windows 11 x64。Linux GDB、macOS LLDB 读到 19、23、-4，Windows 验证 PDB 产物，交互观测仍返回 `unsupported_backend`。Intel 和其他三目标另有上表的原生托管工程验收。首次 Windows 源码作业的图形 JIT 输出差异未能稳定复现，保留原预期。macOS arm64 无运行器时的取消未计作通过。

## snapshot-949caaa 四平台验收

2026-12-16 · [SUNB-109](https://multica.ai/sunbit/issues/01a27d3a-0afe-7a12-b70c-bff36a64c6fb) · [源码 949caaaf](https://github.com/gfushilu07-arch/sunbit/commit/949caaaf2a53e3ff7f793099e0c75a2fe34d0235) · [源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690666) · [候选归档和 SHA256SUMS](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542)

同一提交通过五项源码检查、四项平台构建及解包检查、一次汇总校验和四项工程验收。工作流跳过正式发布。对照工具链为 [`snapshot-bf7427e`](#snapshot-bf7427e-四平台验收)。本次运行时标识为 `fc8df77b0efe`。标准库仍有 29 个模块，公开声明从 848 条增加至 850 条。

下载后逐一核对 GitHub 六个产物的提交、大小和外层摘要，再核对八件下载和跨平台交接文件。`SHA256SUMS` 本身的 SHA-256 为 `2e9832fcdfea9e3593a4f4010b211f81acf01afe2d72d82dd8f35c89d8278984`。各包的 `bit`、`goose`、`logq`、`packidx` 均符合目标架构，独立 `logq` 与包内副本一致。每个包核对 151 个构建与复验输入。扩大到说明、工具和其他示例后，每包共核对 342 个与提交逐字节一致的文件。

| 目标 | C 编译器 | SQLite 版本整数 | 工具链归档 SHA-256 | 平台日志 |
| --- | --- | --- | --- | --- |
| windows-x64 | MSVC 19.44.35230.0 | 3053004 | `a7153b8a834dfd02435a011284d3f6dd0e2c61ee89253d1e6526fcf355fe8ea0` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542/job/153338694550) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542/job/153363422515) |
| linux-x64 | GNU 11.4.0 | 3037002 | `5d2ba1d5cb99ec9f076bc2a3ef3d3283ec1e2d63c144f1a87a885cc5e7947d47` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542/job/153338694666) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542/job/153363422275) |
| macos-arm64 | AppleClang 17.0.0.17000013 | 3043002 | `ecabeb89cc5950d0ccd3370d58fb718a049b9e110d699c4e6b16f485124399c0` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542/job/153353868198) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542/job/153363422361) |
| macos-x64 | AppleClang 17.0.0.17000013 | 3043002 | `52726a0fdb5abc5f865736e868be1c756046384e4785e27cde8451d8e07eacd5` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542/job/153338694696) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542/job/153363422323) |

<details>
<summary>独立 logq 下载件的 SHA-256</summary>

```text
58002a7f833a8936385933192f4745261fa54b43ab59fffe09c9afc853669a2b  logq-snapshot-949caaa-windows-x64.exe
4eebba6bf52e8614126d8b9064fcd9334b4d145a8583340fd57fa432e61fd1ff  logq-snapshot-949caaa-linux-x64
af87d5fd93d7f383c8e5d354ff77864d720eae549a6b67a5ff47e98192a21c5c  logq-snapshot-949caaa-macos-arm64
7fe3806aba079fd9a566db0dcb7d43f309f1c55ac6ca042ff4670b5835d65896  logq-snapshot-949caaa-macos-x64
```

</details>

每个平台都在仓库外按原锁重建 `userd` 和 `userctl`。把包源码仓库移走后，服务、客户端和独立探测程序仍可离线检查、测试、查文档、跳转定义和构建。JIT 和原生模式各通过 14 组 HTTP 对照，核对 JSON 字节、写冲突、过载、响应丢失、停机和重启。明文及 TLS 客户端另在 JIT、原生的 `-O0` 和 `-O2` 上验证。TLS 后端需要单独构建。可写服务仅用于本机回环和合成数据。[使用方法与限制](sunbit-0.1-workloads.md#可写服务与独立客户端)

使用 `snapshot-bf7427e` 原配的查询工程，按旧版、本批、旧版依次重建。四个平台每一阶段的 `logstore` 和 `logstored` 均查得 2，原始工程、锁文件和数据库副本字节不变。旧版缺少运行 `userd` 所需的两个进度通知接口。保留 `snapshot-949caaa` 才能继续运行这个服务。

macOS arm64 首次未分配到构建机器，在同一提交和运行上重试失败作业后通过。托管 macOS x64 跳过样例 27 至 31，下载同一归档后在 Rosetta 下补测，33 个样例均通过 JIT 和原生执行，五个补测程序的架构均为 x86_64。Windows 未强制硬件 GPU。

## snapshot-bf7427e 四平台验收

2026-12-16 · [SUNB-95](https://multica.ai/sunbit/issues/01a278bc-7e7c-7f16-a919-366b5f597b90) · [源码 bf7427ee](https://github.com/gfushilu07-arch/sunbit/commit/bf7427eea66b8128cee34944a5f264e789111975) · [源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765029732) · [候选归档和 SHA256SUMS](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024)

同一提交通过五项源码检查、四项平台构建及解包检查、一次汇总校验和四项工程验收。工作流跳过正式发布。对照工具链为 [`snapshot-6196c60`](#snapshot-6196c60-四平台验收)。本次运行时标识为 `c5cb2536196b`。标准库仍有 29 个模块，公开声明从 839 条增加至 848 条。

下载后逐一核对 GitHub 六个产物的提交、大小和外层摘要，再核对八件下载和跨平台交接文件。`SHA256SUMS` 本身的 SHA-256 为 `ece09922ba43f911e9f66c96203643bd411ffb0db799611f57253874946e4fb1`。各包的 `bit`、`goose`、`logq`、`packidx` 均符合目标架构，独立 `logq` 与包内副本一致。每个包核对 84 个构建与复验输入。扩大到说明、工具和其他示例后，每包共核对 281 个与提交逐字节一致的文件。

| 目标 | C 编译器 | SQLite 版本整数 | 工具链归档 SHA-256 | 平台日志 |
| --- | --- | --- | --- | --- |
| windows-x64 | MSVC 19.44.35230.0 | 3053004 | `aedd96341b6dd32c4bdc1df72ee4e9fa8ba573a75da486b1424a1d0291520c17` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024/job/153309212756) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024/job/153326248900) |
| linux-x64 | GNU 11.4.0 | 3037002 | `4e1f8b0ab947c8c532d73c9b6f87d7bafef663dc9a1fc65f2b87819dbc06c8ac` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024/job/153309213115) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024/job/153326248967) |
| macos-arm64 | AppleClang 17.0.0.17000013 | 3043002 | `9ef2130e6591621549336ab4e62cea5784ff3aa4ef2fc6fee2f9e2036b9efdb6` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024/job/153319110070) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024/job/153326248884) |
| macos-x64 | AppleClang 17.0.0.17000013 | 3043002 | `3cd2ed70bbf5a78dbf2a05c91874ed789eca183dbd4022f869d72d618d2dc507` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024/job/153309213243) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49765033024/job/153326248828) |

<details>
<summary>独立 logq 下载件的 SHA-256</summary>

```text
2c71f0faa88a5d5999be7f7718b06c35aeb13cdbc3c7669da89a40693c5d0cca  logq-snapshot-bf7427e-windows-x64.exe
9fcf77e1971b3e48fd4313cb6e16b36e1e351207ca09dc08d0567eff06b95a19  logq-snapshot-bf7427e-linux-x64
1c03117b2b7c4b726344d7e29c9906e1765ef0b03b52f92a511f5d6cd84fae2e  logq-snapshot-bf7427e-macos-arm64
21186a5ff135ae5bb30751ab30a29647084bd9939641ec5f95023dc6bfc773ad  logq-snapshot-bf7427e-macos-x64
```

</details>

四个平台均用 C10 原配的 `projtest` 工程按旧版、新版、旧版重建。原源码、锁和默认的格式 1 报告不变。两版编译器均能向新版工具提供格式 2。逐文件时限、工程总时限和程序主动退出 124 可区分。19 个线程复制错误及修正例在 CLI、JSON 和 LSP 下通过。各平台的 JIT、原生在 `-O0` 和 `-O2` 下每组完成 11 次只读计数对照，8 份锁不变。[应用与工具的最低版本](sunbit-0.1-workloads.md#logstore-与测试工具的版本要求)

首轮 [b90e0194](https://github.com/gfushilu07-arch/sunbit/actions/runs/49763917965) 沿用了旧版线程参数第 1 列的预期。修正为参数名所在的第 18 列后，四个目标均通过 9 个位置检查和 7 个程序。新提交首次分配 macOS arm64 执行器失败，同一运行只重试失败作业和后续检查。托管 macOS x64 跳过样例 27 至 31。同一下载件在 Apple Silicon 的 Rosetta 下补跑 33 个样例，JIT 和原生全部通过，五个补测程序的架构均为 x86_64。Windows 未强制硬件 GPU。

## snapshot-6196c60 四平台验收

2026-12-15 · [SUNB-82](https://multica.ai/sunbit/issues/01a26eb8-a2d6-7d28-8fdf-27f37f62ad5d) · [源码 6196c603](https://github.com/gfushilu07-arch/sunbit/commit/6196c603d812ee28478593915583860b7198dcf0) · [源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498893703) · [候选归档和 SHA256SUMS](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281)

同一提交通过五项源码检查和九项候选检查。手动工作流跳过正式发布。对照工具链为 [`snapshot-69be123`](#snapshot-69be123-四平台验收)。两个版本的 29 个标准模块和标准模块目录逐字节相同，公开声明均为 839 条。

下载后先核对 GitHub 外层归档。解包后，按下表验证工具链归档，按下面的清单验证独立程序。`SHA256SUMS` 自身的 SHA-256 为 `1ab2ce13a7cf1bfcaa4f52b20237fa3b5dc8db21fc32a8114bec5f36af6ba155`。四个目标上的 `bit`、`goose`、`logq`、`packidx` 架构符合标注，独立 `logq` 与包内副本相同。每个目标抽查的 158 个文件均与提交一致。

| 目标 | C 编译器 | SQLite 版本整数 | 工具链归档 SHA-256 | 平台日志 |
| --- | --- | --- | --- | --- |
| windows-x64 | MSVC 19.44.35230.0 | 3053004 | `28df71889806fe8043008c6e50bf2ab2cbe0f7ef0fa861659ceae5f1dfbb0a3b` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152383997538) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152392639112) |
| linux-x64 | GNU 11.4.0 | 3037002 | `8fbcf56a1b105f9b3f81b6327fc70ed06579cab03cdc17af9c537399a64980db` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152383997758) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152392639123) |
| macos-arm64 | AppleClang 17.0.0.17000013 | 3043002 | `9e96bbca97f6bbc9325eaba27542b60e58ec30d5d0edb53422ae54d7e012866f` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152383997933) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152392639104) |
| macos-x64 | AppleClang 17.0.0.17000013 | 3043002 | `bccd6c80e5aa36e9476b53afaf08191023108e4157159a2d0499fb7527df119f` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152383997271) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152392639040) |

<details>
<summary>独立 logq 下载件的 SHA-256</summary>

```text
a71085995cb26ca6bf950994757ed72086d263b2330527427f7a594edcc2a00e  logq-snapshot-6196c60-windows-x64.exe
b15ae3536b02b61ff78da4fb91c50fa2de6a320857b1d637d2da8943741b8e77  logq-snapshot-6196c60-linux-x64
3d52b71d200e8c1d76b12fe7dce8ebe9ad5db7de2b6ec265a165d12a06273bcb  logq-snapshot-6196c60-macos-arm64
332d3ebbf31ea8576c523ed1f4db56dc1e07cad9b27930fb48b1f5d841e7e9b7  logq-snapshot-6196c60-macos-x64
```

</details>

[包索引验收与工具版本](sunbit-registry-delivery.md#四平台候选复验)记录了无 Node.js 环境下的签名、镜像切换、撤回后冷取和原锁回退。每个平台验收五种来源和三个阶段。标准工程另验 `logq` 的 1、0，`packidx` 的 12、439 和 `countd` 的 0、16、257 与 `STOP 3 0`。Linux 生成的交接包摘要为 `7ebd400fc0eaaabe69302739b00ebb1b5c41edb5f644b9d1e896a76f9a9e6ea3`，格式 1 和 3 的交付目录检查均未启动 Git。

macOS arm64 使用下载件另做完整工程复验。托管 macOS x64 跳过了样例 27 至 31。使用同一 x64 下载件在 Apple Silicon 上经 Rosetta 补跑，全部 33 个样例的 JIT 和原生执行均通过。Windows 未要求硬件 GPU。本轮没有启用真实公共站点，仍处于 0.1 预览阶段。

## snapshot-69be123 四平台验收

2026-12-15 · [SUNB-72](https://multica.ai/sunbit/issues/01a26e9f-7136-731d-95ab-3989da610d04) · [源码 69be1233](https://github.com/gfushilu07-arch/sunbit/commit/69be1233fa7e49f4b350277edb054120bd11aad7) · [源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485984539) · [下载候选及 SHA256SUMS](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590)

同一提交通过五项源码检查、四个目标的构建与解包、联合摘要检查和四项工程验收。工作流跳过正式发布。对照版本为 [`snapshot-54c07c9`](#snapshot-54c07c9-四平台验收)。两版均使用 Goose 基线 `052dc6ff` 和运行时 `61e1c269807b`，各自随附 29 个标准模块和 839 条公开声明。

四份归档中的 `bit`、`goose`、`logq`、`packidx` 均符合目标架构。独立 `logq` 与包内副本相同。每份归档抽查的 152 个文件与打包提交一致。下表列出解开 GitHub 外层下载包后应核对的摘要。`SHA256SUMS` 文件的 SHA-256 为 `d46c2e31d5feacd2222da490c9df45a47acce76bcc787ad7593a8f71044f8517`。

| 目标 | C 编译器 | SQLite 版本整数 | 工具链归档 SHA-256 | 平台日志 |
| --- | --- | --- | --- | --- |
| windows-x64 | MSVC 19.44.35230.0 | 3053004 | `92a6d0501706e07eb1dfe8638ff92cb4b6653a91889bb3848f759bafb501bdee` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590/job/152340711215) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590/job/152350724394) |
| linux-x64 | GNU 11.4.0 | 3037002 | `7484bd852b3969d5f078d5d7f840e9f01686fa128930ea8de2417ee2acceced1` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590/job/152340711289) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590/job/152350724443) |
| macos-arm64 | AppleClang 17.0.0.17000013 | 3043002 | `607c972f2c65dc70e6815d481212e85abe697432ff58df3a51ee33224a10dc4d` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590/job/152340711208) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590/job/152350724385) |
| macos-x64 | AppleClang 17.0.0.17000013 | 3043002 | `9306a93a48b55b17a4350eadab098c28b2b59155f42948ea7ab856d5061a4502` | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590/job/152340710760) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590/job/152350724450) |

<details>
<summary>独立 logq 下载件的 SHA-256</summary>

```text
843b4e8d5cd82cb7c94252575ad2b7c1a0db9449b0f7e8f3e63d35386af995ac  logq-snapshot-69be123-windows-x64.exe
9b071942d99da14589bb41ff573adc7c7d0e6cb53527963cfa3b394a9a27ebcf  logq-snapshot-69be123-linux-x64
2dc0c87b0e9db4112f384081372dcb97964741a76bb8e66eebb2e9bb9bba0292  logq-snapshot-69be123-macos-arm64
202baa709996ca14f090d78673dbe4fd69ae6095a9f208d0362f7d9c88f53051  logq-snapshot-69be123-macos-x64
```

</details>

四个平台均完成[仓库外建库、接口查询、SQLite 升级与网络取数](sunbit-0.1-workloads.md#仓库外的建库升级与网络取数)。旧版、新版、回退三个阶段的 `logq` 输出 1、0，`packidx` 输出 12、439，有限请求版 `countd` 回复 0、16、257 并以 `STOP 3 0` 停机。原锁保持不变。新旧 `bit` 和 `projtest` 四种组合均能读取带 `path_bytes` 的格式 1 报告，两版 `projtest` 均拒绝格式 2。

Linux 生成的跨平台交接包 SHA-256 为 `116f3b1fd6faf431a8b74303fead96ff5bd6e96e0df6a091e799592c6a096b53`。格式 1 和 3 的工程用普通缓存检查时分别启动 Git 7 次和 4 次，改用 `--vendored` 后四个平台均为 0 次。SHA-1 和 SHA-256 索引恢复后，有缓存和无缓存的原锁重建均输出 17，撤回后重新选版输出 11。

macOS arm64 另从下载件重放了完整工程验收。托管 macOS x64 跳过样例 27 至 31，在 Apple Silicon 上使用 Rosetta 补跑同一 x64 下载件，33 个样例的 JIT 与原生执行均通过。Windows 未要求硬件 GPU。连续运行和公网服务能力仍按[场景边界](sunbit-0.1-workloads.md#源码与下载件的能力对照)单独评估。

## snapshot-54c07c9 四平台验收

2026-12-15 · [SUNB-63](https://multica.ai/sunbit/issues/01a26e9d-9a0c-7635-bfe5-ce7982a1acd6) · [源码 54c07c94](https://github.com/gfushilu07-arch/sunbit/commit/54c07c9478d0495b25affedd6f6e3fad43a3e455) · [源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469270526) · [下载候选及 SHA256SUMS](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440)

五项源码检查通过。手动工作流在同一提交上完成四个平台的打包、清单核对和四项工程验收，跳过正式发布。升级前保留 `snapshot-039c79b` 的整套工具链、工程源码及原锁。包内文档记录的是打包时的状态。

下载后核对了四份工具链和四份独立 `logq`。`SHA256SUMS` 文件本身的 SHA-256 为 `8152f7e00b14982ed165eee56bc764f746e250161babbb6d51582776390c186d`。归档中的 `bit`、`goose`、`logq` 和 `packidx` 均符合目标架构，独立 `logq` 与包内副本字节一致。每个归档中抽查的 152 份标准库、示例、脚本和文档均与打包提交一致。

| 目标 | 内层工具链归档 SHA-256 | SQLite 版本整数 | 平台日志 |
| --- | --- | --- | --- |
| windows-x64 | `f3b1a65265fe6f91f6a2824b56efe6f642b88d826890a36f716fdc0d34f40306` | 3053004 | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440/job/152285268839) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440/job/152292460066) |
| linux-x64 | `e9311051ef4752c2e2a76f199a9f47dcebfa416aa3c4d2df9228cbeaa6bc5c67` | 3037002 | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440/job/152285268980) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440/job/152292460243) |
| macos-arm64 | `6d2e0aa75c48655d0cc628cd1df5547354c154b0d468175148f5a8cf6b4668d2` | 3043002 | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440/job/152285268442) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440/job/152292460165) |
| macos-x64 | `79fec8ef522f14c5eb0bda945224ea05b6e345cb7c1dd3df3b6b1568ca924abb` | 3043002 | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440/job/152285268916) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440/job/152292460083) |

<details>
<summary>独立 logq 下载件的 SHA-256</summary>

```text
1b43650b136c6fa111ca8ab13014266e09a85d935f61fff1700cf4f9b84d5ad4  logq-snapshot-54c07c9-windows-x64.exe
a6f2fa1b2f0db5353e445cfdcb841d0cdf7df3ba444e5352d938265ddbd12b87  logq-snapshot-54c07c9-linux-x64
e8076315ea1b4d44520cf85e6c979d05a0d1c2a553c0a7844145c678abfa01e7  logq-snapshot-54c07c9-macos-arm64
9b0cd6a9d3ba12423ae30560dae4b0c8a383958042482fb1937360e7e203eb2c  logq-snapshot-54c07c9-macos-x64
```

</details>

**旧工程与报告。** 四个平台都从旧版升级后再回退。三个阶段 `logq` 均输出 1、0，`packidx` 输出 12、439，有限请求版 `countd` 回复 0、16、257，停机输出 `STOP 3 0`。三份原锁均未改变。新旧 `bit` 与新旧 `projtest` 的四种组合均能读取普通格式 1 报告，保留测试主动退出的 124。只有新消费者可读取 `path_bytes`。两版消费者均拒绝格式 2，需要区分超时的调用者应直接读取 [`--json=2`](../packages.md#reading-a-json-test-report)。

**运行时与标准库。** 四平台解包件验证了具名返回借用、Reader 出错时的缓冲区、双句柄移交、文件复制、受管子进程、C 包生命周期和 SQLite 回调。对照旧版 26 个模块、759 条声明，新版 29 个模块、839 条公开声明，新增 `path`、`records` 和 `datetime`。共用接口未发现删除或签名变化。详见[标准库对照](sunbit-standard-packages.md#从-snapshot-039c79b-升级)。

**依赖与恢复。** 四个平台分别验证 SHA-1 和 SHA-256 索引恢复。测试包 `example@1.2.0` 撤回后，有缓存和无缓存的工程按原锁重建均输出 `17`。无锁工程重新解析 `^1.0.0`，选中 `1.1.0` 并输出 `11`。Linux 交接包 SHA-256 为 `e253b4fc34dec1b0b56c8426bfc55b3e5f6073ec78abb2f27bf4c89c878ff5bb`。格式 1 和 3 的交接工程用普通缓存离线检查分别启动 Git 7 次和 4 次，`--vendored` 接收端从构建、运行、测试到损坏恢复均为 0 次。`sumcheck --jobs 4` 按序核实八份下载件，`--only` 接受本机原件并以 1 拒绝损坏副本。

**复核范围。** macOS arm64 本机从下载件重放了原锁、报告和交接验收。在仓库外用包内标准库运行建库和文档用例，两个路径消费者、一个固定 Git 修订的消费者以及离线查询均通过。

托管 macOS x64 跳过图形相关样例 27 到 31。在 Apple Silicon 上通过 Rosetta 运行同一 x64 下载件，33 个样例全部通过 JIT 和原生执行。Windows 工作流未强制硬件 GPU。Windows 实机上另验了 260 和 268 字符路径的 SHA-256 索引冷获取及旧缓存离线查询。实机的 IPv6 回环连接受限，Windows IPv6 成功收发由托管机验证。Linux 下载件在 WSL 上补跑了 75 次超长回复拒绝用例，均按协议退出。连续 48 小时服务测试由 [SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) 单独记录。

**前两次尝试。** [37237285 的 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49462991759) 在 Windows 长路径读取失败，[9020b4ca 的 Linux 验收](https://github.com/gfushilu07-arch/sunbit/actions/runs/49467060074) 在客户端拒绝超长回复后，测试端尝试半关闭已断开的连接而失败。两次尝试均未用于回退基线。[长路径修复](https://github.com/gfushilu07-arch/sunbit/commit/9020b4ca76d51a13d27cd2e48aac8854b45a57c1) · [协议测试修复](https://github.com/gfushilu07-arch/sunbit/commit/54c07c9478d0495b25affedd6f6e3fad43a3e455)

## snapshot-039c79b 四平台验收

2026-12-13 · [SUNB-50](https://multica.ai/sunbit/issues/01a26976-6517-77f5-b43b-1c800cc41c96) · [源码 039c79b5](https://github.com/gfushilu07-arch/sunbit/commit/039c79b5fb1067db6ed70251c8d4413f76f069ee) · [CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072604927) · [下载候选及 SHA256SUMS](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464)

本轮依赖管理的最低已验收组合为 `snapshot-039c79b` 与包内标准库。下载后分别校验四个工具链和四份独立 `logq` 的摘要。归档中的 `bit`、`goose`、`logq`、`packidx` 架构与目标一致，独立 `logq` 与归档内的副本逐字节一致。每个归档中抽查的标准库、示例及文档共 80 个文件，均与源码修订一致。

| 目标 | 内层工具链归档 SHA-256 | SQLite 版本整数 | 平台日志 |
| --- | --- | --- | --- |
| windows-x64 | `760e70570ed8ea3bc0d2e838013b0760a2391e14c1fafd4805f97fd912cbd8b2` | 3053004 | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464/job/150949405856) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464/job/150953906994) |
| linux-x64 | `29858734def63a94a8cc4e941a5975b386e11ae15169bfaac75fb3a707ff5cf4` | 3037002 | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464/job/150949405671) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464/job/150953906958) |
| macos-arm64 | `33d5be6d20b9efa6f676bad23b78804a54cd4bde32c7d80c25b883e34782e82f` | 3043002 | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464/job/150949405839) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464/job/150953907003) |
| macos-x64 | `16bbfa6e22ec5351b505504df413d0d26627a2af627e4997928ff028bc1a3a67` | 3043002 | [解包](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464/job/150949405875) · [工程与回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464/job/150953906996) |

**依赖交付。** 四个目标都收到了 Linux 生成的同一份格式 1 子模块工程和格式 3 注册表工程。传递包 SHA-256 为 `2e012f03b5401ec453cf05c274de5ed81a8365aa349284bf34adfd2fe3bd127d`，单独核验。接收端无 Git、空包缓存，原生和 JIT 均输出 `1`，两种测试后端均为 `1 passed, 0 failed`，损坏副本被拒绝，恢复后通过。精确依赖 `1.4.0` 保持不变，改为范围后 `1.6.0` 的行为回归在两种测试后端均被发现，原锁未变。[复验步骤和系统库要求](sunbit-vendor.md#sunb-50-候选验收)

**Git 调用。** 四个平台各自运行[交付用例](../../test/project_vendor_delivery.py)。使用普通缓存执行一次 `bit check --locked --offline` 时，格式 1 和格式 3 的示例分别启动 Git 7 次和 4 次。使用 `--vendored` 后，两份示例在接收端的检查、运行、构建、测试和损坏恢复过程中均未启动 Git。次数只对应这两份依赖图。

**升级和回退。** 四个平台分别从 [`snapshot-10d9ee0`](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267) 升级到本候选，再切回旧版。三个阶段都保留三种格式的原锁并用普通缓存离线运行。旧工程 `logq` 返回 1、0，`packidx` 返回 12、439，有限服务 `countd` 回复 0、16、257，停机输出 `STOP 3 0`。回退前保留旧工具链和普通缓存。[回退命令](../packages.md#using-exported-sources)

**复验。** 在 macOS arm64 上另用下载件按[重放命令](../testing.md#running-the-suite)复验，原锁、跨机导出和回退结果一致。`sumcheck --jobs 4` 验证全部八份文件，`--only` 能拒绝损坏的本机归档。Windows 托管图形用例使用软件 Vulkan。TLS 样例另行构建 Mbed TLS 4.1.2 后端，SQLite 使用各平台系统库。

首轮 [CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49068305151) 因格式、驱动帮助归属及信号采样失败。修复后在以上新修订重跑两条工作流。仅生成候选，无版本标签和正式发布。

## snapshot-10d9ee0 四平台验收

2026-12-10，四个平台使用同一修订完成源码 CI 和下载件验收。分别下载并核对了四份工具链和四份独立 `logq` 的 SHA-256。归档内 `bit`、`goose`、`logq`、`packidx` 的架构符合各自目标。`countctl` 与 `dbtables` 的项目文件和 `stdlib/net.goose` 与候选提交逐字节相同。[源码修订](https://github.com/gfushilu07-arch/sunbit/commit/10d9ee078c36db7146fdedcbe9695def7cd0e6bb) · [CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509923417) · [候选下载](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267) · [SUNB-33](https://multica.ai/sunbit/issues/01a25f16-8739-7040-9529-fbfc12437d2a)

| 目标 | 工具链归档 SHA-256 | SQLite 版本整数 | 验收日志 |
| --- | --- | --- | --- |
| windows-x64 | `ab16050718c0494e18fa9e2910b8954d431d264aa6f1a7a6bb4c338278ab324a` | 3053004 | [包内测试](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267/job/149025385843) · [升级和回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267/job/149029491000) |
| linux-x64 | `b14d15c4ce1a1006493f4e54925d79be8fd56f85a936caa9aeaaa891b0196a14` | 3037002 | [包内测试](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267/job/149025385668) · [升级和回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267/job/149029491121) |
| macos-arm64 | `b73fafbc033378c105fb07f457fe0e3ba417c0534a628ae1fdcf567c218919a5` | 3043002 | [包内测试](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267/job/149025385984) · [升级和回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267/job/149029490950) |
| macos-x64 | `2e990b9b85dfc8b6c72d77d030e5c3f5e578fc29196f6c15f869189dcc458621` | 3043002 | [包内测试](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267/job/149025385194) · [升级和回退](https://github.com/gfushilu07-arch/sunbit/actions/runs/48509949267/job/149029491088) |

首轮候选在 Linux x64 优化构建中发现 `bit test --jit -g` 打印溢出诊断后超时。将 GCC 的浮点选项与帧指针选项一同在宿主构建中设置后，Ubuntu 22.04 上连续三次恢复了正确的源码栈和退出码 1。包内工程回归核对 `next` 与 `main` 的源码行。[首次运行](https://github.com/gfushilu07-arch/sunbit/actions/runs/48507169715) · [工程调试回归](../../test/project_test_debug.py)

这是首个四平台验收 `net::parse_ip`、`countctl --address` 和 `bit test --json` 的候选。每个目标都在空缓存中从原锁重建客户端，并在 JIT 与原生的 `-O0/-O2` 下与独立的 IPv4、IPv6 对端交换文件和四字节计数。Windows 托管环境完成了实机环境受限的 `::1` 成功收发。SQLite 只读查询也通过了四种执行组合。工程测试覆盖列举、失败子项的退出码和子进程改动锁时的报告行为。[网络用例](../../test/countctl_cli.py) · [数据库用例](../../test/dbtables_cli.py) · [测试报告用例](../../test/project_test_json.py)

**升级与回退。** 使用 `snapshot-cad2e06`、本候选，再切回 `snapshot-cad2e06`，三个阶段以原锁离线重建有限请求版 `countd`。客户端分别收到计数 0、16、257，服务均以 `STOP 3 0` 正常退出。旧 `logq` 在两个输入上得到 1、0，`packidx` 得到 12、439。回退使用 `--address` 的新客户端时，须同时恢复旧客户端源码和配套标准库。旧工具链检查新源码会报告找不到 `net::parse_ip`。[上一候选](https://github.com/gfushilu07-arch/sunbit/actions/runs/48299809995) · [原始有限请求工程](https://github.com/gfushilu07-arch/sunbit/tree/8bf32123043402adbf19bc42dc657ce60c1d0a7e/examples/countd)

## snapshot-cad2e06 四平台验收

[SUNB-25](https://multica.ai/sunbit/issues/01a25ab0-7487-7d77-bdcb-ef351669f369) 使用同一个[源码提交](https://github.com/gfushilu07-arch/sunbit/commit/cad2e0681630a4825f2513fc31232105b2283c80) 运行[源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/48299807342) 和[候选工作流](https://github.com/gfushilu07-arch/sunbit/actions/runs/48299809995)。两次运行均通过，Publish 跳过。下载后独立核对了四份工具链归档、四份独立 `logq` 的 SHA-256，以及各归档内 `bit`、`goose`、`logq` 和 `packidx` 的目标架构。包内 `countd` 源码、清单、锁和所用的 `task`、`io` 标准库文件均与候选提交逐字节相同。

| 平台与解包验收日志 | 工具链内层归档 SHA-256 | 八批请求后的空闲描述符或句柄数 |
| --- | --- | --- |
| [windows-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48299809995/job/148293585116) | `6ca3b3f89dc1dac44518fa226c1b2e206f3fbddcc974f985c1e59ad9b0586bea` | 153, 150, 153, 150 |
| [linux-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48299809995/job/148293585303) | `e48f77195a5b2d1dd4f75ba289408a7d365a13791d0b8b6626210e9be7140d54` | 12, 12, 12, 12 |
| [macos-arm64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48299809995/job/148293585188) | `00aa1fddc229f6a518104e8a10aceda0dffadc16c35fd1102a62a26d7f94e1cf` | 11, 11, 11, 11 |
| [macos-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48299809995/job/148293585192) | `72fd6cac70678b8d004fd5c2494a111fe247f4763596ee5ada4c7bef2dc0dc55` | 11, 11, 11, 11 |

每行的四个数依次来自原生 `-O0`、JIT `-O0`、原生 `-O2` 和 JIT `-O2`，每组八次测量保持不变。四个平台上，每个客户端都收到了自己发出的字节数。四个名额占满时，第五个连接保持排队，释放一个名额后即可收到回复。有限模式输出 `STOP 5 0`，持续模式满载停机输出 `STOP 44 4`，空闲停机输出 `STOP 0 0`，两次连接中有一个仍未完成时输出 `STOP 2 1`。所有这些停机均以 0 退出。八批测量不能给出长期内存、吞吐或延迟保证。Windows 图形样例未启用强制 GPU 验收。

**保留原锁升级和回退。** 使用[上一版工具链 `snapshot-97d00b2`](https://github.com/gfushilu07-arch/sunbit/actions/runs/48278359755)、本轮工具链、再切回上一版，分别离线重建[同一份有限请求 countd](https://github.com/gfushilu07-arch/sunbit/tree/8bf32123043402adbf19bc42dc657ce60c1d0a7e/examples/countd)。每次客户端发送 16 字节并收到计数 16，服务输出 `STOP 1 0`。源码、清单及原锁均保持不变，锁的 SHA-256 为 `bb4893aaa66aa218b94caee6b75cc9577f296ec6966b256091ee47b0c65c2586`。同样三阶段重建旧版 `logq` 得到 `1, 0`，`packidx` 得到 `12, 439`。只切回旧编译器并保留本轮并发源码时，`clients.below` 会报错，需要同时恢复旧示例源码和配套工具链。[在本机运行 countd](../../examples/countd/README.md)

## snapshot-97d00b2 四平台验收

[候选工作流](https://github.com/gfushilu07-arch/sunbit/actions/runs/48278359755)和[源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/48278357809)均通过，源码修订为 `97d00b207fa66339ddede36983c190b9e7a90e08`。Publish 跳过。四个目标在各自的 runner 上下载并验证同架构的两版工具链，分别执行旧版基线、候选升级、旧版回退，保留同一应用源码与锁。每个阶段的 `logq` 输出均为 `1, 0`，`packidx` 均为 `12, 439`。包内诊断、取消清理及按序并行校验也有单独的测试。Windows 图形样例允许在无 GPU 时跳过。

| 候选目标 | 工具链归档 SHA-256 |
| --- | --- |
| windows-x64 | `c12f302d3ca4ae99def92f6bae503d6d9a09e5b776743b6751cb79ffa9613ca0` |
| linux-x64 | `ef8a36c4b73891b63e4250b5e529893a4c274e7fbcf648e2ebe9f1e9cd52dbd8` |
| macos-arm64 | `827e7b385832cbd7403eab6c4e58a46d8c49f537199519d778a9c2e8b5999f54` |
| macos-x64 | `65335e04458b83375f395da4eaec6a8e3afa9300be563fd68afc2279e48455ba` |

在项目目录里可以分别指定旧、新 `bit` 的绝对路径，按下文重跑升级和回退。安装新工具链即可保留这两个旧工程。已改用新协程写法的工程还需保留旧源码版本。复验中，旧候选在新双句柄程序的组装处退出 1，新候选则通过四种后端与优化组合。

## 从上一个候选升级和回退

以 SUNB-82 为例，将 `snapshot-69be123` 和 `snapshot-6196c60` 解压到不同目录，各自保留随附的 `stdlib`、TinyCC 运行时和包。先用各自的 SHA256SUMS 检查下载件。取消自定义 `GOOSE_STDLIB`、`GOOSE_TCCLIB` 和 `GOOSE_RUNTIME` 覆盖。复制旧归档中的 `examples/logq` 到独立目录，保留原 `bit.project` 和 `bit.lock`。以下命令适用于 POSIX shell。Windows 使用相应目录中的 `bit.exe` 和输出文件 `.exe`。

```sh
# OLD 和 NEW 分别指向同架构的两份已解包工具链，当前目录是旧版 logq 工程副本
printf '%s\n' '{"level":"error"}' '{"level":"info"}' > records.jsonl
"$OLD/bit" build --locked --offline -O2 -o logq-old
"$NEW/bit" build --locked --offline -O2 -o logq-new
"$OLD/bit" build --locked --offline -O2 -o logq-back
./logq-old --level error --count records.jsonl
./logq-new --level error --count records.jsonl
./logq-back --level error --count records.jsonl
```

三次均应输出 `1`，改查 `debug` 均应输出 `0`。原锁的 SHA-256 为 `5f1ab633055d2d6f990d4fbc4ef95cec1e3d4a2aecbc962341c7c22d617a4340`。自动验收还对旧 `packidx` 使用两个不同对象偏移，检查每阶段的源码、清单和锁字节。依赖新编译器特性的工程回退时，应同时恢复可在旧版构建的源码和原锁。[解包验收程序](../../test/release_project.py) · [snapshot-69be123 下载](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590)

## 与 Rust 对照，优先补什么

1. **补全 v1 的安全边界。** 0.1 已逐项验证线性变量的消费、宿主资源取消清理、线程消息和外部借用失效。更广的别名、可重入 C 回调与外部共享存储仍需界定，并补上相应的组合用例。[0.1 检查范围与复验方法](sunbit-safety-boundaries.md)
2. **把兼容性变成可执行的承诺。** 由维护者选定稳定 API 和平台矩阵，保留真实下游工程，用候选持续重建，给破坏性修改写出迁移、弃用和回退办法。Cargo 分开讨论可能破坏下游的 API 变化，Go 1 的说明则界定源码保证和例外。Sunbit 可以采用自己的范围。[Cargo 兼容指南](https://doc.rust-lang.org/cargo/reference/semver.html) · [Go 1 兼容范围](https://go.dev/doc/go1compat) · [Rust 平台支持分级](https://doc.rust-lang.org/rustc/platform-support.html)
3. **按目标场景验证生态。** 请独立项目实际完成依赖选择、集成原生库、离线构建、调试、升级和故障恢复，记录首个卡点。当前 [bytecount](../trials/bytecount/README.md) 是自动试用，不能当作第三方采用证明。[sumcheck 双机结果](../../bench/sumcheck/README.md)支持用户显式选并行，不能推广到所有系统负载。更广的异步库、交叉目标和第三方包可按真实需求排序。

**以后评审 v1 时可先核对的部分。** 以 `logq`、`packidx`、`sumcheck` 用到的语言与标准库子集为起点，包括源程序能否通过检查、命令的输出和退出码、原锁能否在承诺的平台离线重建。对普通池的 `linear`、手动协程和异步任务，应由维护者分别选择稳定或实验性状态。继承的 [§5.5](../goose_spec.md#55-linear-handles-experimental) 和 [§7.16](../goose_spec.md#716-coro-fn-coroutines-experimental) 仍标为实验性，词法拼写可用及测试通过本身不会取消这个标记。

**用于生产选型时的差距。** [SUNB-15 的双路径复验](sunbit-dependency-cache.md#两条依赖路径的复验) 已覆盖六组约束。现有工程继续用根清单选版，实验中的约束交集不能保证行为兼容，也没有启用传递依赖自动选版。[SUNB-14 的离线演练](sunbit-registry-recovery.md) 已验证管理员与发布者交接、索引和源码恢复、撤回及旧锁结果。跨组织服务仍需确认运营方，在部署环境实测镜像切换和撤回传播。做长期维护的产品还需要明确哪个团队负责兼容性回归、平台回归和后续修复。[正式版任务 SUNB-13](https://multica.ai/sunbit/issues/01a25588-e266-7810-975b-1ed8c29f5c61) 要求维护者确认范围、平台和维护责任，并单独作出发布决定。

0.1 阶段由 [SUNB-21](https://multica.ai/sunbit/issues/01a25a5b-7a62-7061-957a-339982f03333) 先验证可开发哪些项目。已用 TCP 服务验证独立客户端、离线构建、请求失败后的清理和恢复。[各场景的证据与停止信号缺口](sunbit-0.1-workloads.md)。在后续 v1 评审中，由维护者根据项目需求判断完整性。Rust 源码和 crate 直接兼容、LLVM 后端及自举目前均未列作 0.1 的承诺。

# bit lang 对标 Rust 的产品方向与能力差距

**bit lang 是一门对标 Rust 的独立系统编程语言。** 我们希望开发者能更快地把一次修改变成可验证的程序，交付时只携带运行所需的文件，同时保有原生性能和明确的内存、资源与并发安全边界。编译器、运行时、标准库、包、开发工具和发行包共同承担这个目标。

命令行工具和解析器便于复核输入输出。网络服务可以检验并发、常驻资源和故障恢复。可复用库和独立应用则检验接口、依赖与升级成本。这些都是试验场景，语言的长期范围包括通用系统开发。

2026-12-23 · 路线图评审 [SUNB-148](https://multica.ai/sunbit/issues/01a2a1fc-9664-7e9c-aff3-9093f636e47b) · [Multica 开发顺序](https://multica.ai/sunbit/projects/7634060e-9eb7-403a-939a-b561f0a35fe2?tab=issues) · [规范与兼容基线](../sunbit-spec.md) · [版本评审](sunbit-v1-review.md)

## 先区分产品目标、源码和下载件

产品目标已确定。以下盘点固定在 [bit 主线 `34b82979`](https://github.com/gfushilu07-arch/bit/tree/34b8297987ca702aab3f0f1db9d20c5fd7037f3e) 和 [Goose `052dc6ff`](https://github.com/aardappel/goose/tree/052dc6ff8d749decc0346ee1bb73dc2772385115)。交付与性能试点补录至 `snapshot-49df6ca`，开发状态以看板为准。

| 层次 | 使用者今天能依赖什么 |
| --- | --- |
| 语言与实现 | 以 [bit lang 规范入口](../sunbit-spec.md) 采纳的规则为准。C++20 前端分析语法、解析名称、检查类型与引用来源，优化后生成 C。TinyCC 用于进程内 JIT，宿主 C 工具链生成原生程序。Rust 是产品能力和实测体验的参照。当前编译器源自 Goose，未采用 rustc，也没有直接编译 Rust 源码或 crate 的兼容承诺。 |
| 源码开发预览 | 主命令 `bit`，沿用 `.goose`、`bit.project`、`bit.lock`、`SUNBIT_*` 和已有协议。可用 `init --with-tests`、`format`、`check`、`run`、`test`、`dev`、`debug`、`build`、`lsp`。调试和构建受平台约束，详见[命令手册](../command_line.md)。 |
| 已验收下载件 | [`snapshot-49df6ca`](sunbit-v1-review.md#snapshot-49df6ca-四平台验收) 通过四平台验收。[从 GitHub 下载](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716)需要登录。可切回 `snapshot-949caaa` 的原始工程和锁。 |
| 版本承诺 | 源码默认 `0.1.0`，仍为开发预览。v1 稳定范围尚未确定。旧工程回退要保留源码、原锁、运行时、标准库及匹配的可执行工具。 |

**可复核的版本差异。** macOS arm64 上，旧候选拒绝 `bit init --with-tests` 和 `--profile`，也没有 `dev`、`debug` 的帮助。`7b2860a3` 的开发构建通过新模板的离线测试，`dev-fast` 与 `small` 都输出 42。两次验证的命令和限制见 [SUNB-119](https://multica.ai/sunbit/issues/01a29328-acba-73a4-9444-109abfe132d1)。开发构建与本次盘点提交之间只有设计检查配置差异。

## J · 0.1 交付和可靠性

[修复前的源码 CI](https://github.com/gfushilu07-arch/bit/actions/runs/51058085036) 的 macOS、Tree-sitter、Linux ASan 与 UBSan 作业通过。以下两项在 `49df6caf` 的[源码 CI](https://github.com/gfushilu07-arch/bit/actions/runs/51296584439) 已通过原调试步骤。完整基线、应用和回退见[四平台验收记录](sunbit-v1-review.md#snapshot-49df6ca-四平台验收)。

| 路径 | 卡片与通过条件 |
| --- | --- |
| Linux | [SUNB-149](https://multica.ai/sunbit/issues/01a2a208-b1fb-753d-ae7c-4a395554e3a5) · `d4fa0f7e` 用测试专用的 C 程序替换重命名的系统 `sleep`。回放保留正确停点、变量及退出状态检查，新增子进程提前退出反例。Linux 托管基线与本机 GDB 通过。 |
| Windows | [SUNB-150](https://multica.ai/sunbit/issues/01a2a208-becf-7d75-8231-44284c9541d4) · `fc87b801` 修复带时限的 Visual Studio 环境查询。`test/debug_values.py` 返回 `ready`，PDB 和源码绑定检查通过。`a9f136af` 覆盖已加载开发环境的终端。交互式后端仍返回 `unsupported_backend`。 |
| 四个下载件 | [SUNB-119](https://multica.ai/sunbit/issues/01a29328-acba-73a4-9444-109abfe132d1) · [SUNB-120](https://multica.ai/sunbit/issues/01a29329-4f41-77f1-9f22-81fad5ebdc02)、[SUNB-121](https://multica.ai/sunbit/issues/01a29329-6790-791c-9020-db854c847ee7)、[SUNB-122](https://multica.ai/sunbit/issues/01a29329-81c9-7531-8e42-e317a6e63440) 已完成本地复验。`49df6caf` 的完整 CI 与 `compare_previous` 通过，已核对归档摘要、架构、运行时身份、首次开发流程、原锁、只读与可写数据库回退。候选验收跳过 Publish。 |
| `countd` 连续运行 | [SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) · 第七轮自北京时间 12 月 23 日 10:50:22 起算，16:18 复核约 5 小时 28 分钟、329 个窗口、零重启。最早 12 月 25 日 10:50 满 48 小时。以同一实例单调时钟达到 172,800 秒为准，前六轮不累加。还要核对首末小时、延迟、错误、FD、RSS、写锁、在途停机、快照和重启。 |

## 怎么和 Rust 比

[SUNB-179 的短连接和冷构建复测](../../bench/rust_compare/countd-179/README.md)保留原版和优化版的同机对照，分别报告 C 编译、链接、运行时复用和回环 TCP。原始四平台快照仍对应签收版本。

[SUNB-151](https://multica.ai/sunbit/issues/01a2a208-cc8b-70da-b692-6ef69e735899) · [历史原生基准](../../bench/results.md) 已比较 Goose、C++ 和 Rust。其 Windows 11 记录使用 rustc 1.98.0，各程序表现不同。见[同机对照与原始样本](../../bench/rust_compare/hosted-49df6ca/README.md)和[复跑方法](../../bench/rust_compare/README.md)。不同维度分别报告，单个样本不能代表整门语言。

**先证明两边做的是同一件事。** 第一对程序复现 [`logq`](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/examples/logq/README.md) 的 JSON Lines 过滤与计数。重复键取首项，匹配行保留拼写，遇坏行报告行号、失败计数不输出。第二对复现 [`countd`](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/examples/countd/README.md) 的回环协议、四连接上限、每连接三秒预算和 65,536 字节边界。再用独立可写服务检验事务。不能满足同一契约时，先记录功能差距。

| 对标维度 | 实验和验收依据 |
| --- | --- |
| 编译速度 | 冷构建、无改动重建、改一个函数体、改公共签名、改本地依赖分别测。分解扫描、前端、生成、C 编译和链接时间，给出绝对毫秒、中位数和 P95。 |
| 开发效率 | 空目录到首个测试，保存到首条有效诊断、修复到测试通过、到新进程首次正确响应。分开统计重跑、复用结果、漏测、求助次数和空闲 CPU。 |
| 轻量交付 | 工具链的下载、解包和缓存分开计。应用按可执行文件、随带动态库、配置、资源和归档总量计，另列系统前置。在无编译器的干净环境搬迁复验。 |
| 原生性能 | 同一输入、并发和资源限制下测启动、吞吐、尾延迟、CPU、峰值 RSS 和持续运行漂移。开发预设与优化发布产物分表，JIT 单列。 |
| 内存与资源安全 | 让有效借用和移交通过。对悬空引用、重复消费、并发别名、越界、取消和外部回调逐项说明由编译器拒绝、由运行时检查或由调用者负责。记录误拒绝和清理结果。 |
| AI 辅助开发 | 同模型、故障、上下文和时间预算比较日志、快照及引导式观测。记录定位、误报、字节、耗时和联合修复率，另放正常样例检查误修。 |
| 跨平台 | 同一版本在四个目标上安装、离线重建、运行、测试、调试、交付和回退。注明真实硬件、翻译运行或仅协议回放，缺失的平台能力留空并说明原因。 |

**实验记录。** 固定 bit 提交和运行时、rustc 与 Cargo 版本、依赖锁、目标、系统库、CPU、线程数、优化、调试符号和缓存目录。将下载与编译拆开。先核对输出、错误位置、退出码和故障行为，再交错运行，留存原始样本、次数、失败、波动及复跑命令。优先复用[编辑测量夹具](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/bench/edit_build/README.md)。分别给出相对 bit 默认值和相对 Rust 的差异。未测、未通过和无显著差异分开报告。

## K · 安装、应用交付与首用

[四平台换机记录](../trial-results.md)列出安装与应用字节、系统依赖、真实启动与运行时间，以及独立接收机的验证结果。

| 已有证据 | 缺口与取舍 |
| --- | --- |
| [SUNB-128](https://multica.ai/sunbit/issues/01a2932c-18d4-7022-bdd3-81e405629a70) · [本地精简试制](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/bench/toolchain_size/README.md) 复用旧候选，四目标归档 4.88–5.82 MB，减少 70.3%–72.8%，解包 12.23–14.35 MB。默认发行流程仍生成完整包。`bit toolchain --json` 探测宿主，`--refresh` 重新探测 Visual Studio 环境。 | [SUNB-152](https://multica.ai/sunbit/issues/01a2a208-d87f-7782-a026-8bfe7dc13128) · [可选的 bitup 启动器](../toolchains.md)提供完整与精简版、离线校验、安装、列举、多版本共存、项目固定、更新、回退和卸载。免登录的持久下载尚未开放。 |
| [SUNB-127](https://multica.ai/sunbit/issues/01a2932c-017b-7732-b82f-13232ceae0ae) · [`small` 对照](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/bench/app_size/README.md) 中 Linux x64 的 hello 为 19,144 字节，Windows 三例降幅为 1.1%–5.3%。三个程序无需随包带库。另有回调动态库及缺库反例。 | [SUNB-153](https://multica.ai/sunbit/issues/01a2a208-e48b-755d-a57f-971e075099b1) · [按清单打包](../app-package.md)覆盖 SQLite、HTTPS、配置与资源。换目录和换机核对缺库、恢复、启动与吞吐。 |
| [SUNB-129](https://multica.ai/sunbit/issues/01a2932d-cfa2-700f-8e27-5cbe67f0c886) · [首次开发回放](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/bench/edit_build/first/README.md) 已覆盖仓库外应用、库、路径依赖和失败测试。 | [SUNB-154](https://multica.ai/sunbit/issues/01a2a208-f06a-7736-87a1-413aad6b6c36) · 本轮按维护者要求自动回放[双语日志工具教程](../trials/logfilter/README.md)，记录失败、修复、交付与回退。真人独立试用暂无数据。 |

安装启动器后可使用 `bit toolchain install`、`list`、`use` 和 `update`。`bit-toolchain` 固定编译器，`bit.lock` 锁定依赖。原生 `bit toolchain` 继续负责环境探测。`bit build --release` 与 `bit package` 需要先证明相对默认原生构建和交付清单的价值。现有源码用 `bit build`、`bit build -g`、`bit build --profile dev-fast` 或 `bit build --profile small`，调试采用 `-g`。

## L · 编译与日常开发

- [SUNB-125](https://multica.ai/sunbit/issues/01a2932b-d3f4-79fc-bebf-93f046e4658d) · [快速原生构建](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/bench/edit_build/dev-fast/README.md) 在 macOS arm64 和 Linux x64 修改 `logq`、`countd` 后，中位构建耗时比本项目默认值降低 35.7%–59.5%。处理十万条日志时运行耗时为默认产物的 2.8–3.8 倍。[SUNB-155](https://multica.ai/sunbit/issues/01a2a208-fe0e-7708-9c38-ce0f5dfefadd) 先测大工程阶段成本和 Windows 表现，[SUNB-156](https://multica.ai/sunbit/issues/01a2a209-09e4-756d-b48d-45a2730bfbff) 再依据数据选择增量解析、类型检查、模块和函数复用或并行构建与链接。
- [SUNB-132](https://multica.ai/sunbit/issues/01a2932e-1865-7886-86be-1652919f70b4)、[SUNB-133](https://multica.ai/sunbit/issues/01a2932e-302e-7dc3-b381-9efc31f7d3e7) · [监听首诊](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/bench/edit_build/watch/README.md) 中位数为 52–66 毫秒，每次完整检查。`bit dev --test` 已可按文件选取，选中入口仍整组重跑。旧进程会在重新检查前停止。[四千个未选测试文件的本机短测](sunbit-dev.md) 空闲 CPU 中位数为 9.25%。[SUNB-157](https://multica.ai/sunbit/issues/01a2a209-176e-700f-8fc8-7ce83956dc50) 用多包工作区检验按影响选测、用例过滤、有界并行、降低空耗和可选保留上一可用进程。漏测或依赖不明时回到全量。
- [SUNB-158](https://multica.ai/sunbit/issues/01a2a209-2408-7cc9-9b30-b71373a3be8e) · 围绕实际工程评估覆盖率、性能分析、火焰图、基准和静态检查。`bit bench`、`bit lint`、`bit fix` 为候选入口。保留 `bit format`，自动修复必须能预览、撤销和重新检查。

## M · AI 读代码、调试与复验

[SUNB-144](https://multica.ai/sunbit/issues/01a2988e-b4db-7302-a201-60e3693012fc) 的 [`bit debug`](sunbit-ai-debugging.md) 在 macOS 走 LLDB DAP，在 Linux 走 GDB MI2。一次请求限一个测试、一个精确断点、零或一次 `next`，读取顶帧 1–16 个整数或布尔变量。Windows 目前支持 PDB 产物，调用返回 `unsupported_backend`。`observed` 表示观测完整，测试本身仍可能失败。

[SUNB-145](https://multica.ai/sunbit/issues/01a2988e-c048-78cf-ac4f-db7b7ea1930c) 的 [对照实验](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/bench/debug/README.md) 中，固定探针的往返中位数从 6 降到 1，返回字节减少 36.5%，耗时略增。Qwen3-0.6B 在四个故障、三种工具条件、两种缓存和两组配置的 48 次故障试验中，联合修复通过 0 次。另有一个无故障对照。重复运行不能算成 48 个不同问题，也不能外推到其他模型。

**目标工作流。** 从失败测试提取结构化诊断、调用链和源码位置，提示可命中的停点与仍可读的变量。用预算内的观测比较预期值与实际值，保留无法读取、过期、截断和未复现状态。在独立副本应用修复，同时通过原失败测试和未向模型展示的保留回归，才计为修复。

| 评审方向 | 决定依据 |
| --- | --- |
| [SUNB-159](https://multica.ai/sunbit/issues/01a2a209-3107-7d1b-9db6-454cf75fe30c) 引导定位 | 先与日志和原快照同预算盲测。增加独立问题和模型，比较 CLI JSON 与 MCP 接入价值。 |
| [SUNB-160](https://multica.ai/sunbit/issues/01a2a209-3dab-7b24-bed2-0c1427d99b1e) Windows | 实机断点、单步、变量、取消和无遗留进程均需通过。 |
| [SUNB-161](https://multica.ai/sunbit/issues/01a2a209-48d3-72ca-9256-d1a0431756a2) 复杂观测 | 用实际盲测缺口决定第 N 次命中、有限多步、结构体、数组、切片和前后值差异。约束深度、字节和时间，保留旧协议。 |
| [SUNB-162](https://multica.ai/sunbit/issues/01a2a209-56ba-7616-9d5a-b6bc265719d1) 编辑修复 | CLI 与 LSP 共用诊断、自动导入与代码操作。核对 UTF-8、UTF-16、同名歧义和过期文档，复验修复前后结果。 |

## N · 语言、安全和原生互操作

[语言规则](../goose_spec.md) 已覆盖结构体、枚举、泛型、模式匹配、类型推断、引用、线性值、数据栈和池。协程、任务、线程、通道和工作池承担不同并发职责。[实现说明第 10 节](../implementation.md) 记录了比规范更保守的路径。[安全边界](sunbit-safety-boundaries.md) 区分静态拒绝、运行期检查和外部调用者责任。

| 工程问题 | 当前边界和评审方式 |
| --- | --- |
| [SUNB-163](https://multica.ai/sunbit/issues/01a2a20a-5ed0-73f1-9542-73f8842b9438) 借用与泛型 | 递归调用、合并引用和切片返回可能保守拒绝。先给出来源、冲突位置与安全改写，再评估约束和推断。[SUNB-61](https://multica.ai/sunbit/issues/01a26e9d-7afd-7070-87a7-af154ac307cc) 已评审[错误传播](sunbit-error-propagation.md)，继续使用 `return … from` 和结果枚举。没有决定引入新语法。 |
| [SUNB-164](https://multica.ai/sunbit/issues/01a2a20a-6bff-700e-84d0-90cabfc2cc67) 动态容器与并发 | [SUNB-112](https://multica.ai/sunbit/issues/01a27d3b-df23-74fe-a640-0b57d4b56d38) 已验证可变长消息的安全复制。进一步移动、组合、独占缓冲跨线程与范围优化需要证明无别名、释放恰好一次、越界仍被拦截。[资源跨等待](sunbit-linear-resources-and-coroutines.md) 当前先拆开并登记清理。只有真实下游需要等待后整体移交时才恢复 [SUNB-111](https://multica.ai/sunbit/issues/01a27d3b-d2ed-7388-85b0-ef6c39b56be9)。 |
| [SUNB-165](https://multica.ai/sunbit/issues/01a2a20a-789b-7143-ac6d-211ca8bc61de) 模块与绑定 | 检验嵌套、可见性、重导出、C 回调寿命与绑定生成。[SUNB-113](https://multica.ai/sunbit/issues/01a27d3b-e7bd-7621-ae67-228c21735045) 已验收回调边界。C++ 优先经 C ABI 包装，外部指针和回调注销仍有调用方责任。显式初始化无法满足真实原生包时恢复 [SUNB-114](https://multica.ai/sunbit/issues/01a27d3b-f216-7e0a-9099-29b024b747a7)。 |

每个规则变更都要有一个应通过和一个应拒绝的例子。按[测试指南](../testing.md)检查诊断、退出码和清理行为，并对照 JIT、原生 `-O0` 和 `-O2`。编译器、标准库、工具和既有包的迁移范围分别写明。

## O · 标准库和独立包

[源码接口清单](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/docs/stdlib-modules.tsv) 有 29 个模块文件，28 个含公开声明，`slice_pool_internal` 为内部模块，共 850 条公开声明。声明包含类型、成员与重载。标准库已有集合、文件、进程、时间、JSON、CSV、二进制、并发和网络基础能力。HTTP、HTTPS、SQLite 等还要区分[随工具链模块、预选包与独立包](sunbit-standard-packages.md)。候选按实际缺口选择，重依赖优先作为可选包交付。

| 使用场景 | 已有基础与候选 |
| --- | --- |
| [SUNB-166](https://multica.ai/sunbit/issues/01a2a20a-86ad-7258-bfdf-a4195238316b) 目录与归档工具 | 核查 YAML、TOML、XML、集合与排序、迭代器与流、目录遍历、临时文件、监听、ZIP、gzip、zstd 和定时调度。已有 [UTC 与固定偏移](sunbit-datetime.md)，地区时区和夏令时等待 [SUNB-115](https://multica.ai/sunbit/issues/01a27d3b-fba9-7a60-9bc2-2237c21441f6) 的日历场景。 |
| [SUNB-167](https://multica.ai/sunbit/issues/01a2a20a-94b7-75b8-882d-4118a5d01fc8) 网络 | [HTTP](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/examples/httpclient/README.md) 的回复正文上限为 8,192 字节，同源批次 1–4 项。[HTTPS](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/examples/httpsclient/README.md) 每次独立建连。先验证流式收发、背压、截断、取消与连接复用，再按需求评估 UDP 和 WebSocket。 |
| [SUNB-168](https://multica.ai/sunbit/issues/01a2a20a-a1b6-7684-9cd8-4afce52d8682) 数据与系统接口 | 从 SQLite 的连接管理、事务和迁移出发，分别评估 PostgreSQL、MySQL 与 Redis。第二个数据库驱动沿用 [SUNB-116](https://multica.ai/sunbit/issues/01a27d3c-0480-7084-aed2-1cc866e4e73b) 的真实使用方与隔离实例要求。另核对结构化日志、轮转、指标、追踪、健康检查、动态加载、IPC 和系统信息。 |
| [SUNB-169](https://multica.ai/sunbit/issues/01a2a20a-aefc-79a7-b1d8-bf70a07624d2) 测试 | 对照现有测试、测试替身、属性测试、模糊测试和覆盖率。保存最小失败输入与种子，能离线复现后再加入普通回归。 |

[SUNB-110](https://multica.ai/sunbit/issues/01a27d3a-99e3-7561-aef6-cbdb2a850e0f) 记录此前的语言与包扩展。已验收的消息和回调能力继续作为基线，余下五个条件分别由 [SUNB-111](https://multica.ai/sunbit/issues/01a27d3b-d2ed-7388-85b0-ef6c39b56be9)、[SUNB-114](https://multica.ai/sunbit/issues/01a27d3b-f216-7e0a-9099-29b024b747a7)、[SUNB-115](https://multica.ai/sunbit/issues/01a27d3b-fba9-7a60-9bc2-2237c21441f6)、[SUNB-116](https://multica.ai/sunbit/issues/01a27d3c-0480-7084-aed2-1cc866e4e73b)、[SUNB-117](https://multica.ai/sunbit/issues/01a27d3c-0e53-7ae1-b04c-5c667097d1e5) 跟踪。

## P · 可维护的服务

[`userd`](https://github.com/gfushilu07-arch/bit/blob/34b8297987ca702aab3f0f1db9d20c5fd7037f3e/examples/userd/README.md) 与 `userctl` 已能演示路由、增删改查、SQLite 写入、工作池和停机。[SUNB-118](https://multica.ai/sunbit/issues/01a29293-815b-7844-bc72-0acfbe8e72a0) 处理了替换异常线程时的旧请求。示例仅限本机 IPv4 回环与合成数据，不具备身份认证、访问隔离或入站 TLS。请勿转发端口或接入业务库。

- [SUNB-170](https://multica.ai/sunbit/issues/01a2a20a-c196-7d45-80f8-1902f74b86f3) 用第二个隔离应用检验可复用框架、中间件、路由与参数校验、鉴权和授权、入站 HTTPS、流式上传下载、WebSocket、SSE、配置、限流及优雅停机。分清应用、包和部署层的职责。
- [SUNB-171](https://multica.ai/sunbit/issues/01a2a20a-cdbf-7670-a0a6-c7c152d8c0e8) 另做可写服务的连续 48 小时混合读写。比较原生与 Docker 部署，覆盖连接池、事务冲突、超时、日志和监控、备份恢复、升级与回退。核对请求结果及落库数据。`countd` 的网络长测不能替代这项验收。

## Q · 包生态、学习路径和版本承诺

[工程与依赖](../packages.md) 已支持路径、Git、索引、原锁、离线缓存和 vendor。`bit publish` 与 `bit yank` 生成可审阅的签名提案，索引由维护者独立复核。LSP、重命名、VSIX 和文档站内搜索已有基础。可用 `bit doc --std file` 离线查看随包的文件接口。

- [SUNB-172](https://multica.ai/sunbit/issues/01a2a20a-dac3-7276-a1a2-c07c5c7f9cc0) 评估多包工作区、私有索引、官方可选包、版本文档与兼容检索。回放提交、撤回、旧锁恢复，明确运营方、服务状态和下载统计边界。传递依赖选版等待六组既有案例以外的冲突图 [SUNB-117](https://multica.ai/sunbit/issues/01a27d3c-0e53-7ae1-b04c-5c667097d1e5)。公共包中心等待跨组织试点、运营责任和部署授权 [SUNB-14](https://multica.ai/sunbit/issues/01a25588-e910-7871-ab01-940c11909ecf)。`pkg.bit.mbu.ltd` 只是候选名称。
- [SUNB-173](https://multica.ai/sunbit/issues/01a2a20a-e7ee-7ef5-9bc9-34983ae24519) 以中英文教程、分版本 API 搜索、错误手册、Rust／Go／C++ 迁移示例和可运行示例验证学习成本。在线执行需单独验证隔离与维护。VS Code 内的专属测试、调试界面沿用 [SUNB-20](https://multica.ai/sunbit/issues/01a25589-024d-7e3c-b97b-34bb3d76ffc4) 的恢复条件。[SUNB-178](https://multica.ai/sunbit/issues/01a2a20b-6ac8-7608-8912-aaeea64483c5) 跟踪仓库文档站点遗漏的链接目标。对照提交的 119 页中，链接检查报告 772 次缺失目标，含重复引用。该检查与官网部署分开。
- [SUNB-174](https://multica.ai/sunbit/issues/01a2a20a-f53c-76df-989a-ca0665a06fbb) 建议在 0.2 扩大多场景试用。记录独立下游的新旧源码、库 API、C ABI、工程与锁格式、命令与 JSON、平台下限、弃用迁移、签名交付、支持期限及回退结果。v1 仍由 [SUNB-13](https://multica.ai/sunbit/issues/01a25588-e266-7810-975b-1ed8c29f5c61) 等待明确兼容范围和维护责任。没有承诺版本日期。

## R · 有条件的长期方向

| 方向 | 重新评估的条件 |
| --- | --- |
| [SUNB-175](https://multica.ai/sunbit/issues/01a2a20b-002f-7e87-8ab5-d69676bdb5be) 新平台 | Linux ARM64、WebAssembly、交叉编译、Android 与 iOS 原生库、嵌入式，先有使用方、目标设备和目标端验证。C 后端受限或出现新目标时再看 LLVM [SUNB-18](https://multica.ai/sunbit/issues/01a25588-faa3-7096-a30d-32d8e8261714)。 |
| [SUNB-176](https://multica.ai/sunbit/issues/01a2a20b-0d5f-7b0c-bf37-6f4b8ff71c96) 系统场景 | SIMD、高性能服务器运行时、编译期元编程、原生 GUI 桌面、C/C++ 集成，先核对现有优化、`const for`、图形包和 C ABI。自举 [SUNB-19](https://multica.ai/sunbit/issues/01a25588-fe64-797a-afba-0fdd3a1682f7) 等待可量化的维护或交付收益。 |
| [SUNB-177](https://multica.ai/sunbit/issues/01a2a20b-1997-72ae-b18a-dd832af34a44) 扩展名 | 若文件识别妨碍实际使用，再评估 `.bit` 与 `.goose` 共存。先验混合导入、同名冲突、测试发现、格式化、编辑器、断点、离线交付及旧版回退。 |

## 对照资料与采用理由

| 一手资料 | 用于本项目的判断 |
| --- | --- |
| [Cargo 0.90.0 构建预设](https://github.com/rust-lang/cargo/blob/0.90.0/src/doc/src/reference/profiles.md) · [rustup 1.28.2 版本覆盖](https://github.com/rust-lang/rustup/blob/1.28.2/doc/user-guide/src/overrides.md) | 记录优化、符号、增量和剥离设置，公开实际选用的版本及原因。验证嵌套目录、环境覆盖和项目固定版，不照搬配置格式。 |
| [Rust 团队的并行前端实验，2023-11-09](https://blog.rust-lang.org/2023/11/09/parallel-rustc/) · [Go 1.24.0 测试缓存行为](https://github.com/golang/go/blob/go1.24.0/src/cmd/go/internal/test/test.go#L97-L125) | 前者是当时的 nightly 实验。并行收益要同时看线程和内存，测试命中缓存和真实执行要分开记录。 |
| [Microsoft Research，debug-gym，2025](https://www.microsoft.com/en-us/research/publication/debug-gym-a-text-based-environment-for-interactive-debugging/) · [LSP 3.17 Code Action](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/#textDocument_codeAction) | 参考 Python 交互调试研究设计等预算对照，另测 bit 的原生后端。编辑器修复从可预览的结构化编辑开始，验证范围、版本与回归。 |

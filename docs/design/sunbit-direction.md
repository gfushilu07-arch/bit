# bit lang 产品方向与技术架构

**2026-12-23 · bit lang 是一门对标 Rust 的独立系统编程语言。** 优先验证快速编译、快速开发和轻量交付，同时检验原生性能、内存与资源安全、AI 辅助开发和跨平台体验。产品范围包括通用系统开发。命令行工具、库和网络服务用于验证这些目标。

[能力盘点与 Rust 对照方法](bit-rust-roadmap.md) · [现行规范和 Goose 基线](../sunbit-spec.md) · [Multica 开发顺序](https://multica.ai/sunbit/projects/7634060e-9eb7-403a-939a-b561f0a35fe2?tab=issues)

以下为历史设计与评审记录。旧提交、原命令名和首版范围按当时的验证环境保留。

2026-12-22，项目及[源码仓库](https://github.com/gfushilu07-arch/bit)更名为 `bit`，主开发分支为 `main`。语言名从 Sunbit 改为 bit lang。以下保留原方案的上游基线和历次评审记录。

2026-11-30 · 待评审 · 语言名 **bit lang** · 工具链命令 **`bit`** · 上游基线 **Goose `f31704ff`**

## 产品定位与首版范围

bit lang 是一门基于 Goose 演进的独立系统编程语言。目标是让原本会选 Rust 的新项目，多一个能直接编译为原生程序的选择。用户选择 bit lang 的具体理由应可通过源码和测量来验证：处理一段输入时，可以直接借用其中的字段，引用有效期由编译器推断；构建动态数据时，可以按作用域批量回收存储。首批场景建议选命令行工具、解析器和数据处理程序。产品交付包括语言规范、编译器、运行时、标准库、开发工具、软件包和发行包。

**已经确定**的是独立语言定位和命令名 `bit`。**本次提请评审**的是首版语言模型、后端选择、Goose 源码兼容范围及交付顺序。Rust 源码或 crate 的直接编译属于另一种兼容目标。与现有原生库互操作建议走 C ABI。首个应用 `logq` 用于检验语言能否独立交付，从一个真实程序中发现标准库和工具链的问题。

**已有证据**来自固定的 Goose 基线。本地 macOS arm64 的 Debug 编译器已完成完整 baseline，19 个测试分组的通过和预期失败计数均与同一提交的上游 macOS CI 一致。bit lang 自有发行包仍需独立验收。[实测结果、已知限制与复跑方法](../sunbit-spec.md) · [编译器实现说明](../implementation.md) · [现有 CI](../../.github/workflows/ci.yml)

### 源码导航的实测结果

在 `f31704ff` 的 Git 跟踪文件中，`src/` 有 4 个 C++ 源文件和 69 个头文件。核心编译阶段由 `src/main.cpp` 按序包含，很多函数体位于头文件。另有 3,125 个 `.goose` 文件，其中 2,958 个在 `test/`。这两部分适合用不同的工具阅读。

| 要回答的问题 | 在本仓库的结果 |
| --- | --- |
| 改类型检查会影响哪些入口？ | 在固定提交的临时副本上运行 CodeGraph v1.6.6，默认索引用时 51.5 秒，记录了 390 个文件。`codegraph callers TypeCheckProgram` 同时返回命令行的 `Main` 和语言服务器的 `Analyze`，两处调用都经源码核对。适合用来发现需要一起回归的入口。[CLI](../../src/main.cpp) · [LSP](../../src/lsp_workspace.h) · [CodeGraph 版本](https://github.com/colbymchenry/codegraph/releases/tag/v1.6.6) |
| C++ 调用对应哪个定义？ | 使用 CMake 导出的 `compile_commands.json` 和本机 Apple clangd 21，从 `main.cpp` 的调用跳到 `src/typecheck.h` 的 `TypeCheckProgram` 定义。编译数据库带有实际的 C++20 参数和构建目录里的生成头文件路径。[类型检查入口](../../src/typecheck.h) · [clangd 编译数据库](https://clangd.llvm.org/design/compile-commands) |
| 标准库重载最终落到哪里？ | 此次 CodeGraph 默认索引中的 `.goose` 文件数为 0。仓库自带的 `goose lsp` 能从 JSON 示例的双参数 `read_file(path, src)` 跳到 `stdlib/os.goose` 对应重载。再按外部符号名 `gs_os_read_file` 可定位 C 运行时定义，也能在 CMake 生成的 JIT 符号表中核对。[示例](../../samples/18_json.goose) · [标准库声明](../../stdlib/os.goose) · [运行时](../../src/runtime/runtime_os.h) |

建议把 CodeGraph CLI 用作可选的编译器开发工具，先用它找调用者，再用 clangd、源码和针对性测试核对。阅读标准库和语言测试时使用 Goose 自带的 LSP。后续若多次需要从 AI 会话查询同一索引，再接 CodeGraph MCP。

## 技术架构

```mermaid
flowchart TD
    CLI["bit check / run / build"] --> FRONT["源码与 import → 解析 AST → 名称解析"]
    LSP["编辑器经 bit lsp"] --> FRONT
    FRONT --> TYPE["类型检查、引用根推断与函数特化"]
    TYPE --> INDEX["源码索引、编辑器诊断"]
    TYPE --> OPT["优化与边界检查消除"]
    OPT --> CHECK["check 返回检查结果"]
    OPT --> C["生成 C"]
    C --> JIT["run · TinyCC 进程内执行"]
    C --> NATIVE["build · 系统 C 编译器及链接器"]
    RT["C 运行时、操作系统接口"] --> JIT
    RT --> NATIVE
    LIB["bit lang 标准库与源码包"] --> FRONT
    NATIVE --> OUT["可执行文件或 C ABI 共享库"]
```

图中展示各入口共享的阶段。编辑器需要处理未完成的源码，分析时使用编辑器缓冲区并保留源位置。项目测试应在相同源码和相同诊断类别下比较 CLI 与 LSP；两者的报错数量和坐标编码可能不同。[编译驱动](../../src/main.cpp) · [LSP 工作区分析](../../src/lsp_workspace.h)

| 层 | 现有实现与边界 | 首版建议与验证办法 |
| --- | --- | --- |
| **语言规范** | 以固定提交的 `docs/goose_spec.md` 为起点。引用根约束一个视图能够存活的范围，只增长数组允许已有元素引用跨追加使用。 | 为 bit lang 建立版本化规范入口，记录采用的条款和差异。每条行为变更给出一份可接受程序和相邻的拒绝或失败用例，以及旧源码的迁移方式。 |
| **前端与语义检查** | C++20 编译器的 `lexer.h`、`parser.h`、`resolve.h` 生成并解析 AST；`typecheck*.h` 负责类型、引用根和函数特化。泛型按使用情形特化。 | CLI 与 LSP 继续使用同一套语义检查。声明位置、引用来源和目的地都来自前端。用“行内读取借用字段通过、把它保存到更长作用域遭拒”贯通规范、编译器与诊断。 |
| **优化与执行** | `optimize*.h`、`bce.h`、`codegen*.h` 在已检查的程序上优化、消除可证明多余的检查并生成 C。TinyCC 运行和系统 C 编译器构建消费生成的 C。 | 建议沿用现有 AST 与特化结果，保留 C 后端。对有确定结果的程序，比较 JIT 与原生运行、-O0 与 -O2 的输出及退出码。Rust 性能对照同时记录负载、机器、编译参数、时间和峰值内存。 |
| **内存、并发与 C 边界** | `src/runtime/` 管理数据栈和 OS 资源。语言用作用域回收动态值，线程通过类型化队列交换可发送的数据。C 接口已有宿主初始化、同线程调用导出函数和退出的约定。 | 将跨作用域引用、数组增长和收缩、线程消息、宿主线程限制列入支持范围说明。第三方 C 函数按声明的调用和内存契约使用。资源清理优先使用已有 `defer` 与库接口。协程和 `own` 在上游属于研究提案。[语言参考](../reference.md) · [运行时](../../src/runtime) · [所有权研究](ownership.md) |
| **标准库与包** | `stdlib/` 提供 OS、容器、JSON、二进制读写等接口。根源文件可以声明路径包和带 Git ref 的包，编译器负责解析和缓存。 | 预览版直接使用源码包。固定依赖用提交哈希，区分可移动标签和不可变提交。先验证冷缓存构建、热缓存离线构建和依赖版本冲突，再根据两个独立工程的结果决定项目清单、锁文件和包注册表的投入。[包模型](../packages.md) |
| **工具链与发行** | `src/main.cpp` 为命令入口，`toolchain.h`、`build.h`、`packages.h` 负责工具发现与构建。现有格式化、LSP、VS Code 扩展和打包脚本可复用。 | 正式入口用 `bit`。建议独立版本、缓存和标准库发现路径，继续接受 `.goose`。发行测试应从解包后的目录调用工具链，在仓库外构建程序，再把原生产物移到另一目录运行。[打包脚本](../../scripts/package_release.py) · [发行流程](../../.github/workflows/release.yml) |

**目录策略。** 保留 `src/`、`stdlib/`、`test/`、`bench/`、`vscode/` 和 `tree-sitter/` 的现有职责。[bit lang 规范入口与兼容基线](../sunbit-spec.md) 记录采用的版本和已知差异，首个用户工程计划放入 `examples/logq/`。语言变更以规范和测试为共同依据。上游修复按固定提交引入，在 bit lang 的兼容用例上复验后记录来源。首版先沿用现有编译阶段的物理布局，模块间若出现可测的编译耗时或维护问题，再拆分编译单元。

## 开发顺序与阶段验收

**第一项工程工作是冻结可比对的基线。** 在固定提交上查到 19 个已知失败夹具：11 个错误接受、5 个类型检查阶段失败、2 个代码生成阶段失败、1 个在特定优化级别输出错误。这是测试标记的清点。每项是否影响内存安全或首版支持范围，需要逐项核查。[已知失败的判定方式](../testing.md#known-fixture-failures)

| 顺序 | 依赖与交付 | 通过条件 |
| --- | --- | --- |
| **1 · 语言基线与缺陷分级** | 从 `f31704ff` 固定语言规则、编译器、运行时和测试。建立版本化规范入口、支持范围和已知差异，运行上游 baseline 并记录 19 项夹具的归属。 | 同一提交可重复构建。每项已知失败都有预期行为、影响范围和处置优先级。凡是会破坏首版承诺的错误接受或错误输出，列为发行阻断项。 |
| **2 · 独立工具链与语义修复** | 基线就绪后，一条线实现 `bit version/check/run/build`、资源定位、缓存和编辑器发现；另一条线用原有夹具修复阻断项。两条线使用同一规范基线。 | 在仓库外，`bit check` 能解释一条非法引用，`bit run` 与 `bit build` 产物对合法程序给出一致结果。标记修复的缺陷通过对应回归。安装 bit lang 的用户可以与 Goose 分别使用各自的资源目录。 |
| **3 · 首个完整应用** | 公开的 I/O、JSON、诊断与构建接口可用后，以第三方项目的用法编写 `logq`。筛选、计数、坏行和大文件用例分别暴露不同层的问题。应用可先在固定基线上开发，最终用 `bit` 验收。 | 同一套输入经两种运行路径产生一致的输出和退出码。固定最大行长、增加总行数测量峰值内存。缺口归到应用、标准库、类型规则或运行时，并附复现所需的普通用例。 |
| **4 · 首个可交付预览版（M1）** | 汇合工具链、阻断项修复和应用。使用现有打包流程生成候选归档，核验安装说明和校验和。 | Linux x64、Windows x64、macOS arm64/x64 的解包测试通过。另一位开发者能在仓库外构建应用，单独复制产物后仍能运行。随包说明准确覆盖已验证行为与已知限制。 |
| **5 · 首项独立语言演进（M2）** | 用首个工程的证据选题。建议优先评估借用视图的错误诊断：同时标出来源、存储目标和越界的作用域。若主要成本来自反复打开文件，则先比较作用域文件读取 API 和增加语言所有权规则的成本。 | 一项提案从用户程序、现有绕法和代价走到明确裁决。采纳的变更具备规范或 API 契约、实现、诊断或行为测试、兼容说明。保留旧用例并验证新旧行为差异。 |
| **6 · 多工程与版本承诺（M3 → M4）** | M3 用独立的二进制索引工具和版本化依赖检验缓存、离线重建及升级。M4 用两个工程和固定测试集核验版本兼容、支持平台与性能边界。 | M3 能以固定源码和依赖重建两个工程，并定位依赖冲突。M4 公布可依赖的语言和标准库范围、升级示例、目标平台和实测结果，再确定稳定版本号。 |

**工期口径。** 原估算的 11–18 个工作日覆盖一名熟悉 C++ 编译器的开发者完成 M1 的工具链接入、首个应用、测量和发行包验收。新增的基线梳理及阻断缺陷修复需在第 1 步后单独估算，四个目标的 runner 可用是排期前提。M2 之后按实测缺口排优先级。[M1 拆解与测试契约](../superpowers/plans/2026-11-30-sunbit-preview.md)

### M3 实现记录 · 2026-12-01

第二个工程选用 Git v2 包索引。文件格式公开，`git show-index` 可以给出每个对象的预期偏移，仓库本身也有可供交叉验证的真实索引。Git 2.49.0 的格式规定按首字节分桶，偏移使用网络字节序，高位表示转查 64 位表。go-git 5.16.0 在 `plumbing/format/idxfile` 中把索引读取与命令行分开，在桶内二分查找。Sunbit 入口负责参数和 I/O，独立的 `packindex` 源码包借用输入切片，用标准库 `binary` 读表。一次验证支持同一索引上的多个查询，只有测试借助 Git 生成期望值。应用的结构检查和 Git 对包内容的校验各有对应命令。[Git 2.49.0 格式](https://github.com/git/git/blob/v2.49.0/Documentation/gitformat-pack.adoc) · [go-git 5.16.0 查找实现](https://github.com/go-git/go-git/blob/v5.16.0/plumbing/format/idxfile/idxfile.go) · [Git 维护者对索引布局的说明](https://github.blog/open-source/git/gits-database-internals-i-packed-object-store/) · [packidx 用法和离线复验](../../examples/packidx/README.md)

macOS arm64 上，原生程序查询本仓库索引中的 20,626 个对象，逐项与 Git 2.52.0 的偏移一致。另用 Git 生成 SHA-1 与 SHA-256 两种索引，在 JIT 和原生模式核对命中、缺失和顺序；用构造的合法表验证超过 4 GiB 的偏移值。集成测试使用临时 Git 来源的两个完整提交，验证首次获取、缓存隔离、升级、离线重建与传递依赖版本提示。

2026-12-02 的审计补充了一个差分用例。两个对象都使用 64 位偏移时，把引用从 `0, 1` 调换为 `1, 0`，原实现接受，Git 2.52.0 的 `show-index` 报错。Git 的写入器按对象名顺序分配连续槽号，读取器也校验这个顺序。`packidx` 现在只需记录下一个槽号即可拒绝调换、重复和遗漏，校验使用常量额外空间。依赖冲突测试另用运行结果分别确认根工程选择旧版和新版的行为。[Git 写索引](https://github.com/git/git/blob/v2.52.0/pack-write.c) · [Git 读索引](https://github.com/git/git/blob/v2.52.0/builtin/show-index.c) · [回归用例](../../test/packidx_cli.py)

### M4 首项交付 · 两个应用的版本与发行包验收

从本轮起，发行包根目录提供 `logq` 和 `packidx`，对应源码放在 `examples/` 下，包含 `packindex/packindex.goose` 路径依赖。打包时用随包的 `bit build --offline -O2` 构建两个程序。发布工作流从归档解包，在临时目录用空包缓存重建工程，并对 JIT、重建产物、随包产物核对相同的输出和退出码。原生程序移到单独目录，清空 PATH 后运行。两个程序和编译器都核对目标架构。Go 1.25.0 的 `cmd/distpack` 按平台检查归档文件；Rust 1.90.0 的 bootstrap 按安装前缀和临时目标目录组织安装。Sunbit 沿用现有打包脚本与系统 C 工具链，把归档内容、目标架构和可观察行为作为本轮的兼容条件。[Go 归档检查](https://github.com/golang/go/blob/go1.25.0/src/cmd/distpack/test.go) · [Rust 安装实现](https://github.com/rust-lang/rust/blob/1.90.0/src/bootstrap/src/core/build_steps/install.rs) · [发行工作流](../../.github/workflows/release.yml)

2026-12-02，取固定提交 `3e9a0c8a` 的两份应用源码和测试，分别交给上次候选版 `snapshot-c234588` 的 macOS arm64 与 x64 工具链。两个归档均先与该次 `SHA256SUMS` 核对。每种架构通过 `logq` 的 74 项检查，以及 `packidx` 的 SHA-1、SHA-256、偏移表和离线依赖测试。x64 在 Apple Silicon 的 Rosetta 环境运行，两个 `packidx` 原生产物均用 `lipo` 核对架构。可在该固定提交检出源码后，以待比较工具链的绝对路径分别运行 `python3 test/logq_cli.py --exe /path/to/bit` 与 `python3 test/packidx_cli.py --exe /path/to/bit`。这项记录覆盖两份应用实际用到的语言和标准库接口。稳定版本号、其余平台的新版归档结果以及性能边界留待 M4 后续验收。[上次候选版](https://github.com/gfushilu07-arch/sunbit/actions/runs/46621913846) · [Sunbit 规范与兼容限制](../sunbit-spec.md)

本地 macOS arm64 的四模块 Release 构建清空了编译时标准库和 TinyCC 路径。移走构建目录后，从解包目录运行 CLI 隔离检查、两个应用的 JIT 与原生测试，以及 62 项样例检查，全部通过。两个线程样例按既有 TinyCC 限制仅运行原生路径。反向验证升级时，将 M3 提交 `998593e0` 的两个工程及其原始测试交给新工具链，两者均通过。发行脚本的失败重试测试覆盖第二个应用编译失败和最后一个可执行文件替换失败，确认原有产物可继续使用。[重试测试](../../test/release_retries.py) · [应用归档验收](../../test/packidx_cli.py)

### M4 · 管道查询与内存边界

在参数模式下，一次提交多少个对象名受操作系统的命令行长度限制。Git 2.52.0 的 `cat-file --batch-check` 从标准输入接收对象并逐个应答。`packidx INDEX --stdin sha1|sha256` 采用同样的输入方式。Git v2 索引没有哈希算法字段，显式指定算法使空输入也能先核验文件结构。索引只读取和校验一次，随后逐行查询。参数模式仍会先验证全部对象名，管道模式则保留坏行之前已经输出的结果。[Git 批量接口](https://github.com/git/git/blob/v2.52.0/Documentation/git-cat-file.adoc) · [Git 索引格式](https://github.com/git/git/blob/v2.52.0/Documentation/gitformat-pack.adoc)

合法的对象名只有 40 或 64 字节。原有 `read_line_status` 会先把整行追加到缓冲区，应用才能检查长度。Go 1.25 的 `bufio.Reader.ReadLine` 处理了 CRLF 恰好跨越缓冲区的情况，Rust 1.90 的 `BufRead::skip_until` 可在丢弃输入时推进至分隔符。Sunbit 在已有的标准输入锁与 C 标准库上实现有上限的重载，超过上限后继续读到行尾，返回独立的状态码。复用公开 API 的应用无需引入包依赖。[Go 行读取实现](https://github.com/golang/go/blob/go1.25.0/src/bufio/bufio.go) · [Rust 缓冲读取](https://github.com/rust-lang/rust/blob/1.90.0/library/std/src/io/mod.rs) · [Sunbit API 契约](../stdlib.md)

在 Apple M1、macOS arm64 上，用 Apple Clang 21.0.0 和 `bit build -O2` 构建原生程序。在 578,600 字节的 SHA-1 索引上，全部 20,626 个对象的结果与 Git 2.52.0 一致。另固定同一个索引和第一个对象名，分别输入 1 万和 100 万行，将 stdout 写入文件并核对全部输出。每种规模预热一次，再用项目的 `run_measured` 启动三个独立进程。峰值 RSS 的中位数均为 **2,473,984 字节**。这组数据衡量固定索引上查询数量的影响，索引本身仍整份驻留内存。复验可按示例指南选定 `idx` 和 `oid`，用下列命令测量。[应用指南](../../examples/packidx/README.md) · [进程测量实现](../../scripts/toolchain.py)

```sh
for count in 10000 1000000; do
    awk -v n="$count" -v id="$oid" 'BEGIN { for (i=0; i<n; i++) print id }' > queries.txt
    ./rebuilt-packidx "$idx" --stdin sha1 < queries.txt > /dev/null
    for trial in 1 2 3; do
        /usr/bin/time -l ./rebuilt-packidx "$idx" --stdin sha1 < queries.txt > offsets.txt
        awk -v n="$count" -v offset="$expected" '$0 != offset { bad=1 } END { exit (bad || NR != n) }' offsets.txt || exit 1
    done
done
```

### M4 · 工程模式预览的前后版本对照

2026-12-03，固定 `a697ef0a` 的应用源码和原始 CLI 测试。分别用 `snapshot-a697ef0`、`snapshot-ea3d704` 的 macOS arm64 和 x64 归档执行文件模式的 JIT 和原生测试。四个组合各通过 `logq` 的 74 项检查，以及 `packidx` 的 SHA-1、SHA-256、流式查询、错误处理和离线依赖升级检查。测试核对标准输出、标准错误和退出码，覆盖退出码 0、1、2。x64 通过 Rosetta 运行。新候选版另在 Windows x64、Linux x64、macOS arm64、macOS x64 的托管主机完成解包与工程模式重建，两版归档下载后均以各自的 SHA256SUMS 复核。[上次候选](https://github.com/gfushilu07-arch/sunbit/actions/runs/47086254078) · [工程模式候选](https://github.com/gfushilu07-arch/sunbit/actions/runs/47102950447)

性能测量在 Apple M1、macOS 27.0 arm64 进行。两版使用 Apple Clang 21.0.0、`bit build --offline -O2` 和同一份源码。每个程序预热一次，再交错运行五轮。每轮都逐字节检查输出，并核对退出码和 stderr。吞吐由行数除以耗时中位数计算，RSS 为单个原生进程的峰值中位数。此表记录这台机器的观测值。

| 输入 | 工具链 | 行/秒 | 耗时中位数（ms） | 峰值 RSS（字节） |
| --- | --- | ---: | ---: | ---: |
| `logq --count`，100 万条 JSON 日志 | `a697ef0` | 12,135,695 | 82.402 | 2,015,232 |
| `logq --count`，100 万条 JSON 日志 | `ea3d704` | 12,076,979 | 82.802 | 2,015,232 |
| `packidx --stdin sha1`，固定索引查询 10 万次 | `a697ef0` | 425,382 | 235.083 | 1,867,776 |
| `packidx --stdin sha1`，固定索引查询 10 万次 | `ea3d704` | 410,429 | 243.647 | 1,867,776 |

复跑时，将 `previous`、`candidate` 分别设为解包后的两个 `bit` 可执行文件的绝对路径。下列命令从 Git 导出当时的应用与测试。测量脚本同时记录输入的 SHA-256。[测量脚本](../../bench/project_compat.py)

```sh
fixed=$(mktemp -d)
git archive a697ef0a examples/logq examples/packidx test/logq_cli.py test/packidx_cli.py test/release_target.py | tar -x -C "$fixed"
for bit in "$previous" "$candidate"; do
    python3 "$fixed/test/logq_cli.py" --exe "$bit"
    python3 "$fixed/test/packidx_cli.py" --exe "$bit"
done
python3 bench/project_compat.py --previous "$previous" --candidate "$candidate" --examples "$fixed/examples"
```

## M1 签收后的五项设计 · 2026-12-02

12 月 2 日确定了以下两条开发线。协程 C1 到 C5 的候选验收结果和工程线接下来的开发顺序见下节。

| 开发线 | 建议顺序 | 何时进入下一阶段 |
| --- | --- | --- |
| 工程与包 | 项目清单 → 依赖锁与按提交缓存 → 私有只读 Git 注册表 | 清单和锁共同通过两个应用的兼容、冷缓存与离线验收后发布。出现两个独立消费者需要同一个命名版本时，再部署索引。[清单、锁与注册表评审稿](sunbit-project-packages.md) |
| 资源与控制流 | 协程语法与 C 状态机 → 带 `own` 的暂停与清理 → 任务树、异步流和取消 → 跨平台文件与网络 I/O → 仓库外离线构建和发行验收 | 用逐项文件扫描和并发回环连接，分别验收正常读完、提前结束、父组取消、在途 I/O 清理和跨平台一致性。[线性资源](sunbit-linear-resources-and-coroutines.md) · [完整协程技术方案](sunbit-coroutines.md) |

## 后续功能清单 · 2026-12-03 评审稿

源码基线 `a697ef0a` 已覆盖手动协程、受支持资源的 `own` 转移与清理、结构化任务、异步流、文件读取与 TCP。用发行包在仓库外离线构建 `filescan` 和 `tcp-loopback` 的候选验收已在 Windows x64、Linux x64、macOS arm64 和 macOS x64 通过。新工程目前仍需指定入口源码。同一个 Git 标签若被移动，两份冷缓存可能编译到不同提交。下一轮优先让新用户在克隆工程后能够找到入口、重建同一组依赖，并在编辑器里看到与命令行一致的结果。[源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/47086253978) · [四平台候选验收](https://github.com/gfushilu07-arch/sunbit/actions/runs/47086254078) · [移动标签的复验与接口草案](sunbit-project-packages.md)

### 工程工具链的交付顺序

| 顺序 | 待开发功能 | 合并或交付时怎样验收 |
| --- | --- | --- |
| 1 · P1，路径工程 | 在现有 CLI 入口读取 `bit.project` 的 `format`、`name`、`entry` 和 `paths`，复用键值解析器，把包声明交给 `ParseProgram`。首个提交只接通显式的 `bit check --project bit.project`。 | 从工程目录外检查临时副本。`logq` 无外部依赖，`packidx` 从相对路径取得 `packindex`。缺入口、重复包名、清单与源码要求不同路径均应指出错误位置。两个原有文件模式入口继续通过。[解析器](../../src/buildfile.h) · [编译入口](../../src/main.cpp) |
| 2 · P1，构建、运行和编辑器 | 让 `bit check`、`bit build` 和 `bit run` 在当前目录查找清单。显式工程路径也适用于三条命令。LSP 从选中的工作区根使用同一套来源解析。 | 从不同工作目录调用 `bit`，入口和包相对清单解析，程序的数据文件相对调用目录打开。编辑器能跳到路径包定义，断网时能诊断缺失依赖。对照两个示例的 JIT 和原生输出、退出码。[LSP 工作区](../../src/lsp_workspace.h) · [logq](../../test/logq_cli.py) · [packidx](../../test/packidx_cli.py) |
| 3 · P2，锁定和获取 | 新增 `bit lock` 和按包显式更新，让现有 `bit fetch` 支持按工程锁预取依赖。锁记录可达依赖、来源、依赖边及 Git 完整提交，缓存按不可变提交物化。开发者可提交锁并审阅升级差异。 | 在本地仓库将标签从 A 移到 B，并保留 A 可获取。旧锁在两份冷缓存中都构建 A，预取后断网仍构建 A。显式更新才得到 B。未受影响的节点保持原值，同一输入重写的锁逐字节一致。[现有 Git 获取实现](../../src/packages.h) · [Git 测试入口](../../test/packages_git.py) |
| 4 · P2，工程模式预览 | 将构建和 LSP 接入同一份只读锁快照，完成子模块校验、缓存污染检测、并发获取和原子替换。给两个示例补齐工程用法和随包验收。 | 模拟缺对象、过期锁、并发更新和写入中断，核对错误信息，确认失败后上一份锁仍可用。四平台从解包目录用预取缓存执行 `bit build --locked --offline`，再用原文件命令重建并比对结果。P1、P2 一起通过后对外提供工程模式。[包契约](sunbit-project-packages.md) · [发行验收入口](../../.github/workflows/release.yml) |

顺序 3 和 4 借鉴 Cargo 将索引元数据与包内容分开的做法，以及 Go 对未完整解包目录的检查。Sunbit 可复用现有 Git 客户端和文件锁。锁文件研究和维护者对合并冲突的分析支持把“相同输入生成相同锁”和“单包升级的差异可审阅”都列为验收项。这里验证的是依赖源码身份，可执行文件的字节一致性还取决于工具链和系统库。[Rust 1.90 随附的 Cargo 源码](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/cargo/sources/registry/mod.rs) · [Go 1.25 缓存实现](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modfetch/cache.go) · [Gamage 等，锁文件实证研究 v3](https://arxiv.org/abs/2505.04834v3) · [Nesbitt，锁格式取舍](https://nesbitt.io/2026/01/17/lockfile-format-design-and-tradeoffs.html)

### 工程预览之后

| 优先级与启动条件 | 待评审功能 | 交付依据 |
| --- | --- | --- |
| 优先 · 工程预览通过后 | 完成 M4 对新项目的兼容承诺。列出可依赖的语言、标准库、工程文件与平台组合，说明旧源码和工具链的升级步骤。 | 用上一个候选工具链和新工具链重建固定版本的应用，对照输出、退出码和可用后端。对工程模式给出最低工具链要求。用固定输入复测吞吐与峰值内存，再据此评审稳定版范围。[兼容基线](../sunbit-spec.md) · [应用与性能记录](../../examples/packidx/README.md) |
| 语言与标准库 · 下一个应用试点 | 建议用分块文件复制工具检验 `own` 与协程。先评审可写文件句柄的取得、借用和消费，再评审异步写的部分进度及取消契约。依据试点中重复出现的资源组合，再决定是否允许用户结构体持有 owner。 | 用空文件、跨多块的大文件和注入短写的测试核对每个字节。取消时核对已承诺的写入进度及句柄只关闭一次。结构体持有 owner 另用移动后误用、部分初始化失败和提前返回验证。试点 API 和语法需要单独评审。[现有文件接口](../../stdlib/file.goose) · [定位读取](../../stdlib/io.goose) · [线性资源设计](sunbit-linear-resources-and-coroutines.md) · [TCP 写进度先例](sunbit-coroutines.md) |
| 按需 · P2 完成且出现两个独立消费工程 | 实施 P3 私有只读 Git 注册表，让两个工程用包名和精确版本共享同一发布记录。 | 先用本地索引和两份独立缓存验收。两个工程锁到同一源码提交。版本撤回后新解析报错，已有锁仍可离线重建。同版本改指由索引检查拒绝。[注册表协议草案](sunbit-project-packages.md) |

## 初版定位的三个决定

| 决定 | 建议 | 影响 |
| --- | --- | --- |
| 首批要说服哪些开发者采用 Sunbit？ | 先服务在桌面和服务器操作系统上编写原生命令行工具、解析器和数据处理组件的人。 | 能优先验证引用推断、确定的存储生命周期和原生交付。若要把异步网络服务列为首批场景，网络 I/O、调度与取消语义就要提前。 |
| 首版继承到哪一层？ | 接受 Goose 的数据栈、引用根推断、消息并发和 C ABI，保留 C++20 → C 实现链路。独立维护规范、测试和发行。 | 可直接复用现有测试和平台支持。LLVM、独立中间表示与完整自举，分别等到有具体负载、工程成本或工具需求时提出。 |
| 首个预览版承诺什么兼容？ | 建议首版继续读取 `.goose` 和既有源码包，使用 `bit` 启动，单独管理版本和缓存。公开支持范围以验收结果为准。 | 固定上游样例可直接参与每日回归。若首版就引入新扩展名，需同步定义导入查找、同名文件优先级、编辑器识别和包迁移规则。 |

## 对照项目与取舍

下表固定在本次查阅的提交。提交日期用于说明维护活动。所列问题是维护者或用户报告的具体例子，不能代表整个项目的质量。

| 项目与版本 | 功能、依赖和目录 | 观察到的问题与对 Sunbit 的影响 |
| --- | --- | --- |
| **Hylo**，新实现 `32561886`，11 月 29 日 | 以可变值语义和泛型实现系统编程。编译器用 Swift，链接 LLVM 23。前端、后端和解释器在 `Sources/FrontEnd`、`Sources/BackEnd`、`Sources/Interpreter`，标准库和测试独立。旧仓库已明确把贡献者导向新实现。 | #685 报告带 Tab 的源码会让诊断箭头错位。Sunbit 应用项目和编辑器共用一组诊断位置用例；沿用 Goose 的引用根规则，独立评估语义改动。[新实现](https://github.com/hylo-lang/hylo-new/tree/32561886ddaddc1eeeb400d215f20cfc57baaa17) · [构建依赖](https://github.com/hylo-lang/hylo-new/blob/32561886ddaddc1eeeb400d215f20cfc57baaa17/Package.swift) · [问题记录](https://github.com/hylo-lang/hylo-new/issues/685) |
| **Roc**，`3e43bf22`，11 月 30 日 | 新编译器用 Zig。`src/parse`、`canonicalize`、`check`、`layout` 分别负责解析、规范化、检查和布局；`src/lsp` 同时有协议单测和调用真实编译器的集成测试。 | #13317 记录了编译器在错误信息里提示过时的类型语法。Sunbit 将 CLI、编辑器诊断和规范样例按同一条语言规则验收；每次改动继续按现有阶段组织源码。[编译器与测试](https://github.com/roc-lang/roc/blob/3e43bf22d3d8e6c241167ad82e07c7cb447f3343/src/README.md) · [问题记录](https://github.com/roc-lang/roc/issues/13317) |
| **Mojo**，`c271fd99`，11 月 29 日 | 2026 年 8 月开放编译器源码。C++ 编译器基于 MLIR，使用 Bazel。`Mojo/lib` 放编译库，`tools` 放命令，`stdlib`、`test`、`integration-test`、`proposals` 分开维护；子项目有自己的 `AGENTS.md`。 | #7839 记录用户需要为更多浮点类型提供字符串解析。高阶后端和日常标准库可用性是两项独立投入。Sunbit 先用真实应用识别标准库缺口，并沿用现有 C 后端；借鉴其提案、实现和集成测试的分工。[编译器结构](https://github.com/modular/modular/blob/c271fd99cb0c10915b7561fec8316817c42ea0b9/Mojo/docs/compiler/README.md) · [项目规则](https://github.com/modular/modular/blob/c271fd99cb0c10915b7561fec8316817c42ea0b9/Mojo/AGENTS.md) · [问题记录](https://github.com/modular/modular/issues/7839) · [团队发布文章](https://www.modular.com/blog/mojo-open-source) |
| **jaq**，`126f17a7`，11 月 19 日 | Rust 实现的 jq 类工具。Cargo workspace 把 `jaq` 命令、`jaq-core` 求值器、`jaq-json` 数据模型和 `jaq-std` 函数库拆开。 | 其完整查询语言需要专用求值器。Sunbit 的首个应用只提供固定的筛选和计数操作，使测试集中在参数、流式 I/O、对象生命周期和发布产物上。[项目](https://github.com/01mf02/jaq/tree/126f17a7f3137876aeaa73dd5246811068f767bd) · [workspace 依赖](https://github.com/01mf02/jaq/blob/126f17a7f3137876aeaa73dd5246811068f767bd/Cargo.toml) |

### 对内存模型有直接意义的研究

- **PLDI 2026，Escape with Your Self**。作者用可达性类型追踪表达式结果能访问的资源，并在 Lean 中验证了双向类型检查算法。Sunbit 可用同类问题检查自己的规范：当函数从多个输入中选择一个视图返回时，编译器怎样确定视图能存到哪个作用域？先用合法与非法程序界定这条规则，再衡量扩大推断能力的收益。这篇论文的证明适用于论文中的系统。[会议论文与摘要](https://pldi26.sigplan.org/details/pldi-2026-papers/92/Escape-with-Your-Self-Sound-and-Expressive-Bidirectional-Typing-with-Avoidance-for-R)
- **ECOOP 2025，Spegion**。作者研究隐式、非词法区域与带大小信息的分配。对 Sunbit 的启发是把“程序能否安全通过”和“存储实际占用到何时”分开测量。首个应用用不同输入规模、固定最大行长测峰值内存；只有测出与现有区域模型有关的具体限制，再做语言实验。[出版方论文](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.ECOOP.2025.15)

## AI 规则、技能与 MCP

- 仓库根 [AGENTS.md](../../AGENTS.md) 保存长期规则。[sunbit-language-change](../../.agents/skills/sunbit-language-change/SKILL.md) 只在改语言行为或标准库契约时提供阶段定位与验证方法，可随仓库版本演进。其格式参考 [Agent Skills 规范](https://github.com/agentskills/agentskills/blob/83021e2be457a9b6679148719c1f6074f0ad975e/docs/specification.mdx)。
- **GitHub MCP** 适合读取指定提交的源码、issue 和 PR；团队接入官方服务器时，可选择只读的 `repos`、`issues`、`pull_requests` 工具组。复核时保留 commit 链接和 issue 编号，未连接 MCP 的环境可以用 `gh api` 读取相同证据。[官方服务器与工具组选项](https://github.com/github/github-mcp-server/tree/1a3b6a7a9151343200f3566ac24ea5db29f7319e)
- **Context7 MCP** 可用于查 CMake 等外部依赖的版本文档。其官方 `context7-mcp` 技能适合团队需要标准化文档查询时选用。Sunbit 自身语义仍以工作区规范和测试为依据。现有服务能支持这两类工作，首版的构建和 CI 直接使用本地命令。[官方技能](https://github.com/upstash/context7/tree/dd443f807fb8d4d54ed05ffde176b21c159530ae/skills/context7-mcp) · [查询接口](https://github.com/upstash/context7/blob/dd443f807fb8d4d54ed05ffde176b21c159530ae/docs/api-guide.mdx)

## 发行归档的流式 SHA-256 · 2026-12-04

`sumcheck` 按块校验归档。三个平台的工具链均可直接编译普通 Sunbit 模块，因此把 `sha256` 随标准库发行。实现按 FIPS 180-4 使用 32 位无符号运算、大端字序和 64 字节块，复用已有的 `rotr` 与 `binary::u32be`。输入累计长度用 u64 字节数表示，转换成位数前检查标准上限。块内填充只发生在摘要副本上，调用方可继续追加。[FIPS 180-4](https://csrc.nist.gov/pubs/fips/180-4/upd1/final) · [接口与示例](../stdlib.md#sha256)

| 对照 | 接口、依赖与取舍 |
| --- | --- |
| Go 1.25.0 | `Write` 接受任意长度，`Sum` 在状态副本上完成填充。Sunbit 采用相同的快照语义，返回定长数组。[Go 实现](https://github.com/golang/go/blob/go1.25.0/src/crypto/internal/fips140/sha256/sha256.go) |
| RustCrypto sha2 0.10.9 | 提供软件后端和按目标选择的加速后端，依赖 digest 等 crate。若作为 Sunbit 原生包引入，离线构建还须准备 Rust 工具链或为发行目标预编译依赖。[Cargo 依赖与特性](https://github.com/RustCrypto/hashes/blob/sha2-v0.10.9/sha2/Cargo.toml) |
| OpenSSL EVP 3.x | 提供增量摘要和上下文复制。使用它需要目标机的 libcrypto 和对应的构建头文件，或在发行时提供库。开发机已有的 Homebrew OpenSSL 3.6.4 arm64 动态库占 4,872,736 字节，这是通用库的完整大小。[EVP 接口](https://docs.openssl.org/3.5/man3/EVP_DigestInit/) |

在 macOS arm64 上，以 `bit build --offline -O2` 对照两个读取 `argv[0]` 的小程序，一个直接输出它，另一个输出其 SHA-256。Mach-O 的 `__text` 分别为 69,016 和 71,252 字节，增量 2,236 字节。`otool -L` 显示二者都只链接 libSystem。标准库随包新增一个源码文件，无需拉取包或编译原生桥接。测量反映这两个程序在本机上的代码段大小。

macOS arm64 基线通过 6,335 项检查。使用发行脚本暂存的标准库，JIT 和原生在 `-O0`、`-O2` 下均通过离线验收。验证包含公开向量、填充临界长度、空更新、状态快照、复制后独立追加及 64 位长度边界。独立脚本生成 8 MiB + 37 字节二进制文件，用两种可重复的伪随机块长读取，每种都按原始 32 字节与 Python hashlib 比较。另以原生程序核对一百万个 `a` 的公开向量，并将 512 MiB 的零字节加一个 `x` 的结果与 hashlib 核对，覆盖位数进入第 33 位的情况。[RFC 6234 测试向量](https://www.rfc-editor.org/rfc/rfc6234#section-8.5) · [边界测试](../../test/stdlib/stdlib_sha256.goose) · [文件分块对照](../../test/sha256_stream.py)

## 发行清单校验工具 sumcheck · 2026-12-04

发行工作流在同一目录运行 `sha256sum *.zip *.tar.gz logq-* > SHA256SUMS`。GNU coreutils 9.7 的摘要解析器支持未标记记录、转义文件名和其他格式。Sunbit 选用工作流实际写出的未转义记录，保留模式位和文件名中的空格，用清单路径定位同目录文件。uutils 0.0.30 通过 clap 解析参数，并复用 uucore 的摘要和校验逻辑。Sunbit 的命令只接收一个可选的清单路径，依赖随工具链交付的 `os`、`file` 和 `sha256`。一个坏条目不会遮住后面文件的校验结果。完整格式、错误输出和退出码见工程说明。[发行工作流](../../.github/workflows/release.yml) · [GNU 源码](https://github.com/coreutils/coreutils/blob/v9.7/src/digest.c) · [uutils 源码](https://github.com/uutils/coreutils/blob/0.0.30/src/uu/hashsum/src/hashsum.rs) · [sumcheck 工程](../../examples/sumcheck/README.md)

macOS arm64 使用 `snapshot-ea3d704` 候选的原始清单、四个工具链归档和四个独立的 `logq` 程序。原生和 JIT 在 `-O0`、`-O2` 均退出 0，逐行输出与系统 `shasum -a 256 -c SHA256SUMS` 完全一致。在单独目录使用同一清单，更改 macOS x64 程序的一个字节，同时移走 Windows 程序。两个工具都退出 1，报告相同的两个失败文件和六个成功文件。发行脚本暂存的工程也已用包内标准库和空缓存离线构建，并校验同一份清单。[原候选包和清单](https://github.com/gfushilu07-arch/sunbit/actions/runs/47102950447) · [合成输入回归](../../test/sumcheck_cli.py)

使用同一个原生 `-O2` 程序分别校验 8 MiB、256 MiB 的全零文件，预期摘要由 Python hashlib 独立计算。在各自清单目录运行 `/usr/bin/time -l /absolute/path/to/sumcheck`，每种大小启动三个独立进程，取 maximum resident set size（字节）。

| 归档大小 | 峰值 RSS 中位数 | 三次中的最高值 |
| --- | ---: | ---: |
| 8 MiB | 2,015,232 | 2,015,232 |
| 256 MiB | 2,015,232 | 2,031,616 |

这次测量包括整个工具进程。程序复用 64 KiB 归档缓冲区，另以 8 KiB 分块读清单；单条超长记录在固定上限处停止保存。

跨平台文件名复核发现，旧解析器接受尾部点或空格以及 Windows 设备名，同一拼写可能打开另一个文件或设备。发行清单现在统一拒绝这些名称和 Windows 禁用字符，保留前导空格、中文和点开头的普通文件。设备名判断覆盖大小写、扩展名和上标数字；Go 1.25.0 的路径实现还查询 Windows 版本相关行为，Sunbit 选择在各平台执行同一套清单规则。既有候选清单均使用普通文件名。解析器按块查找换行并追加切片，跨块 CRLF 和超长行继续沿用 8192 字节上限。[Windows 文件命名规则](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file) · [Go 1.25.0 路径实现](https://github.com/golang/go/blob/go1.25.0/src/internal/filepathlite/path_windows.go)

### 校验用户实际下载的归档

下载指南要求用户选择一个平台，候选总清单列出八个文件。GNU coreutils 9.7 的 `--ignore-missing` 按文件是否存在筛选；GitHub CLI 2.75.0 的 `release verify-asset` 接收一个本地文件，通过 API 查找并验证对应发布的证明。Sunbit 使用已有离线清单，按用户给出的名称逐字节查找唯一记录，复用现有记录解码与 SHA-256 读取逻辑。只保存所选摘要，清单读取及关闭成功后才打开文件。这样，即使后续记录中出现坏行或重复名称，用户也不会收到该文件已校验成功的输出。[GNU coreutils 9.7](https://github.com/coreutils/coreutils/blob/v9.7/src/digest.c) · [GitHub CLI 2.75.0](https://github.com/cli/cli/blob/v2.75.0/pkg/cmd/release/verify-asset/verify_asset.go) · [用法和退出码](../../examples/sumcheck/README.md)

本机使用已发布的 `snapshot-b1050d5` 的 macOS arm64 和 x64 工具链分别离线重建新源码，x64 在 Apple Silicon 上通过 Rosetta 运行。下载目录中只放原始清单和本架构归档，JIT 和原生后端在 `-O0`、`-O2` 下均返回 0，摘要与系统 `shasum` 一致。完整目录的八行结果也与 `shasum -a 256 -c SHA256SUMS` 一致。回归覆盖指定名称缺失、文件损坏、重复记录、清单前后坏行和含空格的名称。[CLI 回归](../../test/sumcheck_cli.py)

单文件模式复查发现，另一条记录的名称含非法 UTF-8 时，原实现仍可能报告所选文件成功。标准库的路径约定使用 UTF-8，Go 1.25 的 `utf8.Valid` 和 Rust 1.90 的 `str` 校验也都区分非法序列与合法的 U+FFFD。为让旧候选工具链继续离线构建此工程，应用复用已有的 `each_utf8` 和 `push_utf8` 对非 ASCII 名称作往返检查。ASCII 名称直接沿用字节检查。名称上限统一取清单每行 8192 字节减去 66 字节前缀，超限的 `--only NAME` 在读取清单前报参数错误。[Go 1.25](https://github.com/golang/go/blob/go1.25.0/src/unicode/utf8/utf8.go) · [Rust 1.90](https://github.com/rust-lang/rust/blob/1.90.0/library/core/src/str/validations.rs) · [标准库文本接口](../stdlib.md)

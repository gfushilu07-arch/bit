# Sunbit 工程清单、依赖锁与私有注册表

## 独立库与消费工程

2026-12-14 · [SUNB-64](https://multica.ai/sunbit/issues/01a26e9d-a935-7f17-84d4-c232439eb09d) · [可运行的建库示例](../packages.md#create-and-consume-a-library)

库作者运行 `bit init --lib calc` 后，`bit.project` 用格式 1 直接指向 `calc.goose`。该文件声明 `namespace calc;` 并提供公开函数。`tests/calc_test.goose` 提供测试入口和断言。消费方以 `import calc;` 访问包，应用的 `main.goose` 留在自己的工程中。目录名与导入名可以通过 `--name` 分开指定。

| 方案 | 在 Sunbit 中的结果 |
| --- | --- |
| 额外生成带 `main` 的宿主 | 旧工具链可以运行，但宿主和真正的库入口可能导入不同的依赖，应用入口也会随库进入 Git 仓库。 |
| 增加库目标与清单字段 | 能表达独立的编译产物，需要同时调整旧清单解析、锁、LSP 和构建命令。本次消费的是源码包，不需要额外的编译产物。 |
| 直接选用现有包入口 | [模块规则 §11.1](../goose_spec.md#111-modules-and-globals) 已规定按包名找到同名文件。检查和入锁从这个文件开始，测试复用现有测试入口与 `TestLock`。实测旧编译器也能处理该布局。 |

[Cargo 0.91 的初始化命令](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/commands/cargo-init.md)区分库和应用，[实现](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/cargo_new.rs)会校验名称及 Windows 保留字。Sunbit 沿用 `--lib`、`--name` 和现有导入名检查，复用离线导出时的设备名规则。另排除 `main` 的大小写变体，避免在默认应用中与本地 `main.goose` 冲突。[Go 1.25 的模块初始化](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modload/init.go)拒绝覆盖已有模块文件，[Go 的测试示例](https://go.dev/doc/tutorial/add-a-test)让包在本目录直接测试。Sunbit 继续用已有的 `tests/` 发现规则，排他创建文件并最后写入清单。写入报错时按逆序移除本次创建的文件与空目录。

库作者用 `bit add oracle --test --path ../oracle` 添加测试辅助包后，只有该库工程的格式 3 测试图能访问它。消费工程从可达的源码导入构造自己的锁。路径来源直接读当前源码，Git 来源固定到提交。库作者需要的生产依赖仍按原有根工程声明规则处理。

**复验。** 运行 `python3 test/project_library.py --exe build/bit`。用两个路径工程和一个固定提交工程调用同一库，移走测试辅助包后仍能运行。更新库实现后，两个路径消费者输出 43，固定版输出 42，三个锁都保持原样。另在 macOS arm64 用 `snapshot-039c79b` 对新建的格式 1 库检查和运行两种测试后端，原锁客户端输出 42。旧工具链不提供建库命令。

## 从命令行查询源码接口

2026-12-14 · [SUNB-65](https://multica.ai/sunbit/issues/01a26e9d-b9ec-7859-aa76-53996ee43a48) · [命令与 JSON 格式 1](../command_line.md#bit-doc)

[Go 1.25 的 go/doc](https://github.com/golang/go/blob/go1.25.0/src/go/doc/doc.go)从包的语法树取得声明并选择可见范围。[Go 作者的示例测试](https://go.dev/blog/examples)把文档代码交给测试执行。Sunbit 用现有的声明注释保留可编译的消费方示例，查询时只提供源码，回归时在独立工程编译运行。这样既不用启动语言服务器，也不会在查询第三方包时执行示例。

[Rust 1.90 的 rustdoc JSON 类型](https://github.com/rust-lang/rust/blob/1.90.0/src/rustdoc-json-types/lib.rs)分开记录格式版本、条目、来源和文档。直接套用其跨 crate 索引需要维护持久符号身份和专用读取器。Sunbit 0.1 以单次查询的相对路径、标识符位置和签名区分重载，不承诺位置跨修订稳定。[In-N-Out（2025）](https://arxiv.org/abs/2509.01560)研究工具 API 之间的参数关系，启发了单列参数和返回值的选择。论文的基准针对工具调用，不能据此推断本命令能提升生成代码的正确率。

按[模块规则 §11.1](../goose_spec.md#111-modules-and-globals)和[C 导出规则 §7.11](../goose_spec.md#711-exporting-goose-functions-to-c)，顶层声明可以跨文件使用，命名空间与包是两个维度。C 导出名单会漏掉普通函数，目录扫描又会把测试和未导入的模块算进去。工程模式复用 `UseLock`、`ParseProgram` 和 `VerifyGraph`，按文件的包身份选取声明。标准库模式只展示指定模块。两种模式都使用解析阶段的类型拼写、LSP 的签名与文档渲染、类型检查器对标准库内部函数的限制。别名保留原名，未标注的返回值不猜测。

用 `python3 test/project_doc.py --exe build/bit` 对照锁定的本地路径、Git 和导出目录。逐字节比较报告，验证文档示例、语言服务位置、同名声明、重载、缺失缓存、已修改的导出文件和原锁不变。旧的 `--dump-docs` 由 `test/doc_comments.py` 独立验证。

复审时在 macOS 的大小写不敏感卷复现了 `--std FILE` 误列 `file::native_open` 的问题。参考 [Go 1.25 的导入路径大小写检查](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/load/pkg.go)，标准模块查询在打开前核对目录条目的实际拼写。这样交给编译器的名字与判定标准模块身份的文件名一致。[CommonMark 0.31.2 的围栏规则](https://spec.commonmark.org/0.31.2/#fenced-code-blocks)要求结束符与开始符同类且长度足够。提取器记录外层围栏，只返回完整、无缩进、由三个反引号和语言名开头的源码示例。

## Git 包中心的包身份与只读副本

2026-12-14 · [SUNB-73](https://multica.ai/sunbit/issues/01a26eb5-2fec-77c1-bec8-ccbd02848f24) · [本地复验与锁样本](../packages.md#checking-a-registry-and-its-replicas)

### 谁决定一个版本的内容

一个发布版本由清单中明确选择的索引 URL、导入名和精确版本共同标识。该标识一经发布，就固定到源码仓库 URL、Git 对象格式和完整提交。锁中另存 `indexCommit`，以便审阅当时使用的索引快照。两个 URL 按工具链现有字符串规则比较，不推断大小写、尾斜线、主机别名或不同协议是否等价。清单中的索引别名只用于查到 URL。当前工程中一个导入名只允许一个来源，生产图和测试图共用这个约束。

| 仓库 | 内容与写入边界 |
| --- | --- |
| 编译器仓库 | 维护 `bit`、标准库、评审工具和临时夹具。独立包源码与正式索引各自发布。 |
| 官方索引 `sunbit-index.git` | 规划由 GitHub 承载主分支 `main`。沿用 `registry.json` 格式 1，管理员通过 `publishers/_registry.allowed` 单独授权 `publishers/packindex.allowed`。签名发布写入 `packages/packindex/1.4.0.json`，撤回只追加 `yanked/packindex/1.4.0.json`。 |
| 包源码仓库 | 作者在自己的公开 Git 仓库维护已发布的提交，建议保留受保护的版本标签。公共记录只含 `name`、`version`、`url`、`objectFormat`、`commit`。移动标签不改变发布身份。 |
| 只读索引 | 计划由 Gitee、GitCode 从 GitHub 单向同步已确认的索引。官方镜像和备份均不包含第三方包源码。 |

### 源码由谁保存和分发

2026-12-14 · [SUNB-77](https://multica.ai/sunbit/issues/01a26eb6-45bc-76ea-ba44-6d55b50ae072) · [SUNB-80](https://multica.ai/sunbit/issues/01a26eb8-8481-72f9-9039-89992ff91e12)

Sunbit 0.1 的公共包中心只维护签名索引。用户从作者仓库直接取回锁定的提交，也可显式配置作者或团队维护的源码镜像。索引维护方无需自建下载服务器。作者预检会临时下载指定提交。[维护工具](sunbit-registry-writer.md)在维护者工作机或临时托管任务中独立浅取新版本，核对后清理。索引同步和备份无需下载各包的历史源码。验收时分别统计索引体积、单次校验流量与临时空间、消费者从作者仓库下载的字节数。

参考 [Swift Package Index 的仓库登记规则](https://github.com/SwiftPackageIndex/PackageList/blob/main/README.md)（2026-12-14 查阅）与 [Cargo 0.91.0 的本地依赖交付](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/commands/cargo-vendor.md)。集中保存全部源码能在作者删库后继续供新机器下载，但会长期占用存储和分发带宽。按当前成本约束，官方不提供这项保证。若所有可用来源都失去原提交，空缓存取回必须失败并保留原锁。已有完整缓存的工程仍可离线使用，支持导出的工程可提前执行 `bit vendor --locked` 并自行保存导出目录。

### 已验证的边界

- [本地回归](../../test/registry_mirrors.py)使用独立的裸仓库传输对象。四个副本拒绝 Git 推送，两个模拟站点各有一份索引和一份源码。受信任起点、授权、发布和撤回使用临时测试身份和[既有评审工具](../../scripts/check_registry.py)。夹具只准本地文件传输，不需要公网账号。
- 三个站点共用同一组逻辑 URL。每次从空缓存创建锁，逐工程比较 `bit.lock` 和 `bit deps --json` 字节。包名相同、索引 URL 不同，即使两个索引的提交相同也须重锁。以前确认的同版本改指会被索引评审和显式更新分别拒绝。首次用空锁解析仍取决于所选索引及其发布审查。
- 精确版本只选指定版本。格式 3 显式使用范围时，已有满足要求的锁仍可复用。夹具的 1.6.0 保留函数签名却停止接受 SHA-256 索引，升级预览的检查和编译均通过，JIT 和原生测试都失败，原锁不变。
- 主索引撤回 1.4.0 后，两个副本仍指向撤回前的提交。新选版和显式更新以主索引验证撤回。已锁工程可仅从完整源码副本冷取原提交并离线重建，取不到该提交时失败。锁里不写物理取回地址、临时目录或同步时间。

### 用户级 Git 镜像

2026-12-14 · [SUNB-74](https://multica.ai/sunbit/issues/01a26eb5-4096-7b7a-ad2e-f668366cceb4) · [源码版命令和 JSON 示例](../packages.md#user-git-mirrors)

用户在 `$SUNBIT_HOME/registry-mirrors.json` 保存格式 1 的有序规则。设置独立于工具链的 `config` 和缓存盘，沿用文件锁、加锁后重读和同目录原子替换。读取时拒绝重复键、未知字段和无效值。没有用户目录时忽略工程下的隐式 `.sunbit`，写入要求显式指定 `SUNBIT_HOME`。同一进程首次需要在线路由时取一份配置，避免同一次解析读到两套策略。离线和正常命中缓存时无需读取。

按 `kind` 和原始完整 URL 区分索引和源码。每个目标是终点，同种类内禁止链和环。保留原锁、缓存键、Git 的 `remote.origin.url` 和依赖图。已确定完整提交的工程源码才可按顺序取回。每次尝试都从干净临时目录开始，验证对象类型、提交及工作树后才发布。普通本地、SSH、file、未匹配来源及旧版 `goose` 保留原路径。匹配的独立文件导入要求先固定工程提交。工程内的分支、标签和子模块按下节处理。镜像检出禁用 Git 自动递归下载和 LFS 自动下载。LFS 仍不在支持范围。

Git 2.51 的 [insteadOf](https://github.com/git/git/blob/v2.51.0/Documentation/config/url.adoc) 会做最长前缀替换。[ls-remote --get-url](https://github.com/git/git/blob/v2.51.0/Documentation/git-ls-remote.adoc) 可在本地展开目标。每个地址先在取回目录核对，遇到不同地址立即停止，探测输出不进入进度行。拉取命令同时关闭通用和对应 URL 的 [HTTP 重定向](https://git-scm.com/docs/git-config/2.51.0#Documentation/git-config.txt-httpfollowRedirects)。这些检查针对 Git 选择的仓库 URL。仍信任本机 Git、代理、DNS、证书、过滤器及用户环境，不能保证流量经过哪台物理主机。

仅在 Git 返回 128，且完整诊断对应当前地址无法解析或当前对象明确缺失时，才进入下一地址。对已确定的提交，`--allow-origin` 只在末尾追加原地址。拒绝未公布对象、认证失败、重定向、无法识别的本地化错误及对象验证失败都会停止，用户可重新指定 `--to`。老工具链忽略设置，要求限制传输的工程回退时应使用已填充缓存和 `--offline`。

索引规则可独立维护。新选版按下文的[主索引确认规则](#新选版的主索引确认)执行。原锁取回无需读取索引。SUNB-73 夹具的 Git 前缀改写只用于未启用用户规则的本地实验。

用 [设置回归](../../test/registry_settings.py) 验证两进程写入、缓存换盘、中文目录、畸形设置和原锁重用。[HTTPS 回归](../../test/registry_https.py) 使用临时证书、回环服务和 Git 自带的 `http-backend`，记录实际路径和顺序，覆盖仅镜像、显式回源、同名标签、HTTP 302、403、旧协议和热缓存。公网部署需要单独验收。

复审发现缺少入口的版本在报错前已进入正式缓存，删除最后一个子模块后遗留的 `.gitmodules` 也会导致正常镜像被误拒。现行实现要求发布前存在普通文件形式的包入口，命中旧缓存时也会复查。按 [Git 2.51 子模块对象模型](https://github.com/git/git/blob/v2.51.0/Documentation/gitsubmodules.adoc)，是否存在子模块由索引中模式为 `160000` 的 gitlink 决定。HTTPS 回归分别检查缺失入口、同名目录和仅保留元数据三种情形。

### 新选版的主索引确认

2026-12-14 · [SUNB-78](https://multica.ai/sunbit/issues/01a26eb7-5310-713e-a39b-24c19e24ced5) · [配置示例](../packages.md#confirming-a-mirrored-index) · [回环验收](../../test/registry_index.py)

匹配 `index` 规则的索引需要显式允许 `--allow-origin` 才能新选版。用户已保存该选项的规则升级后会访问规范主站。未配置索引规则的工程沿用 Git 的 HEAD。旧锁、选择器、包身份和缓存键均保持原格式。发布者签名由主索引的写入流程核对，客户端信任规范 HTTPS 主站公布的分支。

| 阶段 | 操作与失败处理 |
| --- | --- |
| 确认 | 每次需要选版时用 [Git 2.52.0 的 ls-remote](https://github.com/git/git/blob/v2.52.0/Documentation/git-ls-remote.adoc) 只认规范仓库的 `refs/heads/main`。应用和测试共享一次查询。只允许镜像时在联网前报 `requires a confirmed snapshot`。主站断开或分支缺失时报 `cannot confirm registry main`，即使本地已有缓存也停止。 |
| 取回 | 以规范 URL 和确认的提交号加锁。沿用源码镜像的重试规则，请求该对象，最后允许回源。临时裸库验证提交类型和 `registry.json` 后整体改名。失败诊断 `cannot fetch confirmed index` 包含规范地址和提交号。全程不检出索引工作树。 |
| 选版 | 在同一提交读取版本和撤回记录。精确版本撤回时报 `was withdrawn at`，范围无可用版本时报 `no active release`。已锁的其他包沿用自己的版本和索引提交。升级审批包含整个候选锁，应用时重新解析，提交号变化后要求重新预览。 |

[Cargo 0.91.0](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/reference/source-replacement.md)要求替代源内容等价。[SwiftPM SE-0219](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0219-package-manager-dependency-mirroring.md) 在 Swift 5.0 引入按依赖配置镜像的能力。这里允许副本同步有先后，要求传输对象与主站确认值相同。与[Go 模块镜像](https://go.dev/blog/module-mirror-launch)的存储取舍不同，官方只同步元数据。参照 [Package Managers à la Carte v5](https://arxiv.org/abs/2602.18602v5) 对依赖解析语义的分析，沿用现有选版器，独立验证传输和选版。

**仅镜像时禁止新选版。** 在只读副本模拟签发独立的 SSH 附注标签。先签发，再在主站撤回 `1.4.2`。副本上的标签与本地 `main` 一致，仍在 24 小时窗口内且通过 [Git 2.52.0 verify-tag](https://github.com/git/git/blob/v2.52.0/Documentation/git-verify-tag.adoc)，但看不到撤回。首次使用没有更高序号可供比较。试验也验证了新旧公钥交接，已过期、时间在未来、绑定其他索引和序号较低的标签本身仍可通过验签。[TUF 1.0.31](https://github.com/theupdateframework/specification/blob/v1.0.31/tuf-spec.md) 分开处理签名、版本和时效。试验仅在夹具内进行。工具链未启用标签授信、持久序号或自动续签。

在 macOS arm64 上分别使用 Git 2.52.0 和 Apple Git 2.54.0 运行 `python3 -I test/registry_index.py --exe build/bit`。SHA-1 和 SHA-256 均在主站默认分支与同名标签指向旧提交时选中正确版本，跳过落后副本并忽略领先副本新增的版本。SHA-1 另测两个工程并发冷取，两个进程各确认一次，共用一次索引传输。撤回后原锁只取源码，断网测试和 LSP 定义跳转通过。升级复验覆盖 JIT 与原生测试，失败均比较清单与锁的原始字节。

#### 主分支同名后缀和选版成本复审

2026-12-14 复审 `4e2cd0eb`。[Git 2.52.0 的引用匹配](https://github.com/git/git/blob/v2.52.0/Documentation/git-ls-remote.adoc)允许从任一斜线后的部分开始匹配。实际在 Git 协议 v0、v2 下，查询 `refs/heads/main` 都会额外列出 `refs/heads/archive/refs/heads/main`。原来的单行假设让 `bit lock` 和 `bit publish --dry-run` 都失败。现在解析器、作者和维护工具只接受唯一一条完整引用名相等且对象号有效的记录。移除真正的主分支后，同名后缀和标签均不能替代它。

使用 [Git 2.52.0 的 ls-tree](https://github.com/git/git/blob/v2.52.0/Documentation/git-ls-tree.adoc) 在一个提交上同时读取发布和撤回路径。精确请求指定两个文件，范围请求指定两个目录。保留选中记录的对象号，直接读取该对象。macOS arm64 上对同一份含 25 个版本的本地索引运行热缓存 `bit lock --update dep`，用 Git Trace2 统计顶层 Git 进程。精确版本 `1.0.24` 从 11 次降到 10 次，范围 `^1.0.0` 从 12 次降到 10 次。两次更新前后的锁逐字节一致。回环回归还验证应用与测试两个包各一次目录读取。

### 在一个索引内查包

2026-12-14 · [SUNB-79](https://multica.ai/sunbit/issues/01a26eb7-641d-71d5-b2aa-75a48498230b) · [终端与 AI 使用示例](../packages.md#finding-packages-in-one-git-index) · [查询回归](../../test/registry_discovery.py)

`bit search` 和 `bit info` 只接受一个显式索引 URL 或清单里的一个别名。别名解析使用现有清单校验，不要求入口文件或锁可用。没有默认站点。查询词只在本机匹配。两个命令都不读取包源码、运行构建或改动清单与锁。未知版本的兼容性由应用测试判断。

| 设计对照 | Sunbit 的选择 |
| --- | --- |
| [Cargo 0.91.0 search](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/commands/cargo-search.md) 默认返回 10 项，最多 100 项。[同版索引](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/reference/registry-index.md)单独记录撤回。 | 搜索沿用这两个数量限制。详情默认最多 100 个版本，单个历史版本可以精确查询。撤回版本没有添加命令。 |
| [Go 1.25.0 list](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/list/list.go)提供结构化版本列表。[crates.io 团队 2026 年 7 月记录](https://blog.rust-lang.org/2026/07/13/crates-io-development-update/)讨论了避免每次请求重复计算的问题。 | 文本和 JSON 共用有序结果。复用已经确认的 Git 对象，不引入数据库或搜索服务。Git 索引没有描述字段，结果只展示实际记录。 |
| [Git 2.52.0 ls-tree](https://github.com/git/git/blob/v2.52.0/Documentation/git-ls-tree.adoc)支持递归列目录和零字节分隔。[cat-file --batch](https://github.com/git/git/blob/v2.52.0/Documentation/git-cat-file.adoc)按对象回应类型、字节数和内容。 | 搜索一次遍历 `packages` 和 `yanked`，详情将路径限定到包名或版本。按数字分段比较版本。确定展示范围后，复用同一 Git 进程按需读取并校验记录。每条记录上限 1 MiB。输出数量受限，全索引搜索仍需读取所有记录的路径。 |

复审中对照 [Cargo 0.91.0 info](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/commands/cargo-info.md) 的默认选版。Sunbit 查询不根据本工程的锁或工具链推断兼容性。详情截断时，若列表全被已撤回的新版本占满，最后一项留给最高可用版本，保持数字倒序。指定 `--version` 时仅回答该版本。用 `test/registry_discovery.py` 覆盖连续撤回、全部撤回和从工程外复制命令，核对 `add` 与 `lock` 指向同一个清单。

每个规范 URL 的缓存目录中，`last-confirmed` 只记录最近一次确认并通过索引格式检查的提交号。按 URL 串行确认并原子更新文件。离线读取只接受完整提交号，在对应裸库再次核对提交、格式和展示记录，标记为 `offline-possibly-stale`。从旧工具链升级后首次查询可能需要先联网。查包不会为安装固定任何选择。[锁文件研究 v3](https://arxiv.org/abs/2505.04834v3)讨论了依赖解析与锁定的关系。这里按现有规则，在实际解析新依赖时重新检查撤回。未导入的声明仍然不取源码。

在 macOS arm64、Git 2.52.0 上运行 `python3 -I test/registry_discovery.py --exe build/bit`。同一热索引有 125 个匹配名称，返回 1 项和 100 项均记录 6 次顶层 Git 调用。各含一次目录遍历和一次批量读取。两份独立工程分别用文本命令和 JSON 参数添加精确版本、导入、锁定，离线 JIT 和原生测试通过。再测查询后撤回，应用已有导入时 `bit add` 失败，先声明后导入时 `bit lock` 失败。两次失败均保留命令执行前的清单和锁。镜像、仅镜像和两种 Git 对象格式的线上路径由[本机 HTTPS 回归](../../test/registry_index.py)覆盖。

#### Windows 上的长索引路径

2026-12-15 · [SUNB-63](https://multica.ai/sunbit/issues/01a26e9d-9a0c-7635-bfe5-ce7982a1acd6)。[Windows CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/49462991759/job/152264425091) 在查询 SHA-256 索引时报告 `cannot read registry blob`。提交目录和 Git 包文件名各含 64 位十六进制摘要。在 Git for Windows 2.49.0.windows.1 上，同一份缓存的包文件路径分别达到 260 和 268 个字符时，`cat-file --batch` 返回 `missing`，给该命令加上 `-c core.longpaths=true` 后能读到同一个对象。另一次冷获取在重命名临时包时失败，当时该配置已经启用。

按照 [Git for Windows 的长路径说明](https://github.com/git-for-windows/git-for-windows.github.io/blob/main/content/faq.md)和已有的 [vendor 批量读取](../../src/vendor.cpp)，查包只为本次 Git 进程启用长路径。获取索引时在原有的索引刷新锁内使用较短的 `fetch.tmp`，每次尝试仍有独立子目录。验证通过后才移入以完整提交号命名的目录。全局 Git 配置、缓存位置和工程锁均不变。[查询回归](../../test/registry_discovery.py)覆盖冷获取、离线复读、批量读取参数和临时目录清理。

同一轮实机复验还发现，遇到大于 1 MiB 的记录，客户端在读完长度后立即拒绝。此时 [Git for Windows 启动器](https://github.com/git-for-windows/MINGW-packages/blob/main/mingw-w64-git/git-wrapper.c)启动的写入进程可能仍在等待管道空间，并持有标准错误流。参照 [Python 3.13 的管道关闭顺序](https://docs.python.org/3.13/library/subprocess.html#replacing-shell-pipeline)，[交互式子进程](../../src/process.cpp)在异常时先关闭不再消费的输出读端，再等待进程和错误流。用 1 MiB 加 1 字节的记录核对原始大小诊断，之后仍须能查询正常版本。

### 已锁源码和递归子模块

2026-12-14 · [SUNB-75](https://multica.ai/sunbit/issues/01a26eb5-4d50-71ff-848e-24c3124f7c94) · [使用说明](../packages.md#projects-with-git-submodules)

已锁的标签、分支和注册表版本直接复用提交号。匹配源码规则后，只有显式设置 `--allow-origin` 才向规范仓库执行带目的地检查的 `ls-remote`，重新解析分支或标签。副本上的同名标签不会影响选版。索引确认有独立的时效要求，继续沿用 SUNB-78 的边界。

[Cargo 0.91.0 的递归检出](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/sources/git/utils.rs)会传递父仓库地址并取子模块固定提交。[Git 2.51 的子模块规则](https://github.com/git/git/blob/v2.51.0/Documentation/git-submodule.adoc)将父仓库地址当作目录解释相对地址。Sunbit 继续使用现有 Git 命令行，避免引入第二个 Git 实现。用 `git config --no-includes --blob HEAD:.gitmodules --null --list` 读取提交内的路径和地址，按实际 gitlink 路径关联，不假定小节名与路径相同。每一层先查齐所有映射，再取回子模块。只接受规范 HTTPS 地址及基于它的相对地址，子仓库单独授权，单独核对提交、对象格式和实际 origin。递归上限为 32 层，限制异常仓库图对栈的占用。

整个取回操作沿用规范 URL 和提交号对应的文件锁。每个镜像尝试使用独立目录，下一次持锁的进程会清理中断留下的临时目录。子仓库的 Git 数据随工作树一起移动，避免保存指向临时位置的绝对路径。根入口和全部子模块通过验证才整体改名。已有缓存命中时只核对检出内容，移除镜像配置也可继续离线使用。普通 Git 原有的子模块检出保留原流程。

复审时用 [Git 2.52.0 的 `absorbgitdirs`](https://github.com/git/git/blob/v2.52.0/Documentation/git-submodule.adoc) 迁移子模块元数据。原实现从首个子模块的 `.git` 类型推断检出方式，迁移后改写孙模块 origin 仍会通过离线检查。现在按该层 gitlink 对应的已提交地址选择校验方式。可用规范 HTTPS 表达的整层逐个检查 origin，接受内嵌目录和 Git 管理的 gitfile。普通检出中含其他协议的层仍使用 Git 的递归状态校验。回归先只迁移内层，再迁移整棵树，最后改变内层来源，两个合法状态均应离线通过，来源不符应报检出已修改。

[本地验收程序](../../test/registry_fetch.py)在回环 HTTPS 服务上生成带版本的索引、来源和只读测试副本。执行 `python3 -I test/registry_fetch.py --exe build/bit`。除同名标签、跨对象格式失败、两级子模块及并发中断外，还从独立语言服务请求定义，并对离线交付目录重复验证。使用 [Git Trace2](https://git-scm.com/docs/api-trace2) 统计由 `bit` 直接启动的 Git 进程，排除 Git 自己启动的助手。请求数取自测试服务收到的实际 GET 和 POST，不含建立 TLS 隧道。

2026-12-14 在 macOS arm64（Git 2.52.0）、Windows x64（Git 2.49.0.windows.1）和 WSL Linux x64（Git 2.34.1）用同一份单包样例测得以下结果。先创建锁，再让索引与源码主站不可用。冷取时第一个副本含所需对象。此表不包含子模块和重试成本。

| 场景 | Git 进程数 | HTTPS 请求数 |
| --- | ---: | ---: |
| 空缓存执行 `bit fetch --locked` | 10 | 2 |
| 已有缓存执行 `bit check --locked --offline` | 4 | 0 |
| 换成三个不同目的地后重复离线检查 | 4 | 0 |
| 空缓存执行 `bit check --vendored` | 0 | 0 |

不加 `--offline` 再次执行 `bit fetch --locked` 也没有访问远端，缓存里仍只有一个检出。中断实验在第一个请求等待响应时终止驱动，随后两个进程竞争同一缓存槽，成功副本只收到一轮下载请求。

### 发布者预检与签名提案

2026-12-14 · [SUNB-76](https://multica.ai/sunbit/issues/01a26eb6-35f6-7556-93b4-1a891cf2e685) · [作者与审阅者命令](../packages.md#proposing-a-public-git-release-or-withdrawal)

[Cargo 0.91.0 的 publish](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/commands/cargo-publish.md)提供预演并验证打包结果。Sunbit 的源身份已经是 Git 提交，作者命令不从工作树打包，也不运行外来构建或测试。[Go 团队关于镜像与校验数据库的说明](https://go.dev/blog/module-mirror-launch)区分可用性与完整性。[Gamage 等关于锁文件的研究](https://arxiv.org/abs/2505.04834v3)比较了不同生态记录精确版本的方式。预检只证明当时可取。撤回只追加索引记录，建议包作者继续保留旧锁所需的提交。

两个命令都要求规范 HTTPS 地址。按主索引 `refs/heads/main` 取快照，拒绝本地重写地址和 HTTP 重定向。发布从独立空对象库取完整 OID，要求对象本身是提交。根据 [Git LFS 3.7.0 指针规范](https://github.com/git-lfs/git-lfs/blob/v3.7.0/docs/spec.md)，用 [Git 2.52.0 的批量对象读取](https://github.com/git/git/blob/v2.52.0/Documentation/git-cat-file.adoc) 分批检查小于 1 KiB 的不同 blob，遇到指针或 gitlink 即拒绝。撤回直接查原记录，不要求源码仍在线。

编译器只在两个作者命令中从自身目录启动随包的 Python 标准库脚本。脚本以 Git 对象读取源码，只将普通文件形式的入口、清单和同名构建配置交回编译器。复用 `ReadProject`、`Parser::ParseTop` 和 `LoadSidecar`，不通过常规工程解析触发依赖下载。工具列出构建文件、宿主库及入口中的 extern 声明，语法检查不覆盖传递导入或目标平台的链接结果。普通消费路径无需 Python、OpenSSH 或发布者身份。

预演只核对公钥是否列入父提交授权。准备提案时复查主分支，使用 [Git 2.52.0 的 commit-tree](https://github.com/git/git/blob/v2.52.0/Documentation/git-commit-tree.adoc) 与 [SSH 签名配置](https://github.com/git/git/blob/v2.52.0/Documentation/config/gpg.adoc) 生成单父提交。调用与服务端相同的 `check_registry.py` 以父提交授权验签，签名用途和有效期以实际验签为准。[增量 bundle](https://github.com/git/git/blob/v2.52.0/Documentation/git-bundle.adoc) 只导出 `refs/heads/proposal` 并要求原基线。先在临时目录完成验签和归档，再确认调用方仍在等待，排他创建目标目录，最后交付 bundle。命令不推送，无权修改发布者授权。

用 `python3 -I test/registry_proposal.py --exe build/bit` 复验。测试在本机回环 HTTPS 服务中创建两个临时身份及 SHA-1、SHA-256 索引，分别验证空库缺基线、补齐原索引后还原、父授权验签、轮换和撤回。另用 Git Trace2 检查失败预检不会调用签名命令，比对作者仓库、工程锁和远端提交。缺工具和取回中断在 POSIX 上单测。

2026-12-14 在 macOS arm64（Git 2.52.0）、Windows x64（Git 2.49.0.windows.1）和 WSL Linux x64（Git 2.34.1）均通过上述发布与撤回验证及 SUNB-75 的递归检出回归。生成提交时从作者仓库传递的 Git 配置仅限姓名、邮箱和签名键，另测了仅在作者仓库配置姓名和邮箱的情形。提案原件中的作者信息与仓库配置一致。macOS 另跑了公共索引恢复、私有索引、镜像选版和发行包暂存重试。现有候选不包含这些新命令。

### 参考与取舍

[Cargo 0.91.0 的替代源约束](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/reference/source-replacement.md)要求替代源内容等价。[SwiftPM SE-0219](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0219-package-manager-dependency-mirroring.md)已在 Swift 5.0 实现按依赖设置镜像。Sunbit 把传输选择留给用户，锁继续记录规范来源。[Go 团队的模块镜像实践](https://go.dev/blog/module-mirror-launch)说明保留历史源码和校验内容的用途，本轮复用 Git 对象及独立副本，无需额外代理服务。[Gibb 等的依赖解析模型 v5](https://arxiv.org/abs/2602.18602v5)和 [Gamage 等的锁文件研究 v3](https://arxiv.org/abs/2505.04834v3)为预印本。这里分别检验选版、锁的字节复现和应用自身行为，不以版本范围推断程序兼容性。

## 历史设计

2026-12-08 的清单格式 3 增加测试依赖与兼容版本选择。公共索引的发布与撤回可由服务器按包验证 SSH 签名。[最新设计、使用方法与验证](sunbit-host-bundles-and-package-scopes.md)

草案，2026-12-02，源码基线 `dc36935f`。建议先交付一条完整路径：把 `packidx` 放进新目录，从清单找入口；在两份独立缓存中，即使上游移动了标签，也能用同一个锁构建同一份依赖。本页的文件和命令均为拟议接口，现行用法见[包指南](../packages.md)。

## 起点与取舍

今天，`logq` 直接导入同目录的 `query` 和标准库，`packidx` 在根源文件中指定 `./packindex`。编译器已有一程序一包名一来源的规则：传递依赖要求另一个来源会报错，同源不同 ref 会警告并使用根选择。Git 缓存按请求的 ref 取名，更新已有分支或标签时会检出到已有目录。两次冷获取同名标签可能拿到不同提交。第一版应保留平坦的依赖图，把“选了什么”从“到哪里获取”分开。[源码导入与解析](../../src/main.cpp) · [Git 获取和缓存](../../src/packages.h) · [现有离线、升级与冲突用例](../../test/packidx_cli.py)

在 macOS arm64 用现有 `bit` 复验：临时 Git 包的函数在提交 A 返回 1，在 B 返回 2。根源码始终引用同一个 `@v1`。从空缓存运行得到 1；将本地标签从 A 移到 B，旧缓存 `--offline` 仍得到 1，另一份空缓存得到 2。P2 的成功条件是两份缓存都按同一份锁得到 1，显式更新后才得到 2。

| 对照 | 借鉴什么 | 对 Sunbit 的取舍 |
| --- | --- | --- |
| Cargo 的索引、下载、缓存分别位于 registry 源目录。索引协议为每版记录依赖、校验和与撤回状态。 | 分开版本目录、源码身份、已有锁的重建策略。 | 源码沿用 Git 提交和子模块。首版没有压缩包，也无需引入 Cargo 的范围求解器或发布服务。[Cargo Rust 1.90.0 源码](https://github.com/rust-lang/cargo/tree/rust-1.90.0/src/cargo/sources/registry) · [索引协议](https://doc.rust-lang.org/cargo/reference/registry-index.html) |
| Go 将缓存、代理、校验数据库拆在 modfetch 中，go.sum 记录模块内容摘要。 | 离线缺失与内容不符要分别诊断。 | Sunbit 的锁还要保存实际选择及依赖边；校验和清单不足以恢复本项目的选择。沿用现有 Git 可减少首版工具依赖。[Go 1.25.0 源码](https://github.com/golang/go/tree/go1.25.0/src/cmd/go/internal/modfetch) · [Go Modules Reference](https://go.dev/ref/mod) |
| 锁文件实证研究比较七种包管理器；Package Calculus 将“满足依赖”的语义独立建模。Nesbitt 从维护者视角讨论确定性与合并冲突。 | 用干净缓存和移动标签检验锁的效果，用人可读的 diff 检验升级范围。 | v1 采用精确来源和版本，先给同名冲突定义可测试的结果。引入版本范围前再评估求解成本。[锁文件研究 v3](https://arxiv.org/abs/2505.04834v3) · [包解析模型 v5](https://arxiv.org/abs/2602.18602v5) · [Nesbitt，2026-01](https://nesbitt.io/2026/01/17/lockfile-format-design-and-tradeoffs.html) |

## 1. 工程清单 bit.project

第一版面向单个可执行工程。以现有 `examples/packidx` 的目录为例，拟议的完整清单如下。路径均相对清单所在目录，`name` 是工程名，入口仍是普通 Sunbit 源文件。

```text
format = 1;
name = "packidx";
entry = "main.goose";
paths = [["packindex", "./packindex"]];
```

- 必填 `format`、`name`、`entry`；可选 `paths`、`git`，注册表阶段再接受 `registries`、`releases`。每个列表项有固定长度及字符串类型。包名沿用现有导入名规则，一个名字只允许一种来源。未知键、重复键、重复包名、未知格式、找不到入口均给出文件和对应键或包名。复用已有键值及嵌套列表解析器。原生 C、CMake 与目标选项继续由入口或依赖旁的 `.build` 读取。[清单语法可复用的解析器](../../src/buildfile.h)
- Git 来源例如 `git = [["packindex", "https://git.example.org/team/packindex.git", "v1.2.0"]];`，替换样例的 `paths`。声明只提供可用来源，真正的导入边仍来自源码。仅遍历入口可达模块，未使用的声明不下载、不编译。无外部包的 `logq` 只需前三个键。包目录继续以同名的 `.goose` 为入口。
- `bit build`、`bit run`、`bit check` 无位置参数时读取当前目录的清单。`bit build --project path/to/bit.project` 等价于在该清单目录选择工程，运行中相对数据路径仍相对调用者工作目录。显式源文件沿用文件模式，拒绝同时传文件与 `--project`。不向父目录搜索。LSP 只对显式选中的工作区根清单启用工程模式；只读现有锁与缓存，缺依赖时给出终端命令。[现有 LSP 入口](../../src/lsp_workspace.h)
- 项目模式仍接受入口的 `import ... from`。它与清单重复时，要求规格化后的路径或 Git URL 和请求 ref 一致，记为同一声明及一次导入；若两者不同，指出两个位置。清单未列出的入口声明也参与锁定。因此可先给 `packidx` 添加清单保留原命令，再由项目选择是否迁移到只写 `import packindex;`。同目录模块与显式包的重名继续报歧义。标准库和已编入工具链的实现随工具链；需下载的 blessed 包作为外部 Git 来源进入锁。两台工具链的内建配置不同且影响这项选择时，报出不匹配的包和所需配置，禁止静默用内建实现替换锁内的外部提交。
- 传递文件中的 `from` 仍表达对根的要求。工程模式先比较来源，再比较提交：相同 URL 且两个 ref 的记录都指同一提交时接受，不同来源或提交时报错，展示根声明和提出要求的文件。路径要求相对于提出要求的文件解析。文件模式继续保持原来的 ref 警告，已有应用可逐个迁移。

## 2. 依赖锁 bit.lock

开发者编辑清单、提交工具生成的锁。以下是上面路径示例的逻辑内容。根节点单列，普通模块和标准库不占包节点；路径包标成工作区输入。

```json
{
  "format": 1,
  "project": {"name": "packidx", "entry": "main.goose"},
  "roots": ["packindex"],
  "packages": [
    {"name": "packindex", "kind": "path", "path": "packindex", "requires": []}
  ]
}
```

Git 节点记录 `name`、`kind`、`url`、`ref`、`objectFormat`、完整 `commit`、`requires`。每条包间边记录被依赖包的名字；显式 `from` 另记请求来源和 ref，解析到目标节点所载提交。这样离线验证两种 ref 的既有选择无需再次查询标签。子模块按仓库树里的 gitlink 及对应提交递归恢复和验证。可支持的 Git 对象格式由客户端能力决定，遇到未知格式明确报错，短 OID 不作为锁身份。

**锁的一致性。** 工程名、入口、可达包、边、规格化来源及请求必须与锁相符。新加一条未使用的声明不要求改锁；已锁的标签后来移动，普通构建继续使用锁内提交。路径节点按清单相对路径记录，修改其代码后使用当前工作区源码，修改其可达依赖后需重新锁定。要复建同一份路径源码，应同时固定包含该目录的项目提交；项目外的相对路径需另行提供。工具链、标准库版本、C 编译器和系统库由发行或 CI 另行固定，不能由依赖锁推出可执行文件逐字节相同。

**序列化。** UTF-8、LF、末尾换行；写入器固定字段顺序，包按名字、边按目标和来源排序，同一输入重复执行字节一致。项目路径使用 `/` 和词法规格化的相对拼写。项目模式拒绝需要写入锁的主机绝对路径及内嵌凭据的来源，凭据走 Git credential helper 或 SSH agent。读锁拒绝重复 JSON 键、重名节点、悬空边、来源冲突和未知格式。现有 JSON 读取器按顺序保留键值对；锁的 schema 校验应先检查重复键，再按键取值。[现有 JSON 模块](../../src/json.h)

| 项目模式操作 | 锁和网络行为 |
| --- | --- |
| `bit lock` | 创建锁或使已有锁与当前声明一致。保留仍满足请求的节点；为新增或来源规格改变的节点解析提交。下载或校验失败时旧锁仍可用。 |
| `bit lock --update packindex` | 重新解析指定包的 ref，重算它引入或移除的边，保留其余可满足的节点。若还必须改动另一个已锁节点才可满足要求，列出冲突。允许重复使用该选项，如 `bit lock --update a --update b`，在一次事务内更新相互约束的节点。 |
| `bit fetch`、`bit build`、`bit run`、`bit check` | 读取并验证锁，按需要取锁定对象，不写锁。即使只有路径依赖也先用 `bit lock` 建锁。缺锁或锁过期时显示所需命令。 |
| `bit build --locked --offline` | `--locked` 明示禁止修改选择，可用于 CI；`--offline` 禁止访问网络。缺对象报包名、来源和完整提交，指出 `bit fetch`。锁定提交已从远端消失且没有缓存时失败，不退回分支头。 |

**缓存和并发。** 把请求 ref 与已物化目录分开。以规格化仓库 URL、对象格式和完整提交区分目录。先解析或按 OID 获取，在临时目录验证 HEAD、工作树和递归子模块，再原子发布。读取已有目录也需排除已改文件和会影响构建的额外文件；本机生成的原生构建产物放到源码目录外。发现污染可在线重新物化，离线时只从可验证的本地对象恢复，否则报错。持有工程写锁后重新读取当前锁和输入，再解析、写同目录临时文件、原子替换；发布前复核活动的本地输入，发生变化则重试或退出。已开始的构建持有自己的锁快照及对应的不可变目录。现有按 ref 原地更新的目录只能作为可核验的迁移来源。[现有文件锁、临时目录及更新路径](../../src/packages.h)

## 3. 私有包注册表

v0 建议采用**显式配置的只读 Git 索引**。适用场景是两个独立工程希望写“packindex 的 1.2.0 版”，由包维护者统一负责这个版本映射到哪个仓库和提交。一个工程仅需锁定外部仓库时，直接 Git 依赖已经足够。

```text
registries = [["team", "https://git.example.org/team/bit-index.git"]];
releases = [["packindex", "team", "1.2.0"]];
```

- 根目录 `registry.json` 标记索引格式；`packages/packindex/1.2.0.json` 只含包名、精确版本、源码仓库 URL、对象格式和完整提交。v0 允许小写 ASCII 包名和无前缀的三段十进制发布版本（各段除 0 外无前导零）；预发布、范围和同名多版本留待实际需求。索引别名只在本项目有效；锁记录索引 URL、读取该版本记录的索引提交、包版本和源码身份。已锁构建无需在线查询索引。
- 写入通过索引仓库评审完成。索引维护者授权发布者负责具体包名，合并检查拒绝同名版本改指、删除记录或大小写碰撞。撤回用单独的 `yanked/packindex/1.2.0.json` 记录；新解析以所信任索引最新快照为准，拒绝已撤回的版本，已有锁允许继续构建。新索引批次只读取一个提交快照，防止跨版本混读。
- 项目显式给出所信任索引的位置，由组织管理仓库写权限。镜像或不同索引即使有同名包也不自动替换，首次取得索引的真实性依赖 Git 传输和既有主机信任。源码及递归子模块仍受构建环境的 Git 传输策略约束。Git 提交保证选中对象的身份；长期可用性还需要索引和源码对象都可保留。公共账号、签名委派、HTTP 镜像和 tar 包分发另案评审。

### 两个独立消费工程与共享版本

2026-12-03 新建的 `packstat` 输出单个索引的对象数和 64 位偏移条目数，`packwhere` 输出给定对象出现过的各个索引及偏移。两者有独立的入口、清单、锁和命令行契约。它们共享 `packindex` 的 v2 结构校验，第二个工具还使用其二分查询。验证以 Git 自己生成的 SHA-1、SHA-256 索引和 `git show-index` 的输出为准。Git 的参考实现按对象列出偏移；go-git v5.16.0 将索引查询独立为包。这里使用 Sunbit 已有的读取库。[Git 对照命令](https://git-scm.com/docs/git-show-index) · [go-git 索引包](https://github.com/go-git/go-git/tree/v5.16.0/plumbing/format/idxfile) · [packstat](../../examples/packstat/README.md) · [packwhere](../../examples/packwhere/README.md)

源码树里的两个清单用相对路径，检出后可直接离线构建。要得到独立 Git 工程，在仓库根目录运行下列命令，输出位置可以换成任意新目录。

```sh
python3 scripts/setup_pack_projects.py --exe build/bit --out build/independent-pack-projects
```

输出目录内有 `packstat/`、`packwhere/` 和 `packindex/` 三个 Git 仓库，以及每个消费工程自己的缓存。读取库的标签 `1.0.0` 指向 `a859ed6355ece0bf415e1871bf9e03243f64fb83`，两个应用的锁都记录这一提交。工具生成的本地 Git URL 对应本机输出目录，移动来源后可按原锁从预取缓存构建。迁移到另一台机器可在新目录重建示例，或把来源迁移到团队 Git 仓库后重新锁定。各工程的 README 含离线构建命令。[初始化脚本](../../scripts/setup_pack_projects.py) · [独立缓存与功能验收](../../test/pack_consumers.py)

## 实施顺序和验收

| 顺序 | 落点 | 第一批可判定的验收 |
| --- | --- | --- |
| P1 · 清单 | 在 CLI 选定入口后将声明传入 `ParseProgram`；CLI 与 LSP 共用读清单、名称解析及诊断。 | 先给 `logq` 与 `packidx` 的临时副本增加清单。分别验证空外部依赖、本地包、重复及冲突声明、当前目录选择、编辑器无网络。两套程序原有文件模式的测试原样通过。 |
| P2 · 锁与缓存 | 按逻辑分为解析依赖图、读写锁、按不可变身份物化源码；沿用现有 Git 子进程及文件锁。P1、P2 均通过才对用户发布工程模式。 | 创建本地 Git 仓库和子模块，将标签从 A 移到 B，保留 A 可获取；两份冷缓存和一次断网热缓存都须由旧锁构建 A。显式更新后仅预期包和边变化。另测锁过期、脏缓存、缺对象、同名冲突、并发更新、中途失败，以及 Windows 替换文件的行为。 |
| P3 · 注册表 | 给解析器增加“索引版本 → Git 提交”来源，把结果交给 P2；先用本地 Git 索引搭夹具。 | 两个独立消费工程在不同缓存选中同一版本；验证撤回前后、新锁与旧锁、禁止版本改指以及离线重建。用上述两个消费工程核对本地索引；团队托管地址可由实际部署环境提供。 |

首个可合并的改动是 P1 的路径来源，从 `bit check --project …` 穿到 `ParseProgram`，并与文件模式对照。它能先验证清单是否给现有工程带来好处，随后扩到 `build`、`run`、LSP 及 Git 锁定。[包集成测试](../../test/packages_git.py) · [logq 验收](../../test/logq_cli.py) · [packidx 验收](../../test/packidx_cli.py)

### 私有索引的精确版本解析 · 2026-12-03

工程清单格式 2 增加 `registries` 和 `releases`。注册表别名与包名由小写 ASCII 字母开头，后续可用小写字母、数字和下划线。包名还须是 Sunbit 的有效导入名。版本用三个点分十进制数组成，各段除 `0` 本身外不能以零开头。索引根的 `registry.json` 为 `{"format":1}`。例如 `packages/packindex/1.0.0.json` 含 `name`、`version`、`url`、`objectFormat`、`commit`，后两个字段须匹配，名称与版本须和文件路径一致。索引与源码使用显式 Git URL；认证交给 Git。读取发布记录只访问 Git 树中的普通文件，索引不做工作树检出。

首次锁定时，同一批待解析的版本共享一个索引提交。格式 2 的锁记录索引 URL 和提交、精确版本、源码 URL、对象格式与完整提交。重复执行普通 `bit lock` 复用已有选择。显式更新某个发布版本时再核对索引。项目中可同时使用路径、Git 和注册表依赖。已有格式 1 工程继续用原先的锁；需要新增注册表依赖时先升级工具链。检验用两个独立 Git 工程及各自的缓存，包含移走索引后用空缓存按锁获取、断开两个仓库后编译，以及从 LSP 跳转到已锁源码。[包指南](../packages.md) · [两工程验收](../../test/project_registry.py)

Cargo 的索引将包版本与来源元数据分开，Go 的模块协议则要求同一发布版本交付相同内容。Sunbit 使用精确版本和已有的 Git 提交缓存，在记录里同时保留版本目录与源码的身份；读取索引对象复用 Git 的树和 blob 接口。实现未引入常驻服务或版本范围求解器。[Cargo registry index](https://doc.rust-lang.org/cargo/reference/registry-index.html) · [Go module proxy protocol](https://go.dev/ref/mod#goproxy-protocol) · [Git ls-tree](https://git-scm.com/docs/git-ls-tree)


### 撤回、旧锁与索引评审 · 2026-12-03

撤回一份已发布的版本时，保留原始发布记录，并增加 `yanked/packindex/1.0.0.json`，内容为 `{"name":"packindex","version":"1.0.0"}`。首次解析和显式更新都在同一个索引提交上检查撤回路径，返回带有包名、版本与索引提交的诊断。已确认的锁可继续使用原始源码提交。验收覆盖撤回后新工程无锁、失败的更新保留旧锁、两份既有锁断网重建，以及移走索引后从冷缓存获取源码。[撤回与离线验收](../../test/project_registry.py)

索引仓库的维护者可用 `python3 tools/check_registry.py --base <历史提交> --head <待审提交>` 对照两棵 Git 树。检查器校验目录拼写、文件类型和 JSON 字段，逐一比较已发布版本的来源与提交，拒绝删除版本、重新指派版本、孤立的撤回记录和删除已发布的撤回记录。格式化发布记录只要身份相同仍可通过。示例索引包含 GitHub 拉取请求工作流，从基线提交取出检查器读取合并候选树。实际托管仓库由维护者将 `check-index` 加入受保护分支的必需检查。[检查器](../../scripts/check_registry.py) · [索引工作流](../../scripts/registry-review.yml)

Cargo 的 yank 同样保护现有锁，Go 模块撤回则允许显式选取已撤回的版本。Sunbit v0 让新选择统一返回撤回诊断，恢复供应时由发布者提交新的版本记录。[Cargo yank](https://doc.rust-lang.org/cargo/commands/cargo-yank.html) · [Go retract](https://go.dev/ref/mod#go-mod-file-retract)

## 从候选包重建示例工程 · 2026-12-04

Go 1.25.0 的 distpack 检查归档里的必需路径，Cargo 随 Rust 1.90.0 交付的打包检查会解包并编译。Sunbit 的暂存回归逐字节核对示例源码、清单、锁和工具。归档验收用解压后的 `bit` 在空缓存中构建。两个索引工具共用归档内的 `examples/packidx/packindex`，保留原锁中的相对路径。[Go 的归档规则](https://github.com/golang/go/blob/go1.25.0/src/cmd/distpack/test.go) · [Cargo 的解包验证](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/cargo/ops/cargo_package/verify.rs)

工程生成器、索引检查器与工作流模板一起放入 `scripts/`。验收从独立目录调用包内生成器，核对两个消费工程各自锁定的版本、源码提交与索引提交，再移走本地索引及库仓库，用各自缓存重建并按 Git 生成的索引核对输出。[包内用法](../../README.md#try-a-sunbit-candidate) · [打包内容测试](../../test/release_retries.py) · [离线重建测试](../../test/pack_consumers.py)

## 四平台候选验收 · 2026-12-04

手动运行的候选版本为 `snapshot-f88c51a`，四个平台都从提交 `f88c51aeb07dea9ec80e095faa00214cc32f70ef` 构建。每台主机解包后运行 `bit`，检查编译器及三个新示例的原生目标架构。随后重新下载四份归档，对内层文件逐一计算 SHA-256，与该次运行的 `SHA256SUMS` 核对，并复查归档中 `bit` 的可执行文件头。[候选包与校验清单](https://github.com/gfushilu07-arch/sunbit/actions/runs/47275957196)

| 平台 | 归档内的可执行格式 | 内层工具链归档 SHA-256 |
| --- | --- | --- |
| Windows x64 | PE32+ AMD64 | `9bfe79747beb2b97f6027e28e64b3f61a8d86b4c4dfb851264beb91d83732c3d` |
| Linux x64 | ELF64 x86-64 | `7af7c866d315efaf3c3ce24c939ca52c90621a561fd2d96cd233860f30aa8c6b` |
| macOS arm64 | Mach-O arm64 | `80022320d4a4c57160e6769f20e522259732a1497694b164f23a9a76fbb72abe` |
| macOS x64 | Mach-O x86_64 | `f634c75227da7572187c326a77ffdc8dfbb597036e8ed8d29d1852563a926bbc` |

四个平台的 `filecopy` 均逐字节复制了 8,448 字节，遇到已存在目标时保留原内容，退出 1。两个消费工程分别锁定 `packindex 1.0.0` 的源码提交 `a859ed6355ece0bf415e1871bf9e03243f64fb83`。撤回该版本后，使用空缓存的新工程执行 `bit lock` 退出 1，未生成锁文件。移走索引和库仓库后，两份旧锁仍从各自缓存构建成功。

离线重建的 `packstat` 对同一 SHA-1 夹具输出 `objects 24`、`wide_offsets 0`、`index_bytes 1744`。`packwhere` 查到的偏移为 `192`，与 `git show-index` 一致。复验可从仓库运行 `python3 test/pack_consumers.py --release <解包目录> --release-platform <平台>`，平台取 `windows-x64`、`linux-x64`、`macos-arm64` 或 `macos-x64`。[归档验收程序](../../test/pack_consumers.py)

### 从空目录建立可执行工程

`bit init [DIRECTORY]` 用目录名作为清单名称，入口固定为 `main.goose`。默认在当前目录生成工程，也可在已有父目录中新建一层目录。清单、入口和锁是全部交付文件。没有依赖的程序使用已有的格式 1，锁与对同一清单执行 `bit lock --offline` 的输出逐字节相同。

Cargo 在 `rust-1.90.0` 的 `cargo init` 中会探测现有源文件来选择目标。Gleam 1.19.2 的 `new` 在写入前检查计划生成的文件名，允许目录中已有无关文件。Sunbit 采用后者的冲突约定。同名入口可能依赖包或特定目录布局，自动采纳它会让初始化承担依赖解析，超出这个无依赖模板的约定。[Cargo 初始化实现](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/cargo/ops/cargo_new.rs) · [Gleam 初始化实现](https://github.com/gleam-lang/gleam/blob/v1.19.2/compiler-cli/src/new.rs)

默认模板先检查三个目标名，再排他创建入口和锁。初始化与 `bit lock` 共用锁序列化逻辑，锁就绪后才创建清单。遇到写入错误时按逆序清理本次创建的文件及空目录。[工程 CLI 验收](../../test/project_cli.py)覆盖中文和空格路径、已有文件、悬空符号链接和并发初始化。

### 让应用和测试共享同一个函数

2026-12-21 · [SUNB-130](https://multica.ai/sunbit/issues/01a2932d-e863-7bd9-961f-8f9a09a69ae9) · [操作示例](../packages.md#start-an-application-with-a-test)

[Zig 0.15.1 的初始化模板](https://github.com/ziglang/zig/blob/0.15.1/lib/init/src/root.zig)用加法函数展示调用与断言。[Gleam 1.12.0 的工程生成器](https://github.com/gleam-lang/gleam/blob/v1.12.0/compiler-cli/src/new.rs)为测试单独建文件。Sunbit 沿用现有的按文件发现规则。`bit init --with-tests` 让应用入口和测试入口都导入 `logic.goose`，在一个测试中检查两组输入。项目清单和锁与同名普通应用一致。已有工程可以手动增加源文件和测试，无需改动清单格式或升级锁。

应用和名为 `logic` 的库都先排他创建 `logic.goose`，避免各自占用对方所需的文件。所有模板都在创建 `tests/` 前写锁，最后写入清单。POSIX 在初始化期间暂缓处理中断、终止、挂断、文件大小超限信号，让写入或回滚完成。失败时先回滚再打印诊断，避免错误管道已满或断开时阻止清理。Windows 控制台在此期间处理 Ctrl+C 和 Ctrl+Break。强制杀进程或断电仍可能留下文件。

[Go 作者的测试示例](https://go.dev/blog/subtests)展示了如何用多组输入检查同一个函数。[2025 年的测试生成预印本](https://arxiv.org/abs/2506.02954)用实现变异衡量测试发现错误的能力。[应用测试验收](../../test/project_test_cli.py)将共享函数里的加法改成减法，要求输出从 `42` 变成 `-4`，并且测试命令明确报告 `tests/logic_test.goose` 失败。恢复后再验证 JIT 与原生结果，并核对锁字节。

#### 初始化目录与后续工程命令的一致性

`--project` 使用 `AbsolutePath` 折叠 `..`，而 POSIX 文件系统先访问符号链接目标再走到其父目录。[LLVM libc++ 20.1.8 的 canonical 实现](https://github.com/llvm/llvm-project/blob/llvmorg-20.1.8/libcxx/src/filesystem/operations.cpp)在 POSIX 上调用 realpath。[Python 3.13 的 samefile](https://github.com/python/cpython/blob/v3.13.0/Lib/genericpath.py)通过文件身份判断两个路径是否等价。Sunbit 保留已有工程的路径规则。初始化时，若规范化改变了路径写法，先用 `filesystem::equivalent` 确认两种写法指向同一目录，再创建任何源文件。两者不一致时拒绝初始化并回滚新目录。[工程 CLI 用例](../../test/project_cli.py)同时验证旧工程和空路径不会被错误选中，并覆盖普通链接路径和父目录路径。

### 应用作者的工程测试

`bit test [--project FILE] [--locked] [--offline] [--jit | --native] [-O0 | -O1 | -O2] [--debug | -g | --debug-info] [--stats] [--list | --timeout-ms N] [--json | --json=2] [TEST_FILE ...]` 先检查应用及其现有锁，再按文件名顺序处理清单旁 `tests/` 直属的 `*_test.goose` 普通文件。每个文件是带 `fn main()` 的独立程序；子目录可放夹具，符号链接不参加自动发现。测试进程从清单目录启动，普通模块导入从应用入口目录解析，相对导入从测试文件所在目录解析。

默认使用 JIT，线程等需要系统 C 编译器的测试可选原生模式。每个入口独立运行，单个程序的编译错误、断言或非零退出不会阻止其余入口。继续使用语言已有的 `assert` 和源位置。报告逐项结果和通过／失败计数，全部通过或零项时退出 0，参数、工程、发现、编译或运行失败退出 1。缺失锁或过期锁即使在零测试时也报错。

测试可使用应用锁图的子集，包括已锁的直接依赖及其依赖边。测试专用包和新的依赖边尚未纳入锁格式，遇到时应在运行前报错。测试命令只读锁，结束时复核清单和锁的内容；输入发生变化时整轮退出 1。原工程及格式 1、2 的锁均可直接使用，在工程外用 `--project` 选择清单即可复验。

Cargo 随 Rust 1.90 发布的集成测试按目录发现独立目标；Go 1.25 按后缀识别测试源码并隔离测试进程。Go 作者对分项失败的讨论强调，单个失败之后仍要看见其余用例的结果。Sunbit 结合固定目录和后缀，直接复用现有编译器、断言和系统进程，无需增加框架依赖。[Cargo 目标规则](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/doc/src/reference/cargo-targets.md#integration-tests) · [Go 1.25 测试驱动](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/test/test.go) · [Go 作者关于分项测试的说明](https://go.dev/blog/subtests)

2025 年关于顺序依赖测试的实证研究通过重排测试暴露了共享状态的影响。Sunbit 的进程隔离覆盖内存和退出状态；各入口仍共享工程目录，写磁盘的测试须自行管理夹具。[论文原文](https://arxiv.org/abs/2501.12680)

#### 选择工程测试的优化级别 · 2026-12-10

[SUNB-29](https://multica.ai/sunbit/issues/01a25e36-7fed-79ab-9e85-6986fe5bb85f) 来自 SQLite 工程在两个后端对照优化级别的需要。Cargo 0.91.0 的测试命令复用编译配置，Zig 0.14.1 的测试入口也接受已有的优化模式。Sunbit 复用 `bit run` 和 `bit build` 已有的 `-O0`、`-O1`、`-O2`，普通构建省略时保持默认 `-O2`，重复指定时最后一个生效。无需新增构建配置、包依赖或锁字段。[Cargo 测试实现](https://github.com/rust-lang/cargo/blob/0.91.0/src/bin/cargo/commands/test.rs) · [Zig 驱动](https://github.com/ziglang/zig/blob/0.14.1/src/main.zig)

应用预检和每个测试都使用选定的级别。`--list` 同样预检应用，但只列举测试文件。[工程回归](../../test/project_test_levels.py) 使用一个由两个调用方共享的数组读取函数。在 `-O0` 下，检查器无法证明 `checkfree` 调用中的下标安全。在 `-O1` 和 `-O2` 下，内联后的循环能证明下标范围。分别将用例放在应用和测试入口，便可发现驱动只把参数传到其中一处的问题。

#### 调试工程测试 · 2026-12-10

[SUNB-30](https://multica.ai/sunbit/issues/01a25e3e-ae64-7919-89b9-96e3387183e8) 解决用同一工程复查整数溢出时的差异。Cargo 0.91.0 的测试入口沿用构建配置，其中溢出检查可以单独设置。Zig 0.14.1 将运行时检查与优化组合成多种模式。Sunbit 的驱动已经分别实现调试检查、调试信息和内联级别。工程测试将选项交给同一编译器处理，保留原有默认值与锁格式。此次没有增加依赖。[Cargo 测试入口](https://github.com/rust-lang/cargo/blob/0.91.0/src/bin/cargo/commands/test.rs) · [Cargo 溢出检查](https://doc.rust-lang.org/cargo/reference/profiles.html#overflow-checks) · [Zig 驱动](https://github.com/ziglang/zig/blob/0.14.1/src/main.zig)

`--debug` 开启[规范 §9.3](../goose_spec.md) 的运行时检查。`-g` 与 `--debug-info` 还启用源码调试信息，省略显式级别时取 `-O0`。`--stats` 把应用预检及测试编译的统计写入标准错误，便于核对实际内联级别。列举测试时只有预检产生统计。[回归](../../test/project_test_debug.py) 在同一个溢出用例上对照两种后端的默认执行与调试执行，核对源文件行号、后续测试的结果、每个编译进程报告的级别及锁文件字节。

2026-12-10 从源码构建了 Windows x64（MSVC 19.44）、Linux x64（Ubuntu 22.04 / WSL2，GCC 11.4）、macOS arm64 和 macOS x64（Rosetta）的工具链。四个目标均通过 JIT 和原生专项回归。每次调试执行都报告数组累加溢出在用例第 6 行，后续正常用例继续通过。macOS arm64 另用本地发行目录的 `bit` 离线复验。当时尚未生成包含该功能的托管候选。后续 [`snapshot-54c07c9`](sunbit-v1-review.md#snapshot-54c07c9-四平台验收) 已在四个平台用包内 `bit` 验证调试工程测试。

#### 逐文件时限 · 2026-12-13

[SUNB-58](https://multica.ai/sunbit/issues/01a26e9a-a4c0-7022-8c2d-1f2aa2ab04fa) 为 `bit test` 增加可选的 `--timeout-ms N`。默认不限时。应用检查和文件发现结束后，每个文件各自取得一个单调时钟截止时间。原生模式的构建锁等待、编译和执行共用它。锁等待超时不会触碰另一进程的产物，编译超时不会运行残留程序。超时后仍复核清单和锁，内容已变时整轮作废。普通超时计入失败并继续下一个文件。人读报告标出毫秒数。机器报告显式选用 `--json=2`，用 `status=timeout`、`exit_code=null` 与 `timeout_ms` 表示超时，保留真实退出 124 的含义。单独的 `--json` 继续输出格式 1，拒绝与时限一起使用。[命令示例](../packages.md#limiting-each-test-file)

[Go 1.25 测试驱动](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/test/test.go) 提供测试超时策略。[cargo-nextest 的慢测规则](https://nexte.st/docs/features/slow-tests/)与[管道泄漏处理](https://nexte.st/docs/features/leaky-tests/)区分超时和进程退出后仍未关闭的输出流。[ICSE 2024 超时研究](https://arxiv.org/abs/2402.05223)说明了设置固定时限的误判风险。Sunbit 以已有的独立文件进程为边界，时长由调用方显式选择，原生首次构建应留出冷缓存时间。

限时的工作进程把两条输出流直接送到父进程的诊断目标。即使输出管道写满，父进程仍能计时。POSIX 启动时建立进程组，使用 [waitid 的 WNOWAIT](https://man7.org/linux/man-pages/man2/waitid.2.html) 在组长被回收前清理该组。主动离组的进程不在此范围。Windows 通过 [创建进程时指定 Job](https://devblogs.microsoft.com/oldnewthing/20230209-00/?p=107812) 消除先启动再分配的时间窗口，用 [Job 关闭时终止](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) 清理仍在组内的子进程。两端都保留未限时运行的原路径，无新增依赖。底层接口见 [RunProcessUntil](../../src/process.h)。标准库 `process::run` 的直接子进程契约保持不变。

[集成测试](../../test/project_test_timeout.py) 先预热原生工具链，再混合运行等待、正常退出和主动退出 124 的程序，检查延迟写标记、阻塞输出、锁竞争、清单预检和锁被改写。POSIX 另用两个各耗时一秒的阶段核对 1600 毫秒的总时限。[进程测试](../../test/compiler_process.cpp) 覆盖启动错误、启动前过期、标准输入 EOF 和完整转发。

#### 受管子进程与工程自动化 · 2026-12-13

[SUNB-59](https://multica.ai/sunbit/issues/01a26e9a-b339-7912-9a10-885029d5c0aa) 新增 [`process::run_managed`](../stdlib.md#running-a-child-process)。参数、结果和两条流各自的字节上限与 `process::run` 相同。普通调用仍允许后代独立完成。受管调用在进程启动时取得整个组的控制权，等待直接子进程退出和两条流到达 EOF。期限从创建管道前开始，单调时钟读数达到期限即超时。无论正常退出、超时、输出超限还是读失败，返回前都清理仍在组内的进程并回收直接子进程。无法建立组时返回 `StartError`。主动脱离的进程不在保证内。

[libuv 1.53 Unix](https://github.com/libuv/libuv/blob/v1.53.0/src/unix/process.c) 和 [Windows 实现](https://github.com/libuv/libuv/blob/v1.53.0/src/win/process.c) 适合管理直接子进程。这里需要让已退出的组长保留身份直到管道读完，也要能在 Windows 创建时指定本次调用独占的 Job。[Go 1.25 的 WaitDelay](https://github.com/golang/go/blob/go1.25.0/src/os/exec/exec.go) 把进程退出和管道关闭分开处理。Sunbit 沿用这两个完成条件，两个阶段共用一个期限。[进程组实现](../../src/process_group.h) 由编译器和标准库共用，驱动继续直接转发诊断，标准库交替读取两条管道，每轮每条最多 8192 字节。POSIX 空闲时用 `poll` 等待数据。Windows 用 `PeekNamedPipe` 检查同步管道，空闲检查间隔从 1 毫秒增长到 8 毫秒，读到数据即重置。无新增依赖。

POSIX 宿主若忽略 `SIGCHLD` 或设置 `SA_NOCLDWAIT`，组长可能被自动回收，启动前就要拒绝。macOS 实测组内只剩待回收组长时，向进程组发信号会返回 `EPERM`。[XNU 的 killpg1](https://github.com/apple-oss-distributions/xnu/blob/main/bsd/kern/kern_sig.c#L1612-L1621) 会过滤僵尸进程。仅在 macOS 确认组长已退出后，才接受这一结果。

[`projtest`](../../examples/projtest/README.md) 给每个工程一次完整预算，默认 300000 毫秒，保留内层格式 1 报告。[`bit upgrade`](../packages.md#previewing-one-dependency-update) 使用 `bit test` 的逐文件预算，预览与采纳分别传入 `--timeout-ms N`，不指定时保持原行为。任一后端超时均不产生可用预览 ID，不替换锁文件。

[捕获回归](../../test/process_capture.py) 在启动标记出现后，等调用返回才放行后代写文件，以减少[固定延时导致的误判](https://arxiv.org/abs/2402.05223)。普通调用的后代完成，受管的超时及超限用例均未出现迟到写入。正常退出且后代未继承管道的用例保留退出码 37，仍会清理组内后代。下表记录两轮 JIT 和原生 `-O0/-O2` 共八次观测的范围。计时从调用前到返回，含 2000 毫秒期限、调度和清理开销。句柄数取自同一原生进程的第 1 和第 8 组成功与启动失败调用之后。这些数值仅作实测记录。

| 平台 | 持管道后代超时，调用耗时 | 描述符或句柄数 |
| --- | --- | --- |
| macOS arm64 | 2000.6–2135.1 ms | 3 → 3 |
| Ubuntu 22.04 x64，WSL2 | 2001.2–2010.7 ms | 3 → 3 |
| Windows x64，MSVC 19.44 | 2006.5–2021.9 ms | 153 → 153 |

[`compiler_process`](../../test/compiler_process.cpp) 检查刚好到期、极大时限和禁用进程组支持的构建分支。[多工程回归](../../test/projtest_cli.py) 检查第一个工程确实已启动、超时后第二个工程仍通过。[升级回归](../../test/project_upgrade.py) 核对预览与采纳两次失败后清单和锁文件的字节及修改时间。

复审时，父线程屏蔽或忽略 `SIGTERM` 会让受管程序发送给自身的终止信号失效，退出码变成 0。对照 [libuv 1.53 的启动属性](https://github.com/libuv/libuv/blob/v1.53.0/src/unix/process.c#L588-L598) 和 [CPython 3.14 的 POSIX 参数](https://github.com/python/cpython/blob/v3.14.0/Modules/posixmodule.c#L6728-L6755)，在创建子进程时设置默认信号处置和空信号掩码。调用线程保留原设置。`process_capture.py` 分别验证屏蔽和忽略两种情况，`compiler_process.cpp` 验证受管工作进程失败后父线程的设置保持不变。

#### 供 CI 和 AI 工具读取的测试报告 · 2026-12-10

[SUNB-31](https://multica.ai/sunbit/issues/01a25e49-d52b-72dd-a2a4-bb072b4edb62) 让调用方通过 `bit test --json` 和 `bit test --list --json` 取得可直接重跑的路径，无需解析人读的转义和报告文字。Go 1.25 的 test2json 为消费方区分测试动作和程序输出，CTest 3.31 为发现结果提供带版本的 JSON 对象。Sunbit 沿用已有的双流约定。在完成选择、执行和锁文件复核后，把带 `format` 版本的单个文档写入 stdout，程序日志仍实时发往 stderr。运行期间只额外保存各项的退出码，最终用驱动已有的 JSON 写入器序列化。文本模式保留原来的逐项报告。[Go test2json 实现](https://github.com/golang/go/blob/go1.25.0/src/cmd/internal/test2json/test2json.go) · [CTest 3.31 测试发现格式](https://cmake.org/cmake/help/v3.31/manual/ctest.1.html#show-as-json-object-model)

若文件名无法按 UTF-8 解码，直接替换无效字节会使两个文件得到相同的路径。此时附上原始字节数组，消费方可恢复完整路径。应用预检或锁复核失败时不发布结果。测试自身失败时保留完整报告，命令退出 1。[格式与示例](../packages.md#reading-a-json-test-report) · [双后端回归](../../test/project_test_json.py)

2026-12-10 已从源码在 Windows x64 实机、Linux x64（Ubuntu 22.04 / WSL2）、macOS arm64 和 macOS x64（Rosetta）验证 JIT 与原生报告。macOS arm64 的本地发行目录也通过离线重建和报告复验。

#### 按失败报告中的路径重跑 · 2026-12-05

Deno 2.4.0 的测试命令接受一个或多个文件路径。Cargo 随 Rust 1.90 提供的 `--test NAME` 按集成测试目标名选择。Sunbit 的报告已经打印入口路径，直接接受 `tests/parser_test.goose` 可让作者复制失败项重跑。选择只涉及驱动层，沿用现有的发现规则、进程和锁校验。[Deno 命令定义](https://github.com/denoland/deno/blob/v2.4.0/cli/args/flags.rs) · [Cargo 测试命令](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/doc/man/cargo-test.md)

路径以清单目录为基准，接受开头的 `./` 和反斜杠分隔符，按发现时的文件名精确匹配。驱动先核对全部请求，再将去重后的入口按原套件顺序交给测试进程。即使同时传入有效和缺失入口，也能在任何测试写入夹具之前报告错误。回归覆盖工程外调用、逆序重复选择、双后端失败计数、缺失入口、运行中锁变更和过期锁。[工程测试验收](../../test/project_test_cli.py)

2026-12-08 审计复现了两种报告错误。Unix 文件名内的换行会拆开一条结果，只读 stdout 会让原驱动丢失结果却返回成功。Git 2.49.0 的路径输出在特殊字符上采用带引号的转义形式，Sunbit 对含 ASCII 控制字符的路径复用编译器已有的字符串转义。每条结果和汇总写出后都检查流状态，与工程依赖查询的输出约定一致。回归用同一个含换行的名字核对运行与缺失诊断，另用只读句柄覆盖有测试和零测试两种输出。[Git 路径输出](https://github.com/git/git/blob/v2.49.0/quote.c) · [工程测试验收](../../test/project_test_cli.py)

#### 列出将运行的工程测试 · 2026-12-08

Go 1.25 的 `go test -list` 支持按名称列举顶层测试。Catch2 3.8.1 支持将测试选择条件与 `--list-tests` 组合。Sunbit 的测试单元是独立入口文件，驱动可以从工程目录发现它们。新增的 `bit test --list` 共用实际运行时的应用预检、锁、入口发现与精确选择，逐行输出排序后的路径。空套件成功且 stdout 为空。调用者可凭退出码区分空套件和发现错误。[Go 测试命令](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/test/test.go) · [Catch2 测试列举](https://github.com/catchorg/Catch2/blob/v3.8.1/docs/command-line.md#listing-available-tests-tags-or-reporters)

回归分别列举编译有错的测试和会修改锁文件的测试，验证列举只需要发现入口。2026-12-08 在 macOS arm64、macOS x64（Rosetta）、Linux x64（WSL2 Ubuntu）和 Windows x64（MSVC）从源码构建并通过工程测试验收。用例覆盖中文带空格的路径在 JIT 与原生后端的单项重跑，以及列举时的重复项、未知路径、缺锁、过期锁和输出失败。[工程测试验收](../../test/project_test_cli.py)

列举分两步完成。驱动先发现并选定入口，复核清单和锁的快照后才输出第一条路径。旧实现在预检期间发生换锁时，会同时返回错误和已经失效的列表。POSIX 回归在真实的应用检查成功后替换锁内容，验证退出码、诊断和空 stdout。这沿用了 Cargo 1.90 元数据查询先取得完整结果再输出的做法，实际执行测试时仍逐项报告进度。[Cargo 元数据命令](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/bin/cargo/commands/metadata.rs)

#### 从 VS Code 运行工程测试

扩展 0.1.1 在可信工作区为每个使用 `bit` 且有 `bit.project` 的文件夹提供一个 VS Code 测试任务。沿用 rust-analyzer 按工作区提供工具链任务的做法，使用 VS Code 的 `TaskGroup.Test` 和 `ProcessExecution`。扩展把清单、后端和可选入口作为独立参数交给驱动。这样测试发现、锁检查和失败处理都使用命令行实现，带空格的名称也可传递。自定义任务可选择 `native` 或 `jit`，省略后端时沿用驱动默认值；设置的标准库目录通过子进程环境传递。[rust-analyzer 任务实现](https://github.com/rust-lang/rust-analyzer/blob/8331f2ce9a3b914946c6ae16befe4d13b4c2cfc4/editors/code/src/tasks.ts) · [VS Code 1.100.3 任务 API](https://github.com/microsoft/vscode/blob/1.100.3/src/vscode-dts/vscode.d.ts) · [双工作区验收](../../vscode/test/project-host.js)

### 查询锁定依赖及其来源

`bit deps [--project FILE] [--why PACKAGE] [--tests] [--json] [--locked] [--offline]` 读取清单和同目录的一份 `bit.lock` 快照。沿用格式 1 至 3 的解码和图校验，并核对项目名称与入口。命令展示上次成功锁定的结果，所以即使入口源码、工作树、Git 仓库和缓存都已移走，仍可查询。检查当前源码与锁是否一致用 `bit check --locked`。

默认按包名列出每个选定的包一次。凡是出现在锁的根依赖中的都标为直接依赖，其余为传递依赖。路径包报告相对路径，Git 包报告仓库、请求的 ref 和已解析源码提交；注册表包另列版本、索引地址与索引提交。`--why` 先给出目标包的同一条记录，再由目标沿反向边查找所有上游，按父包和子包名输出这部分图。项目根与同名包有不同标记。不同请求 ref 或路径形成的边保留各自限定；共享子图和环中的每条锁边只输出一次。空图查询成功，未知包、缺锁、坏锁及工程身份不符均退出 1。

Go 1.25 的 `go mod why` 选择一条最短导入链。Cargo 随 Rust 1.90 发布的 `cargo tree --invert` 展开反向依赖，并对重复子树做标记。Sunbit 需要同时解释菱形的两支，采用反向可达子图，不逐条展开可能成倍增长的完整路径。直接复用锁中已解析的版本、源码与索引身份，避免为了回答查询而重新解析依赖。这也保留了锁作为可独立审阅快照的用途。[Go 1.25 实现](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modcmd/why.go) · [Cargo 1.90 用法](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/doc/man/cargo-tree.md) · [七种包管理器锁文件的实证研究](https://arxiv.org/abs/2505.04834) · [锁文件格式的设计取舍](https://nesbitt.io/2026/01/17/lockfile-format-design-and-tradeoffs.html)

#### 供工具读取的依赖图 · 2026-12-12

[SUNB-46](https://multica.ai/sunbit/issues/01a26975-5771-757a-9c70-805d76df5853) 让 CI 或 AI 工具能逐项比较两份锁。报告格式 1 与输入锁版本分别演进。每个包名只有一个已验证的来源，直接复用锁的来源和边限定字段编码，保留锁内的相对路径及原始 URL。查询不会添加缓存路径、猜测版本范围或访问索引寻找新版本。[字段和示例](../packages.md#reading-a-graph-from-a-script)

[Cargo 0.91.0 的 metadata](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/cargo_output_metadata.rs#L62-L96) 分开描述包与解析结果，并为输出设置版本。[Go 1.25.0 的 mod graph](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modcmd/graph.go#L23-L84) 输出依赖边，便于找出同一目标的多个父节点。[npm CLI 11.6.2 的 ls](https://github.com/npm/cli/blob/v11.6.2/lib/commands/ls.js) 借助 Arborist 与 treeverse 遍历依赖树。Sunbit 已有按名称索引的锁图，采用独立的包表和边表，避免引入树遍历依赖或在菱形分支中重复输出整包。锁格式研究和作者对格式取舍的讨论也区分了版本选择与可复现的来源信息。[锁文件研究 v3](https://arxiv.org/abs/2505.04834v3) · [Andrew Nesbitt，2026-01-17](https://nesbitt.io/2026/01/17/lockfile-format-design-and-tradeoffs.html)

文本和 JSON 共用同一段追溯逻辑。默认只读应用图，`--tests` 加入测试图。假设应用经 `dep` 引用 `leaf`，测试经 `extra` 引用 `dep` 的另一个模块并访问 `oracle`。若先合图再追溯，会错误地得到应用依赖 `oracle` 的结论。因此 `--why` 在各图内分别计算反向可达集合，最后合并父包、目标和限定完全相同的边。JSON 保留各自的作用域和祖先包记录，根节点用 `null` 表示。文本维持原有的根标记与目标摘要。

复审时发现通用 JSON 读取器会接受 `+1`、`01`、`0x1` 和未转义的换行。参照 [RFC 8259 第 6、7 节](https://www.rfc-editor.org/rfc/rfc8259.html#section-6) 和 [Go 1.25.0 的数字扫描](https://github.com/golang/go/blob/go1.25.0/src/encoding/json/scanner.go#L382-L458)，转换数字前先核对语法，字符串内的控制字符必须转义。锁解码另行拒绝无效 UTF-8 和孤立代理码，避免输出时不同的包名变成同一个替换字符。LSP 继续按 UTF-16 单元处理孤立代理码。

锁与注册表的格式号必须精确匹配。`1.00000000000000001` 转为双精度后会舍入到 1，直接比较可能误收未知版本。[Go 1.25.0 的 UseNumber](https://github.com/golang/go/blob/go1.25.0/src/encoding/json/decode.go#L830-L840) 和 [serde_json 1.0.145 的 arbitrary_precision](https://github.com/serde-rs/json/blob/v1.0.145/src/de.rs#L926-L960) 都能保留数字文本。当前版本号只用正的一位整数，扫描时确认尾数恰有一位非零数字即可排除舍入误判，并保留 `0.1e1` 等等值写法。格式 3 的读者只需逐项核对共享包的来源，避免为了验证而额外复制合并图。

运行 `python3 test/project_deps_cli.py --exe build/bit` 验证无源码、无 Git、空缓存时的三代锁、环、菱形、跨图去重、错误退出和锁字节不变。运行 `python3 test/project_test_cli.py --exe build/bit` 从真实工程生成格式 3 的锁，交叉检查两种作用域的直接和传递关系。运行 `python3 test/project_registry.py --exe build/bit` 验证非整数索引版本不会改写原锁。

### 编辑器选择工程与原生调试 · 2026-12-04

工作区根的 `bit.project` 与旁边的 `bit.lock` 是编辑器和 CLI 的共同输入。任务有明确的文件夹作用域时按该文件夹选择，否则按活动文档的所属文件夹选择。检查、JIT、构建和原生调试显式传入 `--project <清单> --locked`。缺锁或锁过期时直接展示 CLI 错误。任务的 `file`、JIT 启动配置的 `program` 和源码上的 Run CodeLens 可选择独立文件。没有工程清单时沿用 `goose.entryFile` 与活动文件；生成 C 和旧 `goose` 驱动保留文件模式。

Go 的 VS Code 扩展 v0.48.0 将调试启动配置与所属工作区和显式程序路径一起解析。Sunbit 沿用编辑器的工作区对象区分同名模块，包解析继续交给编译器。LLVM 20.1.8 的 LLDB DAP 可直接启动带调试信息的可执行文件。编辑器调用现有的 `bit build -g`，每个会话单独分配临时输出，成功后交给 LLVM 扩展，退出时清理。VS Code 的工作区信任机制覆盖命令、任务、调试和后台编译器进程。[Go 扩展启动配置](https://github.com/golang/vscode-go/blob/v0.48.0/extension/src/goDebugConfiguration.ts) · [LLVM LLDB DAP](https://github.com/llvm/llvm-project/blob/llvmorg-20.1.8/lldb/tools/lldb-dap/README.md) · [VS Code 工作区信任](https://code.visualstudio.com/api/extension-guides/workspace-trust)

双工作区用例将两个工程入口都命名为 `app.goose`，各自锁定工作区内的路径包，在同名依赖中返回不同的值。验收读取实际任务参数、运行 JIT 和原生产物，读取 LLDB 停止帧的绝对路径和行号，并逐项对照编辑器与命令行诊断。受限窗口使用独立配置运行同一组命令，同时开启后台检查和语言服务器，检查编译器、任务和调试器的启动记录。本次实测环境为 macOS arm64、VS Code 1.100.3 和 Apple LLDB 2103.0.34.407。[验收入口](../../vscode/test/run_project_host.py)

### Sunbit 的 VS Code 扩展标识与迁移 · 2026-12-04

本地发行使用 `sunbit.sunbit-language` 和 `vscode/sunbit-language.vsix`。发布者字段是本地扩展标识的一部分，市场发布另行决定。保留 `.goose` 文件、VS Code 语言 ID `goose` 和语言专属设置 `[goose]`。用户可以逐项把 `goose.*` 设置迁至 `sunbit.*`。显式设置的新键优先，包括空字符串、空数组和 false；没有新值时采用旧键，再使用默认值。扩展读取现有配置，用户自己的设置文件由用户管理。任务和启动配置的类型改用 `sunbit`，命令与问题匹配器也使用独立名称。

Deno 根据工作区配置选择语言服务器，rust-analyzer 在扩展宿主检查可能冲突的旧 Rust 扩展。Goose 与 Sunbit 共用已有源码，旧扩展也会主动启动后台检查。两者在同一窗口都启用时，将高亮之外的自动语言服务交给 Goose，Sunbit 仍提供显式检查、构建和调试命令。要由 Sunbit 接管，在当前工作区禁用 Goose 并重载窗口。Sunbit 单独启用时使用自己的语言服务器或保存后检查。[Deno 的选择规则](https://github.com/denoland/vscode_deno/blob/a93c5fd2109381cf4723156db925b09141125c1c/README.md) · [rust-analyzer 的扩展冲突检查](https://github.com/rust-lang/rust-analyzer/blob/8331f2ce9a3b914946c6ae16befe4d13b4c2cfc4/editors/code/src/main.ts) · [VS Code 1.100.3 配置与扩展 API](https://github.com/microsoft/vscode/blob/1.100.3/src/vscode-dts/vscode.d.ts)

验收从本地 VSIX 安装到隔离的扩展目录，在同一份旧工程上检查语言模式、语义高亮、跨模块跳转、运行、原生构建和断点。另启干净窗口验证新旧设置优先级、旧扩展共存时的实际后台服务，以及受限模式下的执行限制。

## 新工程的解包验收 · 2026-12-04

候选包先沿用现有矩阵构建与解包测试，待八个文件和总清单上传后，各平台再从新的 runner 下载同一份产物。参考 Go 1.25.0 的 distpack 按目标枚举归档成员的做法，验收先按版本和目标核对清单的八个文件及其独立摘要，再解包本机工具链。GitHub download-artifact v4 能将各任务上传的文件汇入同目录，适合用原始清单核对四种目标。新任务只检出验收脚本。工程、工具链和空缓存位于临时目录；脚本核对已解包的编译器与独立程序的目标架构。运行最终程序前移走工具链，清空工具链搜索路径。[Go 归档检查](https://github.com/golang/go/blob/go1.25.0/src/cmd/distpack/test.go) · [download-artifact v4](https://github.com/actions/download-artifact/tree/v4) · [验收脚本](../../test/release_project.py)

候选 `snapshot-b1050d5` 的四次独立验收均已通过。每台主机独立复算了清单中八个文件的 SHA-256，解包后用 `bit init hello` 建项，包内算术测试在 JIT 和原生后端各输出 `1 passed, 0 failed`。锁定、离线重建的 `sumcheck` 单独运行，四个工具链归档和四个 `logq` 文件逐一输出 `OK`。下表的 C 编译器版本取自各平台工具链的构建日志。[候选运行与下载](https://github.com/gfushilu07-arch/sunbit/actions/runs/47327425917)

| 目标与验收日志 | 构建候选所用 C 编译器 | 内层工具链归档 SHA-256 |
| --- | --- | --- |
| [windows-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/47327425917/job/145028393988) | MSVC 19.44.35230.0 | `ce9670731a6104432d0095b1870c5e61008d0ff8d991ff51e6e4326899919dcc` |
| [linux-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/47327425917/job/145028394134) | GNU 11.4.0 | `77f0ce555074d4532eb05c7cbdb4c2c05ef08aadbad316c5c049c515153a60d0` |
| [macos-arm64](https://github.com/gfushilu07-arch/sunbit/actions/runs/47327425917/job/145028394078) | AppleClang 17.0.0.17000013 | `8555a0d71eea7224d036c7831c70532f0468d9ed0ef97e0fac85c97438bea951` |
| [macos-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/47327425917/job/145028394137) | AppleClang 17.0.0.17000013 | `cccb5e9a09e3e035a579a563f97000f2686d9379f711c174f417d2d9fd0eb0c2` |

Codex 在仓库外另行解包下载的 macOS arm64 归档，使用空缓存按包内说明完成建项、两个后端的测试与校验工具构建。用同一编译器升级 `snapshot-ea3d704` 随包的 `logq`，保留格式 1 清单和锁，两条日志中一条 error 时输出 `1`，锁文件的原始字节保持一致。移走新工具链和缓存后，独立的 `sumcheck` 与系统 `shasum -a 256 -c SHA256SUMS` 对八个下载文件的输出完全一致。已从四个归档复查对应 `bit` 的处理器架构。

复验时将五个 Actions artifact 的外层下载分别解到同一目录，保留内层归档。使用 Python 3.12 或更高版本从仓库运行 `python3 test/release_project.py --assets <产物目录> --platform <表中目标> --version snapshot-b1050d5`。无需仓库的读者可按包内步骤手动复验。[包内指南](../packages.md#use-an-unpacked-candidate-for-a-new-project)

复查同一批下载件时，四个独立 `logq` 的 SHA-256 均与相应归档内的程序一致。此前将另一份 `logq` 混入下载目录再生成清单，旧脚本仍会通过。验收现用已经复算的独立文件摘要核对归档内的副本，并在移走源码、工具链和缓存后运行新建工程的原生产物，对照其 JIT 输出。文档测试也只从指定小节读取具有结束标记的示例。已在 macOS arm64 用原候选包重跑完整验收，混入其他程序或移除文档示例时均得到对应诊断。[验收脚本](../../test/release_project.py)

## 独立语言服务中的工程测试入口 · 2026-12-08

Cargo 1.90 将集成测试视为各自独立的可执行目标。gopls v0.20 根据显式工作区和打开的文件选择分析上下文。Sunbit 采用独立测试入口，沿用工程测试已有的 `TestLock`，保留未保存的编辑器文本。作用域限定为选中工程的 `tests/` 直接子文件，关闭工作区会撤销该工程上下文。锁和依赖文件变化时重新分析，缺失依赖重新出现时也要清除旧诊断。[Cargo 测试目标](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/doc/src/reference/cargo-targets.md#integration-tests) · [gopls 工作区](https://github.com/golang/tools/blob/gopls/v0.20.0/gopls/doc/workspace.md) · [协议回归](../../test/project_lsp.py)

## snapshot-da4dbf1 四平台候选验收

候选源码为 `da4dbf1f9d319d14d20291c28c9180982f4b51e3`。该提交的 CI 五项检查均通过，包含 Windows、Linux、macOS 基线、Tree-sitter 及 Linux ASan/UBSan。手动候选工作流的四个平台全部通过，Publish 已跳过。下载时选择对应平台和独立的 `SHA256SUMS`，解开 GitHub 外层 artifact 后核对内层归档。下表的链接指向各平台解包后的执行日志。[候选下载](https://github.com/gfushilu07-arch/sunbit/actions/runs/48005915321) · [同一提交的 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/48005915850)

| 平台及日志 | 下载归档内的可执行格式 | 内层工具链归档的 SHA-256 |
| --- | --- | --- |
| [windows-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48005915321/job/147274600549) | PE32+ AMD64 | `b538ce68a1008f8fade7329903b5bf155fc027dacd91700e340ccc9a227f45fd` |
| [linux-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48005915321/job/147274600467) | ELF64 x86-64 | `d17343344a70d99110848420de13b4d40a7a3e4d4e71827cbbadbc18f2ac0b50` |
| [macos-arm64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48005915321/job/147274600547) | Mach-O arm64 | `ea8cea628a71aa6dafb9443a093488d2b7386d8c6806a364e22b6277eb8b0a69` |
| [macos-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48005915321/job/147274600573) | Mach-O x86_64 | `3c565ea7d3177ce2c04552fa38a7d64ebace83567b2a5e3f682ba3e617c1c6f2` |

四个平台均从下载的工具链创建新工程。`--list` 依次列出 `tests/arithmetic_test.goose` 和 `tests/second_test.goose`，JIT 和原生整套均输出 `2 passed, 0 failed`，单选第二项均输出 `1 passed, 0 failed`。同时选择有效项和缺失项时，stdout 为空，退出码为 1。

各平台离线重建的 `sumcheck` 对八份原下载件均输出 `OK`，在只有本平台归档与原总清单的目录中，`--only` 校验原件退出 0。翻转副本首字节后输出 `FAILED` 并退出 1。四份归档内的 `bit`、`goose`、`logq`、`packidx` 已再次核对架构，四个独立 `logq` 的摘要与包内副本一致。各平台还通过了 `packidx` 的 JIT、离线重建和脱离工具链运行检查。[解包验收脚本](../../test/release_project.py)

在 macOS arm64 上，从上个候选 `snapshot-b1050d5` 取出同一份 `examples/logq`，分别用旧、新候选和独立空缓存执行 `bit check --locked --offline` 与 `bit build --locked --offline -O2`。输入两条日志，两个原生程序的错误计数均为 `1`，原锁 SHA-256 均为 `5f1ab633055d2d6f990d4fbc4ef95cec1e3d4a2aecbc962341c7c22d617a4340`。旧候选的整套测试及全清单复验也通过。[旧候选](https://github.com/gfushilu07-arch/sunbit/actions/runs/47327425917) · [重建命令](../packages.md#compare-two-toolchains-with-the-original-lock)

在源码检出目录运行下列命令可复验已下载的两个候选。每个目录都需要对应候选的四个内层归档、四份独立 `logq` 和原始的 `SHA256SUMS`。示例在 macOS arm64 执行，其他系统将 `--platform` 改成本机平台名。

```sh
python3 test/release_project.py --assets downloads/snapshot-b1050d5 --platform macos-arm64 --version snapshot-b1050d5
python3 test/release_project.py --assets downloads/snapshot-da4dbf1 --platform macos-arm64 --version snapshot-da4dbf1
```


## snapshot-80ce965 四平台候选验收

候选基于 Sunbit `80ce96584d90974201a7f02f3ad8bfac62e6b982`，`bit version` 报告 Goose `052dc6ff8d749decc0346ee1bb73dc2772385115` 和运行时 `54fa2baca11e`。四个构建任务和四个独立的下载件工程验收均通过，Publish 已跳过。源码 CI 的三个系统基线、Linux ASan/UBSan 和 Tree-sitter 均通过。[四平台候选](https://github.com/gfushilu07-arch/sunbit/actions/runs/48022640380) · [同一提交 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/48022634484)

| 平台与解包执行日志 | 包内可执行文件格式 | 工具链内层归档 SHA-256 |
| --- | --- | --- |
| [linux-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48022640380/job/147333089705) | ELF64 x86-64 | `ceebc2a665f150bee3b7702567410184ab2dda1a343d0d3ee4cb37dd8c796126` |
| [windows-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48022640380/job/147333089537) | PE32+ AMD64 | `ae3cf36124849d0e7cf25531f5df4992756b13a443f07025da64cfb9edfd56a6` |
| [macos-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48022640380/job/147333089714) | Mach-O x86_64 | `0404769c00795a6ee10e649ac80c4d1dadf5f9325b375123b2708c98b0a82975` |
| [macos-arm64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48022640380/job/147333089739) | Mach-O arm64 | `e22d3adad2fadec887d52e0731d134ced3dd0a7b8a1f0f6330e7c212be1825f3` |

从 GitHub 下载 `SHA256SUMS`、四份工具链和四份独立 `logq` 后，八个摘要均匹配。逐包检查了 `bit`、`goose`、`logq`、`packidx` 的架构，独立 `logq` 与对应归档内的字节摘要相同。

每个平台均使用本机候选创建工程，保留原锁，离线构建。整套和单文件测试在 JIT 与原生后端分别得到 `2 passed, 0 failed` 和 `1 passed, 0 failed`，列举顺序正确，缺失测试退出 1。重建的 `sumcheck` 核对全部八份文件，单归档模式对原件报告 `OK`，翻转首字节后报告 `FAILED` 并退出 1。Windows 使用 MSVC，此次候选采用工作流默认的图形样例策略，未要求 Windows GPU 样例全部执行。

在 macOS arm64 实际下载的工具链上再次运行解包验收，并与 `ffd5a36e` 的编译器对照。同一份旧工程分别使用独立缓存，`logq` 统计一条错误，`packidx` 查到的对象偏移与 Git 同为 `14091432`。重建前后两份锁逐字节一致，SHA-256 分别为 `5f1ab633055d2d6f990d4fbc4ef95cec1e3d4a2aecbc962341c7c22d617a4340` 和 `df7d3fcfcce3e0838208a0f7a74f00522374d77f560f401c4389b0f783808d62`。可用以下命令复验下载件。

```sh
python3 test/release_project.py --assets downloads/snapshot-80ce965 --platform macos-arm64 --version snapshot-80ce965
```

## 解包后的多线程工程验收

候选工作流从同一批八个下载件运行以下命令。复验历史候选时沿用该版本上方记录的命令。验收按工作流要求的能力运行，失败时直接报告具体命令与退出码。[候选工作流](../../.github/workflows/release.yml) · [解包验收](../../test/release_project.py)

```sh
python3 test/release_project.py --assets "$downloads" --platform "$target" --version "$version" --require-threaded-jit
```

脚本在临时目录创建独立工程和空缓存。它先核对归档内的标准库模块和目标平台的 TinyCC 支持文件，再给 JIT 设置空的工具搜索目录。在这个环境中，`bit run --locked --offline` 通过队列把 41 交给工作线程。主线程收到 42 后返回，仍等待下一条消息的工作线程随进程退出。第二次运行由工作线程打印 37 并调用 `exit(37)`。`bit test --jit` 分别选择成功和失败的测试文件，核对各自的报告、子程序退出码和测试命令退出码。随后故意尝试原生构建，核对指定 C 编译器缺失的诊断。线程运行的时限为 30 秒，超时报告保留 stdout 和 stderr 的末尾。最后在有 C 编译器的独立环境构建同一入口，检查原生产物的架构、两种输出与退出码，以及工程锁的原始字节。[线程退出设计](jit_backend.md#threads)

## 解包后的格式 3 工程和双句柄验收

候选工作流同时启用 `--require-threaded-jit` 和 `--require-package-scopes`。从下载件复跑需要目标平台的原生 C 编译器、Git 和支持 SSH 签名的 OpenSSH。Git 索引、服务端裸仓库、密钥和缓存均在临时目录创建。验收只允许本地 Git 传输。历史候选继续使用各自记录的命令。[验收脚本](../../test/release_package_scopes.py) · [候选工作流](../../.github/workflows/release.yml)

```sh
python3 test/release_project.py --assets "$downloads" --platform "$target" --version "$version" \
  --require-threaded-jit --require-package-scopes
```

- **工程作用域。** 验收读取格式 3 锁的两个包图，确认 `oracle` 只出现在测试图。测试可在两个后端使用它。移走包目录后，生产程序仍能离线构建。恢复目录并从生产入口导入该包，会得到具名错误。构建和重新生成锁失败时均检查原锁字节。
- **签名与选版。** 在 SHA-1 和 SHA-256 两种索引上安装归档内的验证器和接收钩子。通过同一本地 Git 推送入口分别验证拒绝和接受路径。`^1.0.0` 在 1.1.0、1.2.0 和 2.0.0 中选中 1.2.0。撤回后，旧锁仍能离线重建并输出 17。无法满足的定向更新会保留旧锁，以原范围新建锁则选中 1.1.0。Windows 验收使用 Git shell 钩子调用启动验收的 Python，适用于机器仅提供 `python.exe` 的情况。[签名用例](../../test/public_registry.py)
- **线性句柄。** 使用同一份双 Reader 源码对照 JIT、原生程序和带文件事件记录的原生产物，分别运行 `-O0` 和 `-O2`。第二次打开失败时只应关闭第一个 Reader。两个文件都打开后，提前返回与正常返回都应按先后注册的逆序分别关闭一次。源码回归和解包验收共享预期输出和逐次打开、关闭的记录。[Sunbit 用例](../../test/stdlib/host_handle_bundle.goose) · [文件事件预期](../../test/expected/host_handle_bundle.trace)

归档成员检查参考 Go 1.25.0 的 distpack。选版验收对照 Cargo 1.90 的撤回规则，分别运行保留旧锁的构建和没有旧锁的解析，使两种结果可以独立观察。[Go 1.25.0 归档检查](https://github.com/golang/go/blob/go1.25.0/src/cmd/distpack/test.go) · [Cargo 1.90 解析规则](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/doc/src/reference/resolver.md#yanked-versions)

## snapshot-9e1eecd 四平台候选验收

[候选工作流](https://github.com/gfushilu07-arch/sunbit/actions/runs/48226504386)在提交 `9e1eecdd638ba20594fd3359f04bc5918fa5b716` 上生成了四份工具链。包内 `bit version` 报告 Goose 基线 `052dc6ff8d749decc0346ee1bb73dc2772385115`、运行时 `48cc1d782895`。四个平台均通过下载后的工程验收，Publish 已跳过。[同一提交的源码 CI](https://github.com/gfushilu07-arch/sunbit/actions/runs/48226504514) 中，三个桌面系统的基线、Linux ASan/UBSan 和 Tree-sitter 检查全部通过。[Multica SUNB-5](https://multica.ai/sunbit/issues/01a25588-b9d8-7ef1-962e-5598b438f436)

| 平台与下载后验收日志 | 包内可执行文件格式 | 内层工具链归档 SHA-256 |
| --- | --- | --- |
| [windows-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48226504386/job/148042403636) | PE32+ AMD64 | `9d140cb6ceebdb42312b38a8fb3a7a8f53b54f31942bb9bd5a0251d84560ba61` |
| [linux-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48226504386/job/148042403653) | ELF64 x86-64 | `93618ce72c30110ddab97381a43becdda8654301c52bcd308764b76edffd63f0` |
| [macos-arm64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48226504386/job/148042403640) | Mach-O arm64 | `4ce5d53306b6eb6404daf8bbcfb19312a4f17912596fb3fce30eeab4f895c5b4` |
| [macos-x64](https://github.com/gfushilu07-arch/sunbit/actions/runs/48226504386/job/148042403656) | Mach-O x86_64 | `aa737d708a65e31b94108ba18f4477f71e7d47fd42afcc87b5ab2f3d63a1932d` |

重新下载四份工具链、四份独立 `logq` 和原始 `SHA256SUMS` 后，八个文件的摘要均匹配。每份归档内的 `bit`、`goose`、`logq`、`packidx` 均符合目标架构，独立 `logq` 与包内副本的摘要一致。

- **旧工程升级。** 每个平台从固定的上一版 `80ce9658` 取出 `logq` 和 `packidx`，分别用空缓存执行 `bit build --locked --offline -O2`。独立运行时，两行日志中有一条错误，`logq` 输出 `1`。在验收生成的 Git 索引中，`packidx` 和 `git show-index` 返回相同的对象偏移 `12`。两份旧锁的 SHA-256 分别为 `5f1ab633055d2d6f990d4fbc4ef95cec1e3d4a2aecbc962341c7c22d617a4340` 和 `df7d3fcfcce3e0838208a0f7a74f00522374d77f560f401c4389b0f783808d62`，构建前后逐字节一致。
- **线程和包。** 隐藏 C 编译器后，JIT 线程用例分别输出 `42`（退出 0）和 `37`（退出 37），与原生程序一致。仅测试可见的包在两个后端通过，生产入口导入会失败。两种 Git 索引格式均拒绝未经授权的发布。撤回后旧锁仍能离线重建并输出 `17`，新解析选中 `1.1.0`。双句柄在部分取得失败、提前返回和正常返回时的关闭顺序在 `-O0` 和 `-O2` 均符合预期。

在 Sunbit 仓库根目录用下列命令复验。需要本平台的 C 工具链、Git、支持 SSH 签名的 OpenSSH、Python 3.12 或更新版本，以及登录后的 GitHub CLI。下载和取出旧源码后，编译与测试均可在本机执行。将最后一条命令的平台名换成本机目标即可。

```sh
work=$(mktemp -d)
gh run download 48226504386 -R gfushilu07-arch/sunbit -n SHA256SUMS -D "$work/assets"
for platform in linux-x64 windows-x64 macos-arm64 macos-x64; do
  gh run download 48226504386 -R gfushilu07-arch/sunbit -n "sunbit-snapshot-9e1eecd-$platform" -D "$work/assets"
done
git archive 80ce96584d90974201a7f02f3ad8bfac62e6b982 examples/logq examples/packidx | tar -x -C "$work"
python3 test/release_project.py --assets "$work/assets" --version snapshot-9e1eecd \
  --platform macos-arm64 --require-threaded-jit --require-package-scopes --upgrade-from "$work/examples"
```

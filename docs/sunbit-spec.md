# bit lang 规范入口与兼容基线

[bit lang 官网](https://bit.mbu.ltd/) · [bit 源码仓库](https://github.com/gfushilu07-arch/bit)

**bit lang 是一门对标 Rust 的独立系统编程语言。** [产品方向与能力差距](design/bit-rust-roadmap.md)说明要比较的开发体验、交付成本和安全边界。语言行为由下列规范和明确采纳的变更定义。Rust 源码和 crate 兼容性不在当前承诺范围内。

项目名为 `bit`，语言名为 bit lang，主开发分支为 `main`。Sunbit 是旧名。新版本沿用 `bit` 命令、`.goose` 源文件、`bit.project`、`bit.lock`、`SUNBIT_*` 环境变量和已有协议标识。旧版下载件与历史验收记录保留原名。

[标准包的交付边界](design/sunbit-standard-packages.md)说明随工具链升级的模块、预选上游包与独立依赖的区别。

bit lang 是基于 Goose 开发的独立系统语言，工具链命令为 **`bit`**。2026-12-08 起，上游比较基线为 `052dc6ff8d749decc0346ee1bb73dc2772385115`。工作区采用 Goose 的线性类型和池，并沿用 bit lang 的宿主资源与协程契约。历史记录中的 `f31704ff` 指 2026-11-30 建立的首个预览基线。[固定版 Goose 规范](https://github.com/aardappel/goose/blob/052dc6ff8d749decc0346ee1bb73dc2772385115/docs/goose_spec.md) · [工作区规范](goose_spec.md) · [升级实施与验证](superpowers/plans/2026-12-08-goose-upgrade.md)

同时通过源码 CI 和四平台下载件验收的首个 `linear` 工具链为 `snapshot-80ce965`。[候选与逐平台摘要](design/sunbit-project-packages.md#snapshot-80ce965-四平台候选验收)

bit lang 处于 **0.1 阶段**，源码默认版本为 `0.1.0`。当前通过四平台验收的工具链为 [`snapshot-49df6ca`](design/sunbit-v1-review.md#snapshot-49df6ca-四平台验收)。维护者已决定暂不进入 v1 稳定化。[0.1 兼容范围、升级回退与 v1 差距](design/sunbit-v1-review.md)。

`snapshot-49df6ca` 提供 `bit init --with-tests`、`dev`、`debug` 和原生构建预设。旧版原件 `snapshot-949caaa` 可读回新版写入的用户数据。回退时应恢复旧版工程和锁，并成套切换工具链。可选的[安装与选版启动器](toolchains.md)随源码提供。

`snapshot-bf7427e` 首次随包提供 `logstore`、`logstored` 和支持两级时限的 `projtest`。前两个工程需配套的编译器、运行时和标准库。回退到 `snapshot-6196c60` 会缺少 `file::identity` 和 `io::wait_thread`。新版 `projtest` 可向两版的 `bit test` 请求格式 2，旧版 `projtest` 仍按格式 1 工作。[各项能力的源码起点和回退验证](design/sunbit-0.1-workloads.md#logstore-与测试工具的版本要求)

`snapshot-949caaa` 首次随包提供[可写服务与独立客户端](design/sunbit-0.1-workloads.md#可写服务与独立客户端)。`userd` 的常驻工作线程需要 `aba92d20` 引入的 `io::notify_progress`、`io::wait_progress` 和配套运行时。本批运行时标识为 `fc8df77b0efe`。`userctl` 无需这两个接口。回退至 `snapshot-bf7427e` 时请成套切换工具链，保留原工程和锁文件。四个平台都验证了旧版 `logstore` 和 `logstored`，继续使用 `userd` 则须保留新版。该服务仅适合用合成数据在本机回环地址试用，无身份认证。

[源码与下载件的能力对照](design/sunbit-0.1-workloads.md#源码与下载件的能力对照)列出相对 `snapshot-039c79b` 新增的具名返回借用检查、受管子进程、同步读取结果和 SQLite 作用域规则。工程测试默认仍可使用 `--json` 生成格式 1 报告。逐文件超时的机器可读结果要求显式选择 [`--json=2`](packages.md#reading-a-json-test-report)。[升级与回退边界](design/sunbit-v1-review.md#源码升级与回退边界)

[`bit publish` 和 `bit yank`](packages.md#proposing-a-public-git-release-or-withdrawal) 可预检并生成 SSH 签名的 Git 提案。命令只生成审阅材料，维护者可用[索引写入工具](design/sunbit-registry-writer.md)独立复核并推进主分支。官方方案只维护索引，包源码由作者托管。工程清单、锁文件及注册表记录格式保持不变。候选已包含这些命令和索引脚本，公开服务部署另行验收。

`snapshot-6196c60` 首次内置 [Git 包索引演练](packages.md#running-the-packaged-registry-drill)。[四平台下载件](design/sunbit-registry-delivery.md#四平台候选复验)均通过查包、签名投稿、切换副本、撤回后按原锁冷取与断网回退。对照版 `snapshot-69be123` 有投稿与副本工具，未附演练入口。测试使用本地回环服务。

0.1 中，移动后访问、跨暂停点清理、线程消息与 C 借用分别由类型检查、执行器和外部 API 契约约束。[检查阶段与可运行的正反例](design/sunbit-safety-boundaries.md)

`snapshot-039c79b` 是首个在四个平台通过 [`bit vendor --locked` 与 `--vendored` 验收](packages.md#using-exported-sources)的候选。接收端可凭原锁和导出目录离线编译、测试和跳转到定义。同一候选也通过了 `bit cache dir`、`bit deps`、`bit add`、`bit remove` 和 `bit upgrade` 的工程回归。

导出目录使用 `sunbit-vendor-v1`，工程锁仍沿用格式 1、2、3。回退到 `snapshot-10d9ee0` 时须保留普通依赖缓存，移除 `--vendored` 并使用 `--locked --offline`。[交付与回退验证](design/sunbit-vendor.md#sunb-50-候选验收)

## 宿主句柄、包格式 3 与多线程 JIT 的最低候选

需要以下功能的工程，应使用 `snapshot-9e1eecd` 或更新的已验收工具链。这是首次在 Windows x64、Linux x64、macOS arm64 和 macOS x64 的下载件上一起验证这些功能的候选。[下载、摘要和原锁离线重建](design/sunbit-project-packages.md#snapshot-9e1eecd-四平台候选验收)

普通结构体可在同步代码中整体移交文件、网络和通道句柄。构造冷协程前须先解包，分别移交句柄。工程清单格式 3 增加测试专用依赖、稳定版本的 `^` 和 `~` 范围。公共 Git 索引的写入端可以按包验证 SSH 签名。[语言和工程规则、验证程序](design/sunbit-host-bundles-and-package-scopes.md)

当前源码中的 `bit run` 和 `bit test --jit` 支持 §11.2 的线程与类型化队列，覆盖上游规范末尾记录的旧 JIT 限制。工作线程使用独立栈和全局变量快照，受控中止可由等待方读取。主程序带着仍在运行的工作线程返回，或任一线程显式退出进程时，命令按原生可执行文件的规则结束。纯 bit lang 线程程序无需外部 C 编译器；包含待编译 C 源码的包仍使用系统工具链。[实现与验证](design/jit_backend.md#threads)

源码版在 §11.2 的线程参数或队列操作被拒绝时指出首个不可复制的字段，如 `Query.filter.level`，并附上关联声明。跨线程复制规则不变。[诊断、迁移写法与复验](design/sunbit-thread-diagnostics.md)

进程退出码一致，并不保证原生包的退出回调一致。`bit run` 和 `bit test --jit` 通过系统装载器加载普通路径包单独编译的 C 库。直接编入生成代码的 `c_headers` 或 `--include` 若依赖构造函数，应使用 `bit build`。需要两种后端都能执行的初始化与清理，应由调用方显式安排，在调用 `exit` 或带着活动线程结束进程前完成。[五种退出路径、平台差异与复验命令](design/jit_backend.md#native-package-lifetime)

## 从旧资源签名迁移

| 用途 | 升级前 | 当前写法 |
| --- | --- | --- |
| 消费打开的文件 | `fn finish(r: own file::Reader)` | `fn finish(r: linear file::Reader)`，调用方写 `finish(take r)` |
| 标准库短借用 | `const own Reader&` | `const Reader&`，读取后仍可用原变量执行关闭 |
| 普通池句柄 | 上个快照使用池的原有接口 | 对线性字段用 `take(slot.conn)` 取出，或用 `replace(slot.conn, v)` 换入并取得旧值 |

新编译器在旧限定符处报错。源码先迁移消费形参、返回类型、别名和泛型实参，再用 `bit check --locked --offline` 检查。短借用限于标准库认可的 API。源码工具链现允许普通非泛型结构体组合宿主句柄，按字段声明顺序一次性解包。为 Reader 或 Writer 登记关闭后可以跨越暂停点。对一般线性值，可在协程内用一个同步块完成取得、使用和消费。[可运行的文件例子](../test/stdlib/file_reader.goose) · [上游连接表](../samples/33_linear_handles.goose) · [同步块与协程用例](../test/codegen/coroutine_resume.goose)

旧锁固定了含 `own` 的 Git 依赖时，在依赖仓库迁移并提交源码，将工程的来源指向该修订或已更新的分支，然后执行 `bit lock --update 包名`。审阅新锁，再运行 `bit test --locked --offline`。对于 `logq`、`packidx` 这类源码可直接通过检查的工程，原清单和原锁可直接离线重建。需要回退时，请同时恢复旧源码、原锁及原候选包随附的标准库。[工程与包](packages.md) · [上一版候选](https://github.com/gfushilu07-arch/bit/actions/runs/48005915321)

## 继承条款与差异

| 范围 | bit lang 的约定 |
| --- | --- |
| 源码与类型 | 以 Goose 的 §1–8 比较求值顺序、数据布局、线性类型、引用和函数特化。对已知不会返回的调用，bit lang 仍按声明检查结果类型。 |
| 存储与执行 | 采用 §9–11 的引用有效期、全程序编译和带类型消息的线程。数组改变表示时，按实际相对引用检查将要移除的长度头。 |
| 线性资源与协程 | 池的取得和释放遵循 Goose §5.5。宿主资源要求显式移交。手动帧使用 `yields`、`receives` 和 `coro::resume`。异步任务沿用 bit lang 的取消和清理规则。 |
| 工具与包 | `bit` 和兼容入口 `goose` 使用同一编译器。`bit` 使用 `SUNBIT_HOME`，默认缓存为 `~/.sunbit`。工程依赖按锁文件解析。可用 [`bit cache dir`](packages.md#5-the-cache) 将缓存放到其他盘，优先级为 `SUNBIT_CACHE_DIR`、持久选择、主目录。锁文件不记录缓存路径。 |

## 工程模式预览的兼容范围与升级 · 2026-12-03

新工程可以依赖下表所列行为。工程模式的最低**已验收工具链**是 `bit version` 报告的 `snapshot-ea3d704`，完整提交为 `ea3d70419686a5196815f6f009327c108162391d`。使用代码快照和校验值选工具链；正式稳定版版本号由后续发布决定。兼容评审参考 Go 1 对源码兼容范围的界定，以及 Cargo 对最低工具链的说明方式。[Go 1 兼容说明](https://go.dev/doc/go1compat) · [Cargo 最低 Rust 版本](https://doc.rust-lang.org/cargo/reference/rust-version.html) · [候选包与 SHA256SUMS](https://github.com/gfushilu07-arch/bit/actions/runs/47102950447)

| 范围 | 已验收的契约 |
| --- | --- |
| 源码与标准库 | 文件模式继续接受固定应用使用的 `.goose` 模块、可增长数组、借用字节切片的结构体、尾随块、枚举匹配和多值返回。`logq` 验证 `json::parse/member/as_string`、按偏移分块读取、逐行读取和输出刷新。`packidx` 验证 `binary::u32be/u64be`、整文件读取、有长度上限的标准输入和流式查询。升级时以两份应用检查的 stdout、stderr 和退出码为兼容判据。 |
| 工程与来源 | `bit.project` 的 `format = 1` 支持 `name`、`entry`、`paths` 和 `git`。`bit.lock` 的 JSON 格式 1 记录可达依赖及其边。Git 节点固定到完整提交。路径包随所在源码仓库版本交付，在工程外的路径由使用方提供。 |
| 工具链和平台 | Windows x64、Linux x64、macOS arm64 与 macOS x64 的归档均通过 JIT 和系统 C 编译器原生重建。Windows 候选使用 MSVC，Linux 候选使用 Ubuntu 22.04，macOS 两种架构使用 macOS 15 runner；更低版本的操作系统尚待实机验收。应用与工具链分开部署时，按原生程序的系统依赖交付。 |
| 演进边界 | 本次承诺覆盖上述应用与工程行为。协程、`own` 的扩展、运行时内部布局、通用二进制 ABI 和跨版本的性能下限继续按各自的规范与验收记录演进。公开依赖格式变化需提高格式版本，并为已有工程提供诊断和迁移说明。 |

**已有工程升级。** 保留原入口源码及 `import … from`，先用原命令运行一次并保存结果。将候选工具链加入 PATH，在入口旁创建清单。下面以 `packidx` 为例；只有本地模块的 `logq` 可省略 `paths`。已有 Git 包可沿用源码声明，或在清单的 `git` 项中重复声明相同仓库和 ref。

```text
format = 1;
name = "packidx";
entry = "main.goose";
paths = [["packindex", "./packindex"]];
```

```sh
bit lock
bit fetch --locked
bit check --locked --offline
bit build --locked --offline -o app
```

提交 `bit.project`、`bit.lock` 和本仓库内的路径包。在新的检出目录运行 `bit fetch --locked`，即可使用同一份锁离线构建。要更新某个 Git 标签，运行 `bit lock --update 包名`，评审锁的差异并重跑应用。仍需支持旧工具链时，保留入口中的来源声明，继续用 `bit build main.goose`。遇到缺失的提交，从仍保有它的仓库或缓存恢复；路径包则恢复对应版本的源码。[工程命令与缓存](packages.md) · [两版对照和性能数据](design/sunbit-direction.md#m4--工程模式预览的前后版本对照)

### 库工程与标准模块

`snapshot-54c07c9` 已包含下列命令和标准模块。[`snapshot-69be123` 的四平台验收](design/sunbit-v1-review.md#snapshot-69be123-四平台验收)在仓库外完成了建库、测试、两个路径工程和一个固定 Git 修订工程的独立使用、离线接口查询及 SQLite 升级与回退。两版各自随附的 29 份模块源码和公开接口目录相同，已有工程可保留原锁。

`bit init --lib [--name NAME] [DIRECTORY]` 生成格式 1 的清单与锁、同名库源码和一个独立测试。库用 `bit check` 和 `bit test`，应用用自己的入口运行或构建。导入库时沿用现有的包名、源码目录和依赖规则，消费方不会继承库的测试依赖。[建库示例](packages.md#create-and-consume-a-library) · [选型与兼容性](design/sunbit-project-packages.md#独立库与消费工程)

[`bit doc`](command_line.md#bit-doc) 可离线查询当前工程、应用锁里的可达依赖或单个标准库模块。命令按声明输出签名、注释和示例，支持格式 1 JSON。项目查询沿用原锁和 `--vendored` 校验。`--std` 仅展示[审定的标准库公开接口](design/sunbit-standard-packages.md#标准模块的公开接口与升级)，该筛选不改变编译器的访问检查。

[`path` 标准库](stdlib.md#path) 提供主机路径和显式 POSIX、Windows 两种语法。拼接返回独立数组，文件名和父目录借用输入。POSIX 上传给 `--project` 的本机目录保留反斜杠和非 UTF-8 字节。清单内部和单文件重跑选择器继续接受两种分隔符，工程锁与 `projtest` 报告使用 `/` 表示层级。现有工程不需要更新原锁。新版 `projtest` 需要配套的标准库和运行时。[边界与验收](design/sunbit-path.md)

[`records` 标准库](stdlib.md#records) 按 LF、CRLF 或 1 至 32 字节的字面分隔符切分分块输入。调用方的缓冲区长度限定记录净载荷。超长记录在边界处报告一次，下一次从剩余字节继续。读错误和取消由输入方处理。现有 `std`、`os` 和 `logq` 行为不变。[接口选择与验证](design/sunbit-records.md)

[`datetime` 标准库](stdlib.md#datetime) 用整秒和非负纳秒表示 Unix 时间戳。日历采用固定 UTC 偏移，解析 RFC 3339 的纳秒子集，格式化结果可以跨越 `await`。`datetime::now()` 读取宿主墙钟，协程期限仍要求 `task::Instant`，虚拟时钟不影响日志时间。旧版工程无需改锁。[时间范围与迁移](design/sunbit-datetime.md)

按 [§11.1](goose_spec.md) 解析标准库时，编译器仅使用一个目录。`--stdlib` 优先于非空的 `GOOSE_STDLIB`，自动查找选择首个含 `std.goose` 的目录。缺少模块时报错，避免在回退时混入其他版本。使用局部覆盖目录的工程应改用完整配套库。[查找顺序](command_line.md#12-environment-and-files)

### 新工程测试与发行摘要工具的最低已验收版本

| 功能 | 首次通过四平台解包验收的组合 |
| --- | --- |
| 可执行工程初始化、`bit test --locked --offline` 整套运行 | `snapshot-b1050d5` 的 `bit`，覆盖 JIT 和原生后端。[旧候选](https://github.com/gfushilu07-arch/bit/actions/runs/47327425917) |
| 全部下载件的 SHA-256 校验 | `snapshot-b1050d5` 随包的 `sumcheck` 源码、同版标准库与工具链。 |
| `bit test tests/NAME_test.goose` 单文件重跑 | `snapshot-da4dbf1` 的 `bit`，覆盖 JIT 和原生后端。[新候选](https://github.com/gfushilu07-arch/bit/actions/runs/48005915321) |
| `bit test --list --offline` 列举 | `snapshot-da4dbf1` 的 `bit`，按文件名排序。 |
| `sumcheck --only NAME SHA256SUMS` | 从 `snapshot-da4dbf1` 随包的 `examples/sumcheck` 用同版 `bit` 离线重建。已经编好的旧校验器，需要单独重建或替换。 |

工程模式的兼容基线为 `snapshot-ea3d704`。升级时保留工程清单和原锁，替换整套工具链。已有本地包可直接离线构建，新的 Git 或注册表缓存先用 `bit fetch --locked` 填充。用以下步骤可在同一份旧版 `logq` 工程上对照两版工具链的输出和锁文件。[原锁重建命令与预期输出](packages.md#compare-two-toolchains-with-the-original-lock)

## 上游基线以外的工作区语义

Sunbit C1 支持顶层手动协程。声明 `coro fn f(...) yields Y -> R`，调用时按源顺序求值实参并构造冷帧，首次 `coro::resume(frame)` 才执行函数体。一次恢复交付一个 `coro::Step<Y, R>`，其分支为 `Yield { value: Y }` 和 `Done { value: R }`。没有完成值的结果为 `coro::Iteration<Y>`，其中 `Done` 没有载荷。声明 `receives X` 的协程用 `coro::start(frame)` 启动，之后用 `coro::resume(frame, x)` 把值送回暂停处。非法启动、重入和完成后恢复在驱动调用行报错。

手动帧可保存固定大小的无借用值。只读切片的元素为扁平值且根可证明全是静态数据时，也可作为构造实参或存活于两个暂停点之间。调用方的局部数组切片和混合来源均会被拒绝。[静态字符串用例](../test/codegen/coroutine_static_text.goose) · [局部借用诊断](../test/errors_tc/coroutine_borrowed_input.goose)

驱动者可借用原帧，普通赋值不可复制它。新构造的帧可以替换冷态、暂停或完成的纯值帧，替换正在运行的帧会在赋值行报错。编译器为 C 宿主隐藏帧布局。普通函数体中的 `yield` 仍可用作标识符。工作区原型的表达式限制以及各后续阶段的语义与验收范围见[协程方案](design/sunbit-coroutines.md)。[交错恢复](../test/codegen/coroutine_resume.goose) · [冷全局初始化](../test/codegen/coroutine_cold_global.goose) · [重入诊断](../test/runtime/coroutine_reentrant.goose)

异步函数中的 `await` 可用于普通值表达式，包括调用实参、运算、字段和数组构造、下标、赋值、返回值及条件。调用和下标先结合，二元运算随后结合。要读取子任务返回的结构体字段，写 `(await fetch()).value`。多个等待按源顺序执行。`&&`、`||`、`if` 和 `match` 只求值所选路径。固定数组作为值实参时保存先前的内容，作为视图时仍观察同一块存储。复合赋值在右侧暂停前确定目标并读取旧值。跨暂停的中间值受与局部变量相同的帧存储约束。仍需兼容早期编译器时，可把等待拆成显式局部绑定，并保留原来的分支和求值顺序。[协程设计](design/sunbit-coroutines.md#表达式中的-await--2026-12-04) · [可运行的顺序和取消用例](../test/codegen/async_expression_order.goose)

`print`、`str` 和 `format` 逐个渲染实参。较早实参的自定义 `format` 必须在后续实参的等待之前执行。此时应显式分步。先将前缀渲染到能容纳其输出的定长存储，再等待并输出整行。向调用者已有缓冲区追加时，即使前缀是常量，也应在等待前单独追加，以便子任务能读取该前缀。等待被取消时，已发生的回调副作用与追加保留，后续实参和外层整行输出跳过。[可运行写法](../test/codegen/async_expression_format_order.goose) · [规则与取舍](design/sunbit-coroutines.md#自定义格式化与后续实参中的等待--2026-12-08)

当前源码的 `file::identity(path)` 返回普通文件身份、路径缺失、其他条目或检查失败。最后一级链接归入其他条目，父目录按系统路径解析。只比较两个普通文件身份，不能用一次检查保证随后打开的对象未变。新增接口须配套同版运行时，已有文件读取接口保持原行为。[文件身份](stdlib.md#file) · [回归](../test/stdlib/file_identity.goose)

工作区的同步文件接口可用 `import file;` 导入。`file::open_reader(path)` 返回 `file::OpenResult`，用 `match take result` 消费命名结果。成功分支绑定一个 `linear file::Reader`，失败分支绑定宿主错误码。把 Reader 传给消费形参或从函数返回时写 `take r`。调用 `file::read_into(r, bytes, max)` 可以短借用它。每条可达出口都须移交 Reader 或执行一次关闭，`defer file::close(take r);` 可以在当前作用域登记关闭。手动协程也可接收或取得 Reader。如果仍持有它，须在暂停前登记关闭。[文件接口](../stdlib/file.goose) · [带非局部返回和循环的可执行示例](../test/stdlib/file_reader.goose) · [资源检查与限制](design/sunbit-linear-resources-and-coroutines.md#r1-同步文件原型)

`snapshot-54c07c9` 提供 `file::read_into_checked(r, bytes, max)`，默认上限为 65536 字节，沿用 `read_into` 的短借用规则。结果类型为 `file::ReadResult`。只要成功追加了字节，即使读到文件末尾也返回 `Data`，其中 `len` 是本次追加量。正上限下没有读到数据且已到末尾才返回 `Eof`。零上限返回 `ZeroLimit`，负上限返回 `InvalidLimit`，两者都不读取文件。读取失败返回 `ReadError`，其中 `code` 保存宿主 C 运行库的错误码，无法取得时为 0。只有 `Data` 改变缓冲区。错误发生前文件位置可能已改变，重新读取完整文件应从头打开。原有 `read_into` 签名保留，零上限和 EOF 都返回 0，非法上限和读取失败都返回 -1。[示例与结果对照](stdlib.md#file) · [故障回归](../test/runtime_io.py)

在异步函数内，`await io::open_reader(path)` 返回与同步文件模块相同的拥有型打开结果，可直接匹配或绑定后用 `match take` 消费。调用方可直接 `await io::read_at(r, offset, max)`，按给定偏移读取已登记清理的 Reader。有效长度为 1 到 4096，默认 4096；返回 Data、Eof 或 ReadError。Data 中只有前 len 个字节是本次读取的内容。等待完成后，Reader 的顺序读取位置保持原值。取消须等宿主交还请求再执行资源清理。[定位读及其宿主契约](design/sunbit-coroutines.md#c4-已接通的文件定位读取)

`await io::create_new(path)` 排他创建目标。成功时从 `Created writer` 领取 `linear file::Writer`，失败时从 `CreateError code` 取得宿主错误码。已存在的目标保留原内容。Writer 在暂停前须登记关闭。可写 `defer file::close(take writer);`，也可用 `defer status = file::close(take writer);` 将关闭结果存入可赋值的变量。退出登记所在的块后，外层可读取该值，0 表示成功。两种写法都只消费句柄一次。直接等待 `io::write_at(writer, offset, bytes)` 会借用 Writer 并保存调用时的字节。偏移非负，载荷为 1 至 4096 字节，尾偏移须能用 i64 表示。一次 `Written` 返回正数，调用方按实际字节数推进。`WriteError` 区分已知零进度和进度未知。取消若与已提交的写竞争，调用方先收到写结果，再在下一个检查点响应取消。升级时须一起更新编译器、标准库和原生 I/O 驱动。[可运行的复制工具](../examples/filecopy/README.md) · [进度与清理回归](../test/filecopy_cli.py)

按产生错误的接口选择分类函数。同步打开、`read_into_checked` 读取错误和关闭用 `file::error_kind(code)`，异步打开、创建、定位读写用 `io::error_kind(code)`。两者都返回 `file::ErrorKind`，可以匹配 `NotFound`、`AlreadyExists`、`PermissionDenied`、`Other`。两个平台同类错误的原始数值可能不同，原始码仍可记录。零、无法识别的码和同步 `read_into` 的失败标记 -1 均可由对应接口归入 `Other`。写入失败时另行匹配 `error.progress` 以取得已知字节数或识别未知进度。[分类与平台映射](design/sunbit-linear-resources-and-coroutines.md#文件错误类别与写入进度--2026-12-04)

可用 `net::listen`、`accept` 和 `connect` 在所属执行器中领取 `linear net::Listener` 或 `linear net::Socket`。在等待前登记 `defer net::close(take peer);`，读、写与半关闭直接 await。写的成功结果带有实际字节数，已提交的写遇到取消时先交付进度，随后在下个检查点传播取消。[TCP 接口及验收](design/sunbit-coroutines.md#c4-的-tcp-接口)

套接字持有者可以直接等待 `net::read_exact<u8[4]>(peer)` 与 `net::write_all(peer, bytes)`。定长读保留有效前缀，区分空流与中途截断。完整写只在已知短写时发送剩余字节，进度未知时报告已确认前缀。默认容量为 4096 字节，显式指定固定数组类型可跨多个宿主请求。旧的单次读写仍可用。新接口和新版 `countctl` 需要同一候选中的编译器与标准库，工程锁格式保持不变。[标准库接口](stdlib.md#tcp-frame-transfers) · [设计与验证](design/sunbit-tcp-transfers.md)

系统服务可在真实执行器中用 `io::enable_stop()` 订阅运维停止通知，再 `await io::wait_stop()`。POSIX 支持 SIGINT/SIGTERM，Windows 支持控制台 Ctrl+C/Ctrl+Break。执行器退出时撤销订阅。四平台下载件从 `snapshot-cad2e06` 起通过此接口的停机与清理验收。[来源掩码、取消规则和宿主边界](design/sunbit-stop-notifications.md)。

真实执行器内可以用 `await io::wait_thread(id)` 等待工作线程退出。正常返回得到 `true`，受控中止得到 `false`。多个观察者可重复取结果，只有 `thread_wait(id, message)` 会取走一次中止消息。取消或超时只撤销本次等待，工作线程仍可完成并交付数据。无效编号、等待自身或虚拟时钟下等待以 `task::CLOSED` 失败，I/O 容量不足以 `task::CAPACITY` 失败。使用同一构建的编译器、标准库和异步后端。原有同步等待和工程锁不变。[接口说明](stdlib.md#io) · [设计与测量](design/sunbit-thread-wait.md)

常驻工作线程在结果入队后调用 `io::notify_progress()`。成功时本线程进度加一，主线程或已达有符号 64 位上限时返回 `false`。观察者从零开始，用 `await io::wait_progress(id, seen)` 取新进度。正数可涵盖多次通知，零表示线程已退出。两种情况都要先取进度再排空结果队列，按消息中的编号匹配请求。取消只撤销本次观察。负进度或超过在运行线程当前值的进度以 `task::CLOSED` 失败，其他准入规则与 `wait_thread` 相同。

当手动协程接收 Reader，或某个 `yield` 位于已登记的 `defer` 作用域内时，构造调用交付一个必须消费的帧。可用 `defer coro::close(take frame);` 登记关闭，再通过原变量调用 start 或 resume。`coro::close(take frame)` 在冷态逆序归还转入的 Reader，在暂停态逆序执行该路径仍有效的清理，在 Done 后只消费帧。沿分支或通过函数移交帧须维持唯一归属。越过协程边界的间接非局部返回在编译期报错。[可执行的文件用例](../test/codegen/coroutine_owned_reader.goose) · [双向恢复与条件清理](../test/codegen/coroutine_suspended_cleanup.goose) · [帧归属诊断](../test/errors_tc/coroutine_frame_ownership.goose)

组合值可以在协程体内同步组装、移交和解包。传给 `async fn` 或 `coro fn` 时，调用者先用 `let a, b = take pair;` 拆开，再分别传入句柄。首次运行前丢弃时，按形参逆序关闭转入的句柄。进入函数后，在 `await`、`yield` 或 `async scope` 末尾的隐式等待之前，须为仍持有的每个句柄登记关闭。离开作用域时按有效 `defer` 的逆序执行。[双 Reader 可运行示例](../test/codegen/async_bundle_handoff.goose) · [调用记录与边界](design/sunbit-host-bundles-and-package-scopes.md#双-reader-的冷态移交与隐式等待)

导入标准库 `task` 后，顶层 `async fn f(...) -> R` 的调用构造冷任务。可以将它交给 `task::run(f())`，也可以在另一个异步函数里写 `let n = await f();` 或 `return await f();`。具名任务通过 `take` 转移。等待子任务时，检查点返回根执行器；恢复后从同一子帧继续。`task::discard(take op)` 消费尚未进入的冷任务。`task::fail(code)` 退出异步调用链，各层依次清理，调用方收到 `Failed { code }`。普通返回交付 `Completed { value }`，无返回值时 value 为 `task::Unit.Value`。同一线程一次运行一个根。无环等待可以内嵌子帧。直接或相互递归的 await 在同一任务上使用独立帧，逐次入队恢复。[嵌套等待](../test/codegen/async_await.goose) · [持有 Reader 的失败路径](../test/codegen/async_reader_failure.goose)

`task::run(op, max_children, max_frames)` 和 `task::run_virtual` 的 `max_frames` 默认为 65,536，限制一个根执行器上同时存活的间接调用帧。递归 await 使用原任务身份；设置 `max_children = 0` 仍可递归。额度耗尽时先清理未启动的调用实参，再返回 `task::CAPACITY`。命名的冷操作保存已求值的实参，`task::discard(take op)` 可在启动前消费它。直接或相互递归中的类型推断若需要完成类型，可在函数签名写明 `-> R`。[深层等待、容量和取消](../test/codegen/async_recursive_await.goose) · [持有文件的递归调用](../test/codegen/async_recursive_reader.goose)

在异步函数内写 `async scope g { … }` 可以建立任务组。`let h = g.spawn(f());` 登记冷任务，`await task::join(take h)` 领取一次结果。正常走到组尾会等待未领取的子任务，提前 return、break 或 continue 会清理离开组的后代。`g.cancel()` 请求整组取消，`task::request_cancel(h)` 只向该子任务及其后代发请求。根收到取消时返回 `Cancelled { reason: 1 }`。可用 `task::run(f(), max_children)` 限制该树的子任务槽数。当前任务失败报告第一份错误码，多个失败的聚合按完整方案继续开发。[可运行的两个子任务](../test/codegen/async_sibling_join.goose) · [任务组契约](design/sunbit-coroutines.md#c3-任务组与取消)

长驻作用域可以用 `g.launch(op)` 启动没有返回值的异步任务。正常结束、失败和取消都在组内处理；子任务结束便归还槽位，不能单独 join。持有组的任务可以用 `await task::select(g.below(n))` 等待其尚未结束的直接子任务少于正整数 `n`。它与定时器等票据可以组合；已结束但尚未 join 的任务不计入活动数，仍按 `spawn` 的约定保留结果。票据不会预留名额。两项操作的最低已验收下载件为 [`snapshot-cad2e06`](design/sunbit-v1-review.md#snapshot-cad2e06-四平台验收)。外组拥有者、过期票据或非正上限均按无效票据处理。[有界服务设计](design/countd-bounded-concurrency.md)。

顶层异步流声明为 `async coro fn f(...) yields Y -> R`。调用只构造冷生产者。任务组的 `g.stream(f())` 登记该生产者，并与子任务共用 `max_children` 容量。导入 `stream` 后，创建流的任务可以直接 `await stream::next(s)`。每次请求交付一个 `Yield { value: Y }` 或唯一的 `Done { value: R }`。省略完成值时，Done 携带 `task::Unit.Value`。当前 Y 和 R 支持固定大小且不含借用或资源的值。两个请求之间生产者保持暂停，已交付 Done 后再请求会以 `task::CLOSED` 结束当前任务。[逐项读取、提前关闭与重复请求](../test/codegen/async_stream.goose)

`await stream::close(take s)` 等待本流清理完成并归还容量，父任务及同组兄弟可继续运行。组正常退出时也会关闭仍登记的流。生产者失败向所属组传播，父任务取消会关闭仍在等待的生产者。生产者可以持有已登记关闭的 Reader，并在两次 yield 之间等待其他任务。句柄须留在所属任务组。异步文件和网络操作仍按平台 I/O 阶段验收。[真实文件句柄观测](../test/codegen/async_stream_reader.goose) · [大数据项、取消和容量复用](../test/codegen/async_stream_storage.goose)

导入 `time` 后可用 `await time::sleep_ms(ms)` 让当前任务休眠。`async scope g until time::after_ms(ms) { … }` 为组设置一次求值的绝对期限。到期由执行器取消该作用域，根观察到 `Cancelled { reason: task::DEADLINE }`（2）；用户请求取消的原因为 `task::REQUESTED`（1）。`task::run_virtual(op)` 使用从零开始的单调时钟，在没有就绪任务时推进到下次事件。同一时刻的期限优先于休眠唤醒；其余同刻唤醒按登记顺序处理。`time::now_ns()` 可读取实际使用的时钟。[休眠顺序、同刻取消与真实时钟](../test/codegen/async_clock.goose) · [子树清理与复用](../test/codegen/async_deadline_cleanup.goose)

多路等待写作 `await task::select(a, b, …)`，参数也可以是单个票据或一个定长的票据数组。`time::ready_at(instant)` 观察单调时间，`task::finished(h)` 借用所属组的子任务句柄。返回值是从零开始的胜者序号。同一任务多次面对同时就绪的选项时，从上一次胜者的下一项开始选择。等待结束会注销其他选项，调用方仍可用原句柄 join。已领取结果的旧票据或另一执行器上的子任务票据触发 `task::CLOSED`。在执行器之外创建的定时器票据可用于真实时钟执行器；虚拟时间票据与创建它的根绑定。就绪票据必须由公开观察操作生成。编译器拒绝为它构造默认值，也拒绝将就绪票据或执行器等待事件写入或读出字节映像，包括嵌套在数组或结构中的情况。[就绪顺序与取消](../test/codegen/async_select.goose) · [票据生存期](../test/codegen/async_select_scope.goose) · [跨线程执行器隔离](../test/threads/async_observer_domain.goose)

`import channel` 提供同一根执行器内的有界通道。`let tx, rx = channel::bounded<T>(capacity);` 同时取得 `linear channel::Sender<T>` 与 `linear channel::Receiver<T>`，正容量按消息个数计算。`channel::clone(endpoint)` 新建独立端点，`channel::close(take endpoint)` 消费一端。`await channel::send(tx, v)` 返回 Sent 或携带未提交值的 Closed；`await channel::recv(rx)` 返回 Item 或 Closed。最后一个发送端关闭后仍可读完已提交的队列。发送方、接收方分别按 FIFO 等待，取消撤销未提交的操作。`channel::readable(rx)` 供 select 观察数据或发送侧结束。消息支持无 owner、无引用和索引依赖的非空定长值，以及 `linear file::Reader`。在 Reader 通道中，发送使用 `take reader`。关闭时从 `Closed returned` 取回未提交的 Reader，接收时从 `Item reader` 接手打开的文件。已命名的资源结果用 `match take result` 消费，跨下一次暂停前须匹配并处理它。手写穷举 `task::Wait` 的调试工具需覆盖新增的 Channel 事件，普通 await 由标准库负责分派。[运行用例](../test/codegen/async_channel.goose) · [端点所有权与诊断](../test/errors_tc/async_channel_ownership.goose)

若根任务已挂起、所有任务都在等待，且执行器没有可交付的事件或定时器，根结果为 `Failed { code: task::STALLED }`（−3）。任务组先清理子任务和已登记的资源。尚有期限时照常等待期限，返回相应的取消原因。[互等、清理顺序与期限用例](../test/codegen/async_channel_stalled.goose)

`let outcome, failures = task::run_report(op());` 返回 `Outcome<R>` 和 `task::Failure[>..]`。可选参数依次为子任务数量上限、是否使用虚拟时钟以及递归等待的帧数上限。每条记录含 `sequence`、`code` 及三个源码位置 `created`、`suspended`、`failed`，位置各含文件名和行号。根任务序号为 0，尚无等待的位置为空文件名和第 0 行。同一失败沿 await 链或父组传播只记一次，同轮已提交的独立失败按任务创建顺序排列。组清理结束后可在调用方遍历记录。[标准库](../stdlib/task.goose) · [完整示例](../test/codegen/async_failure_report.goose)

## 首个预览基线的已知失败与修复顺序

按初始提交 `f31704ff` 的夹具首行计数，共 **19** 个：11 个应拒绝却被接受，5 个合法程序在类型检查阶段遭拒，2 个合法程序在 C 生成阶段报错，1 个程序在特定优化级别产生错误输出。同一夹具可以在多个后端或优化级别各记录一次 XFAIL。表中条款是正确行为的依据，分级是 bit lang 对候选包的处置建议。[上游测试判定规则](testing.md#known-fixture-failures)

| 处置 | 上游夹具 | 条款 | 应有行为与上游基线偏差 |
| --- | --- | --- | --- |
| 已修复 · 引用 | [relative_callback_pass_outer_function](../test/errors_tc/relative_callback_pass_outer_function.goose) | §5.1、§7.5–7.6 | 回调转交外层函数时，该函数捕获的引用仍计入使用范围。开发版在清空操作处报错。 |
| 已修复 · 引用 | [relative_function_argument_after_clear](../test/errors_tc/relative_function_argument_after_clear.goose) | §5.1、§7.6 | 将函数作为实参时，检查器应保留对其捕获引用的使用信息。开发版按原始预期拒绝清空操作。 |
| 已修复 · 引用 | [relative_function_view_shadow_initializer](../test/errors_tc/relative_function_view_shadow_initializer.goose) | §5.1、§7.5–7.6 | 同名局部绑定的初始化表达式仍解析到外层函数。开发版按该绑定找到捕获的引用。 |
| 已修复 · 引用 | [relative_unshadowed_function_view](../test/errors_tc/relative_unshadowed_function_view.goose) | §5.1、§7.5–7.6 | 内层遮蔽结束后，开发版恢复外层函数及其捕获信息。 |
| 已修复 · 控制流 | [dispatch_partial_assignment](../test/errors_tc/dispatch_partial_assignment.goose) | §4.4、§8.2 | 开发版要求所有能返回的分派路径都完成赋值，遗漏时在读取处报错。 |
| 已修复 · 控制流 | [for_rebound_optional_sequence](../test/errors_tc/for_rebound_optional_sequence.goose) | §3.8、§6.5 | 重新绑定后仍会回到循环头的路径必须保证序列非空。开发版在循环头标出失去非空保证的变量。 |
| 已修复 · 类型 | [nonreturning_call_destination](../test/errors_tc/nonreturning_call_destination.goose) | §7.3 | 上游漏报声明结果与目的类型不匹配。Sunbit 0.1.0-dev.1 在调用处检查声明结果，包括直接转发的多返回值。 |
| 已修复 · 返回路径 | [pool_default_zero_count](../test/errors_tc/pool_default_zero_count.goose) | §5.4、§7.3 | 分配零个元素时默认值不求值，开发版报告函数缺少返回值。 |
| 已修复 · 返回路径 | [pool_default_runtime_count](../test/errors_tc/pool_default_runtime_count.goose) | §5.4、§7.3 | 数量由运行时决定时，开发版检查数量为零的返回路径。 |
| 已修复 · 返回路径 | [pool_default_mutable_count](../test/errors_tc/pool_default_mutable_count.goose) | §5.4、§7.3 | 经可写别名改变的数量可能为零，开发版要求覆盖相应返回路径。 |
| 已修复 · 返回路径 | [pool_default_realloc_count](../test/errors_tc/pool_default_realloc_count.goose) | §5.4、§7.3 | 重分配可能保留或缩短原切片，开发版要求覆盖未执行默认值的路径。 |
| 已修复 · 错误输出 | [fixed_assignment_defer](../test/codegen/fixed_assignment_defer.goose) | §4.4、§6.6 | 上游在 -O1 和 -O2 输出 42。Sunbit 0.1.0-dev 已修复，调用方写回结果前，延迟动作仍观察到旧值 7。 |
| 已修复 · 实参 | [conditional_argument_assignment](../test/codegen/conditional_argument_assignment.goose) | §2、§4.4 | 前一个实参已完成初始化时，后一个实参可以读取它或借用它。 |
| 已修复 · 控制流 | [dispatch_argument_assignment](../test/codegen/dispatch_argument_assignment.goose) | §4.4、§8.2 | 实参依次求值一次，各分支可分别初始化同一个外层 `let`。 |
| 已修复 · 实参 | [let_assigned_in_argument](../test/typing/let_assigned_in_argument.goose) | §2、§4.4 | 实参内可以完成一次延后初始化，调用返回后可读。 |
| 已修复 · 实参 | [relative_loop_sequence](../test/storage/relative_loop_sequence.goose) | §4.4、§6.5 | 生成循环序列的实参只求值一次，循环体可访问其元素。 |
| 已修复 · 合法程序遭拒 | [relative_shadowed_function_view](../test/storage/relative_shadowed_function_view.goose) | §5.1、§7.5 | 嵌套函数此处捕获同名内层整数，开发版允许在外层引用已用完时清空数组。 |
| 兼容 · 生成失败 | [named_result_field_link_conversion](../test/storage/named_result_field_link_conversion.goose) | §4.3 | 转换返回数组时应保留指向字段的相对链接。合法程序在生成 C 时报告内部错误。 |
| 兼容 · 生成失败 | [named_result_unlinked_conversion](../test/storage/named_result_unlinked_conversion.goose) | §4.3、§5.2 | 可选链接为空时也应能完成合法的返回值转换。生成 C 时报告内部错误。 |

固定上游基线最初有 **12 项阻断与 7 项兼容限制**，按夹具计数。保留基线中已弃用的 `reusable` 源码兼容范围时，池的四项也在阻断清单内。兼容限制如果命中首个交付工程的用法，则须在该工程验收前解决。各版修复后的计数见下文验证记录。

修复时沿用夹具原有的预期诊断或输出。修复后移除对应 XFAIL 标记，验证原始预期通过，并运行相邻的合法与非法用例。错误输出一项需同时比较 TinyCC 与原生路径和受影响的优化级别。

## 基线验证与复跑

**本机实测，2026-11-30。** macOS 27.0（26A428）arm64，Apple Clang 21.0.0，CMake 4.2.1，Ninja 1.12.1，Python 3.14.4。独立检出构建的编译器报告 `v2026.4-101-gf31704ff`，运行时标识为 `ce832afee04f`。baseline 用 5 个并发任务运行 474 秒，退出码 0，19 组共 5,995 项通过、24 次 XFAIL、0 项意外失败。各组通过和预期失败次数逐组与该提交的上游 macOS 日志一致。

| 含预期失败的测试组 | 通过 | XFAIL 执行次数 |
| --- | ---: | ---: |
| 生成 C，原生编译与运行 | 802 | 2 |
| TinyCC 进程内执行 | 984 | 2 |
| 应拒绝的类型检查用例 | 1,967 | 11 |
| 已知类型检查或代码生成失败的正例 | 0 | 9 |

macOS 跳过 Linux 主栈和大页检查、Windows 提交上限检查。TinyCC 分组按测试器既有规则跳过 40 个用例及 2 个示例。完整日志保存在本机工作区的 `build/baseline-f31704ff/macos-arm64/tests.log`，同目录有配置和编译日志。该目录由 Git 忽略。

从上述提交的独立检出目录执行以下命令。Debug 构建打开编译器断言，`GOOSE_BUILTIN_LIBS=all` 启用 audio、gfx、physics 和 ui。物理包解析到 `805ad8698593e2f7fb05d7b3f62d8cf75b6e435f`，gfx 的 `v2` 标签在本次构建解析到 `8ee6375b65d6c76e162c5d24ba915d3ecb759cf3`。

```sh
CC=/usr/bin/clang CXX=/usr/bin/clang++ cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=Debug -DGOOSE_BUILTIN_LIBS=all
cmake --build build --target goose --parallel 6
build/goose version
python3 -u test/run_tests.py --exe build/goose --profile baseline --cc native --require-clang -j 5 --gpu-jobs 1
```

上游在同一提交的 GitHub Actions 中通过了 macOS、Windows、Ubuntu baseline、Linux ASan/UBSan 和 Tree-sitter 检查。上游 macOS 日志结束于 `all tests passed`，四个分组累计记录 24 次 XFAIL。比较下游结果时同时核对测试退出码、XFAIL 所属夹具、后端与跳过项。[对应提交的上游 CI](https://github.com/aardappel/goose/actions/runs/46342263669) · [上游 macOS baseline](https://github.com/aardappel/goose/actions/runs/46342263669/job/141596528644)

## Sunbit 预览版验证记录

2026-11-30，macOS arm64。开发版本 `0.1.0-dev`，运行时 `ce832afee04f`。打开编译器断言并编入四个原生模块，完整 baseline 用时 458 秒，**5,997 项通过，20 次预期失败，0 项意外失败**。编译器由 Apple Clang 21.0.0 构建，本轮测试生成的 C 使用 Clang 22.1.4。逐组比较原基线，原生和 TinyCC 各增加一个通过的夹具，各减少两次按优化级别计数的 XFAIL。其余组的通过及预期失败数一致。完整日志保存在本地 `build/sunbit-preview/macos-arm64/baseline.log`。

`fixed_assignment_defer` 在 -O0、-O1、-O2 的 JIT 与原生执行均输出 7。该版本剩 18 个已知失败夹具，其中 11 个为建议发行阻断，7 个为兼容限制。

## 0.1.0-dev.1 的类型检查与标准库契约

一个可达调用即使已知会终止执行，初始化标注类型的变量时仍须满足声明的结果类型。直接转发多返回值时逐项检查。此前通过检查的 `Pair` 到 `i64` 的隐式赋值现在会在调用处报错，源码应修正接收类型或函数签名。合法的整数拓宽和所有分支都显式返回的控制表达式继续通过。该规则是 Sunbit 相对 Goose `052dc6ff` §7.3 的差异。调研时对照 Rust 1.90 取调用签名输出类型的实现，以及 Zig 0.15.2 的显式 `noreturn` 类型。本轮复用既有可达性分析和类型转换规则。[单结果负例](../test/errors_tc/nonreturning_call_destination.goose) · [多结果负例](../test/errors_tc/nonreturning_forwarded_results.goose) · [合法控制流与拓宽](../test/typing/diverging_values.goose) · [rustc 调用检查](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_hir_typeck/src/callee.rs) · [Zig noreturn](https://ziglang.org/documentation/0.15.2/#noreturn)

标准库 `os` 新增 `read_line_status(out)`，读到一行返回 1，正常读完返回 0，读取失败返回 -1。失败时保留调用前缓冲区的内容。`flush_stdout_checked()` 让程序在退出前检查写出和刷新结果。沿用现有 C 运行时和行缓冲，无新增依赖。已有 `read_line`、`flush_stdout` 调用可继续使用。采用新接口的项目需使用此版本或更新的工具链重新构建。设计参考 Go 1.25 的 Scanner 将读取错误与 EOF 区分的做法，以及 Loris Cro 对 Zig 缓冲与刷新的讨论。[Sunbit 标准库](stdlib.md) · [Go Scanner](https://github.com/golang/go/blob/go1.25.0/src/bufio/scan.go) · [Zig I/O 设计说明](https://kristoff.it/blog/zig-new-async-io/)

macOS arm64 全量 baseline 使用带断言、内置四个原生模块的编译器。19 组共 **5,999 项通过，19 次预期失败，0 项意外失败**。对比 0.1.0-dev，类型错误组新增两项通过，减少一次 XFAIL，其余组计数相同。当前有 **17 个已知失败夹具**，其中 10 个阻断发行，7 个为兼容限制。运行时标识为 `0125ff7f34fd`。完整日志在本地 `build/sunbit-preview/0.1.0-dev.1/macos-arm64/baseline.log`。

## 静态函数值的引用捕获 · dev.1 之后

本次开发沿用 §5.1、§7.5–7.6。嵌套函数作为实参传递时，类型检查器把函数体内对外层变量的读取计入引用的使用范围。它在尚未检查的表达式中按词法声明识别同名变量，也会检查仍可能被调用的重载。现有源码若在回调仍要读取某个引用时清空其所属数组，`bit check` 会在清空处报错。可把清空移到最后一次读取之后，或在清空前取得所需值的独立副本。原先因内层同名整数而被误拒的合法程序可直接重新检查。

有一项新增的兼容限制。尾随块使用隐式参数 `it`，外层也有一个叫 `it` 的函数，且块内接收 `it` 的调用同时支持普通值与静态函数时，前瞻检查会把外层函数列入候选。即使回调实际只接收整数，也可能在此前的清空操作处报错。把块写为 `{ n => expect(n); }` 即可消除歧义。这个合法用例以独立 XFAIL 跟踪，显式参数的写法也有通过用例。[隐式参数限制](../test/storage/relative_implicit_overloaded_argument.goose) · [同名绑定与显式参数](../test/storage/relative_shadowed_function_view.goose)

对照 Rust 1.90 的 `compiler/rustc_passes/src/upvars.rs`，自由变量由已经解析的局部声明标识追踪。Swift 6.2 的 `lib/Sema/TypeCheckCaptures.cpp` 会传播嵌套闭包的捕获信息。Sunbit 的收缩检查需提前查看尚未特化的后续语句，因此在现有词法遍历中保存源声明，在类型检查阶段沿静态函数值查询函数体。整个改动使用现有 C++ 前端。OOPSLA 2024 的 Capture Separation Calculus 把捕获信息纳入类型和并行分离检查，本次修复仅涉及现有单线程收缩规则的判定。[rustc 实现](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_passes/src/upvars.rs) · [Swift 实现](https://github.com/swiftlang/swift/blob/swift-6.2-RELEASE/lib/Sema/TypeCheckCaptures.cpp) · [作者论文](https://doi.org/10.1145/3649853)

macOS arm64 带断言、内置四个原生模块的完整 baseline 用时 381 秒。19 组共 **6,007 项通过，15 次预期失败，0 项意外失败**。按独立夹具计，仍有 **6 个发行阻断和 7 个兼容限制**。其中两个代码生成夹具各在两个优化级别计入 XFAIL。CLI 与 LSP 验收、`logq` 的 74 项应用检查和 VS Code 扩展的 42 项测试均通过。本机日志在 `build/capture-audit/regression.log`。

## 枚举分派与确定赋值 · dev.1 之后

沿用 §2、§4.4、§7.5 和 §8.2。调用先从左到右求值实参，然后按枚举标签选择一个分支。分支可以给捕获的外层 `let` 赋初值。分派后要读取该变量，每一条能返回的路径都必须已赋值。只要一条能返回的路径可能已赋值，分派后再给同一个 `let` 赋值就会报错。以 `abort` 终止的分支不参与合并。以前依赖漏报的程序可以补全遗漏分支，或把共同的初始化移到分派之前。原先被误拒的合法程序可以直接重新检查。[漏赋值](../test/errors_tc/dispatch_partial_assignment.goose) · [可能重复赋值](../test/errors_tc/dispatch_maybe_assigned_let.goose) · [可返回与终止的分支、实参顺序](../test/codegen/dispatch_argument_assignment.goose)

类型检查器沿用现有的 `FlowState`。重载选择完成后，从调用开始处的状态按源码顺序检查实参。每个枚举分支都从最后一个实参之后的同一状态开始检查，出口按已有的 `match` 规则合并。这也修复了普通调用、成员调用、回调以及循环序列表达式中的延后初始化。Rust 1.90 在 MIR 数据流中分别跟踪可能已初始化、可能未初始化的位置，Swift 6.2 在 SIL 中合并来自不同路径的初始化状态。Sunbit 已在前端保存确定赋值与可能赋值，因而可以在这一层修复，无新增依赖。2026 年的 WG21 文稿 P4222R0 也讨论了读取前的静态初始化检查，该文稿是提案。[rustc 初始化分析](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_mir_dataflow/src/impls/initialized.rs) · [Swift 确定初始化](https://github.com/swiftlang/swift/blob/swift-6.2-RELEASE/lib/SILOptimizer/Mandatory/DefiniteInitialization.cpp) · [P4222R0](https://www.open-std.org/jtc1/sc22/wg21/docs/papers/2026/p4222r0.pdf)

先检查实参也改变了一个同时违反两条规则的程序的首条诊断。入口调用直接把可变大小元素的数组字面量交给切片形参，现在首先命中 §4.2。原程序保留。新增的用例只触发 §7.8，字面量在合法的按值形参位置构造，其临时存储跨越同一语句中的递归调用。[原程序与切片诊断](../test/errors_tc/cycle_temporary_literal_argument.goose) · [递归临时存储诊断](../test/errors_tc/cycle_constructed_literal_argument.goose)

macOS arm64 的四模块 Debug baseline 共 19 组，**6,026 项通过，10 次预期失败，0 项意外失败**，6 路并发用时 255 秒。五个已修复的夹具移除 XFAIL 后，剩余 8 个不同的已知失败程序，其中 5 个阻断发行，3 个为兼容限制。另测三分支在赋值、跳过和终止三种行为下的 54 种读取或写入组合，检查结果均符合上述规则。五个相关正例分别在 TinyCC 和原生的 -O0、-O1、-O2 运行通过。`bit` 的 CLI 与 LSP 验收、`logq` 的 74 项检查和 VS Code 扩展的 42 项测试通过。全量日志保存在本地 `build/capture-audit/dispatch/regression.log`。本轮完整回归平台为 macOS arm64。

## 可空序列的循环读取 · dev.1 之后

`for n in seq` 遍历数组或切片时，每次迭代都可以读取 `seq` 的当前绑定。依据 §3.8、§6.5，若 `seq` 是可空引用，第一次读取和每一条能回到循环头的路径都需要保证它非空。字段和元素同样适用，例如 `for n in current.rows[0]` 会重新读取 `current`。编译器在循环头的变量上报告诊断。循环体直接重新绑定变量，或调用函数改变它的绑定，均受此规则约束。[原始漏报](../test/errors_tc/for_rebound_optional_sequence.goose) · [经分派调用重新绑定并继续](../test/errors_tc/for_rebound_optional_sequence_path.goose)

以前依赖漏报的程序，可以在重新绑定之后写 `if !seq { break; }`，也可以在原有非空分支里用 `let source .= seq;` 保存开始遍历时的引用，再遍历 `source`。前者会跟随下一次非空绑定，后者保留原数组。清空后立即 `break` 或 `return` 可以通过检查。循环次数、用于寻址的下标表达式，以及构造切片的表达式在进入循环时只求值一次。[返回、重新判空与单次求值用例](../test/codegen/for_optional_sequence_flow.goose)

调研对照 Kotlin 2.2.0 的 FIR 数据流分析和 Dart 3.9.0 的共享前端。Kotlin 在可重复执行的条件入口结合循环内赋值信息更新流状态，Dart 在进入 `forEach` 循环体时结合已写入和被捕获的变量保守地合并类型信息。Sunbit 的 §6.5 要求原地遍历，现有循环分析已经区分循环出口和回到循环头的路径。本次让类型检查器与 C 后端共用存储路径的判定，在每个可达循环头验证根变量的非空状态。继续使用已有前端和运行时。[Kotlin FIR 实现](https://github.com/JetBrains/kotlin/blob/v2.2.0/compiler/fir/resolve/src/org/jetbrains/kotlin/fir/resolve/dfa/FirDataFlowAnalyzer.kt) · [Kotlin 循环规则](https://kotlinlang.org/spec/type-inference.html#loop-handling) · [Dart 流分析](https://github.com/dart-lang/sdk/blob/3.9.0/pkg/_fe_analyzer_shared/lib/src/flow_analysis/flow_analysis.dart) · [Dart 类型提升失败示例](https://dart.dev/tools/non-promotion-reasons)

2025 年的 If-T 用小程序比较不同类型检查器在控制流路径上能保留的类型信息。本次也以成对用例核对分派与循环的交界。同一个分支将序列置空后若返回到循环体，检查器必须拒绝下一轮读取，若调用 `abort` 终止该分支，其余保持非空的分支仍可继续。[If-T 论文](https://programming-journal.org/2025/10/17/)

2026-12-01 的 macOS arm64 完整回归使用启用断言和四个原生模块的编译器，生成的 C 使用 Clang 22.1.4。19 组共 **6,032 项通过，9 次预期失败，0 项意外失败**，6 路并发用时 351 秒。剩余 7 个不同的已知失败程序，其中 4 个阻断发行，3 个为兼容限制。六个相关正例在 -O0、-O1、-O2 下分别比较旧版与本版生成的 C，结果逐字节一致，JIT 与原生程序的输出和退出码也符合预期。另用 ASan 与 UBSan 检查两个循环正例。CLI 与 LSP、`logq` 74 项、VS Code 扩展 42 项均通过。本机完整日志位于 `build/optional-loop-audit/regression.log`。

复核发现下标表达式可以在返回下标之前重新绑定序列来源。首次索引已经按求值顺序取得基址，若循环体随即返回，第一个元素仍可读取。编译器现按所有能回到循环头的路径验证后续读取。新增的正例在下标函数清空引用后仍取得 7，原有两个负例继续在循环头报错。[下标副作用与提前退出](../test/codegen/for_optional_sequence_flow.goose)

## 切片池默认值与函数返回路径

`reusable[]` 池在每个新增元素上求值一次字段默认值。分配零个元素、保留原长或缩短切片，都可以继续执行调用后的语句。类型检查器先检查显式实参，再根据新增元素数量判断默认值是否执行。若默认值会 `return ... from make`，只有能证明至少新增一个元素时，这次调用才保证从 `make` 返回。实参数量表达式自身的副作用在两条路径上都生效。[池的继承契约 §5.4](goose_spec.md#54-reusable-arrays-safe-allocation-escape-hatch) · [正例](../test/codegen/pool_default_flow.goose)

对依赖旧行为的程序，在池调用后为零增长路径补上返回值。对于确实固定的数量，可以使用整数常量和只读 `const` 运算。运行时传入的数量、可经引用修改的数量，以及无法静态确定原长的切片，都可能需要后备返回。元素类型在任何长度下都必须有默认值。[零长度返回路径](../test/errors_tc/pool_default_zero_count.goose) · [可写别名](../test/errors_tc/pool_default_mutable_count.goose) · [重分配](../test/errors_tc/pool_default_realloc_count.goose)

调研对照了 Rust 1.90.0 标准库的 `Vec::resize_with` 和 LLVM libc++ 20.1.8 的 `vector::resize`。两者都只为超过旧长度的部分构造元素。Sunbit 已在 C 后端实现这条规则，本次沿用类型检查器的分支合并，并以带副作用的默认值核对执行次数。Chartreux 的 VSTTE 2026 预印本讨论了控制流分析如何影响程序能否通过类型检查，可对照其区分可达路径的做法。[Rust 源码](https://github.com/rust-lang/rust/blob/1.90.0/library/alloc/src/vec/mod.rs#L2965) · [libc++ 源码](https://github.com/llvm/llvm-project/blob/llvmorg-20.1.8/libcxx/include/__vector/vector.h#L1352) · [Chartreux 预印本](https://fmcad.org/FMCAD26/vstte/preprints/paper-27.pdf)

2026-12-01，macOS arm64 四模块 Debug 全量基线 19 组，**6,041 项通过，5 次预期失败，0 项意外失败**，用时 323 秒。按程序计，剩余 3 个兼容性夹具，已登记的发行阻断项剩 0 个。另测 48 组长度表达式与原切片长度的组合。池默认值正例通过 Debug 和 Release 编译器在 -O0、-O1、-O2 的 JIT 和原生执行，生成的 C 通过本机 ASan 和 UBSan。动态默认值可能清空可选引用时，编译器在后续读取处报错。CLI 与 LSP、`logq` 的 74 项检查和 VS Code 的 42 项测试均通过。本机全量日志位于 `build/pool-flow-audit/regression-final.log`。[动态默认值与可选引用](../test/errors_tc/pool_default_optional_rebind.goose)

复核发现两种可以确定返回路径的情况。两个端点都从尾部计数时，它们使用同一个数组长度，`pool[^1..]` 因而恰有一个元素。将它扩到两个元素必定执行一次默认值。已知负长度则在分配前以长度错误终止，返回值检查现在认可这条终止路径。混用首尾端点且无法证明新增元素时，仍须覆盖正常返回。区间计算对照了 .NET 10 的端点转偏移实现，并沿用 §3.10、§5.4 的边界检查。40 组长度和区间通过静态检查比对，两种后端在三个优化级别分别验证了正常执行与预期终止。[尾部切片用例](../test/codegen/pool_default_flow.goose) · [负长度用例](../test/runtime/pool_default_negative_count.goose) · [.NET 10 Range](https://github.com/dotnet/runtime/blob/v10.0.0/src/libraries/System.Private.CoreLib/src/System/Range.cs#L103-L113)

## 具名函数跨层返回借用 · SUNB-57

Sunbit 0.1 开发版放宽了 [Goose 052dc6ff §7.9 与附录 0d](https://github.com/aardappel/goose/blob/052dc6ff8d749decc0346ee1bb73dc2772385115/docs/goose_spec.md) 记录的实现限制。具名函数的 `return E from f` 可以返回调用方持有的切片、引用或含有这类借用的值。写法与函数值中的跨层返回一致，无需添加生命周期标注。

```goose
fn first(s: const u8[:]) -> const u8[:] {
    fn found() { return s[0..1] from first; }
    if s.len > 0 { found(); }
    return s;
}
fn main() { var a: u8[2] = [65, 66]; print(first(a)); }
```

这里输出 `A`。类型检查器沿退出的调用逐层把形参对应到实参，再检查目标函数自身的存储。所有分支的借用来源都必须活过目标调用。借用中间函数或目标函数的局部数组会报错，放进结构体或经 `exception::throw` 传递也一样。错误指向返回处，并在来源可定位时附上声明和作用域终点。可以让调用方提供缓冲区，或返回独立拥有的数据。

递归调用继续传递同一存储的子切片时可以返回借用。这也适用于两个函数互相递归，前提是每一层都能精确追溯到同一份存储。若[中途换成局部数组](../test/errors_tc/from_mutual_replaced.goose)，检查器无法证明该来源对每次调用都成立时会保守拒绝，并指出相关调用。即便入口传入字符串字面量，也不能据此认定每次递归都收到静态数据。直接返回字面量本身仍然有效。§7.8 的递归存储规则、`defer` 执行次序与 `linear` 消费要求保持不变。

设计对照了 [rustc 1.90.0 的区域推断](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_borrowck/src/region_infer/mod.rs)、[Rust 团队的 NLL 回顾](https://blog.rust-lang.org/2022/08/05/nll-by-default/) 和 [Wu 等人关于借用检查的预印本](https://arxiv.org/abs/2611.06319)。Sunbit 已有实参来源、分支合流和递归复查机制，本次复用这些信息，避免引入另一套约束求解器。用 `bit run` 和 `bit build` 分别以 `-O0`、`-O2` 运行[对照程序](../test/lifetimes/named_return_roots.goose)，核对[预期输出](../test/expected/named_return_roots.out)。[局部借用](../test/errors_tc/from_holder_escape.goose)、[递归换源](../test/errors_tc/from_recursive_static.goose)应在类型检查时失败。[CLI 与 LSP 位置校验](../test/sunbit_cli.py)同时检查修正后的诊断刷新。

### 错误传播的用法建议 · SUNB-61

连续操作都返回同一状态类型时，可以在最内层回调中用具名函数接收 `return result from steps`。让管理资源的外层函数收到完整的状态值，以便合并清理错误。异步写入先检查结果枚举并记录进度，再决定是否返回。两种用法沿用 §6.6 和 §7.9，`steps` 与 `require_ok` 是 SQLite 示例包中的普通函数。[可运行的写法与测量](design/sunbit-error-propagation.md)

### SQLite 示例包的借用范围 · SUNB-62

`with_database` 和 `with_statement` 的回调接收借用，复制这些值仍受原所有者的作用域约束。需要保留列数据时，调用 `column_blob` 复制到自己的缓冲区。当前行和列号在运行时检查。主动取得 C 地址的调用方仍负责保证原生对象有效。[迁移、原生边界与验收](design/sunbit-sqlite-scopes.md)

源码版 SQLite 包增加 `with_memory`，每次调用创建独立的内存数据库，连接的借用和清理规则与文件模式相同。`with_database` 仍把 `:memory:` 和 `file:` 开头的路径按文件名处理。原有路径依赖无需换锁。新工程可以[固定独立库的 Git 提交](packages.md#try-the-sqlite-git-package)。

## M2 · 借用视图的存储诊断

2026-12-01。首项 M2 变更选取 §9.2 的直接存储错误。`logq` 在 `query_line` 内读取当行的 JSON 字段，返回匹配数。若要在外层容器中保存字段视图，被借用的字节必须至少活到该容器离开作用域。对应的最小反例把内层数组 `l` 的切片写入外层 `parts[0]`。在候选版 `c234588a` 上，开发者从赋值处得知 `l` 的寿命太短，还要自行找到目的地和内层块的边界。这个例子可以直接验收诊断。对另一个候选题“每块重新打开文件”，现有测量记录了整次查询的时间和峰值内存，尚需单独测出打开文件的开销。[应用](../examples/logq/query.goose) · [最小反例](../test/errors_tc/slice_element_inner_local.goose) · [M1 测量记录](superpowers/plans/2026-11-30-sunbit-preview.md)

在仓库根目录运行 `bit check test/errors_tc/slice_element_inner_local.goose`。主错误指向第 8 行的赋值右侧。附注分别定位第 7 行的 `l` 声明、第 5 行的 `parts` 声明和第 9 行结束 `l` 作用域的右花括号。这里可以把缓冲区声明移到与 `parts` 相同的作用域，或在内层块中用完切片。`bit check --diagnostics json` 的 `related` 提供文件、行和字节列，编辑器通过 LSP 的 `relatedInformation` 得到对应位置。调用链继续随主错误报告。已有程序沿用 §9.2 的接受条件和退出码，按 JSON 数组下标读取调用链的工具应同时处理这些新附注。[存储规则](goose_spec.md#92-roots-and-the-depth-check) · [CLI 与 LSP 回归](../test/sunbit_cli.py)

类型检查器只为能确定唯一声明的一方标注位置。借用临时值时可以标出目的地。通过引用可能写入多个容器时，可以标出已知的借用来源。作用域终点取自声明所在块实际解析到的右花括号。调研时对照了 rustc 1.90.0 如何从 MIR 取出借用、声明和销毁位置，以及 Clang 20.1.8 如何在 AST 上追溯生命周期并附加来源说明。Rust 团队 2026 年的 Polonius Alpha 记录了借用分析精度的演进。PLDI 2025 的 Argus 研究则在 Rust trait 错误上验证了按需呈现诊断证据的方法。Sunbit 已有根、作用域与结构化诊断，本项直接使用这些信息，无新增依赖。[rustc](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_borrowck/src/diagnostics/conflict_errors.rs#L2687-L2713) · [Clang](https://github.com/llvm/llvm-project/blob/llvmorg-20.1.8/clang/lib/Sema/CheckExprLifetime.cpp) · [Polonius Alpha](https://blog.rust-lang.org/2026/08/04/enabling-polonius-alpha-on-nightly/) · [Argus 论文](https://cel.cs.brown.edu/paper/an-interactive-debugger-for-rust-trait-errors/)

2026-12-01 在 macOS arm64 上，用启用断言和四个原生模块的编译器完成 19 组 baseline，6,047 项通过，5 次已登记的 XFAIL，0 项意外失败。原反例经 `check`、`run` 和 `build` 均在类型检查阶段拒绝。把缓冲区移到外层后，TinyCC 和原生程序在 -O0、-O2 下都输出 `row` 并正常退出。另核验 CLI 字节列、LSP UTF-16 列、跨文件声明、同名变量遮蔽、临时值与有多个可能目标的引用。

复核 `d9a19166` 时发现，多行声明 `var a, b` 的附注总是跳到 `var`，按值传入的固定数组也缺少来源附注。现在按解析器保留的标识符定位每个名字。借用按值形参自己的存储时，标出形参名和所属函数的右花括号。通过引用形参间接访问的调用方存储仍按 §9.2 的根信息判断。回归覆盖跨行第二个名字、含非 ASCII 注释的 CLI/LSP 列号，以及写入另一文件中全局变量的按值形参。[CLI 与编辑器定位](../test/sunbit_cli.py) · [跨文件与形参用例](../test/diagnostics_json.py)

## M4 · 有长度上限的标准输入行

2026-12-02，`os` 增加 `read_line_status(out, max)` 重载，按字节限制一行可追加的内容。读入返回 1，干净 EOF 返回 0，读取错误返回 -1。超长行消费到 LF 或 EOF，返回 -2，调用方可继续读取下一行。后三种结果保留原缓冲区。长度按去掉 LF 或 CRLF 后的内容计算，零或负上限可读空行。已有的单参数调用保持原语义。新重载依赖同版标准库和运行时，升级时应一起替换工具链目录。上一候选版 `10d8e41f` 的应用可直接用新版工具链重建，使用两参数调用的新源码需要升级工具链。[标准库契约](stdlib.md) · [原生和 JIT 边界用例](../test/runtime_io.py)

## 命名返回数组和尾随块的隐式参数 · 2026-12-02

按 §4.3 和 §7.3，函数按名返回可变长度数组时，接收方可以将其元素作为可增长数组的初值。元素之间、元素与其字段之间的相对引用随整个元素区移动，空引用保持为空。如果实际存入的引用指向将被移除的数组长度头，转换会在移动前终止，并报告 `array conversion would invalidate a relative reference`。需要保留这个目标时，可以让接收方沿用生产函数的数组表示。[字段和跨元素引用](../test/storage/named_result_field_link_conversion.goose) · [空引用](../test/storage/named_result_unlinked_conversion.goose) · [长度头边界](../test/runtime/named_result_prefix_link.goose)

按 §5.1 和 §7.6，尾随块以一个参数调用时，该参数绑定为 `it`。如果接收块的函数只有一个泛型参数，且它只用一个实参直接调用该回调，块内将 `it` 传给重载函数不再延长外层同名函数捕获的借用。前瞻检查涵盖可选的重载。零参数调用仍可能使用外层函数。回调被转交给其他函数等无法从当前函数源码判定实参数量的情况仍保守检查，可给块参数显式命名。[隐式参数](../test/storage/relative_implicit_overloaded_argument.goose) · [混合参数个数](../test/errors_tc/relative_callback_mixed_arity.goose)

实现复用现有的命名结果存储、相对偏移和源码绑定，无新增依赖。Zig 0.14.1 的结果位置规则说明了如何把接收位置传给子表达式，Rust 1.90 的 MIR 目的地传播则限制在类型一致的存储之间。Sunbit 有带前缀的数组布局，因此要额外验证被移动的范围。Kotlin 规范将单参数 lambda 的隐式参数视为具名参数，Sunbit 在收缩检查时还需要区分同一回调的零参数调用。验证分别覆盖原生和 TinyCC 的优化级别、相同布局下的长度头引用、去除长度头时的运行时诊断，以及确实捕获外层借用时的类型诊断。[Zig 结果位置](https://ziglang.org/documentation/0.14.1/#Result-Locations) · [rustc 目的地传播](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_mir_transform/src/dest_prop.rs) · [Kotlin lambda 参数推断](https://kotlinlang.org/spec/type-inference.html#statements-with-lambda-literals)

中文版 Visual Studio 的 `cl.exe` 在版本号后显示“版”。`bit toolchain --json` 现在读取其中的点分数字，构建缓存目录也使用该数字。旧驱动会把本机代码页中的“版”写进工具链标识，在该 Windows 环境中原生构建退出，退出码为 3。已有项目升级工具链后可直接重新执行原构建命令。测试用 GBK 横幅从实际 CLI 检查 JSON 和缓存标识。版本字段依据微软记录的主版本、次版本和构建号。[MSVC 编译器版本](https://learn.microsoft.com/en-us/cpp/overview/compiler-versions?view=msvc-170)

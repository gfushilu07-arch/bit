# 宿主句柄组合、测试依赖与跨组织发包

2026-12-08 在 Goose 基线 `052dc6ff` 和 Sunbit `e6a3604f` 上评审。以下规则用于本次源码工具链。已归档的 `snapshot-80ce965` 对应升级前的行为。

## 宿主句柄如何整体移交

文件复制在创建目标失败时只有 Reader 需要关闭。网络服务也可以让一个同步函数同时接手已打开的文件和监听器。Goose 的池通过可置空字段支持逐个取走资源，Sunbit 的文件和网络句柄没有可安全构造的空值。Rust 对部分初始化的变量只析构已经初始化的字段，部分移动后也限制整值操作。这里选择先分别取得句柄，再用一次完整构造完成移交，借此沿用 Sunbit 对局部所有者和 `defer` 的检查。[Goose 连接池，052dc6ff](https://github.com/aardappel/goose/blob/052dc6ff8d749decc0346ee1bb73dc2772385115/samples/33_linear_handles.goose) · [Rust 析构规则](https://doc.rust-lang.org/reference/destructors.html) · [Rust 部分移动](https://doc.rust-lang.org/rust-by-example/scope/move/partial_move.html)

```goose
struct Inputs { left: linear file::Reader, right: linear file::Reader }

fn finish(inputs: Inputs) {
    let left, right = take inputs;
    defer file::close(take left);
    defer file::close(take right);
}
```

- 普通非泛型结构体至少有两个字段，其中至少一个是标准库的文件、TCP 或通道句柄。其余字段可为普通定宽整数、浮点数或布尔值。填充、字段默认值、嵌套资源、用户自定义析构和容器另有生命周期问题。本次保留这些形式的原有规则。
- 资源字段写 `linear`。具体结构体的字段已经决定其所有权，函数签名可以直接写 `Inputs`。组装时显式写 `take` 转移每个已经取得的句柄。标量实参使用字面量或已求值的变量，包括负数字面量及赋给浮点字段时的隐式整数转换。调用函数计算元数据要放在组装之前。
- `finish(take inputs)` 整体移交。接收方用一次多名称声明按字段声明顺序全部取出，原绑定随即失效。局部变量仍可按正常规则短借用、关闭和登记 `defer`。单独移动或覆盖一个字段、重复消费、丢弃剩余字段、把组合值存入冷协程均报错。需要暂停的程序先拆开值，再按现有帧协议给独立句柄登记关闭。
- 实现复用名义资源检查、分支合并、作用域退出和既有的 C 字段布局。字段读取只在完整解包的代码生成步骤发生。用户无法经字段访问复制句柄，也无需维护每个字段的运行时所有权标志。[阶段入口](../../src/ownership.h) · [误用诊断](../../test/errors_tc/host_handle_bundle_misuse.goose)

双 Reader 用例先让第二次打开失败，再分别执行提前返回和读完后返回。真实文件调用记录分别是 `+a -a`、`+a +b -b -a`、`+a +b -b -a`。另一个程序在回环地址开监听器，把监听器、文件和状态一起交给同步函数，读取一个字节、检查实际监听端口，再关闭两个句柄。[文件程序](../../test/stdlib/host_handle_bundle.goose) · [逐句柄关闭验证](../../test/filecopy_cli.py) · [文件与 TCP 程序](../../test/async_io/file_listener_bundle.goose)

### 在异步函数里取得和解包句柄

[SUNB-10](https://multica.ai/sunbit/issues/01a25588-d26d-7ec9-b686-f3fc397b081f) 沿用同一条所有权规则。异步函数可以在一次运行中组装、转交和解包句柄。在可能暂停的 `await` 或 `yield` 处，每个仍持有的句柄都需要有自己的关闭登记。编译器内部将一段代码拆为多个状态时，临时槽可以保留已经移交的组合值的字节。取消时只运行仍有效的清理登记。未解包的组合值仍不能作为冷协程参数传入。

测试设计参考了 [rustc 1.90.0 按暂停状态生成清理路径的实现](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_mir_transform/src/coroutine.rs)、[CPython 3.14.0 异步退出栈的清理顺序用例](https://github.com/python/cpython/blob/v3.14.0/Lib/test/test_contextlib_async.py)及 [AnyIO 4.10.0 的任务组取消用例](https://github.com/agronholm/anyio/blob/4.10.0/tests/test_taskgroups.py)。Sunbit 用已有的虚拟时钟把取消固定在任务挂起期间，避免用宿主线程的调度快慢判定结果。

[同步与异步文件程序](../../test/codegen/async_bundle_cleanup.goose)先开左文件，再开右文件。右边先登记关闭，左边后登记，故两者都取得时左边先关闭。实际的打开和关闭顺序由 [C 标准库调用记录](../../test/runtime_io.py)独立核对。

| 路径 | 可观察结果 | 关闭顺序 |
| --- | --- | --- |
| 第二次打开失败 | 同步返回 `-2`，异步完成值也是 `-2` | 只关闭左文件 |
| 提前返回 | 两个版本都返回 `7`，异步版本先从等待中恢复 | 左、右 |
| 正常完成 | 两个版本都读到 `AB` 并返回 `4` | 左、右 |
| 暂停时取消 | 等待 20 ms，虚拟时钟在 5 ms 截止。得到 `Cancelled { 2 }`，不执行恢复后的读取 | 左、右 |

[手动协程对照](../../test/codegen/coroutine_owned_reader.goose)复用同一对句柄。冷帧未启动就关闭时，按参数逆序关闭。恢复到首个 `yield` 后再关闭时，按解包后登记的 `defer` 逆序关闭。

[相邻的拒绝用例](../../test/errors_tc/async_bundle_obligations.goose)检查仍持有整个组合值，以及解包后漏登记一个句柄时的诊断。主诊断标在 `await`，关联位置分别指向组合值绑定和解包声明。异步等待和任务作用域的隐式等待都使用「暂停」描述缺失的清理，手动协程仍指出 `yield`。

### 双 Reader 的冷态移交与隐式等待

2026-12-13 · [SUNB-16](https://multica.ai/sunbit/issues/01a25588-f2dd-735d-a434-5f0eb1e8a51f) · 基于 `205cfc78` 复核。**保留完整解包、逐项移交的规则。** 以下调用方都能明确表达谁负责清理，尚未找到需要让组合值整体进入冷帧的独立工程。

| 实际调用点 | 所有权与失败路径 |
| --- | --- |
| [filecopy 的 copy](../../examples/filecopy/main.goose#L22) | 取得 Reader 后立即登记关闭。创建目标本身要等待，失败时只关 Reader。成功后先关 Writer，再关 Reader。 |
| [countd 的 serve 和 count](../../examples/countd/main.goose#L58) | 监听器归服务任务，单个连接移交给处理任务。接收失败时退出任务组，清理在途任务和监听器。连接超时只取消对应的子任务。 |
| [dbtables 的 count_tables 和 main](../../examples/dbtables/main.goose#L31) | 同步调用 SQLite。成功准备语句后先 finalize，再由调用方关库。打开失败且地址非零时也关库。这里的两个 C 地址是 `u64`，生命周期由调用者负责。 |

[完整程序](../../test/codegen/async_bundle_handoff.goose)按 A、B 取得文件。同步函数 `dispatch` 用 `let a, b = take inputs;` 解包，调用 `consume(take b, take a, mode)`。冷帧只接收两个独立句柄。任务启动后，函数体把它们组装成局部组合并立即拆开，按 A、B 的顺序登记关闭。此时若恢复后能读到 `AB`，就能确认读操作仍指向原文件。

| 路径 | 观察结果 | 关闭顺序 |
| --- | --- | --- |
| 第二次打开失败 | 只关闭已取得的 A，关闭返回 0 | A |
| `task::discard` | 没有进入函数体，按形参逆序清理 | A、B |
| 启动后提前返回 | `Completed { 7 }` | B、A |
| 第一次显式等待超时 | `Cancelled { 2 }`，未读取 | B、A |
| 任务组隐式等待完成 | 子任务在虚拟时间 1 ms 结束，父任务读出 `AB` 并返回 `Completed { 2 }` | 子任务探针、B、A |
| 任务组隐式等待超时 | 5 ms 截止，子任务未正常完成，父任务返回 `Cancelled { 2 }` | 子任务探针、B、A |

同一轮还核对了上面的手动 `yield` 用例和反向登记的异步用例。三者分别改变取得、形参和登记顺序。[类型检查器](../../src/typecheck_exprs.h)在任务组右花括号插入等待，[资源检查](../../src/typecheck_nodes.h)在此核对仍有效的清理。[冷帧和隐式等待反例](../../test/errors_tc/async_bundle_scope.goose)覆盖整组传参、未拆包和漏登记。重复移动及部分移动仍由[原有反例](../../test/errors_tc/host_handle_bundle_misuse.goose)覆盖。

[帧生成器](../../src/coroutine.h)的 `CloseDriver` 在未启动时按参数建立清理，暂停后只执行该状态仍有效的登记。设计复核参考了 [rustc 1.90.0 的未启动状态](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_mir_transform/src/coroutine.rs#L43-L52)、[CPython 3.14 的退出栈](https://github.com/python/cpython/blob/v3.14.0/Lib/contextlib.py#L685)、[AnyIO 4.10.0 的退出任务组时取消用例](https://github.com/agronholm/anyio/blob/4.10.0/tests/test_taskgroups.py#L436)、[Yosh Wuyts 对异步取消的讨论](https://blog.yoshuawuyts.com/async-cancellation-1/)和 [Gray 等对异步取消传播方向的分析，v1 §3.3](https://arxiv.org/abs/2608.20677v1)。Sunbit 复用现有帧状态和虚拟时钟，没有增加运行时依赖、字段标志或帧槽。若以后出现整组传入的调用方，须先确定未启动时的字段关闭顺序、启动后接管与借用失效时点，再实测帧大小并评审诊断变化。

**复验。** 普通构建运行 `python3 test/safety_boundaries.py --exe build/bit`。macOS arm64 使用本地构建，macOS x64（Rosetta）、Windows x64（MSVC）和 Linux x64（Ubuntu 22.04 WSL）使用 `snapshot-039c79b` 配本轮测试源码。四者均通过 9 个诊断位置及 7 个程序的 JIT、原生 `-O0/-O2` 验证。

macOS arm64 另用独立测试构建通过[测试配置](../../test/reader_trace.cmake)给 JIT 宿主的 `src/jit_runtime.c` 引入[文件调用记录](../../bench/logq_reader/trace.h)。[测试脚本](../../test/runtime_io.py)用同一组预期比对 JIT 和独立生成的 C 程序。以下命令从仓库根目录运行，跟踪构建仅用于测试。

```sh
cmake -S . -B build/reader-trace -G Ninja -DCMAKE_BUILD_TYPE=Debug \
  -DCMAKE_PROJECT_goose_INCLUDE="$PWD/test/reader_trace.cmake"
cmake --build build/reader-trace --target bit
python3 test/runtime_io.py --traced-jit build/reader-trace/bit
```

10 个程序在两个后端、两个优化级别共 40 次执行，逐项核对退出码、输出、打开尝试次数和每个句柄的打开关闭顺序。新程序每次尝试 16 次，成功打开 15 次，关闭 15 次，包含准备测试文件的两次写入。交换两条 `defer` 后，程序输出和总数不变，加入失败事件后，第 14 个事件从关闭 7 号变为关闭 6 号，JIT 和原生检查均能检出该差异。原生程序另跑 Clang ASan 与 UBSan，10 组调用记录均通过。

跟踪用例运行在单线程内。`+N`、`-N` 分别表示第 N 个成功打开的流及其关闭，`!N` 表示第 N 次尝试打开失败。因此第二次取得失败必须记录为 `+3 !4 -3`，前两次打开用于准备文件。关闭未登记的流记作 `?0`，已登记流关闭失败记作 `xN`，都不能算作正常关闭。未设置跟踪变量时，独立测试构建也不会占用跟踪表。对照 [SQLite 3.50.4 的文件操作记录](https://github.com/sqlite/sqlite/blob/version-3.50.4/src/test_vfs.c#L287)和 [libuv 1.51.0 的关闭回调测试](https://github.com/libuv/libuv/blob/v1.51.0/test/test-fs.c#L360)，这里同时核对事件顺序和总数。

## 测试依赖如何入锁

Cargo 将开发依赖限定在开发目标，依赖库的开发依赖不会自动传播给消费者。Gamage 等人的锁文件研究比较了七个包管理器，讨论了复现、可解释性及锁文件维护成本。Sunbit 的包来源由根工程声明，CLI 和独立 LSP 已有同一套解析器。本次在同一清单中标记测试用途，复用原有路径、Git 和注册表来源语法。[Cargo 开发依赖](https://doc.rust-lang.org/cargo/reference/specifying-dependencies.html#development-dependencies) · [锁文件研究 v3](https://arxiv.org/abs/2505.04834v3)

```text
format = 3;
name = "report";
entry = "app/main.goose";
paths = [["fixture", "testdata/fixture"]];
test_packages = ["fixture"];
```

`bit lock` 分别从应用入口和显式测试包入口解析可达边。测试目录不必为生成锁可编译，单纯增删测试也不会改变锁。两个图使用同一次索引快照和一致的同名包来源。它们可以经由同一个包的不同模块导入不同依赖，因此分别记录边。锁的外层记录显式 `testPackages`、`application` 和 `tests`，一次原子替换发布两图。定向更新在两张图上使用同一份包名清单。另一张图中已有包的来源也发生变化时，命令会指出还需更新哪个包，并保留原锁。包在测试与生产之间迁移时复用仍匹配的旧选择，缓存完整即可离线重新入锁。没有测试专用包的工程继续使用原先的锁编码。[锁读写与校验](../../src/project_lock.h)

| 操作 | 使用的依赖 |
| --- | --- |
| `bit check/build/run --locked --offline` | 只读取应用源码及生产依赖。生产代码导入显式测试包时报错。 |
| `bit fetch --locked` | 按锁填充生产和测试所需的缓存。 |
| `bit test --locked --offline`、测试文件的 `bit lsp` | 可使用应用直接依赖和测试直接依赖。原有的传递依赖边检查同样生效。 |
| `bit deps`、`bit deps --tests --why fixture` | 前者列生产图，后者在两图内分别追溯目标包，再汇总查到的边。编辑清单后仍可查询原锁。 |

验收用一份能独立编译的应用、一个只由测试导入的包和生产机缺少该包的情形。生产构建继续成功，选中相关测试时报告缺失。恢复包后可离线跑 JIT 和原生。编辑器对新增和移除的测试权限刷新定义跳转。[CLI 回归](../../test/project_test_cli.py) · [LSP 回归](../../test/project_lsp.py)

## 公共注册表如何识别发布者

客户端从显式配置的 Git 索引读取版本记录，再从作者的 HTTPS 仓库或用户指定的源码镜像取回固定提交。[官方包中心](sunbit-project-packages.md#源码由谁保存和分发)计划在 GitHub 维护签名索引，发布者负责自己的源码仓库。下文介绍自管 Git 服务可使用的接收钩子和 OpenSSH 验签流程。运营方限制索引写入权限，并独立保管管理员的初始公钥。[Git 2.52.0 签名实现](https://github.com/git/git/blob/v2.52.0/gpg-interface.c) · [Git 接收钩子与隔离对象](https://git-scm.com/docs/githooks#pre-receive) · [Git 信任的 SSH 签名者](https://git-scm.com/docs/git-config#Documentation/git-config.txt-gpgsshallowedSignersFile)

1. 运营方初始化裸仓库的默认分支 `main`，首个可信提交含 `registry.json` 和 `publishers/_registry.allowed`。后者是 OpenSSH allowed-signers 文本，每行可形如 `registry namespaces="git" ssh-ed25519 <公钥>`。在开放写入前，把本仓库的 `scripts/check_registry.py` 安装为服务器的 `hooks/check_registry.py`，把 `scripts/public_registry_pre_receive.py` 安装为可执行的 `hooks/pre-receive`。
2. 管理员核实组织和包名的归属，用管理员密钥签署单独的提交，增加或轮换 `publishers/<包名>.allowed`。移除此文件可停止后续发布。首个声明包名的普通提交不会取得其所有权。改授权和发版本各用单独提交。
3. 发布者以服务器当前 `main` 为直接父提交，增加 `packages/<包名>/<版本>.json`，用已授权的 SSH 密钥签名后推送。同一提交涉及多个包时，签名必须在各包原有的授权名单中均有效。两个发布者并发时，后推送的一方要以最新索引为基线重新签署。接收钩子只读取可信旧提交的授权，校验整个新树，拒绝任意版本改指、删除、非 HTTPS 源码及未授权签名。
4. 撤回由该包当前发布者签署，增加 `yanked/<包名>/<版本>.json`。已有锁和完整缓存可按旧提交离线构建。未来无锁解析跳过撤回版本。冷缓存重建要求作者仓库或可用的源码镜像仍提供旧提交。

接收钩子逐项核对两棵索引树，成本随发布记录数增加。目前的验收覆盖功能与授权，大规模索引的接收吞吐量尚待实测。

管理员交接、源码保留、备份验证、恢复及回退步骤见[公共注册表恢复手册](sunbit-registry-recovery.md)。用独立保管的初始提交和最后确认提交复核整条授权历史，恢复时也检查已撤回版本的源码。

本地回归用管理员和两个发布者的临时密钥实际推送到裸仓库，核对拒绝后远端分支指向原提交。在测试环境把两个 HTTPS 地址映射到本地 Git 仓库，完成消费、撤回和原锁离线运行。此验证不依赖互联网域名或真实组织的私钥。[接收钩子](../../scripts/public_registry_pre_receive.py) · [授权检查器](../../scripts/check_registry.py) · [签名发布回归](../../test/public_registry.py)

## 包版本如何选择

Cargo 的兼容版本约束、Russ Cox 的最小版本选择和 Dart Pub 的 PubGrub 分别处理不同的选版目标。Sunbit 目前让工程在清单中为同名导入指定一个来源和一个版本需求。依赖源码可以另行要求同一 Git 来源或修订。无需为这个模型引入多版本并存或回溯求解器。先在一个已固定的索引提交上选出候选，再用原有依赖边核对源码要求。如果源码要求的 Git 提交不一致，沿用具名冲突诊断，整次锁变更失败。[Cargo 1.90.0 解析器](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/cargo/core/resolver/mod.rs) · [Cox 的选版设计](https://research.swtch.com/vgo-mvs) · [Dart Pub 求解器设计](https://github.com/dart-lang/pub/blob/master/doc/solver.md)

Gibb 等人在 2026 年的 Package Calculus 中分别建模包约束与解析策略。本方案也分别验证“版本满足范围”和“新建、更新或复用锁时选哪个版本”。若将来允许依赖包各自声明范围，需要增加多约束交集及冲突来源链的用例，再决定是否引入求解器。[Package Managers à la Carte，v5](https://arxiv.org/abs/2602.18602v5)

格式 3 的 `releases` 接受以下三种稳定版本需求。各版本分量按十进制数值比较，超过机器整型长度的数字仍按同一规则排序。索引中的发布记录及所有锁仍记录精确版本。[SemVer 2.0.0](https://semver.org/spec/v2.0.0.html)

| 清单需求 | 可选发布 |
| --- | --- |
| `1.2.3` | 仅 `1.2.3`，与旧格式相同。 |
| `^1.2.3` | 至少 `1.2.3`，主版本为 1。 |
| `^0.2.3`、`^0.0.3` | 前者允许同一 0.2 系列的更新，后者只匹配 `0.0.3`。 |
| `~1.2.3` | 至少 `1.2.3`，主次版本均相同。 |

首次解析及 `bit lock --update 包名` 选择满足条件的最高未撤回版本。普通 `bit lock` 优先复用仍满足约束的已有锁，日常构建和离线测试不查询最新索引。无解的诊断包含包名、需求和索引提交；先前锁文件逐字节保留。预发布、通配、多段并集和依赖包自行声明独立版本范围留待另行设计。[解析与撤回回归](../../test/project_registry.py)

## 本地复验

在源码仓库根目录用本次构建的 `bit` 运行。公共注册表用例还需 Git 和支持 SSH 签名的 `ssh-keygen`。

```sh
python3 test/filecopy_cli.py --exe build/bit
python3 test/project_test_cli.py --exe build/bit
python3 test/project_lsp.py --exe build/bit
python3 test/project_registry.py --exe build/bit
python3 test/public_registry.py --exe build/bit
python3 -I test/public_registry.py --exe build/bit --recovery
```

其中注册表回归还验证测试专用发布包在生产图与测试图之间迁移时保留原选版、移走索引后从冷缓存获取源码、不可满足的范围和源码修订冲突。公共注册表试验使用一次性身份与独立裸仓库。

2026-12-08 在 macOS arm64 运行带全部内建库的 Debug 编译器基线，19 组共 6,799 项通过。双 Reader 与“通道端点、文件和监听器”程序的 JIT、原生 `-O0/-O2` 结果均与预期一致。Release 版另外通过作用域切换后保留版本的工程锁回归。签名发布试验分别使用 SHA-1 和 SHA-256 索引。当前结果属于本地源码验收；四平台候选仍是前一批 `snapshot-80ce965`。

同日复审中，双后端在 `-O0/-O2` 下均保留了资源字段、负数元数据和隐式转成浮点数的元数据。语言回归再次通过 19 组、6,799 项。最终 Release 构建通过 11 个工程、LSP、注册表、文件复制及归档回归脚本。定向更新遗漏已改约束的测试包时会报错并保留原锁，依赖查询也只展示对应图中真实可达的路径。

另用 Git 进程跟踪核对了连续撤回 12 个较高版本的情形。范围解析用一次 `ls-tree` 同时列出该包的发布和撤回目录，随后核验所选 `1.0.1` 的记录。签名发布回归确认了超范围端口和带查询分隔符的公共源码 URL 均在写入索引前被拒绝。

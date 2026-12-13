# Sunbit 的线性资源与协程

2026-12-08 的源码实现已支持将多个宿主句柄整体移交。下文保留早期试点的约束和实测记录。[当前组合与解包规则](sunbit-host-bundles-and-package-scopes.md#宿主句柄如何整体移交)

草案，2026-12-02，源码基线 `dc36935f`。本页给出线性资源的契约。协程的目标包括手动恢复、异步函数、结构化任务组、异步流和取消；跨暂停点持有文件的清理规则与 owner 同步设计。[完整协程技术方案](sunbit-coroutines.md)

## 起点与参考设计

现有 Sunbit 通过数据栈、引用根和作用域管理普通数据；`defer` 在离开已进入的块时执行，返回值在清理前构造。线程与类型化队列是独立的并发机制。Goose 已有两份详细研究笔记，所提语法均未纳入 Sunbit 的现行规范。资源原型以一个名义句柄验证，协程以同一套帧支撑生成器和异步任务。[现行规范 §6.6、§7.3、§7.8–7.9、§9.2、§11.2](../goose_spec.md) · [所有权研究](ownership.md) · [协程研究](coroutines.md) · [线程运行时](../../src/runtime/runtime_threads.h)

| 一手资料 | 可借鉴的机制 | Sunbit 需要另作的决定 |
| --- | --- | --- |
| Swift SE-0390，已采纳于 Swift 5.9 | 名义类型可以限制复制；类型作者可以定义析构。 | Sunbit v0 借鉴类型边界，要求程序显式交还或转移资源。沿每个正常出口判定是否消费，比单独禁止复制多一项义务。[已采纳提案与限制](https://github.com/swiftlang/swift-evolution/blob/821970ae986219f88eb3f950ed787a55ce31d512/proposals/0390-noncopyable-structs-and-enums.md) |
| Wagner 等，OOPSLA 2025，《From Linearity to Borrowing》 | 从线性资源出发推导短期借用，借用期间限制销毁等权限。 | 首个原型只需给受信库调用一次临时借用；论文的健全性证明适用于论文的演算，Sunbit 的非局部返回与数据栈仍需各自验证。[作者论文](https://www.andrewwagner.io/assets/papers/linbor.pdf) |
| Rust 1.90.0 的 coroutine transform | 将跨暂停的局部放进帧，生成恢复分派及随帧状态变化的 drop 路径。 | 按暂停点检查帧可保存的值，并为有资源的帧生成取消清理分派。代码生成沿用现有 C 后端与 TinyCC。[固定版本编译器源码](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_mir_transform/src/coroutine.rs) |
| Loris Cro，2025，《Zig’s New Async I/O》 | 作者讨论由调用方提供 I/O 实现，相同接口可以配不同的执行方式。 | 挂起交由编译器生成，标准库执行器对接平台 I/O 和就绪通知。[作者博客](https://kristoff.it/blog/zig-new-async-io/) |

## 1. own 的首个契约

建议选取**打开的只读文件**作为首个真实资源。`logq` 的文件路径按 65,536 字节分块调用带偏移的 `read_file`，运行时每次调用都会打开文件、定位并在读完后关闭，包括最后一次探测 EOF。R0 已比较这条路径与限定回调作用域的 reader，实测见文末。可从函数返回并在暂停时持有的 owner 留给 R1 和 C2 验证。[logq 文件读取循环](../../examples/logq/input.goose) · [运行时分段读取](../../src/runtime/runtime_os.h)

**能力边界。** `own Reader` 是不透明的固定大小名义句柄，创建权、借用操作和消费操作由工具链已知的标准库接口声明，后端私有实现可调用宿主文件 API。普通用户代码可以接收、移动、返回和显式关闭它。首版不允许从整数、引用、字节或公开构造器制造 owner；禁止普通复制、比较其表示、按位序列化、穿越外部 C ABI、跨线程、闭包捕获、放入普通字段或容器。普通数据和普通引用继续走现有类型规则。

**类型与名字。** 拟议文件模块的公开全名为 `own file::Reader`。下文的 `Reader`、`open_reader`、`read_into` 和 `close` 按文件模块内的写法展示。外部代码可写 `file::open_reader(path)` 与 `defer file::close(take r)`。异步的 `io::open_reader` 也交付同一文件资源类型。现有 `binary::Reader` 和 `json::Reader` 是借用内存的解析器，它们不持有文件。检查器按解析后的标准库声明身份识别资源和关闭操作，类型别名保留该身份，用户自己声明同名类型或同名函数无法获得创建或消费权限。[二进制解析器](../../stdlib/binary.goose) · [JSON 解析器](../../stdlib/json.goose)

`own` 只在类型位置接类型名时作限定词，`take r` 消费当前作用域中解析到的资源绑定。`take(x)`、`take<T>()` 和 `own()` 仍按普通函数调用解析。验收时要同时运行旧的普通函数、新资源与局部同名函数，检查普通 `defer close(...)` 不会因拼写相同而被计为消费。[既有 take 调用](../../test/lifetimes/slice_ref_slots.goose) · [既有泛型 take](../../test/threads/queue_unsent_warning.goose) · [既有 own 函数](../../test/lifetimes/construct_grow_ok.goose)

以下为拟议语法。沿用 Sunbit 调用引用形参时传变量的写法。`match take` 消费一个不透明的打开结果，成功分支直接绑定 owner，失败分支只绑定错误码。这是一种受限的结果类型，避免为打开失败引入空句柄或通用的字段移出。

```text
let outcome = open_reader(path);
match take outcome {
    Opened r => {
        defer close(take r);
        read_into(r, buffer);
    },
    OpenError code => report(code),
}
```

在签名里，`own Reader` 表示调用或返回时移交关闭义务。类型作者在标准库声明 `Reader` 的创建、短借用和消费入口。下例里的转交必须在两处都看得见，便于在评审时沿调用链找到最终的关闭位置。

```text
fn pass_reader(r: own Reader) -> own Reader {
    return take r;
}

fn consume_reader(r: own Reader) {
    let file = pass_reader(take r);
    defer close(take file);
    // 在这里可以短借用 file。离开本块时，已登记的 close 消费它。
}
```

| 操作或控制流 | 静态规则和可观察结果 |
| --- | --- |
| 接收、转移 | 成功创建或接收入参后，该绑定持有一份义务。`take r` 只能出现在接收 owner 的调用、初始化、消耗式匹配或返回位置；移出后原绑定不可读。被调用函数负责所有返回路径。禁止隐式移动、覆盖仍持有的绑定、丢弃带 owner 的结果。 |
| 借用 | `read_into` 可在本次调用内操作句柄，不得关闭、保存其地址、返回依赖该借用的值或调用可捕获它的回调。普通函数只开放有此契约的短借用。受信异步 I/O 持有独立的宿主使用记录，等待其归还后方可清理；同次调用的其他实参不得消费或再次可变借用同一个 owner。 |
| 显式关闭 | `close(take r)` 消费一次，返回关闭状态码。即使底层报告失败，调用者的 owner 也已交还，不得再关闭同一逻辑句柄；各平台适配器负责资源收尾和错误映射。需报告失败时检查显式关闭的结果。 |
| 延迟关闭 | 用 `defer close(take r);` 登记关闭。有返回值的标准关闭操作也可写成 `defer status = close(take r);`，将结果保存到可赋值的变量。登记后可以短借用，禁止再移动、重绑、重复登记或显式关闭。离开块时按后进先出顺序执行。其他延迟体不得捕获 owner。 |
| 分支与循环 | 跟踪“空、持有、已预约（含清理所在块）”。先处理离开块的清理，再合并可达前驱；同一绑定在所有前驱上状态与预约位置必须一致。对循环头、回边、break 和 continue 分别检查。走不到后继的分支单独检查它自己的出口。 |
| 返回与异常路径 | 普通返回、隐式函数末尾、词法回调返回以及穿过该作用域的 `return … from` 均须满足消费或清理义务。对可能触发非局部返回的调用也检查该出口，不等到下一行才检查；无法判定的逃逸调用在 owner 活跃时拒绝。进程强制终止、`exit` 或运行时致命错误不承诺执行清理。 |

**应用迁移。** `logq` 现在从行解析和分块回调返回失败状态，由 CLI 外层决定退出码。作用域 reader 可以在提前退出路径上执行 close。原有行号、输出字节和退出码由原测试核对。[坏行处理](../../examples/logq/query.goose) · [CLI 验收](../../test/logq_cli.py)

**为何不从池开始。** 现有 `slot_pool` 公开槽及按索引释放接口，而且已用测试确认旧引用能观察到复用的槽。给单个 `alloc_ref` 的返回值加 `own`，仍有其他入口能释放它。若未来支持池所有权，需要一个独立、不暴露这些旁路的池类型，并验证池身份、槽的代际和释放前借用已结束。现有池用户无需迁移。[池实现](../../stdlib/slot_pool.goose) · [复用行为用例](../../test/stdlib/stdlib_slot_pool.goose)

**实现落点。** 解析器标记显式移动与消费匹配；类型检查器在现有 `FlowState` 增加资源状态，用既有分支合并、循环回边和退出检查报告“哪里取得、哪里已移动或预约、哪条路径未交还”。无复制的相对引用约束继续独立检查。代码生成沿用已有的结果放置与作用域清理位置；将一次关闭放在登记过的出口即可，普通类型不生成析构代码。原型先以计数句柄隔离宿主差异，再接入真实文件。[流状态与循环检查](../../src/typecheck.h) · [流检查实现](../../src/typecheck_flow.h) · [语句和清理代码生成](../../src/codegen_stmts.h)

### R1 的检查顺序

1. 解析后用标准库声明的名义身份区分 Reader、打开结果与普通值。记录每个 `take` 的源绑定。针对同一实参的重载试探只检查是否适用，选定消费形参后才提交移出，调用者的状态只改变一次。
2. 把持有状态和登记位置放入按 `VarDef` 保存的流状态。分支回退、循环试算和不可达路径沿用现有的快照与合并。`return` 先构造结果并完成移交，再检查要退出的每一层。可能经回调触发的非局部退出也要经过出口检查。[流快照与合并](../../src/typecheck_flow.h) · [特化调用与返回路径](../../src/typecheck_calls.h)
3. 冷构造在调用点接收 owner，即刻承担尚未启动时的关闭义务。协程源码的类型检查与生成后恢复函数的复查各自使用独立的流状态，不能通过第二次检查再次移动调用者的绑定。正常退出和提前关闭都要先标记帧正在清理，清理完成后才发布终态。[现有冷构造及恢复生成](../../src/coroutine.h)
4. 先用可计数的测试资源逐个核对取得、移动和关闭，再接入文件适配器。分别试验构造后从未启动、每个暂停点提前关闭、正常完成再归还帧、条件路径未登记 defer。每条路径校验关闭次数及顺序，编译失败用例核对主诊断和有关联的源码位置。[现有诊断协议用例](../../test/diagnostics_json.py)

### R1 同步文件原型

`bit check` 按标准库声明身份检查 Reader 与 OpenResult。普通函数可以接收、移动、返回 Reader，也可以消耗式匹配打开结果。分支、循环及非局部退出沿用编译器既有的流快照。检查器在选定重载后核对实参用途。移动诊断给出此次误用、前一次移动和取得资源的位置。显式关闭成功时返回 0，失败时返回宿主错误码。读取向目标缓冲区追加字节，返回本次追加的数量，EOF 返回 0，读取失败返回 -1。[标准库实现](../../stdlib/file.goose) · [实参及资源用途检查](../../src/ownership.h) · [结构化诊断](../../test/diagnostics_json.py)

审计发现两个需要在调用处检查的时机。其一，`read_into` 的后续实参可能在宿主读取开始前移走已借用的 Reader。其二，前一个实参已移交 Reader 时，后一个实参可能非局部返回，导致被调函数还未接手。原型会拒绝这两种写法。可以先在局部变量中算好后续参数，再进行转交。原型只开放单个资源返回值，用户代码中的普通引用、容器和线程边界都不能保存文件 owner。[误用与退出路径](../../test/errors_tc/file_reader_use.goose) · [分支、回边与预约关闭](../../test/errors_tc/file_reader_flow.goose)

在 macOS arm64 上，同一份文件读取用例通过 TinyCC JIT 和原生可执行文件的 `-O0`、`-O2` 检查。输入为五字节 `ABCDE`，两次读取分别返回 2 和 3，下一次返回 0。将 R0 的 CRT 计数头预包含到独立 C 产物，再执行这份用例，记录到 6 次打开尝试、5 次成功和 5 次关闭。其中一次是写入测试文件；四个 Reader 分别经正常返回、非局部返回、continue 和 break 归还；删除文件后的打开失败。冷帧、暂停后提前关闭以及平台异步回调另有验收。[程序与预期](../../test/stdlib/file_reader.goose) · [计数头](../../bench/logq_reader/trace.h)

## 2. owner 如何跨协程暂停

带资源的帧按上游研究的方案 B 设计。打开 Reader 后登记 `defer close(take r)`，即可在仍持有它时 `await io::read_at(r, offset, 4096)` 或逐项 yield。正常完成、调用方只取第一项和父组请求取消都必须释放同一资源一次。若 OS 还在访问缓冲区，执行器先排空在途操作，再运行已登记的清理。构造时已接收 owner、但尚未进入函数体的冷帧，由类型声明的冷态清理消费实参。[语法示例、任务树和取消契约](sunbit-coroutines.md)

手动生成器若可保存资源，调用方承担归还帧的义务，可登记 `defer coro::close(take c)`。异步函数及异步流则由唯一父调用或任务组持有，组退出时等待它们结束。这两种驱动接口复用生成的清理代码。[帧、借用与清理](sunbit-coroutines.md#3-帧借用与清理)

## 实施顺序与放行条件

| 阶段 | 需要交付的证据 |
| --- | --- |
| R0 · 文件读取对照 | 在相同文件、相同分块及相同坏输入上比较 `logq` 现有读法与限定作用域的 reader。记录实际打开与关闭次数、stdout、stderr、退出码、耗时及峰值 RSS。用这组数据决定 `logq` 采用哪种库接口。跨函数转移与跨暂停清理由 R1、C2 各自验收。 |
| R1 · 线性检查原型 | 计数句柄验证成功、失败、移动返回、分支、循环、正常及非局部退出、移出后的原绑定不可用。负例含丢弃成功结果、重复 close、旧别名、移动已预约资源和用普通泛型绕过复制检查。诊断须指出取得和误用位置，合法路径取得次数等于关闭次数。通过后再以真实只读文件适配器验证 JIT、原生和宿主差异。 |
| 与协程合流 | Reader 的资源流检查供协程 C2 复用，逐个验证冷态、暂停态与正常完成后的归还；后续任务树和平台 I/O 继续用同一个 reader 验证取消与宿主回调竞态。完整实施和验收集中在[协程开发顺序](sunbit-coroutines.md#6-开发顺序和完成条件)。 |

原型变为正式语言功能前，要同步更新规范入口、格式化器、Tree-sitter 和 LSP，用旧源码中的同名符号覆盖兼容性。按测试指南分别在 `check`、TinyCC JIT 与原生 -O0/-O2 验证通过样例、拒绝样例和运行时错误。涉及宿主运行时的改动还要重生成运行时头，并在各支持平台验证。[测试指南](../testing.md) · [现行规范入口](../sunbit-spec.md) · [现有 defer 出口用例](../../test/codegen/defer_exits.goose)

## R0 文件读取实测

2026-12-02 在 macOS arm64、Clang 22.1.4、`-O2` 上，两份原生程序编译自同一份 `logq`。输入均按 65,536 字节读取，仅替换文件模块。作用域版本在成功打开后登记 `defer reader_close()`，读取复用现有运行时的追加和失败回滚。OCaml 5.3.0 的 `In_channel.with_open_bin` 同样将关闭放在回调的退出路径上，Sunbit 实验直接复用了现有的同步 defer。[作用域 reader](../../bench/logq_reader/input.goose) · [OCaml 5.3.0 实现](https://github.com/ocaml/ocaml/blob/5.3.0/stdlib/in_channel.ml)

| 输入 | 可观察结果 | 成功打开及关闭次数，分块重开 / 作用域 | 耗时中位数 ms，分块重开 / 作用域 | 峰值 RSS 中位数 KiB，分块重开 / 作用域 |
| --- | --- | --- | --- | --- |
| 3,600,000 字节，十万条记录 | stdout 为 `100000` 加换行，退出 0 | 56 / 1 | 40.967 / 31.485 | 1904 / 1904 |
| 空文件 | stdout 为 `0` 加换行，退出 0 | 1 / 1 | 10.496 / 8.123 | 1744 / 1760 |
| 第二行 JSON 语法错 | 保留 stdout 第一行，stderr 含第 2 行与第 1 字节，退出 1 | 1 / 1 | 7.363 / 19.756 | 1808 / 1824 |
| 跨块后，末行没有换行且为数字 | 计数模式 stdout 为空，stderr 指出第 2001 行，退出 1 | 3 / 1 | 11.782 / 13.296 | 1920 / 1920 |
| 文件缺失 | 尝试打开 1 次，stderr 指出文件不可读，退出 1 | 0 / 0 | 17.467 / 24.158 | 1744 / 1760 |
| 以目录为输入 | 此机成功打开后读取失败，stderr 指出不可读，退出 1 | 1 / 1 | 8.717 / 7.539 | 1744 / 1760 |

分别验证每个程序的 stdout、stderr 原始字节、退出码和实际 CRT 调用。计数程序在每次打开和关闭时写入独立文件，这样运行时通过 `_Exit` 终止时仍保留记录。时间及 RSS 来自另一份未插桩的可执行文件，七轮交错取中位数，含进程启动。期间本机有其他构建负载，两次测量的速度排序发生过变化。对该应用选择作用域回调，是因为文件只属于一次扫描，且所有受测出口都归还了句柄。交付版目前仍用公开的按偏移读接口，计划在标准库拥有通过 R1 验收的 Reader 后切换实现。跨函数转移和跨暂停需要另外验收。[测量与断言](../../bench/logq_reader/compare.py) · [宿主计数](../../bench/logq_reader/trace.h)

在仓库根目录运行以下命令即可复测。

```sh
python3 bench/logq_reader/compare.py --bit /path/to/bit --repeats 7
python3 test/logq_cli.py --exe /path/to/bit
```

## 文件复制试点 · Writer 与定位写的接口评审

2026-12-03。本节是下一阶段的设计，候选版 `snapshot-ea3d704` 中已提供 `Reader` 和定位读。试点的可观察结果是复制后的字节、失败或取消时可确认的前缀长度，以及每个已领取句柄的关闭次数。

### 创建、借用与消费

* `await io::create_new(path)` 以排他方式创建普通文件，返回拟议的 `file::CreateResult`。成功分支 `Created { value: own file::Writer }`，失败分支 `CreateError { code: i64 }`。路径在调用时复制。已有目标，包括源与目标同名、硬链接或符号链接指向已有输入，均须在写入前失败。这样复制工具可以直接在结果中说明哪个新文件可能保留了部分数据。
* 与 Reader 相同，`match take opened` 消费命名结果。直接打开后在下一次暂停前登记 `defer file::close(take writer);`。显式关闭也消费句柄，即使报告宿主错误。构造 token、复制、丢弃拥有型成功结果、从应用取得底层 fd，以及把 writer 传入只接受 reader 的通道，都应在编译时被拒绝。应用试点只需要通过异步入口创建写端。
* `await io::write_at(writer, offset, bytes)` 只在直接等待期间借用 writer。偏移以字节计数，有效载荷为 1 至 4096 字节。调用时把载荷复制到任务拥有的缓冲区，发出一次定位写。非空请求返回 `Written { count: i64 }` 时满足 `1 <= count <= bytes.len`。零进度须返回错误，防止调用者永久重试。负偏移、偏移加长度溢出或载荷越界须在提交前失败。
* 复制程序只在前一段写成功后递增偏移。短写后继续写同一块剩余的切片。空文件仍要创建目标。正常完成表示请求交还且内容可读取。需要断电持久性、覆盖原目标或事务发布的应用另选明确提供这些保证的接口。

拟议语法沿用现有的 `await`、`own`、`take` 和枚举匹配。下面是一段块内循环，`offset` 是这一块在文件中的起点，`report_error` 代表复制应用记录进度与退出的错误处理。

```goose
var done: i64 = 0;
while done < part.len {
    match await io::write_at(writer, offset + done, part.bytes[done..part.len]) {
        Written result => { done += result.count; },
        WriteError error => { report_error(offset + done, error); return; },
    }
}
```

### 写入进度与取消

| 宿主所处阶段 | 调用者可以依赖的结果 |
| --- | --- |
| 提交前 | 参数错误或同步拒绝排队时，`WriteError { code, progress: Known { count: 0 } }`。先到达的取消可在检查点结束任务。 |
| 已提交，回调尚未交还 | 保留请求、fd 和载荷。发出取消请求后仍等待同一序号的最终回调，期间不得关闭该句柄或重复提交同一段。 |
| 回调报告正数 | 优先交付 `Written { count }`，使调用方能累计已确认的字节。已请求的取消在下一个取消检查点传播，包括部分成功后立即取消的情况。 |
| 回调报告失败 | 驱动能证明没有落下字节时报告 `Known { count: 0 }`，否则报告 `Unknown`。前面已经成功的块保留其确认长度。进度未知时停止复制，错误输出区分已确认前缀和本次未确认范围。 |

复用 TCP 已有的已提交写进度交付约定，保持网络模块现有的公开类型身份。文件模块提供自己的写结果。宿主在运行时的请求表中保存带代际号的请求和稳定的字节缓冲区，由 libuv 反馈实际写入数。打开成功但调用方尚未来得及领取的句柄由请求持有；驱动交还后由领取者或运行时其中一方关闭。试点的两个 owner 分别在各自的词法作用域管理。[现有所有权检查](../../src/ownership.h) · [等待与进度交付](../../src/coroutine.h) · [宿主请求的生命周期](../../src/runtime/runtime_task_io.h)

### 设计依据与验收

* OCaml Eio 区分单次定位写与完整写入，短写重试属于后一层。Tokio 1.48.0 的接口文档区分 `write` 和可能已写出前缀的 `write_all`。Sunbit 选择公开单次写入的字节数，由应用管理已确认偏移。[Eio 0.13 文件接口](https://ocaml.org/p/eio/0.13/doc/eio/Eio/File/index.html) · [Tokio 1.48.0 写接口](https://docs.rs/tokio/1.48.0/tokio/io/trait.AsyncWriteExt.html)
* libuv 1.53.0 随当前工具链交付。`uv_fs_write` 可指定文件偏移；`uv_cancel` 可能返回忙，取消成功也要等回调再释放请求。采用现有的 C 驱动，并将取消确认和逻辑关闭分别计数。Osprey 2026 年 10 月的结构化取消规范仍是待实施设计，只作为清理隔离的对照。[libuv 文件操作](https://docs.libuv.org/en/v1.x/fs.html) · [libuv 请求取消](https://docs.libuv.org/en/v1.x/request.html) · [Osprey 规范状态](https://www.ospreylang.dev/spec/0036-structuredconcurrency/)
* 用真实后端逐字节比较空文件、1 字节、恰好 4096 字节及跨多块输入，并验证已存在目标的原字节。用确定性的测试驱动安排短写、零进度、提交失败、完成与取消竞争、打开后未领取。核对每次提交的偏移和后缀、调用方最终记下的进度、回调结束与关闭的顺序以及打开和关闭次数。分别运行 JIT、原生 `-O0` 和 `-O2`；反例检查复用已移动句柄、借用逃逸、未登记清理就等待以及双重关闭。试点代码合入后再根据真实的跨函数转移决定是否需要允许普通用户结构体持有 owner。

### 复制试点后的 owner 字段决策 · 2026-12-03

本轮保留普通用户结构体对 owner 字段的限制。完成的 `filecopy` 只在一个异步函数内同时持有 Reader 和 Writer。打开输入后立即登记关闭，然后排他创建输出。输出创建失败时仅关闭输入，进入复制循环后每条路径先关闭输出、再关闭输入。这两个资源没有作为整体从一个调用方移交给另一个调用方。`filescan` 的生产者只持有一个 Reader，它向消费者交付字节；TCP 示例分别把一个 Socket 交给响应和交换函数。候选应用中尚未出现需要转移同一对句柄的接口。[文件复制](../../examples/filecopy/main.goose) · [文件扫描](../../examples/filescan/main.goose) · [TCP 示例](../../examples/tcp-loopback/main.goose)

用真实文件和注入短写的驱动验证，正常复制和写入失败都产生 `+r +w -w -r`，已有目标产生 `+r -r`。在已提交的写入完成前取消子任务，调用方先取得该次写入的进度，再在下一个检查点结束，Writer 只关闭一次。现有作用域能表达上述生命周期。用户可继续用普通结构体传递复制进度、缓冲区等数据；直接将句柄放进字段、或经泛型把 Writer 放进字段均在类型检查时报错。[关闭顺序与短写验收](../../test/filecopy_cli.py) · [直接字段](../../test/errors_tc/file_owner_fields.goose) · [泛型字段](../../test/errors_tc/file_owner_generic_field.goose)

Swift 5.9 的 SE-0390 将不可复制字段的约束传给外层类型。Swift 6.0 的 SE-0429 另行规定了字段移出和部分消费。Rust 的移动分析按存储位置记录哪些路径仍已初始化。这些实现说明，若今后出现需要把多个句柄整体交付的公开 API，届时应同时评审外层类型能否复制、字段部分移出后的可用操作，以及初始化中途失败和跨暂停取消时的逐字段清理顺序。两份 Swift 提案均已实施。[Swift SE-0390](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0390-noncopyable-structs-and-enums.md) · [Swift SE-0429](https://github.com/swiftlang/swift-evolution/blob/main/proposals/0429-partial-consumption.md) · [rustc 移动与初始化](https://github.com/rust-lang/rustc-dev-guide/blob/main/src/borrow-check/moves-and-initialization.md)

### filecopy 的目标关闭错误 · 2026-12-04

GNU coreutils 9.7 的复制实现把目标关闭失败计入命令失败。Go 1.25.0 的 `os.WriteFile` 在写入后检查关闭结果，写入与关闭同时失败时返回写入错误。Sunbit 采用同样的首错优先级，继续用已有的 `file::close` 和宿主错误码。[coreutils 9.7 copy_reg](https://github.com/coreutils/coreutils/blob/v9.7/src/copy.c) · [Go 1.25.0 WriteFile](https://github.com/golang/go/blob/go1.25.0/src/os/file.go)

`filecopy` 在 Writer 所在的块登记 `defer close_status = file::close(take writer);`。读到 EOF 时先离开循环和 Writer 的块，再读外层变量。读写失败时，返回值在清理前已经确定。类型检查只把直接调用标准关闭操作或把该结果直接赋给变量视为登记。这样，关闭前无需先求值数组下标等可能失败的表达式。已有程序可继续丢弃关闭结果，采用新写法的源码须使用支持它的编译器。[语言规则](../sunbit-spec.md) · [复制程序](../../examples/filecopy/main.goose)

故障注入在真实关闭目标后模拟宿主返回 `EIO`。用空文件和多块文件验证单独关闭失败，再在短写 733 字节后分别注入进度已知和进度未知的写入错误，同时令关闭失败。核对命令退出码、stderr、文件内容及读写句柄各一次的关闭记录。[回归用例](../../test/filecopy_cli.py)

### 文件错误类别与写入进度 · 2026-12-04

同步打开、关闭返回正的 C 运行库错误码。异步打开和创建也交付正数，但驱动错误来自 libuv；异步读写的失败码为负数。libuv 在 Unix 上通常使用负 errno，在 Windows 为同名错误分配独立的负值。Sunbit 提供 `file::error_kind(code)` 和 `io::error_kind(code)`，分别按调用来源解释，统一返回 `file::ErrorKind`。首批类别为 `NotFound`、`AlreadyExists`、`PermissionDenied` 和兜底的 `Other`。文件不存在、目标已存在分别对应 ENOENT、EEXIST，权限类别覆盖 EACCES 和 EPERM。零和未识别的值归入 Other。同步读取的 -1 仅表示失败，无法还原具体原因。

Go 1.25 的系统调用错误可匹配通用权限、存在与缺失错误，同时保留具体系统错误。这里沿用同样的分层；在编译 libuv 后端时使用该平台头文件的 UV 常量，保持同步分类独立于异步库。已有结果的字段、数值、符号与调用方式保持兼容。写入错误仍单独携带 `Known` 或 `Unknown` 进度，类别相同也可能具有不同的进度。验收分别用真实的缺失路径、排他创建、可控驱动的权限错误和相同错误码的两种写入进度，并单独链接只调用分类函数的程序。[Go 1.25 的错误匹配](https://github.com/golang/go/blob/go1.25.0/src/syscall/syscall_unix.go) · [libuv 1.53.0 平台常量](https://github.com/libuv/libuv/blob/v1.53.0/include/uv/errno.h) · [Windows 原生错误到 libuv 的映射](https://github.com/libuv/libuv/blob/v1.53.0/src/win/error.c)

2026-12-04 以同一份 `filecopy` 源码在 macOS arm64 和 Windows 11 x64 实机复验。表中是这两个宿主的实测原始码。应用按类别分支时能输出相同的路径提示。三种失败的退出码均为 1，已确认写入 0 字节。

| 条件 | 分类 | macOS 原始码 | Windows 原始码 |
| --- | --- | ---: | ---: |
| 源路径缺失 | `NotFound` | 2 | 4058 |
| 创建时目标已存在 | `AlreadyExists` | 17 | 4075 |
| 拒绝读取源文件 | `PermissionDenied` | 13 | 4048 |

Windows 上从本次源码用 MSVC 19.44 构建编译器，权限用例在临时文件设置拒绝读取的 ACL，并以关闭备份特权的测试子进程执行。macOS 使用无读权限的临时文件。两端均运行 TinyCC JIT 和原生 `-O0/-O2`，以及注入短写、取消、关闭失败的驱动用例。[复验入口](../../test/filecopy_cli.py)

### 同步读取错误与缓冲区回滚 · 2026-12-13

[SUNB-60](https://multica.ai/sunbit/issues/01a26e9a-bef2-78bb-a302-c8ba65b914fb) 在 `0374eb2b` 的基础上增加 [`file::read_into_checked`](../stdlib.md#file)。它和 `read_into` 一样短借用具名 Reader。检查器按标准库声明身份识别借用，禁止调用方在求值后续实参时移走同一个 Reader。原整数接口、默认上限和旧 C 入口保留。新接口、编译器和运行时须一起更新，不改变工程锁。

[Go 1.25 Reader](https://github.com/golang/go/blob/go1.25.0/src/io/io.go#L55-L77) 允许同时返回数据和错误，并明确零长度请求不能证明到达文件末尾。[Rust 1.90 Read](https://github.com/rust-lang/rust/blob/1.90.0/library/std/src/io/mod.rs#L735-L836) 区分单次读取和连续追加的错误约定。[Zig 0.15.2 Reader](https://github.com/ziglang/zig/blob/0.15.2/lib/std/Io/Reader.zig#L96-L123) 区分流结束与读取失败。Sunbit 保留现有按调用回滚的约定，用 `Data` 交付成功追加的长度，正上限下读完最后一小段也返回 `Data`。下一次正上限读取才返回 `Eof`。`ZeroLimit` 和 `InvalidLimit` 均不访问流。`ReadError.code` 直接携带错误码，调用方不必维护第二份状态。[Rob Pike 对错误值与迭代接口的讨论](https://go.dev/blog/errors-are-values)

[POSIX fread](https://www.man7.org/linux/man-pages/man3/fread.3p.html) 和 [Microsoft CRT fread](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/fread?view=msvc-170) 都要求区分短读时的 EOF 和错误。每次调用前把 `errno` 置零，返回后立刻保存它，再检查流状态。即使本次返回了字节，也优先处理错误，恢复调用开始时的数组长度和数据栈顶，清除错误标志。若宿主没有提供错误码，保留 0 并归为 `Other`。错误发生后的文件位置可能不确定。重试允许继续使用句柄，校验完整文件需要重新打开。运行时仍使用原来的 64 KiB 临时缓冲区。

参考[存储错误传播研究](https://www.usenix.org/legacy/event/fast08/tech/full_papers/gunawi/gunawi_html/)，回归从 C 运行库一直检查到命令输出。[夹具](../../test/runtime/fixtures/reader_failure.h) 在追加 65536 字节后模拟下一次读取同时返回 1 字节并报错，随后查询错误标志时故意改写 `errno`。预填的 7 字节含 NUL，回滚后验证原长度、逐字节内容、追加位置和再次读取。另用只写描述符触发真实读取错误，独立记录 CRT 原码，检查 [sumcheck](../../examples/sumcheck/main.goose) 的诊断、退出码和唯一一次关闭。故障模拟仅编入测试程序和[追踪版 JIT](../../test/reader_trace.cmake)。

macOS arm64、Windows x64（MSVC 19.44）、Ubuntu 22.04 x64（WSL2）均用 JIT 和原生 `-O0/-O2` 运行[读取回归](../../test/runtime_io.py)。本轮三平台只写描述符返回的错误码均为 9，断言使用现场记录的值。中文和空格路径、空文件、跨块二进制数据和并行校验均通过。POSIX 另检查对目录读取时清单失败退出 2、归档失败退出 1 且继续下一项。追踪版复验命令见[宿主资源验收记录](sunbit-host-bundles-and-package-scopes.md)。

### 同步 Goose 时采用 linear · 2026-12-08

维护者已确定 v1 前直接迁移到 `linear`，升级后的编译器拒绝类型限定符 `own`。下表列出本次采用的消费、借用和协程规则。分支、实施顺序、源码迁移和跨平台验收见[同步 Goose 052dc6ff 的实施方案](../superpowers/plans/2026-12-08-goose-upgrade.md)。

比较 Sunbit `ffd5a36e` 与 Goose 当日 `master` 的 `052dc6ff`。共同基线为 `f31704ff`，此后双方分别增加 123 和 122 个提交。`git merge-tree --write-tree --name-only --no-messages ffd5a36e 052dc6ff` 报告 35 个冲突路径，涉及类型与控制流检查、代码生成、Tree-sitter 和构建。上游在这一段历史中实现了线性句柄，也独立实现了手动协程，两者仍标为实验功能。[上游改名提交](https://github.com/aardappel/goose/commit/6932c759) · [固定版本规范 §5.5、§7.16](https://github.com/aardappel/goose/blob/052dc6ff8d749decc0346ee1bb73dc2772385115/docs/goose_spec.md)

| 用户操作 | Goose 的规则 | Sunbit 的处理 |
| --- | --- | --- |
| 把句柄交给关闭函数 | 声明为 `linear` 的形参消费实参，可写 `close(c)`。从可置空的位置取走值用 `take(place)`，换入新值并取得旧值用 `replace(place, v)`。 | 文件关闭形参迁为 `linear Reader`，调用方继续显式移交具名句柄 `close(take r)`。文件读取的短借用形参从 `const own Reader&` 迁为 `const Reader&`，用拒绝逃逸和重复消费的用例核对。 |
| 从函数取得文件或错误 | 上游禁止线性枚举载荷。允许的线性结构体字段有可验证的空状态，如 `linear Conn?` 或 `linear u8[:]`。 | 保留 `Opened reader`、`Created writer` 的结果匹配和线性义务。试验普通字段时先用上游连接表示例，并为文件句柄单独验证合法空状态及不可伪造性。 |
| 暂停、恢复或关闭文件协程 | 在 `yield` 处，外围块不能有待执行的 `defer`，作用域内不能仍持有线性值。 | 保留 Sunbit 登记关闭后携带 Reader 跨暂停的能力。取消时应执行有效清理，每个已领取的句柄只关闭一次。 |

双亲合并 `c9764ecd` 保留了两边历史。同一套线性池样例、文件和 TCP 测试核对了取得、借用、转移和释放。手动与异步协程共用 Sunbit 的帧生成路径。普通线性句柄可在同步块内完成消费，宿主句柄则能登记关闭并跨暂停。集成后的帧尺寸、资源关闭顺序和候选归档的验收记录见[升级实施方案](../superpowers/plans/2026-12-08-goose-upgrade.md)。[Goose 连接表](https://github.com/aardappel/goose/blob/052dc6ff8d749decc0346ee1bb73dc2772385115/samples/33_linear_handles.goose) · [Sunbit 手动帧与 Reader](../../test/codegen/coroutine_owned_reader.goose) · [文件复制与清理](../../test/filecopy_cli.py)

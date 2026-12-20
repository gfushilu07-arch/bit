# 跨线程复制失败时定位到字段

[SUNB-89](https://multica.ai/sunbit/issues/01a278bc-524a-7a92-8e66-413285b278c8) · 2026-12-15 · 源码版。沿用 [Goose 基线](../goose_spec.md) §1.1、§3.11 和 §11.2。可通过检查的程序、线程 ABI、队列和线性资源的规则均不变。

## 从 logstore 查询复现

```goose
struct Filter { level: const u8[:] }
struct Query { filter: Filter }
thread_fn worker(q: Query) {}
fn main() {}
```

在 macOS arm64 上用 [snapshot-6196c60](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281) 检查这段代码，主错误落在第 3 行第 1 列，只说明 `Query` 不满足扁平类型规则。加入一次 `thread_spawn` 后，启动处和声明还会各报一次。

源码版把主错误标在参数 `q`，第 3 行第 18 列。消息保留原有的 §11.2 前缀，并指出 `Query.filter.level (const u8[:]) is a borrowed slice`。相关位置依次指向 `filter` 和 `level` 的声明。若从队列传值，主位置是 `qput`、`qget`、`qpoll` 或 `qlimit` 的调用。只显示主消息的客户端也能读到完整路径。

切片只借用原存储。可以在发送前复制数据，让工作线程在收到的副本上创建局部切片。[可运行的查询样例](../../test/runtime/fixtures/logstore_query.goose) 用 `u8[32]` 和实际字节数保存条件，区分短前缀、空串和恰好用满缓冲区的值。输入超过 32 字节时在启动线程前返回 2。这个上限只用于演示，应用需要接受更长的条件时可选用按值拥有的 `u8[]`。文件句柄等线性资源依然不可通过队列复制。

## 诊断怎样生成

- [线程入口](../../src/typecheck_calls.h)和[队列内建函数](../../src/typecheck_builtins.h)继续使用 [IsFlat 和 HoldsIndexT](../../src/typecheck_types.h)。只在判定失败后查找原因。线程入口与启动路径检查同一声明时，按文件、行、列和已报告的消息去重。一次被丢弃的试探检查不会吞掉后续错误。
- 从已实例化的字段按声明顺序找第一条失败路径，跳过填充。枚举包含变体名，指定变体只看自己的载荷，数组用 `[]` 表示任一元素。遇到借用或相对引用即停止。句柄组合可定位到具体成员，单个句柄保留公开类型。数组索引沿用 §3.11 的独立检查时机。
- 复用现有错误和关联位置。JSON 的行号和 UTF-8 字节列从 1 开始，结束列不含末端。LSP 从 0 开始，按协商使用 UTF-16 代码单元或 UTF-8 字节。调用链仍跟在字段声明之后。读取编译器输出的工具应使用结构化位置，避免依赖整条旧文案或重复次数。

## 设计参照

[Rust 1.90.0 的类型约束错误](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_trait_selection/src/error_reporting/traits/fulfillment_errors.rs#L304)在主错误上补充约束来源。[Zig 0.15.2 的 Sema](https://github.com/ziglang/zig/blob/0.15.2/src/Sema.zig#L24169-L24189)在结构体和联合体需要编译期求值时指向引发要求的字段。Sunbit 的扁平性已经由类型实例记录，沿第一条失败路径附注即可，无需引入依赖或改变检查器。

[Rust 诊断设计说明](https://blog.rust-lang.org/2016/08/10/Shape-of-errors-to-come/)区分主位置与辅助位置。[Gray 等人的 Argus 研究（2025）](https://arxiv.org/abs/2504.18704)讨论用交互方式探索类型约束。此处只有一条路径需要解释，沿用现有 CLI 和 LSP 协议即可在没有专用编辑器插件时查看原因。若多个字段都不合规，修复第一处后重新检查会揭示下一处。

## 复验

```sh
build/bit check --diagnostics json test/errors_tc/thread_query_borrow.goose
build/bit run test/runtime/fixtures/logstore_query.goose -- error warn error err error
python3 -I test/thread_diagnostics.py --exe build/bit
```

第一条应返回 1，第二条输出 2。最后一条核对终端、JSON、独立 LSP 的范围和内容，检查修复后的编辑清除诊断，并在 JIT 和原生的 `-O0`、`-O2` 上比较输出、标准错误和退出码。

2026-12-15 在 macOS arm64 上，旧候选和源码版对 19 个反例的拒绝结果一致，诊断总数从 20 条降为 19 条。两版各跑 7 组查询、2 个优化级别和 2 个后端，均通过。多字节输入按字节计数，11 个三字节汉字与 33 个 ASCII 字符均触发长度错误。

## 工作池消息测量

[SUNB-112](https://multica.ai/sunbit/issues/01a27d3b-df23-74fe-a640-0b57d4b56d38) · 2026-12-20。保留 §11.2 的扁平值规则。给 [workpool](../../examples/workpool/README.md#发送变长数据) 补充显式复制的收发入口，现有 `userd` 继续用定长消息。编译器、运行时、队列 ABI 和依赖锁均不变。

### 从 PUT /users/7 复现

[解码器](../../examples/userd/route.goose)从 JSON 取得的姓名借用输入或转义解码缓冲区。若将字段改成 `const u8[:]` 并直接发送，即便外层调用了 `copy`，包里的 `qput` 也会拒绝 `Envelope<Writer, Request>.data.command.profile.name`。诊断附有四处字段声明。发送前复制到 [Profile](../../examples/userapi/userapi.goose) 的 `u8[..128]` 能解决这个问题。

另一种做法是只保留实际字节，用 `u8[]` 存储。它能独立存在，仍是扁平值。原先的 `send` 在构造 `Envelope` 时隐式复制变长形参，违反 §4.1。即使调用者传入副本，包内这一步仍会失败。新增的 `send_copy` 和 `publish_copy` 从本地变量借用数据，在构造信封时显式复制。这样保留了原接口接收定长字面量的能力。

### 同机对照

```sh
python3 -I bench/workpool/messages.py --exe build/bit --verify
python3 -I test/thread_diagnostics.py --exe build/bit
python3 test/user_contract.py --exe build/bit
python3 test/user_service.py --exe build/bit
python3 test/user_packages.py --exe build/bit
```

[驱动](../../bench/workpool/messages.py)复制九个本地工程，仅替换 `userd` 的入口，使用空缓存和原锁离线构建。[测量程序](../../bench/workpool/messages.goose)调用实际的 `route::decode`，输入为 JSON 转义后的 `A李` 或 128 个 ASCII 字节，版本为 1。定长路径直接发送 `work::Request`。变长路径把同样的字段和实际姓名装入自有值，接收后还原请求。序列化路径对整个定长请求使用 `to_bytes` 并以 `from_bytes` 校验和还原，保留容量和编码前缀。此格式只用作同一程序内的对照。

单个常驻工作线程检查字段，模拟版本加一的成功回执。三条路径都返回 180 字节的 `work::Response` 信封。每次从提交前计至完成票据并核对回复，含格式转换和进度唤醒。每次只处理一项，计时不含 JSON 解析、HTTP、SQLite 或启动和停止。真实写入、回滚、重启和丢失回复由服务回归另测。

macOS arm64，`local-421544c0`，运行时 `fc8df77b0efe`，Clang 21 原生 `-O2`。每组按三种路径的六种排列各跑一轮，每个进程预热 200 次后记录 4,000 次。下表取各轮指标的中位数，RSS 由 `wait4` 读取，覆盖整个进程。吞吐以整轮实际耗时计算。

| 姓名字节 | 请求路径 | 请求字节 | 队列往返复制字节 | 峰值载荷字节 | 峰值 RSS 字节 | P50 / P95 微秒 | 往返次数/秒 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 4 | 定长 | 187 | 734 | 187 | 2,277,376 | 4.5 / 57.5 | 38,557 |
| 4 | 变长副本 | 66 | 492 | 180 | 2,285,568 | 5.5 / 119 | 18,210 |
| 4 | 序列化 | 193 | 746 | 193 | 2,277,376 | 6 / 44.5 | 35,611 |
| 128 | 定长 | 187 | 734 | 187 | 2,244,608 | 5 / 98 | 25,158 |
| 128 | 变长副本 | 190 | 740 | 190 | 2,260,992 | 5.5 / 53.5 | 40,003 |
| 128 | 序列化 | 193 | 746 | 193 | 2,244,608 | 4.5 / 84 | 32,791 |

`bytes_of` 测量单个信封的元素区，含标签和票据。[入队](../../src/runtime/runtime_threads.h)在加锁前分配节点并复制载荷，锁内检查上限并发布，满时释放刚分配的节点。[出队代码](../../src/codegen_builtins.h)向接收方复制并释放节点。三种方式成功往返都发生四次队列边界复制，总字节为两倍的请求与回复之和。上一节点在发送下一条消息前已释放，所以峰值载荷取二者较大值，不含节点头、分配器和线程栈。局部构造、编解码及编译器临时副本只在耗时和进程内存中体现。

短姓名让队列往返少复制 242 字节，峰值载荷只降 7 字节。满长时多复制 6 字节。调度负载使尾延迟波动，未观察到稳定的吞吐优势。当前结果支持按数据表达需要选用新接口。若真实服务在更大消息或多并发下反复出现可归因于复制的内存或延迟瓶颈，再用同一方法评估专门的所有权移交协议。

### 所有权与同步边界

| 路径 | 可见性和释放者 | 验证 |
| --- | --- | --- |
| 已接纳的值复制 | 发送方保有原值，队列锁保护节点的发布和取出。接收线程持有独立数据。进度通知只负责唤醒，票据决定回复能否交付。 | [双向测试](../../examples/workpool/tests/owned_test.goose)先复用原存储再放行工作线程，并在发布后修改回复原值。两端仍读到 `Alice`。 |
| 试图移交独占缓冲区 | `slice_pool.take_slice` 的线性声明约束归还义务。池内的旧视图可以看到复用后的 `other`，单独转移归还义务无法消除视图。 | `qput(take(owner))` 在 `Payload.data (linear u8[:])` 被拒，无运行数据。归还后读原线性变量、二次归还、发送旧视图分别在读取、释放参数及 `qput` 处被拒。 |
| 传递共享引用 | 只读借用也可能随解析缓冲区失效。允许多方写入还需要约定互斥、可见性和最后一个访问者退出的时机。 | 返回局部视图在返回表达式被拒。可写切片在工作线程参数 `Record.name` 被拒。池状态由执行器单独修改，SQLite 会话由工作线程单独管理。 |

[诊断回归](../../test/thread_diagnostics.py)覆盖跨文件位置、修正后清除诊断和旧资源绑定。[工作池行为表](../../examples/workpool/README.md#发送变长数据)说明拒收、取消和关闭。若未来增加移交，成功时必须能排除旧别名，失败要能交还原所有者，关闭和迟到回复也要有唯一回收方。当前消费者能靠独立副本和线程内状态完成操作，不需要新的共享可变对象或 ABI。

### 复审与复验

在 `b8ef46bc` 让线程在第一次取件前中止。执行器结清 1 号票并回收线程后，替代线程收到的仍是 1 号请求，2 号留在队列中。检查回复票号无法撤销工作线程已产生的副作用。参照 [Tokio 1.48 的接收端关闭顺序](https://github.com/tokio-rs/tokio/blob/tokio-1.48.0/tokio/src/sync/mpsc/mod.rs#L28-L45)，区分已发布的回复和不应再执行的输入。Sunbit 的类型队列与进程同寿命。执行器先取最后的回复并结清票据，调用 [join_mailbox](../../examples/workpool/README.md#异常退出和替换) 等到唯一接收方退出，随后丢弃旧输入和停止标记，最后才能复用邮箱。定长和变长输入走同一套回收规则。原 `join` 接口缺少邮箱类型信息，无法独立清理队列。

基准改用显式类型参数指定邮箱，省去构造只用于推断类型的示例值。复测六组消息的尺寸与表中一致。驱动在输出前验证全部项目的锁文件集合、各路径的布局关系和样本的类型与计时范围。[CPython 3.14 的 Popen 上下文退出](https://github.com/python/cpython/blob/v3.14.0/Lib/subprocess.py#L1101-L1135)对键盘中断只短时等待，故驱动在异常和超时时主动终止并回收测量子进程。[驱动测试](../../bench/workpool/check_messages.py)会实际中断等待并检查子进程已经回收。

### 参照和兼容性

- [Rust 1.90 的 Send 和 Sync](https://github.com/rust-lang/rust/blob/1.90.0/library/core/src/marker.rs#L505-L535)区分值迁移与引用共享。[Arc 的说明](https://github.com/rust-lang/rust/blob/1.90.0/library/alloc/src/sync.rs#L112-L132)和 [Tokio 共享状态教程](https://tokio.rs/tokio/tutorial/shared-state)说明共享寿命与访问同步需要分别处理。Sunbit 这里没有可直接复用的跨线程共享字节所有者。
- [Tokio 1.48.0 的 try_send](https://github.com/tokio-rs/tokio/blob/tokio-1.48.0/tokio/src/sync/mpsc/bounded.rs#L897-L912)在满或关闭时带回原值。[Go 1.24.0 的有缓冲通道](https://github.com/golang/go/blob/go1.24.0/src/runtime/chan.go#L222-L228)复制元素到槽位。Sunbit 的 `qput` 在拒收时返回布尔值，原值一直在调用方，元素还要通过扁平性检查。
- [Tree Borrows，PLDI 2025](https://iris-project.org/pdfs/2025-pldi-treeborrows.pdf)研究指针别名的访问权限。这里独立测试旧视图在原存储复用后的行为，继续遵守 [Sunbit 的池契约](../../stdlib/slice_pool.goose)。

macOS arm64 以 `3f07e6bd` 的九个工程依次验证原版、只替换工作池源码、恢复原版。每次使用独立缓存和旧锁，`userd` 离线测试、构建和回环创建及读取均通过，九份锁逐字节一致。原有 `userd` 在两个优化级别的生成 C 也与修改前一致。选择新接口的消费者回退前须先恢复旧的消息类型和调用。

macOS arm64 与 x64（Rosetta）通过 29 个拒绝用例、2 个修正用例及 JIT 和原生 `-O0/-O2` 工作池测试。Windows x64（MSVC）与 Ubuntu 22.04 WSL x64（GCC）使用同一编译器生成的两档 C 代码，链接各自平台随包提供的异步库，两个工作池测试各运行三次，逐次检查退出码、标准输出和标准错误。后两端只测原生行为，性能数据仅取自 macOS arm64。

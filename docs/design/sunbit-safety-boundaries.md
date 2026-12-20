# Sunbit 0.1 的资源、线程与 C 借用

下面五种情况分别说明程序在哪一步得到保护，以及调用者还要保证什么。在仓库根目录执行 `python3 test/safety_boundaries.py --exe build/bit`。脚本用 `bit check --diagnostics json` 核对九处诊断，编译临时 C 共享库，再在 JIT 和原生的 `-O0`、`-O2` 执行八个正例。[验收脚本](../../test/safety_boundaries.py) · [Multica SUNB-37](https://multica.ai/sunbit/issues/01a25f16-a1b9-7988-9e62-7a4f0a647892)

| 情形 | 检查阶段和可观察结果 | 调用者或实现者的责任 |
| --- | --- | --- |
| 两次消费同一变量 | 类型检查在第二次消费处拒绝。普通线性值在第 7 行第 54 列报错，文件 Reader 在第 6 行第 22 列报错 | 普通线性参数可以消费变量。文件、套接字等名义资源用 `take` 显式移交，通过对应库的借用接口访问 |
| 持有文件跨过 `await` | 类型检查要求先拆开资源组合，再为每个活过暂停点的 Reader 登记关闭。显式等待的两个违规程序段分别在第 9 和 17 行报错。[冷帧与隐式等待的反例](../../test/errors_tc/async_bundle_scope.goose)分别指向形参和任务组右花括号 | 在每个成功取得资源的分支安排清理。第二次打开失败时，仍需关闭第一个文件 |
| 向工作线程移交数据 | 类型检查拒绝非扁平的线程参数和队列元素。运行时在错误的执行器上等待任务观察键时返回 `Failed { -1 }` | 通过类型化队列发送可复制的扁平消息，保留任务所属作用域，在原执行器执行 `join` |
| 保存外部库的借用地址 | C 函数返回的 `u64` 可以复制。编译器无法从地址推断外部库允许读取到何时 | 在地址有效时复制数据，或由包装器在给出地址前检查借用是否有效。外部对象的析构、线程亲和性及回调注销遵照该库的契约 |
| C 库保存回调和上下文 | 运行时拒绝通过 C 符号重入正在执行的 Sunbit 程序。启用线程的程序还会拒绝从其他线程进入导出函数 | 让回调留在 C 侧，按票号复制结果。先停止接收新回调，等已进入的回调退出后再释放上下文 |

## 普通线性值和名义资源

普通 `linear T` 跟踪变量的消费义务。`trusted fn` 可以建立、解除这个义务，其实现者要使实际的取得与释放相符。若底层类型是整数，把整数值拷入普通变量并不会转移这个义务。正例最后用 `live` 和 `windows` 两个计数验证归零。[普通线性值](../../test/typing/linear_values.goose) · [重复消费](../../test/errors_tc/linear_consumed_twice.goose) · [线性检查器](../../src/typecheck_linear.h)

`linear file::Reader` 有库声明的资源身份。打开成功才产生 Reader，读取只作短借用，关闭会消费它。用户不能把普通整数、引用或同形结构当作 Reader。移动组合后应使用新绑定，整个组合按字段顺序拆开一次。标记为 `u64` 的外部地址仍遵循 C 接口的约定。[文件 API](../../stdlib/file.goose) · [名义资源检查器](../../src/ownership.h) · [再次关闭反例](../../test/errors_tc/file_reader_flow.goose) · [组合与拆开](../../test/stdlib/host_handle_bundle.goose)

## 提前返回与取消

`defer` 按登记的反序执行。同步的句柄跟踪对第二次打开失败记录 `+a -a`，提前返回与正常完成均记录 `+a +b -b -a`。协程用例在虚拟时钟中途取消等待，返回 `Cancelled { 2 }`，并报告两个关闭调用的返回码 `0 0`。调换两个关闭动作的登记顺序也会调换其执行顺序。操作系统仍可能报告关闭失败，调用者须处理有意义的错误码。[关闭跟踪](../../test/expected/host_handle_bundle.trace) · [协程取消与恢复](../../test/codegen/async_bundle_cleanup.goose) · [遗漏清理的反例](../../test/errors_tc/async_bundle_obligations.goose)

## 跨线程传值

队列样例在四个生产者结束后收到 800 条消息，求和为 79600。线程参数与队列元素须满足扁平类型规则。任务观察键本身可以装进消息，但运行时只允许所属执行器观察它。样例中工作线程收到失败，原执行器随后仍能取得 `Completed { 42 }`。通过 C API 共享可变存储或安排异步回调时，调用者还须保证同步和回调数据的存活期。[队列正例](../../test/threads/queue_producers.goose) · [线程参数反例](../../test/errors_tc/linear_thread_parameter.goose) · [队列反例](../../test/errors_tc/linear_queue.goose) · [跨执行器观察](../../test/threads/async_observer_domain.goose)

## 外部指针与复制

`ffi::cstr` 要求地址可读且字符串以 NUL 结束；`ffi::bytes` 要求整个给定区间可读。向接收缓冲区追加的两种接口遇到空地址返回 false。有效地址复制出的 Sunbit 字节可以在 C 借用到期后继续使用。`dbtables` 在数据库连接有效时复制错误消息，因为后续 SQLite 调用可能覆盖这个缓冲区。查询返回的列数据也有自己的失效时点。[FFI 标准库](../../stdlib/ffi.goose) · [dbtables](../../examples/dbtables/main.goose) · [SQLite 错误消息](https://sqlite.org/c3ref/errcode.html) · [SQLite 列值生命周期](https://sqlite.org/c3ref/column_blob.html)

测试包装器用递增的编号标识每次借用。更新消息后查询旧标识、关闭后查询现标识，均返回空地址。用例输出 `first second 1 1 2`，依次为两份副本、取得数、释放数和拒绝数。这里的过期检测由示例 C 包装器实现。传入任意非零地址时，标准库无法查询其所有者。[C 包装器](../../test/runtime/fixtures/ffi_message_lifetime.h) · [Sunbit 调用](../../test/runtime/fixtures/ffi_message_lifetime.goose)

## C 库保存回调和上下文

2026-12-20 · [SUNB-113](https://multica.ai/sunbit/issues/01a27d3b-e7bd-7621-ae67-228c21735045)。[tlsecho 的绑定](../../examples/tlsecho/tls/backend/client.c)在创建会话时把收发函数和 `client *` 交给 Mbed TLS 4.1.2。[注册实现](https://github.com/Mbed-TLS/mbedtls/blob/mbedtls-4.1.2/library/ssl_tls.c#L1500-L1510)保存它们，[记录层](https://github.com/Mbed-TLS/mbedtls/blob/mbedtls-4.1.2/library/ssl_msg.c#L2082)在后续操作中调用它们。会话跨 `await` 存活，实际回调在 `sunbit_tls_step` 持锁期间同步执行。绑定把等待网络的工作交还执行器，C 侧持有有界缓冲区。释放会话使票号失效。

运行[真实 TLS 用例](../../test/runtime/fixtures/tls_sessions.goose)时，先取消同时请求中的一个，另一个收到 `second`。在两个会话关闭后，依次开启三个新会话。每次都用两张旧票号尝试复制响应、输入数据和重复释放。三种操作均应返回 `invalid`（-11），输出哨兵保持原值，新会话照常处理限额，关闭后存活数归零。已复制的 `second` 仍可读。[构建和复验步骤](../../examples/tlsecho/README.md)

### 可以跨线程触发的绑定范例

[C 测试库](../../test/runtime/fixtures/ffi_callback_lifetime.c)和 [Sunbit 调用方](../../test/runtime/fixtures/ffi_callback_lifetime.goose)把异步交错单独做成可复验用例。运行本页开头的命令即可。测试库只允许一个注册项和一个在途回调，使用 pthread 或 Windows 条件变量安排顺序，无需根据休眠时长猜测回调进度。

1. 所有者调用 `cb_open`。模拟注册失败时，已取得的上下文由 C 侧当场释放。成功时返回新票号，排队的事件只携带票号和数据副本。
2. 工作线程调用 `cb_emit`，在锁内核对票号并标记在途，离开锁后调用已保存的 C 函数。嵌套投递返回忙碌（-2），工作线程试图注销或所有者自行投递返回线程错误（-3）。
3. 回调把借来的字节复制到 C 存储。所有者通过 `cb_read` 在同一把锁下核对票号和数据版本并复制到自己的变量。第二次更新后，读第一版本返回失效（-1），输出保持原值。C 侧不保存输出地址。
4. 第三次回调在测试屏障处暂停。所有者等到 `cb_wait` 返回后调用 `cb_cancel`，立即拒绝读取、迟到事件和再次注销。此时提前释放返回忙碌。`cb_drain` 放行并等待回调退出，该回调返回取消（0），不再发布数据。所有者等工作线程结束，再调用 `cb_release`。旧票号在释放后和下一轮均失效。

两轮依次输出 `41 42 2 2 3 3` 和 `41 42 4 4 6 6`。前两列是释放后仍可用的字节，后四列是累计取得、释放、进入回调及拒绝重入的次数。一次注册失败和一次正常关闭各释放一个上下文。若真实库把裸指针放进待执行的事件，必须按该库契约先排空这些事件，不能在指针失效后再解引用来检查票号。

### 选择和兼容范围

[规范 §7.11](../goose_spec.md) 只允许 C 宿主在两次调用之间、在初始化线程上通过 C 符号调用导出函数。[主线程重入](../../test/codegen/export_callback.goose)和[工作线程重入](../../test/threads/export_from_worker.goose)都在运行时拒绝。[外部宿主](../../test/threads/host_exit.c)另用系统线程在 `goose_init` 返回后调用 `bump`，验证使用线程的程序会单独报告线程归属错误。

包内方案每次投递需要同步和复制，绑定作者还须为具体库实现注销、排空和析构。它能覆盖当前 TLS 消费方，无需修改语言、运行时 ABI、项目锁或现有调用代码。若出现必须从任意外部线程同步进入 Sunbit、或复制开销已有实测瓶颈的绑定，再评估新的语言契约。届时需定义执行栈、线程归属、取消与异常传播，仍需外部库提供对象失效的明确时点。

设计对照包括 [Rustonomicon 的异步回调](https://doc.rust-lang.org/nomicon/ffi.html#asynchronous-callbacks)、[libuv 1.51.0 的关闭通知](https://github.com/libuv/libuv/blob/v1.51.0/docs/src/handle.rst#L130-L141)和 [SQLite 函数注册](https://www.sqlite.org/c3ref/create_function.html)。SQLite 的 `sqlite3_create_function_v2` 在注册失败时也会调用已提供的析构函数，调用方再次释放会造成重复销毁。每个库都要单独确认这一点。[Tokio 对异步缓冲区所有权的讨论](https://tokio.rs/blog/2021-07-tokio-uring)说明了把缓冲区交给操作直到完成的方式。v1 更广泛的引用失效和共享同步规则仍待界定，可对照 [Rust Reference](https://doc.rust-lang.org/reference/behavior-considered-undefined.html) 和 [PLDI 2025 Tree Borrows](https://plf.inf.ethz.ch/research/pldi25-tree-borrows.html)。

**本轮复验**　macOS arm64 与 x64（Rosetta）用 `local-421544c0` 的 `bit` 跑完本页脚本。arm64 另通过真实 TLS、SQLite、动态外部库和包生命周期回归。Windows x64（MSVC）与 Ubuntu 22.04 WSL x64（GCC）用同一编译器生成的独立 C 源码，在关闭优化和二级优化下运行回调库及三种宿主入口，逐项核对输出、错误及退出码。这两端只复验了原生路径。

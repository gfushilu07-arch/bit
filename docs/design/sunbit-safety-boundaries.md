# Sunbit 0.1 的资源、线程与 C 借用

下面四种情况分别说明程序在哪一步得到保护，以及调用者还要保证什么。可在仓库根目录执行 `python3 test/safety_boundaries.py --exe build/bit`。脚本用 `bit check --diagnostics json` 检查原始源码的位置和错误内容，再在 JIT 和原生的 `-O0`、`-O2` 执行七个正例。[验收脚本](../../test/safety_boundaries.py) · [Multica SUNB-37](https://multica.ai/sunbit/issues/01a25f16-a1b9-7988-9e62-7a4f0a647892)

| 情形 | 检查阶段和可观察结果 | 调用者或实现者的责任 |
| --- | --- | --- |
| 两次消费同一变量 | 类型检查在第二次消费处拒绝。普通线性值在第 7 行第 54 列报错，文件 Reader 在第 6 行第 22 列报错 | 普通线性参数可以消费变量。文件、套接字等名义资源用 `take` 显式移交，通过对应库的借用接口访问 |
| 持有文件跨过 `await` | 类型检查要求先拆开资源组合，再为每个活过暂停点的 Reader 登记关闭。显式等待的两个违规程序段分别在第 9 和 17 行报错。[冷帧与隐式等待的反例](../../test/errors_tc/async_bundle_scope.goose)分别指向形参和任务组右花括号 | 在每个成功取得资源的分支安排清理。第二次打开失败时，仍需关闭第一个文件 |
| 向工作线程移交数据 | 类型检查拒绝非扁平的线程参数和队列元素。运行时在错误的执行器上等待任务观察键时返回 `Failed { -1 }` | 通过类型化队列发送可复制的扁平消息，保留任务所属作用域，在原执行器执行 `join` |
| 保存外部库的借用地址 | C 函数返回的 `u64` 可以复制。编译器无法从地址推断外部库允许读取到何时 | 在地址有效时复制数据，或由包装器在给出地址前检查借用是否有效。外部对象的析构、线程亲和性及回调注销遵照该库的契约 |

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

本轮补充 0.1 源码可复验的行为，沿用现有语法和 ABI。v1 仍需界定更广的引用失效规则、可重入的外部回调以及共享内存同步。Rust Reference 的未定义行为分类和 PLDI 2025 的 Tree Borrows 提供了描述别名假设的参照；Sunbit 的上述检查范围以自己的用例为准。[Rust Reference](https://doc.rust-lang.org/reference/behavior-considered-undefined.html) · [Tree Borrows](https://plf.inf.ethz.ch/research/pldi25-tree-borrows.html)

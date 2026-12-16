# 在协程中等待工作线程退出

2026-12-16 · [SUNB-92](https://multica.ai/sunbit/issues/01a278bc-685a-702b-9f01-9b0c1eccfa90) · Sunbit 0.1 源码验证，Goose 基线 `052dc6ff`。

## 选择与边界

[复现实验](../../bench/logstore_wait/stall.goose)用另一个 SQLite 连接执行 `BEGIN EXCLUSIVE`。读方报告开始后，持锁线程收到健康检查信号才回滚，另有 500 ms 看门狗防止死锁。读连接的忙等待上限为 5 s。同步查询占用执行器时，已经就绪的健康检查只能在看门狗放锁后执行。改在工作线程查询时，两种等待方式均能在放锁前完成健康检查，最终计数均为 2。

定时调用 `qpoll` 在成功路径可行，但会反复唤醒，且受控中止的线程可能根本没有发布消息。为此给 `io` 增加一个公开接口 `await io::wait_thread(id)`。阻塞工作仍由程序显式放到线程上。限流、请求编号与结果队列由应用决定，标准库没有引入线程池或 SQLite 依赖。原有同步 API 与工程锁不变。升级时整体更新 `bit`、`stdlib` 与 `tcclib/async`。

- [Tokio 1.48 的阻塞任务队列](https://github.com/tokio-rs/tokio/blob/tokio-1.48.0/tokio/src/runtime/blocking/pool.rs)与[取消说明](https://docs.rs/tokio/1.48.0/tokio/task/fn.spawn_blocking.html)区分排队任务与已开始的调用。这里在启动之前限制队列，超时后继续持有执行许可直到工作实际结束。
- [CPython 3.14 的线程安全回调](https://github.com/python/cpython/blob/v3.14.0/Lib/asyncio/base_events.py)把执行交还事件循环。Sunbit 复用随包提供的 libuv 1.53.0，核对了 [Unix](https://github.com/libuv/libuv/blob/v1.53.0/src/unix/async.c) 和 [Windows](https://github.com/libuv/libuv/blob/v1.53.0/src/win/async.c) 的实现。[多次通知可以合并](https://docs.libuv.org/en/v1.x/async.html)，因此事件只表示需要检查状态，结果另存。
- [Tokio 调度器设计](https://tokio.rs/blog/2019-10-scheduler)讨论跨线程唤醒的开销。[Guo 等在 NSDI 2025 的研究](https://www.usenix.org/system/files/nsdi25-guo.pdf)考察依赖用户中断的抢占调度。这里需要在各平台保留 SQLite 调用的线程归属和清理顺序，选用协作等待。

## 退出、取消与回收

1. 执行器检查线程编号和 I/O 预算。首次检查时线程已经退出，就经过一次取消检查点再读取结果，无需创建事件循环或分配请求。仍在运行时，创建一次性事件并在工作线程表的锁下复查。期间已退出就自行通知，否则将观察记录挂在该工作线程上。记录位于地址稳定的 I/O 请求中，任务表扩容不会使它失效。
2. 工作线程完成清理、登记退出结果，在同一把锁下发送通知。只有执行器线程会验证根、任务编号和等待序号并恢复任务。取消也使用同一事件，收到确认后在锁下解除登记再关闭事件。多个等待者彼此独立。
3. 正常返回得到 `true`，受控中止得到 `false`，`thread_wait(id, message)` 仍能取一次消息。等待自身、未签发的编号和虚拟时钟返回 `task::CLOSED`，I/O 预算耗尽返回 `task::CAPACITY`。调用方须避免线程相互等待。
4. [实验调度代码](../../bench/logstore_wait/dispatch.goose)使用一个执行位置和一个排队位置。每个启动的作业新建工作线程，复制路径和请求编号，连接和语句都在该线程内打开和关闭。结果通过有界的类型队列返回。`channel` 仍限于同一根执行器。
5. 排队取消立即移除作业。运行中取消仅释放逻辑位置，旧工作线程退出后才启动队首。交付时同时核对位置和本批递增编号。停机先拒绝新请求、撤销排队请求，再收回运行中的结果。测试中 7 次接纳对应 7 次释放，启动和收回各 5 次，其中包括一次受控失败，两份迟到结果被丢弃。生产者若无限阻塞，取消等待也无法保证生产者按时退出。

观察者本身也可能是受控工作线程。中止会跳过 `task::run` 的正常退出路径，因此运行时在回收线程存储前排空其根执行器并撤销登记。macOS 上让 32 个观察者先后中止，保持被观察者运行，用 `lsof` 检查进程，残留的 `kqueue` 从 32 个降到 0 个。此路径清理执行器持有的资源，不会继续执行应用代码或补跑用户的 `defer`。

### 复审记录

在 `8979db85` 上令宿主拒绝创建事件循环，新执行器观察已经退出的线程仍报容量不足。参照 [Tokio 1.48 的结果读取](https://github.com/tokio-rs/tokio/blob/tokio-1.48.0/tokio/src/runtime/task/harness.rs) 和 [CPython 3.14 对已完成任务的处理](https://github.com/python/cpython/blob/v3.14.0/Lib/asyncio/tasks.py)，把已发布结果与需要登记的等待分开。测试同时验证仍在运行的目标会报告宿主故障，零配额和取消仍生效。观察记录保存指向它的链接，取消时在锁内直接摘除，工作线程退出前也逐项摘除，避免重复扫描整个线程表和等待链表。

原实验在读方发出开始信号后就允许放锁。现在先在同一读连接上执行查询并断言 [SQLITE_BUSY](https://sqlite.org/c3ref/busy_timeout.html)，确认[排他锁](https://www.sqlite.org/lockingv3.html)已实际阻止读取，再设置等待期限、发信号并重试。这样即使健康检查抢先运行，实验也不会遗漏锁冲突。

## 本机复验

在仓库根目录使用同次构建的编译器。去掉 `--measure` 仅运行正确性测试。传入 `--root` 可指定已解包的发行目录。若在含此脚本的解包目录中运行，将 `build/bit` 换成 `./bit` 即可。

```sh
python3 test/logstore_wait.py --exe build/bit --measure
```

[脚本](../../test/logstore_wait.py)将工程和两个路径依赖复制到隔离目录，离线重建锁并核对字节。JIT 和原生各运行 `-O0`、`-O2`。另见[多观察者与取消](../../test/async_io/thread_wait.goose)和[登记与退出竞态](../../test/runtime/runtime_task_io.c)。

macOS arm64 本机原生 `-O2`。SQLite 对 258 行做带索引的筛选计数，文件负载读取 8192 字节。两种方式按轮交替先后，每组 4 轮，每轮 200 次。吞吐按总次数除以总耗时，延迟从接纳算到交付，包含排队和创建线程，分位数取合并样本的向上取整名次。另在工作线程中人为延迟 100 ms，统计定时恢复后仍未取得回复的次数，表中为四轮中位数。这个计数只覆盖应用空轮询，未测操作系统总唤醒次数。

| 负载 | 等待 | 空轮询 | 次/秒 | P95 ms | P99 ms | 排队峰值 | 释放请求 / 收回线程 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| SQLite | 1 ms 轮询 | 79.5 | 634.9 | 5.290 | 8.101 | 1 | 800 / 800 |
| SQLite | 退出事件 | 0 | 2315.8 | 2.717 | 4.249 | 1 | 800 / 800 |
| 文件 | 1 ms 轮询 | 68 | 559.4 | 6.299 | 8.472 | 1 | 800 / 800 |
| 文件 | 退出事件 | 0 | 5217.8 | 0.963 | 1.857 | 1 | 800 / 800 |

表中数据来自本地打包后复验，运行时标识为 `7aabc5a0d288`。早一轮开发构建的 SQLite 退出事件为 1455.9 次/秒、P99 为 5.950 ms，说明短作业的测量波动较大。两轮均消除了定时空轮询。这些结果只适用于上述小负载和单工作线程上限。CI 只检查行为、计数和资源归属，不设吞吐、延迟门槛。

## 常驻线程的结果通知

2026-12-16 · [SUNB-102](https://multica.ai/sunbit/issues/01a27d39-cde4-72e8-8a10-98bad621971c) · 运行时 `fc8df77b0efe`。

让工作线程写出结果并等待确认。旧的 `wait_thread` 要等线程退出，消费端等不到结果就不能给出确认。`qget` 会阻塞执行器，`channel` 限于同一根，轮询又引入定时唤醒。参考 [SQLx 0.8.6 的工作线程](https://github.com/launchbadge/sqlx/blob/v0.8.6/sqlx-sqlite/src/connection/worker.rs)分离消息和通知，复用已有 [libuv 1.53 的异步事件](https://github.com/libuv/libuv/blob/v1.53.0/docs/src/async.rst)及取消确认路径。没有新增宿主依赖或改变驱动结构。

工作线程成功入队后调用 `io::notify_progress()`。每个观察者独立保存游标，从零开始，先取 `await io::wait_progress(id, seen)` 再排空消息。先排空再刷新游标会漏掉两步之间的结果。事件可以合并，游标可以跳过多个值；退出时返回零，仍需排空最后一批并核对退出状态。线程表锁保护进度值和两条观察链。进度只唤醒进度观察者，退出同时唤醒两条链。游标不跨线程复用。停止和超时仍需调用方收回工作线程。

[可重跑的测量](../../test/logstore_wait.py)沿用上节命令。`progress` 在单个常驻线程交替执行 16 次 SQLite 和 16 次文件摘要。每次都要等执行器收到结果后才发下一条，首次额外等待 200 ms。macOS arm64 原生 O0/O2 分别用时 216.16/216.32 ms，从入队前采样至执行器观察的中位时间为 5/7 微秒，整个子进程 CPU 为 10/20 ms（含实际计算及启动，计时粒度 10 ms）。空闲时没有应用轮询。JIT 与原生均核对结果。[宿主模拟](../../test/runtime/runtime_task_io.c)强制在登记中间发布，[并发用例](../../test/async_io/thread_progress.goose)覆盖两次观察、取消、受控中止及根释放。

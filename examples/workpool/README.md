# 有界工作池

[Sunbit 0.1 · SUNB-103](https://multica.ai/sunbit/issues/SUNB-103) · 独立源码包。一个真实执行器持有调度状态，1 至 4 个常驻工作线程，另有 0 至 16 个等待位置。应用决定工作函数和每项数据的大小。只跨线程传递自包含的值，数据库连接和语句留在打开它们的线程。

- 每个池使用不同的正整数标识。每个工作线程用不同的空结构体作为邮箱类型参数，同一进程内不要复用活动邮箱的类型。进程的类型队列按完整类型区分，单独改变字段值无法隔离两个消费者。[测试](tests/pool_test.goose)让两个池同时发送同一编号、相同类型的内容。
- 在执行器上调用 `create`、`bound` 和 `attach`。调用 `submit`，编号为零表示拒绝。按返回的槽位存放输入，立即对空闲线程调用 `dispatch` 和 `send`。调度按接纳序号取最早的待办，分配前的输入仍在执行器上。执行中的调用即使超时也继续占用槽位和线程。队列计数只在一次同步调度完成后观察。
- 工作线程用 `receive` 取任务，`publish` 先写回复再发进度。执行器等 `io::wait_progress`、取 `result`，按池、请求号、位置、代际和线程核对后调用 `complete`。重复或过期回复不会释放当前许可。进度为零时应先排空结果，无结果时按任务失败或结果未知处理，回收线程后才可替换。每个邮箱至多一个工作请求、一个停止标记和一个回复。
- `cancel` 立即撤销排队项，执行中只标记放弃。调用 `close` 后停止接纳，待办全部撤销。向每个活动线程发送空票，收齐当前回复和退出状态后检查 `drained`。同步 `join` 只能在确认线程退出后或在执行器外执行。宿主调用不返回时，停机也可能无限等待。

选择依据见 [Tokio 1.48 阻塞任务](https://github.com/tokio-rs/tokio/blob/tokio-1.48.0/tokio/src/task/blocking.rs)和[协作调度的限制](https://tokio.rs/blog/2020-04-preemption)。运行时仅需[已有进度通知](../../docs/design/sunbit-thread-wait.md)，调度和邮箱由这个包实现。[userd](../userd/work.goose)和[双负载程序](../../bench/workpool/main.goose)是独立消费者。

## 发送变长数据

定长输入和回复沿用 `send` 和 `publish`。若消息包含自己持有的 `u8[]`，用 `send_copy` 和 `publish_copy`。传入已绑定的变量，函数只在构造消息时借用它。调用前先验证长度。邮箱限制条数，应用仍需限制每条的大小。

```goose
struct Profile { id: i64, name: u8[] }
struct Writer {}
fn send_name(t: workpool::Ticket, text: const u8[:]) {
    assert(text.len <= 128);
    let input = Profile { id: t.id, name: text };
    workpool::send_copy(Writer {}, t, input);
}
```

这里的 `text` 在本线程复制进 `Profile.name`。工作线程拿到独立副本。不能直接把字段改成借用切片、共享引用或线性资源。

两端须使用相同的消息类型。如果输入和回复都是 `Profile`，用 `bound<Writer, Profile, Profile>()` 设定容量，工作线程调用 `receive<Writer, Profile>()`，执行器调用 `result<Writer, Profile>()`。这样无需为指定类型而构造数据。原有按示例值推断类型的调用仍可用，变长示例须传新构造的值或 `copy(value)`，直接传变量可能推断为借用。见[双向复制与存储复用](tests/owned_test.goose)。

| 事件 | 数据和票据的归属 |
| --- | --- |
| 提交被拒 | `submit` 返回零号票。执行器保留输入，不发送。 |
| 底层队列已满 | `qput` 返回假并释放临时节点，调用方仍拥有原值，可稍后重试。四个发送接口都断言投递成功，只用于已分配的工作和约定的停止标记或回复。 |
| 接收和回复 | `receive` 取走请求副本。工作线程先入队回复，再通知进度。执行器取 `result` 并核对票据与进度后调用 `complete`。原值可在发送返回后修改。 |
| 取消 | 待分配的输入由执行器撤销。运行中的任务保留物理位置，迟到的回复仍要取出并以 `Discarded` 结清。取消不能撤回已提交的数据库写入。 |
| 关闭 | `close` 拒收新任务并取消未完成的票据。用同类型数据随零号票发送停止标记，处理最后一份回复，回收各线程及其邮箱，核对 `drained`。 |

## 异常退出和替换

进程内的类型队列在线程退出后仍保留消息。工作线程可能在取件前中止，也可能刚发完回复就退出。在复用同一组邮箱前，按以下顺序处理。

1. 进度为零表示已观察到退出，仍须调用 `result`。已发布的回复照常核对，无回复时把业务结果视为未知。有活动票时用该票和零进度调用 `complete`。`Delivered` 表示票据仍有效，业务是否成功取决于回复。
2. 在旧线程退出、活动票已结清后调用 `join_mailbox<Writer, Profile>(pool, lane)`，类型参数为标签和**输入**。它等待旧线程结束，再移除未读取的请求及停止标记。返回值沿用 `join` 的线程结果，受控中止返回假，也会清理输入。再次调用不会触碰已释放的邮箱。
3. 现在才可 `attach` 新线程并分配下一个任务。禁止自动重试结果未知的写入。原 `join` 只回收线程，适用于能保证输入已全部消费的调用。不要先调用 `join` 再调用 `join_mailbox`。

[退出与替换回归](tests/restart_test.goose)覆盖未取件、回复后退出、关闭时仍有两个输入，以及重复回收。

原有接口与锁文件仍可用。要在故障后复用邮箱，请将回收点迁移到 `join_mailbox`。回退旧包前先恢复旧收发调用，并停用失败后复用邮箱的路径，或在旧线程退出后显式排空输入。复制成本、同步边界及同机对照见[工作池消息测量](../../docs/design/sunbit-thread-diagnostics.md#工作池消息测量)。

## 本机测量

在仓库根目录运行。测量脚本使用 POSIX wait4。

~~~sh
bit test --project examples/workpool/bit.project --locked --offline
bit build --project bench/workpool/bit.project --locked --offline -O2 -o poolbench
python3 bench/workpool/measure.py --app ./poolbench
~~~

macOS arm64 原生 O2。每轮独立进程串行执行 400 次，交替先后，表中为四轮各项中位数。SQLite 每次单独打开数据库对 258 行查询，摘要读取 8192 字节。时间从提交前到收到结果，包含每次新建线程的成本。CPU 和 RSS 覆盖整个进程，包括常驻线程的启动和退出。线程数是每轮创建数。

| 负载 | 方式 | 线程数 | P50 / P95 / P99 微秒 | CPU 毫秒 | 峰值 RSS 字节 |
| --- | --- | ---: | ---: | ---: | ---: |
| SQLite | 逐次创建 | 400 | 324.5 / 1596 / 3449.5 | 152.75 | 3776512 |
| SQLite | 常驻 | 1 | 102 / 471.5 / 1254 | 56.29 | 3432448 |
| SHA-256 | 逐次创建 | 400 | 266 / 1085.5 / 1833.5 | 111.72 | 2334720 |
| SHA-256 | 常驻 | 1 | 87 / 453 / 1286 | 41.18 | 2293760 |

小任务的线程创建开销占比较高。长时间阻塞的调用仍需要独立限制并发和等待时间。测试只断言行为和资源平衡。

# projtest 的工程时限和文件时限

[SUNB-90](https://multica.ai/sunbit/issues/01a278bc-593c-76f9-a810-05019e08becb) · 2026-12-15 · [命令、退出码和完整报告](../../examples/projtest/README.md#两级时限)

## 旧版失效条件

在 macOS arm64 上用 [snapshot-6196c60](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281) 做了两次隔离试验。测试先创建启动标记，只有在调用者返回后才放行写入第二个标记。工程时限设为 1150 毫秒。

| 试验 | 工程结果 | 命令返回后还能写入 |
| --- | --- | --- |
| 现有 `projtest` 调用 `bit test --json` | `timed_out` | 否 |
| 临时将调用改成 `bit test --json=2 --timeout-ms 6000` | `timed_out` | 是 |

[工程测试驱动](../../src/project_test.h)只在有文件截止时间时走 `RunProcessUntil`。[POSIX 进程组](../../src/process_group.h)把每个受管命令放进新组。这样嵌套两层后，外层结束工程所在的组，内层文件已经在另一个组中。两次报告看起来一样，检查启动标记和退出后行为才能发现差别。

2026-12-21 的[嵌套进程回收](sunbit-dev.md#嵌套受管进程)让新版 `bit test` 在调用者退出时也能结束文件进程组。[反向时限测试](../../test/project_test_timeout.py)用 3 秒外层时限打断 30 秒文件时限，确认已启动的后代没有在放行后继续写入。旧版内层执行者仍受上面的限制。`projtest` 继续由一个执行者计算两级预算，避免给每次启动重新分配整份工程时限。

## 一个执行者负责两个时限

[逐文件执行](../../examples/projtest/timed.goose)由 `projtest` 负责，每次只用一层 `process::run_managed` 管理子进程。无需更改编译器、运行时或锁格式。未指定 `--file-timeout-ms` 时仍只调用一次 `bit test --json`，验证后原样转发格式 1。

1. 记录单调时钟起点和清单、锁的内容。通过 `bit test --locked --offline --list --json=2` 获取有序文件名。拒绝非法路径、重复值、乱序和不支持的格式。遇到旧编译器时保留其诊断并提示升级或去掉文件时限。
2. 每次只选择一个文件，使用 `--json=2` 及相同的锁定、离线参数。预算取文件上限和工程剩余毫秒数中的较小值。工程时间用尽或两者同时到期时，整份报告置空。文件单独超时则记录 `timeout` 和空退出码，随后继续执行。普通退出 124 仍是 `failed`。
3. 核对所选路径的原始字节、唯一条目、状态、退出码及计数。列举和文件执行后都比对清单和锁，文件超时也要检查。合并后先核对输出长度再写到标准输出。遇到不完整结果时继续下一个工程。
4. 工程级计时包括列举、每次启动和重新检查。在单独的 [`bit test --timeout-ms`](../packages.md#reading-a-json-test-report) 中，文件计时从应用检查和列举完成后开始。两个入口启动的工作量不同。进程组或 Windows 作业外的主动脱离进程，以及强制终止前已完成的外部写入，都不受回收保证。

## 2026-12-16 的快照复审

工程监督进程直接读锁时，若锁是没有写端的 POSIX 命名管道，打开它就会阻塞。用 600 毫秒工程时限复现，外部监控在 2 秒后仍需终止命令。对照 [CPython 3.14 拷贝文件前对 FIFO 的检查](https://github.com/python/cpython/blob/v3.14.0/Lib/shutil.py#L281-L283)与 [Go 1.25 文件系统的普通文件判定](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/fsys/fsys.go#L565-L577)，逐文件模式在每次快照前复用 `each_dir_entry` 核对两份文件类型，遇到非普通文件即报错并继续下一个工程。复核字节时最多读取原长度加一。类型核对和打开文件是两个操作，不保证抵御两者之间的并发替换。原有默认模式没有新增快照步骤。

列举报告只提供路径。含有执行状态、退出码、超时或计数的列举结果不再用于启动逐文件测试。锁缺失等工程错误保留其自身诊断。

## 取舍和复验

[Nextest 0.9.100](https://github.com/nextest-rs/nextest/releases/tag/cargo-nextest-0.9.100) 引入整场时限，其[逐测试执行模型](https://nexte.st/docs/design/how-it-works/)和[超时处理](https://github.com/nextest-rs/nextest/blob/main/site/src/docs/features/slow-tests.md)将执行及终止交给测试调度器。[Go 1.25 的回归](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/testdata/script/test_json_timeout.txt)同时核对测试超时和包的 JSON 失败结果。Sunbit 已有格式 2 和受管进程接口，可直接复用，无需第三方调度服务。参考 [ICSE 2024 关于超时测试不稳定性的研究](https://arxiv.org/abs/2402.05223)，这里以事件标记和最终状态检验清理，避免断言命令在某个精确毫秒返回。

在同一台 macOS arm64 机器，用 `snapshot-6196c60` 离线构建新版 `projtest` 并调用该版本 `bit`。一个工程包含 6 个空测试。每种模式预热一次后交替跑 5 次，默认模式中位数为 88.5 毫秒，文件上限 3000 毫秒时为 204.7 毫秒。逐文件模式启动 7 次 `bit test`，适用于需要隔离时限的工程。数据仅代表本机小样本。

```sh
python3 test/projtest_cli.py --exe build/bit --previous-exe previous/bit
python3 test/project_test_timeout.py --exe build/bit
python3 test/process_capture.py --exe build/bit
python3 test/release_rollback.py
```

第一条命令中的 `previous` 指已解包的 `snapshot-6196c60` 目录。三份临时工程模拟查询库、CLI 和服务。验证两个时限分别先到、多个文件耗尽同一总预算、原始路径字节、锁变更、后续测试及工程继续执行。真实文件系统不接受非 UTF-8 名称时，在 POSIX 上回放原始字节报告。新旧消费者与生产者交叉核对格式 1，新消费者显式开启逐文件时限后再对照两版生产者的格式 2。

# countd 如何限制在途连接

[SUNB-24](https://multica.ai/sunbit/issues/01a25a9f-a400-7264-8fe4-0078062c23d8)，2026-12-09。源码 `f21a4b7d` 中，一个已接受但未发送 EOF 的连接，让第二个仅发送四字节的客户端等了 3.001 秒才收到回复。

[Tokio mini-redis](https://github.com/tokio-rs/mini-redis/blob/3d93b42bc363220f85af4fc9e1bebd35b588a4a3/src/server.rs) 在接受连接前等待信号量，一个客户端由一个任务负责。[Go errgroup v0.17.0](https://github.com/golang/sync/blob/v0.17.0/errgroup/errgroup.go) 在达到组的上限后阻塞提交者。[Trio 0.30.0 的 Nursery](https://github.com/python-trio/trio/blob/v0.30.0/src/trio/_core/_run.py) 允许父作用域启动无需单独领取结果的任务，作用域仍负责取消和等待。Sunbit 沿用现有执行器及 libuv，无新增依赖。

服务设四个在途名额，由唯一的接收任务控制。满员时等待任一已接受请求完成，再发起下一次 accept。额外的连接可以留在操作系统的监听队列里，排队时间不计入已接受请求的三秒期限。工作任务独占 socket，从被接受时的单调时刻计算截止时间。成功写回和关闭的任务更新计数，执行器随后唤醒正在等待空位的父任务。达到有限请求数时排空仍在处理的任务，收到运维停止通知时取消整个服务子树。

已有 `g.spawn` 返回可领取一次的句柄，未领取的结果由组出口回收。对持续接受请求的作用域，按连接忽略句柄会留下与请求数相同的任务槽。新增 `g.launch(op)` 只接受无返回值的冷异步操作，子任务结束后立即归还槽。它仍属于原组，失败向父任务传播，提前退出要清理后代。需要结果或要单独取消时继续用 `g.spawn`。

接收任务用 `await task::select(clients.below(4))` 等待组内未结束的直接子任务少于四个。使用执行器已有的组计数和完成通知，无需轮询，也无需让每个连接另外持有一个通道端点。已结束但尚未 join 的任务不计入这个计数。只有组的拥有者可以等待该票据，非正上限、失效的组及其他执行器的票据按已有无效票据规则返回 `task::CLOSED`。

## 如何复验

从仓库根目录运行以下命令。Windows 将可执行文件路径替换为实际的 `bit.exe`。源码 CI 与新候选的解包验收都运行并发用例。

```sh
python3 bench/countd/check_sampler.py
python3 test/countd_service.py --exe build/bit --check-stop --check-concurrency
```

[并发客户端](../../test/countd_concurrency.py)先占满四个名额，再建立第五个连接。它释放最后接受的连接，等待第五个请求回复，然后才让最早的三个客户端发送 EOF 并核对各自的回复。此顺序同时验证补位与请求隔离，旧串行服务无法通过。有限模式接受五个请求后会排空并输出 `STOP 5 0`。

持续模式重复八批，每批检查空闲时的句柄数，最后再次填满并发送系统停机事件。服务只应计入四个已经接受的未完成连接，关闭在途和排队的连接，输出 `STOP 44 4` 并退出 0。macOS arm64、Linux x64（Ubuntu / WSL2）和 Windows x64（MSVC 实机）均覆盖原生、JIT 的 `-O0/-O2`。三台环境在这一组八个采样点分别保持 11 个 FD、12 个 FD 和 169 个句柄。绝对值受运行环境影响。

[任务槽复用、组退出和错误报告](../../test/codegen/async_launch.goose)及[活动数票据、无效票据](../../test/codegen/async_group_below.goose)有独立语言用例。吞吐、连接之间的调度延迟上界以及公网服务行为未在本轮测量。[SUNB-25](https://multica.ai/sunbit/issues/01a25ab0-7487-7d77-bdcb-ef351669f369)已从四个平台下载的候选分别完成复验。[归档摘要、停机结果与回退](sunbit-v1-review.md#snapshot-cad2e06-四平台验收)。

## 如何核对正在采样的服务

[SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) · 2026-12-13

从同一次运行保留两份只读日志快照。第一份在一条完整记录后结束，第二份可以仍在追加。运行以下命令时无须连接服务、发送请求或操作进程。

```sh
python3 bench/countd/soak_report.py samples.jsonl --progress
python3 bench/countd/soak_report.py samples.jsonl --progress --previous earlier.jsonl.gz
python3 bench/countd/check_soak_report.py
```

`--previous` 按解压后的原始字节比较同一轮测量的前缀。旧快照若有残行，或两次采样的构建、进程、窗口数据有任何变化，比较会失败。跨轮复用与[核对原件](#构建记录与原件)单独处理。每行 JSON 必须使用唯一的字段名和有限数值，避免同名字段覆盖失败退出码。[CPython 3.14 解码器](https://github.com/python/cpython/blob/v3.14.0/Lib/json/decoder.py) 提供了逐对象检查键值对的接口。

进度统计从首个完整采样窗口开始。写入中的末行若尚未完成，进度模式会暂时跳过并标注 `partial_line`。终止记录后不得追加残行。即使构建失败、首个窗口尚未完成，或末行缺少换行符，完整的异常记录也会保留并以状态码 1 返回。校验失败返回 2，成功返回 0。

| `state` | 能从快照确认的事实 |
| --- | --- |
| `sampling` | 已核对完整窗口。快照无法证明此刻进程仍在运行 |
| `drained` | 已记录最后一组延迟和空闲资源，等待停机计数 |
| `stopped` | 已核对同一 PID 的退出码、连接数与失败数，等待重启 |
| `finalizing` | 原机已读到重启记录，采样器仍持有写锁，尚不能验收 |
| `complete` | 已核对停机及重启。加速测试也可能达到这个状态 |
| `error` | 保留最后的完整测量和原始错误，命令退出码为 1 |

`elapsed_seconds` 和 `remaining_seconds` 取自单调时钟。`utc_minus_monotonic_seconds` 比较从预热完成到最新采样或排空的两种计时，排空之后等待进程退出的时间不计入差值。停机时刻另记为 `stop_utc`。时钟差值可以辅助排查宿主休眠或时钟调整，无法单独确定原因。接入数和预期失败数截至停机前，最终的 `STOP` 还包括停机时的四个在途请求。窗口 P95 的中位数只描述典型窗口，原始请求的整体 P95 无法从这些分位数还原。

启动后的首批请求注入一次故障，后续按从预热结束起算的绝对时间表注入。报告允许采样延后，拒绝提前出现的窗口。例如按 60 秒周期采样时，第 8 秒不能出现第二个故障窗口。

报告还会按每批四个连接核对窗口内的接入数。采样器对相邻两批的启动间隔和最后一批到结束的间隔设有上限，取 30 秒与设定发起间隔的四倍中较大的值。若某段时间内的批次数即使按这个上限推算也不足以覆盖该时段，报告会拒绝这份记录。这样能发现只在开头几秒有请求、随后把结束时间改成 48 小时的日志。这个检查无法从汇总数据还原每个请求的发起时间。

2026-12-20 · [SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) 验证了另一种缺口。每分钟只有一批、最大间隔却声称为 30 秒的合成日志，原先能在每个窗口重复借用一次边界余量，最终通过 48 小时校验。现在从预热结束起，按新增批数和截至该窗口记录的最大间隔，逐窗推算最后一批最晚可能开始的时间。它不能晚于窗口结束，也必须能到达本次故障的预定时间。间隔和结束时刻分别保留四位和三位小数，各允许半个最小单位的舍入误差。排空行没有最大间隔字段，沿用采样器上限。

[k6 1.3.0](https://github.com/grafana/k6/blob/v1.3.0/lib/executor/constant_arrival_rate.go#L297-L320) 单独统计未执行的迭代，[Prometheus 3.5.0](https://github.com/prometheus/prometheus/blob/v3.5.0/promql/functions.go#L63-L172) 可在区间边界外推变化量。验收只检查记录中的请求能否覆盖计时，不估算缺失请求。用 `python3 bench/countd/check_soak_report.py` 复验稀疏流量和舍入边界，36 份历史快照共 6390 个采样窗口的报告结果保持一致。

**正式验收运行 `python3 bench/countd/soak_report.py samples.jsonl`，不附加模式参数。** [SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) 采用[实测配置](../../bench/countd/README.md#48-小时连续运行)作为比较基准。目标时长至少 48 小时，设定的批次间隔至多 5 秒，故障采样周期至多 60 秒。允许更高频率。仍须实际达到目标时长，完成在途停机和重启。自定义间隔可用 `--short` 复核整个试验，或用 `--progress` 查看进度。低于上述负载频率的记录不会得到 `completed_48h=true`。

在 `3ede035a` 对应的旧报告器上，把两个间隔都改为 48 小时，预热后仅一批请求就能通过正式验收。另一个反例保留每分钟十二批的接入数，但把故障周期改成 30 秒，旧报告仍会接受漏掉一半故障的记录。只比较总时长和最大间隔无法区分这些情况。

[报告器](../../bench/countd/soak_report.py)按[采样器](../../bench/countd/soak.py)的单调时钟和循环条件逐窗推算每个末批最早、最晚可能发起的时刻。第六轮保留了当时的脚本，可用 `git show e73867ee:bench/countd/soak.py` 取回，文件 SHA-256 以 `04cd2f6a` 开头。

- 上一窗口结束前不能启动新批次，连续批次起点至少相隔设定的间隔。累计最大间隔变大时，本窗口还要容得下这次延迟。间隔上限也按日志的四位小数比较。
- 每个普通批次都要在下一次故障到期前开始。故障批次可以晚到，下一次仍按原时间表计算。故障批次至少需要 2.85 秒等待取消和 100 毫秒空闲。排空可能没有请求，有请求时仍要给最后的慢客户端留出 50 毫秒。末批之后的休眠可以截短。
- Linux 采样器从 [VmRSS](../../scripts/toolchain.py) 的 KiB 数换算字节，结果必须是 1024 的正整数倍。除已建立的连接外，进程还持有三个标准流和一个监听套接字。排空时刻须等于停机记录的原始计时按三位小数舍入的结果。

复审 `1ffe607a` 时发现，第一批在第 9 秒结束，下一窗口却报告最长间隔仅 5 秒的合成记录仍能通过。现在还要核对下一批最早开始时刻与上一批最晚开始时刻之差。反过来，假设批次在第 0、29、58、87 秒发起，第二次故障采样在第 97 秒结束。触发故障和等待结束都可能延迟，[CPython 3.14 的 sleep](https://github.com/python/cpython/blob/v3.14.0/Doc/library/time.rst#time.sleep) 也允许调度延误。这种记录按每个间隔和实际收尾分别判断，去掉了对整个窗口的单一时长上限。

[延迟采样器](../../bench/countd/latency.py)将请求排序，用向上取整的样本序号读取分位数。单个样本的 P50 与 P95 必须一致。19 个样本的 P95 是最大值，20 个样本允许一项更大。参考 [HdrHistogram 2.2.2 的分位数查询](https://github.com/HdrHistogram/HdrHistogram/blob/HdrHistogram-2.2.2/src/main/java/org/HdrHistogram/AbstractHistogram.java#L1321)，这里直接核对现有精确样本序号，不引入分桶依赖。单个请求受批次间隔上限和窗口可用时长约束。故障窗口应扣除最后的 100 毫秒空闲。每批只有一个慢客户端，普通客户端最多三个并行，按分位数推得的耗时下限也须容纳在这些批次中。仅累加同一连接的互不重叠阶段。报表只验证必要条件，聚合记录无法证明每个请求的具体时刻。

用 `python3 bench/countd/check_soak_report.py` 复验。合成记录只验证报告器，Linux 实测仍需独立保留原始 JSONL、固定构建、采样器和完整收尾。

设计参考 [k6 1.0.0 的逐条 JSON 输出](https://github.com/grafana/k6/blob/v1.0.0/internal/output/json/json.go)、[Prometheus procfs 0.16.1 的进程读取](https://github.com/prometheus/procfs/blob/v0.16.1/proc.go)和 [Python 3.14 的计时接口](https://github.com/python/cpython/blob/v3.14.0/Doc/library/time.rst)。Linux 采样器负责获取进程资源。进度与最终报告复用同一套记录校验，仅依赖 Python 标准库，可在其他系统分析快照。短测用于复验故障路径，持续运行期间的资源变化另行核实。[Grafana 长测指南](https://grafana.com/docs/k6/latest/testing-guides/test-types/soak-testing/) · [开环与闭环负载研究](https://static.usenix.org/events/nsdi06/tech/full_papers/schroeder/schroeder_html/index.html)

### 构建记录与原件

[SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) · 在 `da826919` 的合成完整记录中同时改变运行编号、平台架构和服务二进制摘要，报告仍逐项相同。为便于离线交接，报告保留原有统计，另列三种证据。

| 字段 | 可确认的内容 |
| --- | --- |
| `build` | 日志首行记录的构建、运行平台、工具和测量配置。没有构建行时为空对象 |
| `original_build_matched` | 显式传入 `--original-build` 时才出现。比对首次构建的修订、架构、优化、编译器、服务与输入摘要，并核对原构建时间、平台和采样脚本摘要 |
| `verified_files` | 只列本次实际读取的匹配文件。两个日志记录相符仍不能代替文件核对 |

复测可以更换宿主和采样周期。采样器和报告器共用首次构建的解码和校验逻辑，要求四路并发、Linux 平台和原生编译器记录，拒绝另一份复测或双方都缺少编译器的记录。复用时再与本机架构比对，并在复制服务前后核对摘要。离线核对只比较记录中的架构，因此可以在 macOS 上验证 Linux 证据。

`--original-build` 只解析首行 JSON。对压缩原件继续分块读到文件末尾，让 [CPython 3.10.12 的 gzip 读取器](https://github.com/python/cpython/blob/v3.10.12/Lib/gzip.py#L475-L520) 检查校验和与长度。即使首次测量的末条事件未写完，完整压缩包中的首建记录仍可使用。旧的外部驱动在 `runner_sha256` 中记录自身，`sampler_sha256` 仍指首次采样器。当前 `--reuse-build` 用 `build_sampler_sha256` 保留首次摘要，`runner_sha256` 和 `sampler_sha256` 指向同一份本轮脚本。`--verify-runner` 和 `--verify-sampler` 各自严格匹配同名字段。

[SLSA 1.1 的构建来源模型](https://slsa.dev/spec/v1.1/provenance)区分产物和构建输入。[pip 25.3](https://github.com/pypa/pip/blob/25.3/src/pip/_internal/utils/hashes.py#L62-L99) 分块读取并核对摘要，[download-artifact v6](https://github.com/actions/download-artifact/blob/v6/src/download-artifact.ts#L154-L184) 将预期摘要交给下载端核对。这里沿用 Python 标准库，只读取命令行指定的原件和固定的三个工程文件，不执行被测程序。文件不一致返回 2，便于 Linux CI 直接拦截。摘要比对以可信日志为前提，不能证明日志来源或运行时加载了哪些文件。[复验命令](../../bench/countd/README.md#核对本轮构建和文件)

### 持久目录和中断识别

2026-12-16 · [SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) · 第三轮的 WSL 临时目录在复查时已不存在。最后一份本地快照含 139 个窗口，没有进程退出、停机或重启证据。用 `--progress` 读取这份快照得到 `sampling`，仅说明最后一条完整记录是采样。无法据此断定中断时间或原因。

- [XDG 0.8](https://specifications.freedesktop.org/basedir-spec/0.8/) 将跨启动保留的状态放在用户状态目录。参照 [Prometheus 3.5 的数据目录锁](https://github.com/prometheus/prometheus/blob/v3.5.0/tsdb/tsdbutil/dir_locker.go)和 [Cargo 0.91 的文件锁](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/util/flock.rs)，[命名长测](../../bench/countd/README.md#在-linux-或-wsl-上保留长测记录)独占新目录并锁住原始日志，沿用每条记录写入后的 `fsync`。不引入数据库或后台服务。
- 采样器持有 [Linux 独占文件锁](https://man7.org/linux/man-pages/man2/flock.2.html)。同机 `--run-id` 查询非阻塞地尝试共享锁，冲突时进度模式记录 `writer_active=true`。最后一条重启记录可能在 `fsync` 返回前就可读，故持锁期间短测与正式验收都拒绝通过。写锁只能证明查询时锁被占用。还需比较连续快照的前缀、单调计时和接入数来判断负载是否推进。文件锁随文件描述符关闭而释放，避免将旧 PID 误认成原进程。该约定只用于本机原目录，网络文件系统或复制出的日志应使用快照模式。
- [tmux](https://github.com/tmux/tmux/wiki/Getting-Started) 能让终端分离，[WSL 的实例生命周期](https://devblogs.microsoft.com/commandline/systemd-support-is-now-available-in-wsl/)还受宿主控制。第四轮分离后只留下一个完整窗口，复查时锁已释放。即使外层脚本写下 0，缺少停机和重启记录也不能通过。原机查询报告 `interrupted`，原始字节复制到另一台机器仍可校验。后续在 Windows 前台保留 WSL 命令。
- 第五轮在第 297 个窗口后中断，保留了 17767.602 秒、14204 次接入的原始记录，原因未确定。第六轮在同一台 Ubuntu 22.04 WSL 上用 [systemd 249 的临时用户服务](https://github.com/systemd/systemd/blob/v249/man/systemd-run.xml) 运行原采样器，日志直接写入状态目录，前台 `wsl.exe` 用 `systemd-run --user --wait --collect` 等待。服务和 SSH 的输出管道分离，宿主休眠、关机或 WSL 退出仍可能中断测量。

正式验收沿用 48 小时、原构建身份、逐窗口负载、在途停机与重启的全部要求。中断后换新名称和新目录，旧日志不续写，时长不相加。

### 同次读取与快照移交

[SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) · 2026-12-20。第六轮服务每分钟追加采样。先查进度再单独拷贝日志，拷贝时可能已经多出一个窗口。[导出命令](../../bench/countd/README.md#在查看进度时保存快照)使用与报告相同的一次读取，完成前缀、原件、时序和负载核对后才写文件。报告中的摘要可以帮助核对移交内容，日志的来源仍需另行确认。

按 LF 分行，保留原始空白和 CRLF。只允许进度模式跳过尚未解析完成的末行，避免裸回车让损坏的中间记录截断后续检查。启动阶段尚无样本、末条正常记录缺 LF 或仍在收尾时不导出。完整的 `error` 即使缺少末尾 LF 也会原样保留，供诊断使用。缺 LF 的记录不能用作 `--previous`。命名运行保留写锁判定，POSIX 上若直接指定的日志路径仍有独占锁，须改用 `--run-id` 导出。

[Prometheus 3.5.0](https://github.com/prometheus/prometheus/blob/v3.5.0/tsdb/block.go#L628-L660) 可以为已落盘的数据块创建硬链接。这里的源日志仍在追加，直接链接原件会使快照跟着变化。因此先把已核对的字节写进目标目录的临时文件，关闭压缩流并同步数据，再参照 [Git 2.50.0](https://github.com/git/git/blob/v2.50.0/object-file.c#L583-L609) 用硬链接发布新文件名，遇到同名文件直接失败。[CPython 3.10.12 gzip](https://github.com/python/cpython/blob/v3.10.12/Lib/gzip.py#L220-L247) 允许省略文件名并固定修改时间。不同压缩实现的输出可能不同，跨机器核对解压后的字节。

在 Ubuntu 22.04 WSL 导出第 266 和第 267 窗口的两份快照，带启动记录共 269 行和 270 行，分别为 204630 和 205401 字节。macOS 解压复验，前缀、摘要、构建原件核对和逐小时统计一致。原机的 `writer_active` 和顶层 `run_id` 只在按名称查询时提供。运行 `python3 bench/countd/check_soak_report.py -k snapshot -k restart` 可复验采样中追加、持锁收尾、写入失败与重名保护。Linux CI 还会逐字节比对完整短测和解压后的快照。

### 定位最大批次间隔

[SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) · 2026-12-20。第六轮在第 226 窗口首次记录到 26.6736 秒的批次间隔，低于本轮 30 秒上限。该轮配置每 5 秒发起一批，每 60 秒采样。下表按窗口结束时刻排列，接入数包含重置与超时各一次。

| 窗口 | 结束时间 UTC | 累计最大间隔（秒） | 批数 | 接入 | 普通 / 慢请求 P95（毫秒） |
| --- | --- | ---: | ---: | ---: | ---: |
| 225 | 10:12:46.055 | 5.0351 | 12 | 48 | 10.186 / 60.358 |
| 226 | 10:13:42.748 | 26.6736 | 7 | 28 | 9.538 / 58.120 |
| 227 | 10:14:42.799 | 26.6736 | 12 | 48 | 7.496 / 57.386 |

采样器比较相邻两批的启动时间，首批从预热结束算起。每个 `sample` 只记截至当时的最大值。[Prometheus 3.5.0](https://github.com/prometheus/prometheus/blob/v3.5.0/promql/functions.go#L781-L786) 的峰值时间函数在相等时更新时刻，[k6 1.0.0](https://github.com/grafana/k6/blob/v1.0.0/metrics/sink.go#L85-L95) 的 Gauge 只在严格增大时更新最大值。这里选取记录中首次达到最大值的窗口，避免后续持平的值把观测时刻推到末尾。用已有 JSONL 即可回放。

`max_wave_gap_window` 包含相邻的 `previous`、`observed`、`next` 三项。序号 `sample` 从 1 开始，`seconds` 和 `utc` 对应窗口结束。`accepted` 取累计接入量之差，首窗扣除预热的四次接入。连接、句柄和内存分忙闲两次读取。缺少邻窗时对应项为空，尚无正间隔时整项为空。排空行不记录最大间隔，也不参与定位。实际间隔可能跨越窗口边界，现有记录只能确认接入量恢复，无法确定延迟的精确起止与原因。

运行 `python3 bench/countd/check_soak_report.py -k wave_gap_window` 可复验上表的负载变化及边界。[Linux 复验脚本](../../bench/countd/check_soak_failures.py)另用独立进程延迟发压。首批请求完成后、首次读取空闲资源前暂停 5 秒，第二批启动时才量到这次间隔。复验脚本在采样器调用 `wave` 时保存刚读到的单调时钟起点，独立计算相邻差值，按四位小数核对报告，避免将回调调度时间混入间隔。Ubuntu 22.04 WSL 复用 `0275ef39` 服务实测相邻间隔为 8.115 秒和 3.110 秒，停机输出 `STOP 40 16`，重启输出 `STOP 1 0`。短测仅验证峰值定位和恢复路径。

复审 `b1552bff` 时，合成日志每批最多间隔 5 秒，第二窗慢请求 P95 填成 22 秒仍能通过。采样器等待整批请求完成才发起下一批，因此普通批次受本窗累计峰值限制。每窗末批注入两种故障，剩下普通和慢请求各一个，之后还须空闲 100 毫秒。末批到下一批的间隔记在下一采样窗口，缺少该窗口时只能用配置上限。排空行也沿用配置上限。时序、延迟和分阶段检查共用同一组间隔上界。

按[分位数的向上取整规则](https://github.com/HdrHistogram/HdrHistogram/blob/HdrHistogram-2.2.2/src/main/java/org/HdrHistogram/AbstractHistogram.java#L1321-L1330)，同类请求达到 2 个时至少有两个值不低于 P50，达到 20 个时至少有两个值不低于 P95。两者中至少一个来自普通批次，因此该分位数不能借用下一窗口才出现的峰值。分阶段记录有连接号，可直接按批次判断。运行 `python3 bench/countd/check_soak_report.py -k latency -k fault -k future_peak` 复验合法跨窗延迟、错误峰值和舍入边界。

### 逐小时比较负载与资源

[SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) · 2026-12-13。若内存在中途连续增长后又回落，只比首尾两小时就可能错过这段变化。以下两条命令分别用于看进度和检查已结束的长测。`--hourly` 只增加报告字段，沿用相同的输入校验与退出码。

```sh
python3 bench/countd/soak_report.py samples.jsonl --progress --hourly
python3 bench/countd/soak_report.py samples.jsonl --hourly
```

- **分组。** `hourly.hours` 从预热结束开始，以单调时间划分左开右闭区间。第 3600 秒属于第 1 小时，3600.001 秒属于第 2 小时。每个窗口的接入、故障和延迟全部计入结束时所在的小时。预热和停机各自的四个请求不纳入分组。将各小时的 `accepted` 相加再加四，应等于 `accepted_before_stop`。
- **资源。** 每小时分别列出 `idle` 和 `busy` 的文件描述符数与 RSS 中位数和峰值，峰值并列时保留首次出现的窗口时间。可与顶层 `resources` 中的就绪、预热和排空值比较。排空窗口可以有最后一批请求，但没有对应的忙碌读数，因此只计入负载与延迟。仅包含排空记录的小时会显示零个资源样本和空值。
- **趋势。** `hourly.trends` 只比较时间已满且有资源样本的小时。`delta` 是最后与最早可用小时的中位数之差，少于两个小时则为空。`longest_rise` 给出中位数连续严格上升的最长区间，并列时取最早的一段。持平、下降或缺少采样都会中断区间。没有记录的整小时由下一行的 `skipped_hours_before` 标明，不补零。`full_hour` 只表示该小时已结束，仍需检查样本量。
- **基线。** `last_median` 取最后一个有资源样本的完整小时，与覆盖最近 3600 秒的 `last_hour_idle_median` 分开计算。`delta_from_warm` 用它减去预热时同状态的读数，空闲时用 `resources` 中的 `warm`，四连接时用 `warm_busy`。就绪时只有空闲读数，因此仅 `idle` 给出 `delta_from_ready`。只有一个完整小时时也可对照基线。

分组边界参考 [Prometheus 3.5.0 的区间规则](https://github.com/prometheus/prometheus/blob/v3.5.0/docs/querying/basics.md#range-vector-selectors)。[k6 1.0.0 的 TrendSink](https://github.com/grafana/k6/blob/v1.0.0/metrics/sink.go) 从样本计算分位数。本采样器只保留窗口摘要，因此每小时展示窗口 P95 的中位数和最大值，不能推算全部请求的 P95。实现沿用 Python 标准库。

[Grafana 的长测实践](https://grafana.com/blog/soak-testing/)和 [Moura 等人 2025 年的负载变化研究](https://www.sd.cs.tsukuba.ac.jp/papers/sscad2025-moura.pdf) 提醒我们结合负载分析资源变化。先对照同一时段的请求数、取消和延迟，再回看峰值附近的原始窗口。仅凭 RSS 上升无法判定存在泄漏。

### 分阶段耗时与异常退出

[SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) · 2026-12-15。第二轮长测在客户端第二次写入时发生 `BrokenPipeError`。旧记录只给出了清理后的退出码 `-9`，无法确定当时服务是否已提前退出。复测保持相同的服务二进制、三秒期限、连接批次和连续 48 小时要求。[复测方法](../../bench/countd/README.md#用同一份服务二进制重新计时)

参考 [Go 1.25.0 的 httptrace](https://github.com/golang/go/blob/go1.25.0/src/net/http/httptrace/trace.go) 和 [Go 团队对回调时序的说明](https://go.dev/blog/http-tracing)，按连接标记事件。参考 [k6 v1.3.0 的 Tracer](https://github.com/grafana/k6/blob/v1.3.0/lib/netext/httpext/tracer.go)，用事件差值区分各段等待。这里直接在 TCP 客户端调用 [Python 3.10 的 monotonic_ns](https://docs.python.org/3.10/library/time.html#time.monotonic_ns)，无需增加协议消息或采集依赖。各工作线程独立写入本连接的记录。

成功窗口只保存普通和慢客户端各阶段的峰值及连接号。报告的 `phase_peaks` 给出全程各峰值和窗口结束时间，排除预热。三个峰值可能来自不同连接，不能相加还原单个请求。没有这些字段的旧日志仍可读取。

报告检查预热、采样和排空窗口有无缺失的阶段记录。复用构建时，旧版外部脚本使用单独的 `runner_sha256`，新版 `--reuse-build` 由采样器直接运行，要求 `runner_sha256` 与 `sampler_sha256` 相同，另用 `build_sampler_sha256` 记录原采样器摘要。[Linux 故障复验](../../bench/countd/check_soak_failures.py)使用独立服务进程核对客户端延误和进程提前退出。TCP 错误可能在写入或读取时才被观测到，因此以事件顺序和退出状态判断，保留实际的错误阶段。

| 字段 | 起点 | 终点 |
| --- | --- | --- |
| `accept_wait` | 客户端开始连接 | 客户端读到对应的 `ACCEPT` |
| `before_write` | 读到 `ACCEPT` | 开始第一次写入 |
| `between_writes` | 第一次写入返回 | 开始第二次写入 |

[服务端](../../examples/countd/main.goose)先设置三秒期限，再写出 `ACCEPT`。客户端的 `accept_seen_ns` 晚于期限起点，`before_write` 还可能包括等待同批其他连接、读取进程资源和调度工作线程的时间。它无法直接给出服务端剩余时间。

一批连接失败时，日志保留四个客户端已发生的事件。按 `failed_ns` 和 `failed_stage` 定位最先观测到的错误，用 `after_accept_ms` 查看读到标记后的时间差。对照 [CPython 3.10.12 的子进程实现](https://github.com/python/cpython/blob/v3.10.12/Lib/subprocess.py)，分别记录异常现场的 `returncode_at_failure`、清理前的 `cleanup.returncode_before`、是否请求终止的 `kill_requested` 和等待结束后的 `returncode_after`。空值表示采样时尚未观测到退出。

在 Ubuntu 22.04 WSL 上，受控延迟首次写入约 3.5 秒后，第二次写入出现断管，清理前退出码为空，请求终止后为 `-9`。另一次让服务接受一个连接后自行结束，第二个连接未收到标记，清理前后退出码均为 `0`，未请求终止。这两组对照验证了诊断能够区分退出顺序。第二轮故障的起因仍未确定。

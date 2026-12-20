# countd 连续处理请求时的资源用量

[Multica SUNB-23](https://multica.ai/sunbit/issues/01a25a92-1213-74fa-be6d-8505301b1876) · 2026-12-09 · Sunbit 0.1 源码提交 `68e239b6`，Goose 基线 `052dc6ff`。

**结论**　在三种系统上，对同一服务进程重复发起正常、超限及超时连接，各批结束后的文件描述符或句柄数均保持不变。Windows 加长到 8,772 个连接后，工作集曾上升也曾下降，最后三个批次持平。这些结果支持现有串行回环服务的资源回收行为。它们没有覆盖并发请求、数天运行或其他应用。

## 从源码复验

要复现表中串行服务的数据，请使用提交 `68e239b6` 的 countd 工程及匹配工具链，用本目录的脚本传入 `--project /path/to/old-checkout/examples/countd`。省略该选项会读取当前检出的 `examples/countd`。较新的 countd 使用有界并发，结果应单独记录。先按仓库说明构建含 TinyCC 的 `bit`。从仓库根目录执行以下命令，Windows 将编译器路径换成实际的 `bit.exe`。脚本本身只用 Python 标准库及随系统提供的工具。

```sh
python3 bench/countd/check_sampler.py
python3 bench/countd/steady.py --exe build/bit --output countd.json
python3 bench/countd/steady.py --exe build/bit --output extended.json --backend native --batches 16 --normal 512
```

每个后端在隔离目录使用原锁和独立缓存，按 `--locked --offline -O2` 运行。原生程序在移除工具链路径及库覆盖的环境中启动。每次测量只启动一个无请求数上限的服务，先等到其报告就绪，再预热一整批。原生随后运行 8 个测量批次，JIT 运行 3 个。每批依次发送普通请求（原生 256 个，JIT 32 个）、分别长 65,537 和 131,072 字节的两个超限请求，再留下一个未半关闭的请求等待三秒截止时间。最后发一个 13 字节请求确认超时后仍可服务。客户端逐条检查回复和 EOF。

每批完成后空闲 100 毫秒再采样。最后向仍在监听的同一进程发送 SIGTERM 或 Windows 隔离控制台中的 Ctrl+Break，核对服务报告的接受数、失败数、空 stderr、退出码 0，以及原锁字节。报告中的普通批次应得到 `STOP 2340 27`（原生）或 `STOP 144 12`（JIT）。失败数是预期被拒的超限请求与超时请求之和。

## 实测结果

内存为当前常驻集，单位 KiB。中间列给出预热后到最后一批的范围，最后一列单列终点。每行的描述符或句柄数从就绪到停机前均未改变。各平台原始 JSON 包含进程 PID、耗时、逐批读数、工程文件摘要和实际编译器版本。

| 系统与后端 | 连接总数 | FD / 句柄 | 就绪 → 预热后 | 预热后范围 | 末批 |
| --- | ---: | ---: | ---: | ---: | ---: |
| [macOS arm64](results/macos-arm64.json) 原生 | 2,340 | 11 | 1,920 → 1,504 | 1,440–1,504 | 1,456 |
| macOS arm64 JIT | 144 | 11 | 23,328 → 12,528 | 5,824–12,528 | 5,840 |
| [Linux x64 / WSL2](results/linux-x64.json) 原生 | 2,340 | 12 | 2,228 → 2,296 | 2,296 | 2,296 |
| Linux x64 / WSL2 JIT | 144 | 12 | 24,940 → 25,012 | 25,012 | 25,012 |
| [Windows x64](results/windows-x64.json) 原生 | 2,340 | 175 | 9,380 → 9,472 | 9,472–9,544 | 9,544 |
| Windows x64 JIT | 144 | 169 | 30,276 → 30,368 | 30,368 | 30,368 |
| [Windows x64 原生加长复验](results/windows-extended.json) | 8,772 | 175 | 9,368 → 9,520 | 9,520–9,584 | 9,536 |

首轮 Windows 原生工作集在预热后增加 72 KiB。另起同版本进程，将每批普通请求和批次数都翻倍，工作集一度从 9,584 KiB 回落到 9,528 KiB，最终比预热高 16 KiB，得到 `STOP 8772 51`。没有复现随批次持续增长，因此本轮未调整内存分配策略。macOS 为 Apple Silicon 原生；Linux 是 Windows 实机上的 Ubuntu 22.04 / WSL2。macOS 编译器构建标记中的 `dirty` 包括既有文档改动。各平台使用同一份服务源码与工程锁。

## 指标能说明什么

- macOS 用 `lsof -nP -a -p PID -Ff` 仅计数字编号的描述符，排除工作目录和映射文件条目，`ps -o rss=` 读取当前 RSS。Linux 用 [procfs](https://github.com/prometheus/procfs/blob/v0.16.1/proc.go) 中的 `/proc/PID/fd`，以及 [进程状态](https://man7.org/linux/man-pages/man5/proc_pid_status.5.html) 的 `VmRSS` 近似值。
- Windows 使用 [GetProcessHandleCount](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-getprocesshandlecount) 与 [GetProcessMemoryInfo](https://learn.microsoft.com/en-us/windows/win32/api/psapi/nf-psapi-getprocessmemoryinfo) 的 `WorkingSetSize`。与 [psutil 7.0.0 的 Windows 实现](https://github.com/giampaolo/psutil/blob/release-7.0.0/psutil/_pswindows.py) 对照后复用了仓库的 Windows 计数器结构，避免引入外部 Python 包。`check_sampler.py` 在三种系统均观测到子进程明确打开后又关闭的 32 个资源，以及触及页后的常驻集变化。审计后，校准用例会触及 32 MiB 的匿名映射，再解除映射，分别要求观察到至少 8 MiB 的上升和下降，以捕捉误用峰值的实现。
- 执行器[复用任务槽并释放连接、等待项和任务结果](../../src/runtime/runtime_tasks.h)，暂存的槽表容量可保留至执行器退出。系统工作集还包括分配器保留页、代码以及 JIT 所在编译器的页面。进程采样无法把每一页准确归因，也看不到采样间的瞬时峰值。当前结果没有显示逐批的资源累积，更小的泄漏仍可能低于测量分辨率。多客户端延迟和吞吐需要独立验证。

## 多客户端吞吐与延迟

2026-12-10 使用同一个 `snapshot-cad2e06` 编译器，以原锁和原生 `-O2` 分别构建串行服务与最多同时处理四个连接的服务。两版的清单和锁逐字节相同。每次请求都新建本机 IPv4 连接，发送数据并半关闭写端，随后核对四字节回复和 EOF。四个客户端持续发请求，每个客户端收到回复后再发下一个。[SUNB-27](https://multica.ai/sunbit/issues/01a25e25-d1aa-7f3b-b608-42512ef65070) · [串行源码](https://github.com/gfushilu07-arch/sunbit/blob/27c2bea43276b1398a1dcac2b99ebae0a1c30df9/examples/countd/main.goose) · [并发源码](https://github.com/gfushilu07-arch/sunbit/blob/1d3cb314a6acf3717eaeca540e0776e76ab2ff30/examples/countd/main.goose)

纯快速负载中的客户端发完数据立即半关闭。混合负载中，每八个请求有一个在发送后等待 25 ms 再半关闭。每个进程先预热 32 个请求，再计时 256 个请求，最后须输出 `STOP 288 0` 并以 0 退出。各负载做四轮，逐轮交换两版服务的测试先后顺序。

| 平台及逐请求数据 | 负载 | 串行请求/秒 | 四连接请求/秒 | 串行快速请求 P95（ms） | 四连接快速请求 P95（ms） |
| --- | --- | ---: | ---: | ---: | ---: |
| [macOS arm64 · Apple M1](results/latency-macos-arm64.json) | 纯快速 | 6,760 | 6,216 | 0.854 | 1.049 |
| macOS arm64 | 混合 | 265 | 1,014 | 30.891 | 0.887 |
| [Windows x64 · MSVC](results/latency-windows-x64.json) | 纯快速 | 703 | 2,349 | 24.151 | 13.628 |
| Windows x64 | 混合 | 236 | 791 | 36.683 | 9.007 |
| [Linux x64 · Ubuntu 22.04 / WSL2](results/latency-linux-x64.json) | 纯快速 | 3,657 | 3,639 | 1.490 | 1.508 |
| Linux x64 | 混合 | 270 | 1,124 | 28.472 | 0.540 |

吞吐取四轮请求率的中位数，包含两类请求。延迟从客户端尝试建立连接开始，到校验回复并关闭连接为止。每轮先对快速请求的耗时排序，取第 `ceil(0.95 × 样本数)` 个，再对四轮 P95 取中位数。混合负载每轮包含 224 个快速请求和 32 个延迟半关闭的请求，JSON 也保留了后者的分位数和所有请求按提交顺序排列的纳秒读数。

混合负载下，三种环境的快速请求 P95 均下降，吞吐提高约 3.3 至 4.2 倍。纯快速负载中，macOS 的吞吐中位数下降约 8%，Linux 两版接近，Windows 在这台机器上提高。数字包含本机 TCP 栈、Python 客户端调度和连接建立开销。固定客户端数的闭环负载会随服务变慢而降低发起频率，适用范围是本实验的四个同步客户端。固定到达率下的排队延迟需要另行测量。[Redis 基准测试方法](https://redis.io/docs/latest/operate/oss_and_stack/management/optimization/benchmarks/) · [wrk2 的到达率与延迟记录](https://github.com/giltene/wrk2/tree/44a94c17d8e6a0bac8559b53da76848e430cb7a7) · [NSDI 的开环与闭环比较](https://static.usenix.org/events/nsdi06/tech/full_papers/schroeder/schroeder_html/index.html)

从仓库根目录运行以下命令。脚本从本地 Git 读取固定的串行版本，并以当前工作树的 `examples/countd` 作为并发版。仅有导出文件时，可用 `--serial-project` 传入串行版工程目录。要复现表中的并发版，使用上方固定提交的工程目录作为 `--project`。程序会核对两版清单与锁的摘要，并校验每次构建前后的工程文件。

```sh
python3 bench/countd/latency.py --exe /path/to/bit --output countd-latency.json
```

## 48 小时连续运行

[SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) 在固定的 Linux 原生构建上运行单个回环服务。默认每 5 秒接受一组 4 个连接。普通客户端发送 257 字节并核对四字节回复及 EOF。慢客户端分两次发送并延迟 50 毫秒。每 60 秒有一组用 TCP RST 提前断开一个连接，同时让另一个未结束的请求触发服务端的三秒取消期限。下一组继续在原进程上核对完整回复。最后让 4 个连接保持在途，发送 SIGTERM，逐项对照服务的接受数、失败数和退出码，再启动同一可执行文件完成一次请求。

请从同一 Git 修订构建 `bit` 和示例，指定尚未创建的输出目录。下面的第一条命令包含编译器的完整路径和完整源码提交号。测量计时从预热结束开始，脚本把编译器、产物、输入文件和采样器的 SHA-256 写入首条记录。每次采样均落盘。记录中的 UTC 用于对齐外部事件，持续时间和延迟使用单调时钟。

```sh
python3 bench/countd/soak.py --exe "$PWD/build/bit" --source-revision "$(git rev-parse HEAD)" --output "$PWD/build/countd-48h"
python3 bench/countd/soak_report.py build/countd-48h/samples.jsonl
```

运行中可用 `python3 bench/countd/soak_report.py build/countd-48h/samples.jsonl --progress` 只读查看进度。用 `--previous` 比对早先的快照，详见[日志和退出码](../../docs/design/countd-bounded-concurrency.md#如何核对正在采样的服务)。报告校验可在其他平台独立运行，执行 `python3 bench/countd/check_soak_report.py` 无需启动服务。

查看 [`max_wave_gap_window`](../../docs/design/countd-bounded-concurrency.md#定位最大批次间隔) 可以定位首次记录最大间隔的采样窗口。`observed` 给出窗口序号、结束时间、本窗口接入量、批数、P95 和资源。`previous` 和 `next` 方便判断前后负载变化。累计最大值持平时，只有首次观测的窗口会被选中。

加上 [`--hourly`](../../docs/design/countd-bounded-concurrency.md#逐小时比较负载与资源) 可对照每小时的接入量、故障数、空闲和忙碌时的文件描述符数与 RSS。`hourly.trends` 展示完整小时之间的变化及最长连续上升区间。`delta_from_warm` 比较最后一个有样本的完整小时与相同状态下的预热基线，空闲时还有相对就绪值的 `delta_from_ready`。最后不足一小时的数据仍列在 `hourly.hours` 中。

每个采样窗口记录成功请求数、普通和慢客户端各自的 P50/P95、累计故障注入次数、并发与空闲两次的文件描述符数和 RSS。活跃连接数只统计被测进程实际持有、处于 ESTABLISHED 状态且属于本次监听端口的 IPv4 TCP 套接字。延迟从创建客户端连接前开始计算，包含等待四个连接就绪的时间。报告给出各窗口 P95 的中位数、最慢窗口及其 UTC；故障连接单独计数。对照首次就绪、预热后、首尾小时的空闲中位数及最终停机前的状态，原始窗口保留时间顺序。[现有采样器](../../scripts/toolchain.py) · [Linux procfs](https://www.kernel.org/doc/html/latest/filesystems/proc.html) · [k6 长时测量说明](https://grafana.com/docs/k6/latest/testing-guides/test-types/soak-testing/)

在新目录加上 `--seconds 15 --wave-seconds 1 --sample-seconds 5` 可以快速复验连接计数、故障路径、资源采样、停机和重启。用 `soak_report.py LOG --short` 核对短测或自定义频率的完整记录。遇到异常，保留输出目录中的二进制、最后一个完整窗口及带时间的错误记录，用同一构建运行短测复验同组故障。

正式验收要求设定的批次间隔不超过 5 秒、采样周期不超过 60 秒、测量目标至少 48 小时，并实际达到目标、停机和重启。设定频率与实际间隔分别核对，允许调度延迟。自定义的低频记录可以完成诊断，但不会标为 `completed_48h`。详见[时序和判定依据](../../docs/design/countd-bounded-concurrency.md#如何核对正在采样的服务)。

### 在 Linux 或 WSL 上保留长测记录

长测可以用 `--run-id` 代替 `--output`。在采样机执行第一条命令并保留终端，另开终端查看进度。两个终端须使用同一用户和状态目录。示例中的名称只能用于一个新轮次。

```sh
python3 bench/countd/soak.py --exe "$PWD/build/bit" --source-revision "$(git rev-parse HEAD)" --run-id trial-01
python3 bench/countd/soak_report.py --run-id trial-01 --progress --hourly
```

默认目录为 `~/.local/state/sunbit/countd/trial-01/`。若设置了绝对路径 `XDG_STATE_HOME`，就用它替代 `~/.local/state`。请选择持久的本机 Linux 文件系统。名称限 1 至 80 个 ASCII 字符，以字母或数字开头，后面还可用点、下划线和连字符。已有目录不会被覆盖。也可将 `--run-id` 与下节的 `--reuse-build` 组合。

`--run-id` 在原机检查日志写锁。配合 `--progress` 可看到预热中的 `starting` 和已有重启记录、仍待写入结束的 `finalizing`。写锁释放前，短测与正式验收都不能通过。若写入者已退出且没有完整收尾，结果为 `interrupted`，退出码为 1。`last_state` 保留中断前能确认的阶段。将日志另存后，用文件路径读取快照，快照不判断原进程是否存活。[判定依据与限制](../../docs/design/countd-bounded-concurrency.md#持久目录和中断识别)

采样器正常退出后，在原机运行 `python3 bench/countd/soak_report.py --run-id trial-01 --hourly` 验收。WSL 退出或主机重启后，保留原目录，用新名称从零计时。

### 在查看进度时保存快照

用 `--snapshot` 将本次报告核对过的原始记录写入新文件。下面的命令在原机执行，第二次取样前等待至少一个采样周期。

```sh
python3 bench/countd/soak_report.py --run-id trial-01 --progress --hourly --snapshot first.jsonl.gz
python3 bench/countd/soak_report.py --run-id trial-01 --progress --hourly \
  --previous first.jsonl.gz --snapshot second.jsonl.gz
python3 bench/countd/soak_report.py second.jsonl.gz --progress --hourly --previous first.jsonl.gz
```

最后一条也可以在另一台机器上运行。以 `.gz` 结尾时压缩输出。报告中 `snapshot.sha256` 和 `snapshot.bytes` 均针对解压后的原始字节，`snapshot.records` 包含启动和收尾记录。快照不会带上进度模式跳过的残行，原机报告的 `partial_line` 会注明是否跳过。文件已存在、校验失败或目标文件系统不支持硬链接时返回 2，已有文件保持原样。

请在首个采样窗口后导出。处于 `finalizing` 时须等待写锁释放。已中断的测量和完整的错误记录也可导出，命令仍返回 1。请一并保留原机的报告，离线快照无法还原写锁状态。正式验收仍在原机进行。[快照边界与实测](../../docs/design/countd-bounded-concurrency.md#同次读取与快照移交)

### 核对本轮构建和文件

报告的 `build` 来自日志首行，包含修订、平台、架构、并发度、测量配置和文件摘要。命名测量还包含 `build.run_id`。只看日志时 `verified_files` 是空对象。下面的命令适用于上面用 `build/bit` 首次构建的例子，请在仓库根目录运行。

```sh
python3 bench/countd/soak_report.py build/countd-48h/samples.jsonl --progress \
  --verify-app build/countd-48h/countd --verify-bit build/bit \
  --verify-sampler bench/countd/soak.py --verify-project examples/countd
```

各项可独立使用。只传手头有原件的选项，`verified_files` 只列本次从文件读取并确认匹配的 SHA-256。`--verify-project` 一次核对 `main.goose`、`bit.project`、`bit.lock`。可与 `--hourly`、`--previous` 和 gzip 快照组合使用。移交时保留对应版本的工具链和采样脚本，直接使用后来重建的文件可能得到不同摘要。

`--run-id`、`--previous`、`--original-build` 和每个 `--verify-*` 选项各限一次。重复指定、文件缺失、gzip 损坏、缺少对应摘要或内容不符时，命令返回 2。

### 用同一份服务二进制重新计时

在 Linux 上，将 `original_dir` 指向可信的首次构建目录，里面要有 `countd` 和首行记录了构建信息的 `samples.jsonl`。将 `original_revision` 设为当时的完整 Git 提交号，`new_dir` 设为尚未创建的目录。保持 `examples/countd` 的源码、清单和锁与原构建一致。

```sh
python3 bench/countd/soak.py --reuse-build "$original_dir" --source-revision "$original_revision" --output "$new_dir"
```

`--reuse-build` 与 `--exe` 二选一。采样器核对修订、三个输入文件的摘要、Linux 架构及复制前后的服务摘要，拒绝把复测目录当成首次构建。新日志的 `build_sampler_sha256` 标识原构建使用的采样器，`sampler_sha256` 标识本次采样器。每轮单独预热和计时，保留旧日志。

另开终端用 `python3 bench/countd/soak_report.py "$new_dir/samples.jsonl" --progress --hourly` 查看进度。结束后去掉 `--progress` 执行正式验收。若运行中断，先读原始日志末条 `error` 的 `clients` 和 `cleanup`，再对照成功窗口的 [分阶段耗时](../../docs/design/countd-bounded-concurrency.md#分阶段耗时与异常退出)。运行 `python3 bench/countd/check_soak_trace.py` 可独立检查故障记录和构建复用。

复测时可同时核对首次构建记录和本轮服务文件。

```sh
python3 bench/countd/soak_report.py "$new_dir/samples.jsonl" --progress \
  --original-build "$original_dir/samples.jsonl" --verify-app "$new_dir/countd" \
  --verify-sampler bench/countd/soak.py --verify-project examples/countd
```

`original_build_matched=true` 表示两条构建记录的固定字段相符。复用或核对原件时，首次构建须记录 Linux 平台、原生编译器和四路并发。首次测量的时长、请求和退出结果均不计入本轮。旧外部复测脚本可另用 `--verify-runner` 核对。详见[构建记录与原件](../../docs/design/countd-bounded-concurrency.md#构建记录与原件)。

在 Linux 上，可用首次构建的产物复验两种退出顺序和一次发压延迟。短测的首次构建也可用于此命令。输出目录须为新目录。

```sh
python3 bench/countd/check_soak_failures.py --reuse-build "$original_dir" \
  --source-revision "$original_revision" --output "$PWD/build/countd-soak-failures"
```

`late-client` 让预热后的首个慢客户端延迟 3.5 秒发送，检查采样器清理前服务仍在运行。`finite-service` 核对空请求返回四个零字节、EOF 和 `STOP 1 0`，等服务退出后再尝试第二次连接，检查清理前后都保留退出码 0。两个子目录都应留下以 `error` 结尾的日志。

`delayed-wave` 完成首批请求后暂停发压 5 秒，运行 22 秒短测。脚本根据真实批次起点重算间隔，核对第二个采样窗口首次记录的峰值、下一次启动间隔缩短、服务正常停机和重启。脚本退出 0 表示三个场景均通过。可在输出目录中查看 `delayed-wave/samples.jsonl`，用 `soak_report.py` 的 `--short` 模式复核。

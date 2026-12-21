# 保存到第一条诊断

2026-12-21 · [SUNB-132](https://multica.ai/sunbit/issues/01a2932e-1865-7886-86be-1652919f70b4) · [命令用法](../../../docs/command_line.md#bit-dev)

`bit dev --check` 省去每次保存后手动发起检查的步骤。若人或脚本在保存后立刻启动 `bit check`，在这三个环境里都能更早看到错误。监听的首诊中位数为 52–66 毫秒，增加的时间包含轮询和合并连续写入的等待。每次仍完整解析和检查工程。

## 实测

每格为中位数 / P95，单位为毫秒。每个平台有 20 对热样本。首诊指收到带当轮唯一函数名的完整错误行。

| 平台 | 方式 | 首诊 | 出错到检查结束 | 修复到检查结束 |
| --- | --- | ---: | ---: | ---: |
| macos-arm64 | manual | 10.61 / 12.96 | 16.86 / 19.55 | 41.23 / 46.95 |
| macos-arm64 | watch | 52.01 / 66.36 | 57.67 / 71.25 | 91.64 / 98.43 |
| linux-x64 | manual | 6.18 / 6.53 | 13.71 / 14.17 | 39.48 / 40.07 |
| linux-x64 | watch | 53.71 / 56.46 | 59.76 / 62.67 | 87.55 / 90.13 |
| windows-x64 | manual | 15.58 / 16.99 | 26.71 / 27.84 | 54.83 / 56.47 |
| windows-x64 | watch | 65.62 / 79.81 | 77.87 / 90.86 | 131.68 / 137.67 |

| 平台 | 扫描次数 | 平均每次扫描耗时（微秒） | 等待期间 CPU（单核） |
| --- | ---: | ---: | ---: |
| macos-arm64 | 224 | 424.170 | 0.8757% |
| linux-x64 | 245 | 80.257 | 0.4422% |
| windows-x64 | 241 | 848.527 | 3.8883% |

中断时 `scans` 和 `scan_us` 统计全部扫描次数及墙钟耗时。`cpu_us` 和 `elapsed_ms` 覆盖整个监听循环。`idle_cpu_us / idle_us` 只计两轮检查之间的进程 CPU 时间与墙钟时间，包括两秒静置、扫描、合并等待及手动命令运行期间的轮询。Windows 使用 GetProcessTimes，短窗口有计时粒度误差。这些数据不能推算大型工程或网络文件系统的开销。

## 复测

在仓库根目录运行。Windows 将编译器路径换为 `build/Release/bit.exe`。采集需要全新的输出路径，最后一行可以独立复算已保存数据。

```sh
cmake --build build --config Release --target bit
python3 -I -B test/project_dev.py --exe build/bit
python3 -B bench/edit_build/watch.py --exe build/bit --output build/watch-new.json
python3 -B -m unittest discover -s bench/edit_build -p test_watch.py
```

沿用 [SUNB-124](https://multica.ai/sunbit/issues/01a2932b-bd33-7956-a6c2-4d5d115f9b13) 的真实工程和配对方式。在两个带空格和中文的临时目录复制 [logq](../../../examples/logq)，每种方式共用各自的缓存。分别运行 `bit check --locked --offline` 与 `bit dev --check --locked --offline`。首次检查和一轮预热单列。奇数对监听先行，偶数对手动先行。每轮在 `main.goose` 插入一次不存在的函数调用，再恢复原文件。原子替换返回后开始计时，手动检查计到进程退出，监听计到刷新完成状态。每次核对五个输入的内容。取排序后的第 19 个样本作为 P95。

同一平台的两种方式使用同一份 Release 编译器。基于 `60a32759` 加入本次源码，构建早于提交。三端核对了编译器改动、测试脚本与工程输入的 SHA-256。各记录保留构建目录原有的版本标签和实际二进制摘要。Linux 和 Windows 在同一台 i7-13700F 上错开采集。请按平台内的配对结果比较。

- [macOS 27 arm64](macos-arm64.json) 使用 M1、Apple Clang 21 和 Python 3.12.4，未编入预选包。
- [Ubuntu 22.04 x64](linux-x64.json) 使用 WSL 2、GCC 11.4 和 Python 3.10.12，编入预选包。
- [Windows 11 x64](windows-x64.json) 使用原生 MSVC 19.44 和 Python 3.13.15。版本中的 `sunb131-verify` 是复用的构建目录标签。

## 为什么选择按输入轮询

[Watchexec 2.3.2](https://github.com/watchexec/watchexec/blob/v2.3.2/doc/watchexec.1.md) 将事件合并与执行分开，[Chokidar 4.0.3](https://github.com/paulmillr/chokidar/blob/4.0.3/README.md) 处理编辑器原子保存带来的删除与重建。[notify 8.2.0](https://github.com/notify-rs/notify/blob/notify-8.2.0/notify/src/config.rs) 支持在轮询中比较内容。Sunbit 直接比较路径的文件类型和字节，能识别长度和时间戳均未变化的保存，无需增加宿主依赖。代价是每轮扫描的读取量随可达本地源码增长。

[Cargo 0.91.0](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/core/compiler/fingerprint/mod.rs) 按编译开始时间识别编译期间的编辑。[Lyu 等关于增量构建依赖错误的论文](https://arxiv.org/abs/2404.13295v2) 和 [Russ Cox 的构建输入分析](https://go.dev/blog/rebuild) 也说明了遗漏输入的风险。这里由解析器记录实际查找的本地路径，包括目前缺失、出现后会遮蔽其他包的模块。每轮在读取前记录输入，清单和本地源文件按已记录的字节交给解析器。检查结束立即比对，后续间隔约 25 毫秒，发现变化后等待 20 毫秒稳定再复查。检查中继续保存可能先看到旧结果，随后会看到最新结果。首轮仅支持应用检查，外部缓存和导出包内部按固定输入处理。

[功能回归](../../../test/project_dev.py) 覆盖保留时间戳的等长写入、原子替换、删除恢复、连续保存、切换路径依赖、候选文件冲突、锁漂移、导出目录、无关文件和中断。POSIX 还检查命名管道替换为普通文件后能恢复。macOS 独立复验在 `logq` 追加 12000 个函数以延长检查，在检查期间交替写入错误与修复，六轮的最后结果都对应最新输入。

## 复审后的复测

在 `89753e88` 上复审时，常规程序的文件监听遗漏了内嵌资源。即使主动触发检查，着色器也可能复用已失效的包含文件。现在从实际的编译期读取入口采集 `embed_file`、`embed_shader` 和 GLSL `#include` 的路径，按每轮 AST 缓存着色器。锁和本地构建配置复用扫描到的内容，导出根、标记和两个必要目录按链接本身的类型检查。POSIX 读取快照时以非阻塞方式打开并复核普通文件，去掉小文件重复申请和压缩 64 KiB 缓冲区的步骤。复验命令为 `python3 -I test/project_dev_embed.py --exe build/bit` 及上文的功能和测量命令。

同一组输入重新采集 20 对。下表末列为监听首诊的中位数 / P95（毫秒）。Linux 和 Windows 的等待 CPU 下降，macOS 上升。Windows 和 macOS 的平均扫描时间增加，本轮 macOS 手动首诊中位数也从 10.61 上升到 24.63 毫秒。两次采集相互独立，主机负载不同，不据此断言整体加速。

| 平台及原始记录 | 扫描次数 | 平均扫描（微秒） | 等待 CPU（单核） | 首诊 |
| --- | ---: | ---: | ---: | ---: |
| [macos-arm64](macos-arm64-review.json) | 281 | 572.021 | 1.3578% | 61.74 / 75.65 |
| [linux-x64](linux-x64-review.json) | 246 | 60.915 | 0.3438% | 52.85 / 58.05 |
| [windows-x64](windows-x64-review.json) | 240 | 1096.204 | 2.1917% | 73.73 / 91.58 |

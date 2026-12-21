# dev-fast 的编辑收益和运行代价

[Multica SUNB-125](https://multica.ai/sunbit/issues/01a2932b-d3f4-79fc-bebf-93f046e4658d) · 2026-12-21 · [命令选项](../../../docs/command_line.md#3-building-an-executable)

**开发时需要原生程序，可以显式使用 `bit build --profile dev-fast`。发布时去掉该选项。** 两台机器上，修改 `logq` 或 `countd` 后重新构建的中位耗时降低 35.7% 至 59.5%。代价是可执行文件更大，处理 10 万条日志时耗时约为默认产物的 2.8 至 3.8 倍。空白工程的结果不支持自动启用。

## 采纳条件和结论

[SUNB-124](../README.md) 将 `logq` 编辑后的主要开销定位到宿主 C 编译和链接。改动前用 `--dry-run` 复核了默认和显式 `-O0`，两者均传给宿主 `-O2`。这次在**同一个新版编译器**上比较三种模式，以无优化参数的默认命令为对照。旧版数据仅用于定位开销。

试验前采用看板门槛，每个平台的两个真实应用分别要求热编辑构建中位数降低至少 15%，P95 无稳定退化。本次对主文件和本地依赖分别判定，每组 24 轮，P95 均未上升。表中单位是毫秒，每格依次为中位数和最近秩 P95（第 23 个样本）。降幅为 1 减快速模式中位数与默认中位数之比。

| 平台 | 工程与编辑 | 默认 | 显式 -O0 | dev-fast | 降幅 |
| --- | --- | ---: | ---: | ---: | ---: |
| macOS arm64 | logq 主文件 | 733.53 / 1260.21 | 611.49 / 1436.90 | 336.86 / 977.13 | 54.1% |
| macOS arm64 | logq 依赖 | 682.05 / 1184.13 | 708.40 / 1184.38 | 365.47 / 1146.67 | 46.4% |
| macOS arm64 | countd 主文件 | 352.10 / 749.58 | 352.60 / 758.48 | 226.44 / 397.48 | 35.7% |
| macOS arm64 | countd 依赖 | 533.02 / 776.63 | 547.69 / 1755.73 | 307.04 / 751.70 | 42.4% |
| Linux x64 | logq 主文件 | 500.68 / 545.22 | 383.15 / 396.79 | 203.85 / 209.72 | 59.3% |
| Linux x64 | logq 依赖 | 512.40 / 537.32 | 387.86 / 398.95 | 207.72 / 215.58 | 59.5% |
| Linux x64 | countd 主文件 | 313.06 / 321.34 | 304.25 / 309.10 | 185.23 / 189.36 | 40.8% |
| Linux x64 | countd 依赖 | 313.41 / 330.67 | 300.54 / 328.44 | 184.32 / 192.89 | 41.2% |

macOS 的 96 对真实编辑中有 89 对变快，Linux 为 96 对。macOS 的一分钟负载均值为 6.21 至 9.69，依赖编辑的 P95 只降低约 3%，尾部结论限于这一轮。Linux 对应负载为 0.54 至 1.06。空白工程 `hello` 主文件编辑在 macOS 只缩短 8.3%，Linux 从 49.15 毫秒增至 65.87 毫秒。

## 交付和运行代价

下表取主文件编辑的交付字节中位数，均无额外非系统动态库。命令输出、运行时诊断和锁文件均需通过复验。单独启动和请求处理的耗时不计入构建。

| 平台 | 程序 | 默认字节 | dev-fast 字节 | 增幅 |
| --- | --- | ---: | ---: | ---: |
| macOS arm64 | logq | 168,800 | 219,712 | 30.2% |
| macOS arm64 | countd | 318,064 | 353,488 | 11.1% |
| Linux x64 | logq | 168,696 | 225,424 | 33.6% |
| Linux x64 | countd | 380,496 | 451,808 | 18.7% |

每次成功构建后连续执行两次，分别计到进程退出。`countd` 每次都接收 16 字节并回复一次，再检查 STOP。macOS 的新产物首次启动常需约 295 毫秒。Linux 的 `countd` 主文件编辑后，第二次运行中位数从默认的 10.17 毫秒增至 20.39 毫秒。短运行受系统调度和通信影响，不能据此推算持续吞吐量。

另用未改动的 `logq` 执行 `--count`，将两条样例记录重复 50,000 次。每种模式预热一次，再轮换 24 轮，每次要求输出 100000、无错误且退出码为零。下表为包含进程启动、读入、解析和退出的毫秒数。首次探索后补录了宿主参数、产物摘要和输入摘要，表格使用补录后的完整一轮。

| 平台 | 默认 | 显式 -O0 | dev-fast |
| --- | ---: | ---: | ---: |
| macOS arm64 | 16.51 / 46.45 | 16.76 / 37.45 | 62.43 / 186.48 |
| Linux x64 | 4.93 / 5.84 | 7.71 / 8.13 | 13.80 / 14.41 |

## 实现和实验边界

- [构建器](../../../src/build.h) 仅对最后一次编译生成 C 并链接的命令用 `-O0` 或 `/Od`。不定义 `GS_DEBUG`，不改内联策略。运行时与单独编译的 C 对象保留原有缓存键。区分两种模式的生成 C、链接日志和 MSVC 临时文件。并发构建仍需给出不同的 `-o`。拒绝调试和嵌入运行时的组合，旧版工具链去掉选项即可重建。
- 两台机器使用提交 `765ef8d4` 加本次 `src/main.cpp`、`src/build.h`、`src/native.h` 的改动，Release 开启全部预选包，运行时为 `fc8df77b0efe`。macOS 的本地版本标签是 `dev-fast-765ef8d`，Linux 是 `snapshot-765ef8d`。标签仅标识本地基点，实际编译器按原始数据中的 SHA-256 识别。未发布新候选。
- [macOS 原始记录](macos-arm64.json)和[完整报告](macos-arm64.md)来自 Apple M1、macOS 27、Apple clang 21、Python 3.12.4。[Linux 原始记录](linux-x64.json)和[完整报告](linux-x64.md)来自 i7-13700F、WSL 2 Ubuntu 22.04、GCC 11.4、Python 3.10.12。沿用基线的 Linux 图形配置，未测图形应用、Intel Mac 或 Windows 性能。MSVC 参数由受控编译器验证。
- [采集器](../profiles.py) 沿用[基线输入和编辑规则](../workloads.py)，各模式使用独立的工程和缓存。每六轮覆盖所有顺序，同机串行。冷构建、三次未修改重建、依赖准备、预期拒绝与修复另计。每台有 1,467 条命令观察和 75 条大输入运行记录，保留全部样本。宿主调用记录实际优化参数。每次启动前后核对摘要，检查清单、原锁、诊断、程序输出和退出码。每次构建前移除旧可执行文件。
- 设计参考 [Cargo 0.91.0 的 profile 配置](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/reference/profiles.md)和 [Nim 2.2.4 的外部 C 驱动](https://github.com/nim-lang/Nim/blob/v2.2.4/compiler/extccomp.nim)，分开处理调试语义与宿主优化，避免增加清单格式。[Kotlin 2.0 团队的编辑测量](https://blog.jetbrains.com/kotlin/2024/04/k2-compiler-performance-benchmarks-and-how-to-measure-them-on-your-projects/)和 [Kubernetes 构建系统案例研究，2025 预印本](https://arxiv.org/abs/2510.20041)提供了区分工作负载与资源条件的依据。结论仅使用 Sunbit 自身实测。

## 复验

在仓库根目录从原始记录复算，无需下载工具链。

```sh
python3 -B -m unittest discover -s bench/edit_build
for target in macos-arm64 linux-x64; do
  file="bench/edit_build/dev-fast/$target"
  python3 -B bench/edit_build/profiles.py report "$file.json" | cmp - "$file.md"
done
```

重采使用本机架构的 Release 版 `bit`，带配套标准库和运行时，系统须提供 `/usr/bin/cc`。把 `BIT` 设为该编译器路径。用 `--rounds 1` 可试跑，少于 20 轮的记录不能判定收益。

```sh
set -eu
work=$(mktemp -d)
git archive 8bf32123043402adbf19bc42dc657ce60c1d0a7e examples/logq examples/countd |
  tar -xf - -C "$work"
python3 -B bench/edit_build/profiles.py run --bit "$BIT" --examples "$work/examples" \
  --rounds 24 --output "$work/edits.json"
python3 -B bench/edit_build/profiles.py runtime --bit "$BIT" --input "$work/edits.json" \
  --output "$work/full.json"
python3 -B bench/edit_build/profiles.py report "$work/full.json"
```

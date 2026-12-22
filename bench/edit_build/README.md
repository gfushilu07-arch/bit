# 编辑、构建和交付基线

[Multica SUNB-124](https://multica.ai/sunbit/issues/01a2932b-bd33-7956-a6c2-4d5d115f9b13) · 2026-12-21

改动一个函数后，原生构建的大部分时间花在调用宿主 C 工具链。以 `logq` 的 `-O2` 构建为例，20 次叶函数编辑的宿主占比中位数为 macOS 85.7%、Linux 88.9%。两台机器上三种工程的排序均为 `logq`、`countd`、`hello`。这里按本地版热构建耗时中位数从高到低排，编译与链接由同一条命令完成时只报合计。

新一轮 [dev-fast 三种构建模式对照](dev-fast/README.md) 用同一编译器重放下列编辑，另测了 10 万条日志的运行代价。

[保存后自动检查](watch/README.md) 在三平台用 `logq` 比较手动检查和 `bit dev --check`，分开记录首条错误、检查结束和修复完成的时间。

[源码调试基线](debug/README.md) 记录主程序与路径依赖改行前后的真实停点、变量、构建时间与符号体积。

[新项目实测](first/README.md) 从解包后的 README 创建本地库和应用，记录首次测试、运行输出与编辑器诊断的耗时，验证按文件重跑、调试、重命名和独立交付。

## 实测结果

下表是本地 Release 版的叶函数编辑结果，单位为毫秒。每格记中位数 / P95，每组 20 次。检查和构建计到退出，运行和启动计到首条有效输出。启动列专指刚构建的 `-O2` 产物首次运行。

| 平台 | 工程 | bit check | bit run | build -O0 | build -O2 | 产物启动 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| macOS arm64 | hello | 14.87 / 47.33 | 14.16 / 53.98 | 157.06 / 238.66 | 146.31 / 293.93 | 125.65 / 142.40 |
| macOS arm64 | logq | 51.22 / 81.07 | 57.30 / 98.12 | 447.90 / 724.45 | 463.18 / 883.56 | 293.84 / 303.05 |
| macOS arm64 | countd | 26.88 / 29.19 | 34.84 / 37.46 | 278.04 / 301.81 | 287.16 / 300.71 | 294.67 / 304.31 |
| Linux x64 | hello | 2.31 / 2.89 | 3.72 / 4.14 | 49.69 / 52.51 | 49.49 / 51.10 | 0.58 / 0.73 |
| Linux x64 | logq | 49.45 / 50.75 | 54.94 / 56.65 | 396.98 / 407.36 | 516.01 / 564.67 | 0.69 / 0.79 |
| Linux x64 | countd | 26.91 / 28.72 | 34.61 / 36.03 | 310.50 / 322.97 | 320.52 / 345.05 | 1.57 / 2.22 |

| 原始记录与完整报告 | 机器 | 本地版归档 / 安装字节 | hello / logq / countd 原生交付字节 |
| --- | --- | ---: | ---: |
| [macOS 数据](macos-arm64.json) · [报告](macos-arm64.md) | macOS 27.0，Apple M1，8 核，Apple clang 21.0.0，Python 3.12.4 | 17,640,009 / 43,679,200 | 134,576 / 168,800 / 318,064 |
| [Linux 数据](linux-x64.json) · [报告](linux-x64.md) | WSL 2 Ubuntu 22.04，i7-13700F，24 逻辑核，GCC 11.4.0，Python 3.10.12 | 19,304,059 / 48,091,867 | 138,648 / 168,696 / 380,496 |

交付字节取未改动工程首次 `-O2` 构建，三者额外非系统动态库均为 0 字节。应用交付不计工具链、输入文件或测试数据。完整报告另列 `-O0`、旧版、运行所需非系统库和首次构建缓存。归档用文件长度，安装和缓存按普通文件逻辑字节求和。macOS 用 `otool -L` 递归解析，Linux 用 `ldd`，仅对刚生成的本机应用执行。未解析的库会中止采集。

### 如何解读

- [上一候选](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542)来自 `949caaaf2a53e3ff7f793099e0c75a2fe34d0235`。本地版来自 `a3013465e6b08077be232250aa58b273774e401f`。两版运行时均为 `fc8df77b0efe`。执行 `git diff 949caaaf a3013465 -- src stdlib cmake CMakeLists.txt` 可核对这些源码相同。包装、构建机和系统环境有差别，不能据此归因于编译器优化。
- 两版均启用全部预选包。本地版采用 gfx v5 和 physics 的[固定输入](../../docs/design/sunbit-0.1-workloads.md#本地打包与回退记录)。Linux 缺少部分开发头，保留 X11，关闭 SDL_WAYLAND、SDL_X11_XCURSOR、SDL_X11_XFIXES、SDL_X11_XINPUT、SDL_X11_XRANDR、SDL_X11_XSCRNSAVER 和 SDL_X11_XTEST。图形程序不在本次试验范围内。此配置差异也影响安装体积。
- [命令行规则](../../docs/command_line.md)与 [Builder::CFlags](../../src/build.h) 显示，Sunbit 的 `-O0` 和 `-O2` 改变内联策略，两者在非调试构建上仍向系统 C 编译器传递 `-O2`。当前最值得试验的是降低生成 C 的优化成本。此处没有改变默认行为，也没有测量新的快速预设。
- 两台主机独立运行。每对开始前采集 1、5、15 分钟负载均值。1 分钟值范围分别为 6.10–13.23 和 0.05–0.96。macOS 的 `logq` 编辑构建尾部波动很大，不用单次最快值判定收益。macOS 新产物首次启动也较慢。另用新建的四份 `logq` 连续启动三次，首轮为 288.771、292.952、296.464、290.997 毫秒，后两轮均在 2.910–5.224 毫秒内。此补充观察未合并到配对样本，未确认系统层面的原因。
- 仅覆盖 macOS arm64 和 Linux x64（WSL 2）。Windows、Intel Mac、原生 Linux 主机和长时间吞吐不在这组数字的适用范围内。

## 复算与重新采集

从仓库根目录运行以下命令即可复算，不需要原构建机。报告命令先验证完整记录，再输出 Markdown。单测会逐字节对照两个报告，并对错误输出、过期二进制、缺样、重复样本、锁漂移、命令失败、诊断不符和宿主计时遗漏等注入反例。

```sh
python3 -B -m unittest discover -s bench/edit_build
for target in macos-arm64 linux-x64; do
  python3 -B bench/edit_build/measure.py report "bench/edit_build/$target.json" |
    diff -u "bench/edit_build/$target.md" -
done
```

新采集需要 macOS arm64 或 Linux x64，Python 支持 `tarfile` 的 `data` 过滤器（实测 3.12.4 和带回移补丁的 Ubuntu 3.10.12）、系统 `/usr/bin/cc`，以及本机架构的两份 tar.gz。按[本地发行包步骤](../../docs/testing.md#rehearse-one-local-build)准备本地版。将 `PREVIOUS`、`CANDIDATE` 设为两个归档路径，`CANDIDATE_SHA256` 取自该次构建的清单。上一版使用已固定的候选摘要。保留原始文件名。

```sh
set -eu
work=$(mktemp -d)
git archive 8bf32123043402adbf19bc42dc657ce60c1d0a7e examples/logq examples/countd |
  tar -xf - -C "$work"
python3 -B bench/edit_build/measure.py run \
  --previous "$PREVIOUS" --candidate "$CANDIDATE" --candidate-sha256 "$CANDIDATE_SHA256" \
  --examples "$work/examples" --rounds 20 --output "$work/samples.json"
python3 -B bench/edit_build/measure.py report "$work/samples.json" > "$work/report.md"
```

可用 `--rounds 1` 在新目录试跑。少于 20 对的报告标为试跑。采集不覆盖已有文件，任一预期外的失败使整轮无效。两个 JSON 各含 1,680 条命令观察，含准备轮和特意引入的失败。原始时间用整数纳秒，诊断中的临时目录前缀统一替换为 `<work>`。

## 测量约定

1. 复用 [project_compat.py](../project_compat.py) 的临时工程与交错思路。为每个工程、工具版本及命令分别创建源码副本、HOME、空工具缓存。只使用系统 PATH，全程 `--locked --offline`，禁用 ccache。每轮按旧版、本地版或相反次序执行，同一对使用相同输入。各热编辑组两个顺序各 10 对。系统文件缓存保留。
2. 先空缓存执行一次，再不改源码执行三次。每次原生构建前移走上个输出，原有编译缓存保留。随后 20 对修改主文件中的返回值或计算，单独一对建立依赖编辑起点，再做 20 对只改本地模块的编辑。最后回到基础源码并添加一个未定义函数，验证拒绝后用产生新输出的源码修复。准备轮单独记录，冷构建、故障和修复各只有一对，只供复现。
3. [输入与编辑规则](workloads.py) 固定 `bit init hello` 模板、历史 `logq` 和有限请求 `countd`。两个单文件工程（hello、countd）在依赖准备轮引入本地 stamp 模块。logq 每轮扫描两条固定 JSON 记录，依赖编辑改 query 模块的命中权重。countd 等待 READY，通过回环发送 16 字节，核对大端回复与 EOF，最后检查 STOP 中的请求数、失败数和编辑标记。清单和原锁全程不变。
4. [子进程计时](runner.py) 从启动前取单调钟，到收到首条完整输出或 READY，再到退出。产物启动前已读过文件摘要并检查过依赖，因此磁盘页可能已热。检查命令成功时无输出，用前后源码、清单及锁摘要和退出码校验。JIT 和两档原生产物的输出均须与当次编辑相符。启动前后校验产物摘要，拒绝不同编辑复用同一二进制。
5. [宿主计时](trace_cc.c) 将系统 C 命令原样转交 `/usr/bin/cc`，以单调钟记录从创建进程到等待完成的时间。按调用区分工具探测、运行时对象编译和应用编译链接。总耗时包含包装器开销。剩余时间包含 Sunbit 前端、代码生成、文件操作和进程管理，无法单独推算代码生成耗时。格式 1 校验本次两版实际的调用顺序，变更后端或缓存策略须复核这项约定。
6. [报告](report.py) 独立计算每组中位数、最近秩 P95（20 对取第 19 个值）、各对本地版减旧版差值的中位数。宿主占比先对每个样本求比再取中位数。RSS 来自 `wait4` 的 `ru_maxrss`，macOS 单位是字节，Linux 的 KiB 乘 1024。它不表示进程树同时占用的内存总和，Linux 还可能计入 exec 前继承的 Python 内存高水位，不能据此估算小程序自身的增量内存。

### 设计参考

[hyperfine 1.19.0](https://github.com/sharkdp/hyperfine/blob/v1.19.0/README.md) 将预热和逐轮准备分开，支持逐次导出。[rustc-perf collector](https://github.com/rust-lang/rustc-perf/blob/main/collector/README.md) 的 Full、IncrUnchanged 和 IncrPatched 划分有助于区分未改动与真实编辑，参阅的是 2026-12-21 的主分支文档。这里沿用 Python 标准库和小型 C 包装器，以便同时验证服务回复、产物和锁文件。[Rust 基础设施团队记录](https://blog.rust-lang.org/inside-rust/2026/01/13/infrastructure-team-q4-2025-recap-and-q1-2026-plan/)讨论了用不同机器并行执行编译器基准。[ATC 2023 的顺序效应研究](https://www.flux.utah.edu/paper/duplyakin-atc23)和 [2025 年云端性能波动研究](https://arxiv.org/abs/2504.11826)提示应记录试验顺序和环境波动。本次只跨主机并行，同机串行配对，保留所有原始观测。

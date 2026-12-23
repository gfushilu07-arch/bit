# bit 与 Rust 的四平台托管对照

2026-12-23 · [验收作业](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575) · [脚本版本](https://github.com/gfushilu07-arch/bit/tree/56219464f40f426e7cf644865f4dc0c17082960f) · [原件](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716) · [旧版](https://github.com/gfushilu07-arch/bit/actions/runs/49773690542)

[测量方法和复跑命令](../README.md) · [安装与应用验收](../../../docs/trial-results.md) · [SUNB-151](https://multica.ai/sunbit/issues/SUNB-151)

每个平台用同一台构建机对照 bit lang `snapshot-49df6ca` 和 Rust 1.95.0。原生默认构建配对 Cargo release。函数体修改到首个正确结果一列比较 `bit run` 的 JIT 与 `cargo run` 的开发构建，反映等待时间。冷构建为单次，其他列为三次中位数，单位为毫秒，顺序均为 **bit / Rust**。

| 运行环境与报告 | logq 冷构建 | logq 无改动 | logq 改动到首个结果 | countd 冷构建 | 原始数据 |
| --- | ---: | ---: | ---: | ---: | --- |
| [linux-x64](linux-x64.md) | 1931.1 / 3084.0 | 585.8 / 56.3 | 57.8 / 179.1 | 1840.4 / 256.3 | [186 条](linux-x64.json) |
| [windows-x64](windows-x64.md) | 1695.7 / 5916.5 | 874.8 / 122.8 | 92.0 / 509.3 | 1610.3 / 632.0 | [186 条](windows-x64.json) |
| [macos-arm64](macos-arm64.md) | 2141.1 / 10913.8 | 567.6 / 137.1 | 50.3 / 240.7 | 1335.8 / 394.5 | [186 条](macos-arm64.json) |
| [macos-x64](macos-x64.md) | 3497.6 / 19367.5 | 1395.6 / 231.6 | 135.1 / 676.8 | 3844.3 / 1538.5 | [186 条](macos-x64.json) |

四组短测中，bit 修改函数后更早得到 `logq` 的正确结果，默认原生 `logq` 的处理吞吐也更高，交付字节更少。Cargo 无改动时都命中了整程序缓存，bit 仍需重链。Rust 冷构建 `countd` 用时更少，Linux 和两种 macOS 的 TCP 吞吐也更高。Windows 的回环请求延迟两边均接近 16 ms，这组数据难以区分实现差异。

以 Linux x64 为例，bit 和 Rust 的默认原生 `logq` 分别处理约 794 万与 570 万行/秒，交付 168,696 和 603,336 字节，峰值内存为 2.12 和 2.00 MiB。`countd` 分别处理 5,969 和 8,684 请求/秒，请求 P95 为 0.281 和 0.146 毫秒。开发预设、体积预设与原生默认值按各自报告解读。

`logq` 处理相同的 JSON Lines 输入。Rust 需要编译已下载的 JSON 依赖，bit 用内置模块。`countd` 无第三方 Rust 依赖，测试固定的 4 KiB 请求和停机计数。所有预设先核对程序输出并预热一次再记录启动。22 项 `logq` 行为与 `countd` 的错误、`STOP 7 3`、`STOP 5 0` 均通过。

各报告另列缓存、改依赖、诊断、修复后实跑、原生启动与吞吐、TCP P95、CPU、峰值内存和交付字节。托管机硬件和系统不同，不合并样本。三次热测的 P95 等于最大值，仅供复验。Windows CPU 仍受系统记账精度影响。Linux 另用 GNU time 复核峰值。开发机的[早期样本](../49df6ca/README.md)使用不同预热顺序和部分不同的二进制文件，单独保留。

在本目录用 `shasum -a 256 -c SHA256SUMS` 检查记录。执行 `python3 -B ../report.py linux-x64.json` 可重新生成第一份报告，其他三份替换目标名即可。每个平台的 `*-delivery.json` 包含对应的安装、应用与日志工具验收记录。

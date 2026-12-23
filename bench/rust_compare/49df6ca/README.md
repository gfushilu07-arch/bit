# 在两台开发机上比较 bit 与 Rust

2026-12-23 · [测量方法与重跑命令](../README.md) · [SUNB-151](https://multica.ai/sunbit/issues/SUNB-151)

`logq` 过滤 JSON Lines。修改函数体后，我们测量从启动命令到首个有效结果的等待时间。四组环境中，bit 使用 TinyCC 在进程内执行，各组中位数为 45–131 毫秒，Cargo 开发模式为 174–1,823 毫秒。程序没有变化时，Cargo 三次都复用了整个可执行文件，bit 三次都重新链接。前者的等待时间更短。这两项衡量开发者等待时间，运行方式不同。

下表单位为毫秒，每格按 **bit / Rust** 排列。同一行用相同主机、输入和断言。冷构建每组一次，其他项为三次中位数。原生默认构建与 Cargo release 配对。`countd` 只覆盖固定请求批次和停机行为。

| 主机和完整报告 | logq 冷构建 | logq 无改动 | logq 改函数到首个结果 | countd 冷构建 | 原始样本 |
| --- | ---: | ---: | ---: | ---: | --- |
| [macOS 27 arm64](macos-arm64.md) | 3,627 / 6,484 | 488 / 100 | 69 / 1,210 | 1,256 / 419 | [JSON](macos-arm64.json) |
| [Ubuntu 22.04 WSL2](linux-x64.md) | 1,462 / 1,990 | 479 / 31 | 45 / 174 | 1,409 / 200 | [JSON](linux-x64.json) |
| [Windows 11 x64](windows-x64.md) | 906 / 4,134 | 595 / 159 | 58 / 696 | 877 / 501 | [JSON](windows-x64.json) |
| [macOS 27 x64 经 Rosetta](macos-x64.md) | 1,775 / 28,439 | 527 / 206 | 131 / 1,823 | 1,098 / 3,201 | [JSON](macos-x64.json) |

在三组原生执行环境中，Rust 冷构建无第三方依赖的 `countd` 更快。`logq` 的 Rust 实现需要编译 JSON 依赖，bit 使用自带模块。两边均把网络下载移到计时之前。以 Linux 为例，默认 `logq` 交付 168,696 / 595,384 字节，同一批输入处理 1,292 / 920 万行每秒，峰值 2.08 / 1.90 MiB。bit 在这个输入上用时更短，峰值内存略高。各报告还列出开发和体积预设、改依赖、首诊、修复后实际测试、启动、CPU、网络 P95 和工具链占用。

## 数据来源与限制

- 固定 [49df6caf](https://github.com/gfushilu07-arch/bit/tree/49df6caf6bb70518ec424a0cd65c39a259ce45be)，运行时 `fc8df77b0efe`。[原始构建](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716) 提供三份 x64 下载件。arm64 为同修订、相同 Release 选项的本机构建。正式交付状态见 [SUNB-119](https://multica.ai/sunbit/issues/SUNB-119)。
- [605d95cf 的驱动](https://github.com/gfushilu07-arch/bit/tree/605d95cf/bench/rust_compare) 在各平台读取同一组源码和锁。每份 JSON 的 `files` 已与实际文件的 SHA-256 比对，`bit.compiler_sha256` 已与对应归档内的程序比对。`revision` 表示运行测量脚本时的仓库提交，Windows 与 Linux 在仓库外运行，故为 `null`。
- M1 同一台主机分两次执行。x64 工具和原生程序经 Rosetta 转译，包含初次运行成本，不能代替 Intel 实机数据。i7-13700F 的两次执行分别用 Windows 11 与 WSL2。WSL 用 rustc 1.94.1，其他用 1.95.0。不同主机的结果不合并。Windows CPU 计时可能低于系统刻度。Linux 峰值用 GNU time 复跑。
- 这批样本中，只有 `release` 产物在计时前执行过行为验收。`dev` 和 `small` 的启动时间包含一次首次执行和两次后续执行。以 macOS arm64 的 `logq` 开发预设为例，bit 与 Rust 首次启动分别约为 447 和 452 毫秒，后两次均约为 4–5 毫秒。因此只比较同一预设的两种语言，不跨预设比较启动 P95。后续驱动为三个预设统一增加了一次不计时的启动预热。
- 每份 186 条记录。三次的 P95 是三个值中的最大值。短测只能用于重放与发现问题，不能推断稳定优势。TCP 客户端也占用本机 CPU。当前数据不代表长连接服务、其他硬件或更大项目。

在仓库根目录重放报告，无需安装 Rust 或 bit。

```sh
for target in macos-arm64 linux-x64 windows-x64 macos-x64; do
  python3 -B bench/rust_compare/report.py "bench/rust_compare/49df6ca/$target.json" |
    diff -u "bench/rust_compare/49df6ca/$target.md" -
done
```

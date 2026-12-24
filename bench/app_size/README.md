# 应用交付体积

[Multica SUNB-127](https://multica.ai/sunbit/issues/01a2932c-017b-7732-b82f-13232ceae0ae) · 2026-12-22 · [命令选项](../../docs/command_line.md#3-building-an-executable) · [原始记录与中位数](results/summary.md)

需要减小发布文件时，在工程目录执行 `bit build --profile small`，Windows 可显式加 `--cc msvc`。普通构建保持原样。实测每轮的日志查询程序和 TCP 服务都缩小了，Windows 收益较小且编译更慢。发布前请实测自己的程序，尤其是首次启动、热路径和动态加载的库。

## 交付结果

每格是四轮中位数，单位为字节。以默认构建为分母，比较双方都未手工剥离符号的文件。三个样例都没有需要随程序复制的库，交付总量等于可执行文件大小。共 96 次冷构建和 336 次运行验证。各平台每个组合四次的字节数相同。

| 目标 | hello | logq | countd |
| --- | ---: | ---: | ---: |
| [macOS arm64](results/macos-arm64.json) | 134584 → 53112（−60.5%） | 168808 → 89176（−47.2%） | 318072 → 156904（−50.7%） |
| [macOS x64，Rosetta](results/macos-x64.json) | 117152 → 19840（−83.1%） | 155232 → 63824（−58.9%） | 297072 → 136056（−54.2%） |
| [Linux x64](results/linux-x64.json) | 138648 → 19144（−86.2%） | 168696 → 64032（−62.0%） | 380496 → 300472（−21.0%） |
| [Windows x64](results/windows-x64.json) | 161280 → 159232（−1.3%） | 224256 → 221696（−1.1%） | 359936 → 340992（−5.3%） |

- macOS 27.0，Apple Clang 21.0.0。x64 在 Apple Silicon 上通过 Rosetta 运行，只用来验证交付字节与兼容性，耗时不代表 Intel 硬件。 arm64 两个真实程序复制后的首启都约 440 ms，第二次约 5 ms。旧版 `logq` 在两种模式下均有 Clang 对 `frexp` 参数对齐的警告。这次保留原输入。
- Ubuntu 22.04 x86_64，WSL 2，GCC 11.4.0。`countd` 两种模式首启约 1.3 ms，再启约 19 ms。两种结果都保留，不能用它们推算长期吞吐量。
- Windows 11 x64，Visual Studio 2022，MSVC 19.44.35224。`logq` 冷构建从 1058.301 增至 1103.781 ms，`countd` 从 981.012 增至 1111.634 ms。10 万行扫描的第二轮运行从 16.373 增至 16.640 ms。没有在此机器上验证真实 clang-cl。

## 先试编译参数，再改驱动

[独立试验](probe.py)从默认构建的 `-v` 输出取得实际运行时编译与程序编译链接命令。在独立缓存里重放，分别改变尺寸优化和段回收。下表每格按 hello / logq / countd 顺序给出一次筛选的字节数。最终验收另用改后的驱动独立重建。

| 目标 | 默认 | 只优化尺寸 | 只回收未使用段 | 两者同时启用 |
| --- | --- | --- | --- | --- |
| macOS arm64 | 134584 / 168808 / 318072 | 119096 / 153432 / 302600 | 53112 / 89176 / 156904 | 53224 / 89432 / 157592 |
| macOS x64 | 117152 / 155232 / 297072 | 93576 / 123520 / 273488 | 19840 / 63824 / 136056 | 19952 / 55872 / 128512 |
| Linux x64 | 138648 / 168696 / 380496 | 107760 / 138648 / 353944 | 23096 / 67144 / 313528 | 19144 / 64032 / 300472 |
| Windows x64 | 161280 / 224256 / 359936 | 160256 / 221696 / 352768 | 160256 / 224256 / 348160 | 159232 / 221696 / 340992 |

- macOS arm64 的三个程序都在保留 `-O2`、只加 `-Wl,-dead_strip` 时最小。复用普通运行时对象。补测 x64 时，两个实际应用加尺寸优化还可再省 7952 B 和 7544 B。本次保持 macOS 两个目标的参数一致，避免新增运行时编译和缓存。
- Linux 用 `-Os -ffunction-sections -fdata-sections` 编译运行时与生成的 C，再加 `-Wl,--gc-sections`。Windows 的 MSVC 风格驱动用 `/O1 /Gy /Gw` 和 `/link /OPT:REF`。MSVC 部分选项隐含其他优化，默认链接也可能启用引用回收。这里比较完整命令组合，无法分离每个开关的边际收益。
- [构建器](../../src/build.h)分别处理生成程序、运行时和其他对象。Linux 和 Windows 的运行时对象与锁单独缓存，所有平台的生成程序都写在 `small/` 下。包、用户 C 文件及 JIT 保持原策略。[驱动](../../src/main.cpp)把显式导出函数传给链接器作为保留入口。没有强制合并相同函数、自动剥离符号或改写已签名的产物。
- 设计对照了 [Rust 1.90.0 的平台链接参数](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_codegen_ssa/src/back/linker.rs#L626-L649)、[LLVM 21.1.8 的 Mach-O 可达性标记](https://github.com/llvm/llvm-project/blob/llvmorg-21.1.8/lld/MachO/MarkLive.cpp)和 [MaskRay 的段回收分析](https://maskray.me/blog/2021-02-27-linker-garbage-collection)。实际用 Apple 系统链接器、[GCC 11.4](https://gcc.gnu.org/onlinedocs/gcc-11.4.0/gcc/Optimize-Options.html) 和 [Visual Studio 2022 的链接选项](https://learn.microsoft.com/en-us/cpp/build/reference/opt-optimizations?view=msvc-170)。参考 [Bloaty 1.1](https://github.com/google/bloaty/releases/tag/v1.1) 区分文件字节与内存占用。[CC 2025 的链接后代码提取研究](https://cyclelaboratory.github.io/publication/cc_2025/)涉及额外的二进制变换，本次仅依赖宿主编译器和链接器。

## 字节与兼容性核对

[原始记录](results/)的 `generated_c` 和 `runtime_object` 分别是生成的 C 源文件和运行时对象的字节数，均留在构建机。两种模式生成相同大小的 C。运行时对象在 macOS arm64 和 x64 上分别为 117800 和 125912 B，Linux 从 158048 增至 180464 B，Windows 从 316272 降至 239815 B。Linux 的中间文件变大，链接后才省下空间。对象里有重定位与段表，不能把它的大小直接当成最终程序中的运行时代码量。

[格式检查](inspect_binary.py)复用发行目标校验。记录 Mach-O 文件入口偏移、ELF 入口地址、PE 入口 RVA，核对导入、导出数和符号表条目。系统库不计入分发字节。POSIX 另查非系统依赖，PE 查直接及延迟导入。遇到需要另带的文件时，三个固定样例都会拒绝出报告。

| 目标 | 直接系统依赖 | 导出条目，依次为 hello / logq / countd |
| --- | --- | --- |
| Mach-O arm64 和 x64 | libSystem.B.dylib | 184 / 184 / 471 → 8 / 18 / 126 |
| ELF x64 | libc.so.6，logq 还用 libm.so.6 | 3 / 3 / 3 → 2 / 3 / 2 |
| PE x64 | kernel32.dll，countd 还用 advapi32.dll、api-ms-win-core-synch-l1-2-0.dll、user32.dll、ws2_32.dll | 0 / 0 / 0 → 0 / 0 / 0 |

三个样例没有显式导出。部分未引用的实现符号随链接被移除。所有样本都没有发现调试信息，单独符号文件为 0 B。POSIX 运行同一文件后在交付目录内用 macOS `strip -x` 或 Linux `strip -s`，重新核对入口、依赖、导出数、符号减少和运行行为。arm64 还用 `codesign --verify` 检查签名。PE 没有 COFF 符号表或 PDB，表中用横线表示未执行二次剥离。

[ABI 回归](../../test/small_abi.py)为 small 单独编译一个程序，检查未被调用的 `goose_add`。POSIX 用 `nm` 校验，MSVC 验证保留参数和链接成功。共享库仍按原模式生成，由独立宿主连续两次调用初始化、加法和退出。动态回调测试删除构建树、换工作目录，再分别验证回调输出和移走库后的错误。下表将必带库单列，避免漏算运行时加载的文件。

| 目标 | 回调程序默认 → small（B） | 必带回调库（B） | 独立共享库测试（B） |
| --- | ---: | ---: | ---: |
| macOS arm64 | 135288 → 56248 | 51024 | 35280 |
| macOS x64 | 117864 → 35240 | 13616 | 14376 |
| Linux x64 | 139504 → 38576 | 16600 | 17664 |
| Windows x64 | 175616 → 173568 | 104448 | 148992 |

## 如何复算与重新采集

在仓库根目录用 Python 3.10+ 复算。第一条还会重放错误记录的反例，并在 macOS 和 Linux 上试编小程序检查剥离。Windows 跳过该 POSIX 检查。

```sh
python3 -B -m unittest discover -s bench/app_size
python3 -B bench/app_size/report.py bench/app_size/results/macos-arm64.json bench/app_size/results/macos-x64.json bench/app_size/results/linux-x64.json bench/app_size/results/windows-x64.json
```

重新测量需同架构的 Release 编译器、配套 `tcclib`、当前源码树的 `stdlib` 和系统 C 工具链。macOS 需 Xcode 命令行工具，Linux 需 binutils 和 ldd，Windows 使用安装 MSVC 的 x64 开发者命令行。以下是 POSIX 命令，在仓库根目录运行。Windows 可用 Git Bash，把 `python3` 换成 `python`、`build/bit` 换成 `build/Release/bit.exe`。x86_64 Mac 的转译复验要让编译器和 Python 都以 x86_64 运行。

```sh
work=$(mktemp -d)
git archive 8bf32123043402adbf19bc42dc657ce60c1d0a7e examples/logq examples/countd | tar -xf - -C "$work"
python3 -B bench/app_size/probe.py --exe build/bit --examples "$work/examples"
python3 -B bench/app_size/measure.py --exe build/bit --examples "$work/examples" --rounds 4 --output "$work/raw.json"
python3 -B bench/app_size/report.py "$work/raw.json"
python3 -B test/small_abi.py --exe build/bit --profile small
```

[固定输入](../edit_build/workloads.py)来自 [SUNB-124](../edit_build/README.md)，包括 hello 模板、日志查询和有限次服务。采集器校验输入摘要和原锁，固定 `--locked --offline`。只在本机重放本次生成的命令和可执行文件。Linux 与 Windows 的定时采集在同一台机器上错开运行。

1. [每轮](measure.py)为三个程序各建一对默认与 small 产物，轮换先后顺序。每次用独立工程和全新缓存。冷构建从调用 `bit build -v` 到进程退出，含工具链探测，排除复制 SDK 的时间。核对运行时与程序的优化参数。命中 SDK 预编对象时记录 `runtime_bundled`，在计时结束后用同一命令的 `--dry-run` 取得本机重编运行时的参数，并核对链接命令与实跑一致。独立筛选仍会按每种参数重编运行时。预处理探针不算一次编译。保留编译器和产物 SHA-256、平台与编译器版本，摘要用于识别这次产物。
2. 只把程序复制到空目录，检查复制前后的字节摘要，删除临时 SDK、源工程和缓存，清空 PATH 和动态加载覆盖项。对原文件及各自的剥离版本都做[两次运行](exercise.py)，分别记录输出、错误与纳秒计时。首启指本次复制或剥离后第一次运行，不清系统页缓存。末列是第二次执行的工作负载耗时。
3. hello 计启动到退出。logq 启动计两条记录的完整命令，运行计另一次扫描十万条的完整命令。第三条非法时必须精确报出文件和行号并返回 1。countd 启动计至 READY，运行计从就绪到完成一次 16 字节 TCP 请求、四字节回复、EOF 和 `STOP 1 0`。非法参数必须返回 2 并打印用法。诊断校验与输入准备都不计入运行时间。
4. [报告](report.py)按组合给出中位数。CI 核对存档、构建选项与 ABI，不使用短时采样作性能门槛。复审增加了重复优化参数、错误顺序、遗漏诊断、外置依赖、符号信息和部分记录的拒绝测试。另用当前版本的 `examples/countd` 复验 7 次请求，覆盖超限、超时、恢复和 `STOP 7 3`。这个程序的结果未混入历史样例。

## 2026-12-22 复审

独立复审重现了两种冲突。通过 `-D` 或头文件意外改名的导出在普通构建中会失去声明的符号，在 macOS small 中还会因保留原名而链接失败。现在包装函数与宿主头都在预处理时指出冲突，调用者应移除宏或显式改名。依据为[规范 §7.11](../../docs/goose_spec.md#711-exporting-goose-functions-to-c)和 [GCC 的预处理诊断](https://gcc.gnu.org/onlinedocs/cpp/Diagnostics.html)。

原采集器还会接受提前剥离本地符号的链接选项，直到复算才报错。现在写出前与复算共用同一校验，核对构建组合、对象大小、入口、依赖、摘要、计时与剥离结果，并识别 ELF 行号节和外部调试引用。原始四轮数据逐项复算通过，保留原计时。重建四个目标后各另跑一轮，24 个文件的交付字节与原表一致。

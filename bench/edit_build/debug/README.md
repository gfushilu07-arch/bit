# 源码调试的构建时间与符号体积

[Multica SUNB-126](https://multica.ai/sunbit/issues/01a2932b-ea95-7ca4-abc9-fdc5ec3a0b39) · 2026-12-22 · [调试指南](../../../docs/debugger.md) · [自动复验](../../../test/debug_source.py)

**源码断点和单步继续用 `bit build -g`。** 它已经包含运行时检查、宿主调试信息、源码行和变量映射，默认关闭 Sunbit 内联。`--debug-info` 是同义选项。没有额外的配置需要 `dev-debug`，再增加一个名称会让帮助、参数冲突和默认值多一处要同步。已有工程、锁文件和命令无需迁移。

## 断点实测

测试在临时目录中创建 `调试 客户端` 和路径依赖 `计算 库`。每次构建均离线并锁定依赖。先在主程序单步越过调用，再独立启动同一程序，在库里检查参数和调用者。每次都核对实际栈帧的绝对路径、函数名和行号，继续至输出和退出码均正确。按这次生成的 `main.debug.json` 查找 C 名称，只在赋值后验证局部变量。

| 本轮输入 | 主程序停点 → 单步 | 依赖停点 → 单步 | 参数 | 调用者 | 两处赋值后的值 / 退出码 |
| --- | --- | --- | --- | --- | --- |
| `w * h` | main.goose 3 → 4 | calc.goose 3 → 4 | 6，7 | main.goose 3 | 42 / 0 |
| 加一行注释，改为 `w * (h + 1)` | main.goose 3 → 4 | calc.goose 4 → 5 | 6，7 | main.goose 3 | 48 / 0 |

- macOS 27.0 arm64，Apple LLDB 2103.0.37.1，以及 Ubuntu 22.04.5 x64（WSL 2），GDB 12.1，均在严格模式下通过表内四次实停。Windows 11 x64 验证 MSVC 最终链接 PDB 的路径、GUID、age、源码绝对路径和函数名，未运行交互式断点。同一路径重建时观察到 GUID 相同、age 从 1 变到 2，换回旧 PDB 会被拒绝。
- 改行后依次运行 `--debug`、`--profile dev-fast`、默认构建，三次输出均更新为 48，旧调试 C 和映射保持原字节。再次 `-g` 后，库第 3 行的旧指令消失，局部变量的声明与作用域结束行一起移动。显式 `-O1 --debug-info`、`-g -O2` 均重新生成映射。内联可能消掉函数帧。
- 同一有符号溢出用例在 `--debug`、`-g` 下报告第 6 行并退出 1，默认和 `dev-fast` 回绕到 `-1294967296`。这些检查遵循[运算规则](../../../docs/goose_spec.md)和[构建参数](../../../docs/command_line.md#3-building-an-executable)。
- 映射可被同一入口的后续构建改写，甚至发生在链接成功之前。此处只验证刚成功构建的程序和固定输入。构建身份、初始化证明和机器协议见 [AI 调试设计](../../../docs/design/sunbit-ai-debugging.md)。

## 8 轮热编辑实测

每个平台、每个选项预热一次。每轮在两个公式间切换，四种模式使用相同输入，起始模式循环轮换。新输出名避免符号残留和旧 PDB 增量链接。计时包含启动、编译和链接，排除写入源码、运行程序与统计符号。macOS 和 Linux 复用[仓库测量器](../runner.py)的 `wait4`，避免 Python 3.10 限时等待的轮询误差。Windows 使用进程句柄等待，计入捕获构建输出所用临时文件的创建和读取时间。

`default` 无额外选项，`dev-fast` 传 `--profile dev-fast`，`debug` 传 `--debug`，`source` 传 `-g`。字节数列出实测范围。macOS 统计整个 dSYM 目录下的文件，Windows 统计最终 PDB。**Linux 统计 ELF 内的调试段，已包含在程序字节中。** 这些数字不含构建缓存、生成的 C、JSON 和编译器自己的 PDB。零代表未生成对应的调试数据，程序仍可能包含普通符号。

| 平台 | 模式 | 中位数 ms | 范围 ms | 程序字节 | 调试信息字节 |
| --- | --- | ---: | ---: | ---: | ---: |
| macos-arm64 | default | 374.87 | 221.95–924.98 | 134,584 | 0 |
| macos-arm64 | dev-fast | 347.11 | 219.62–610.92 | 135,048 | 0 |
| macos-arm64 | debug | 535.57 | 322.36–965.20 | 278,200 | 190,129 |
| macos-arm64 | source | 434.66 | 306.59–1517.20 | 278,408–278,504 | 190,593–190,793 |
| linux-x64 | default | 37.69 | 37.47–38.56 | 138,648 | 0 |
| linux-x64 | dev-fast | 51.30 | 50.97–52.01 | 145,472 | 0 |
| linux-x64 | debug | 68.77 | 68.13–69.25 | 642,952 | 285,026 |
| linux-x64 | source | 69.00 | 68.19–69.65 | 643,464–643,472 | 285,467–285,468 |
| windows-x64 | default | 218.35 | 195.66–573.02 | 161,792 | 0 |
| windows-x64 | dev-fast | 205.91 | 190.10–619.01 | 162,816 | 0 |
| windows-x64 | debug | 274.56 | 264.01–580.11 | 855,040 | 7,917,568 |
| windows-x64 | source | 762.57 | 250.38–895.10 | 855,040–855,552 | 7,909,376–7,917,568 |

这是小工程的本地观测。macOS 和 Windows 波动较大，不能从这些中位数推断模式间的稳定速度差异。真实应用的编辑性能另见 [dev-fast 对照](../dev-fast/README.md)。本轮没有测 macOS x64 或托管 CI 的耗时。

## 重放与来源

原始记录含每个平台实际 `bit` 的 SHA-256、宿主编译器、轮次和逐次测量。源码基线 `16ad5cfe` 加本次驱动帮助更新，Release 构建。使用 [macOS Clang 21.0.0](macos-arm64.json)、[Linux GCC 11.4.0](linux-x64.json) 和 [Windows MSVC 19.44.35224](windows-x64.json)。从仓库根目录运行，最后两行分别用于相应平台，输出文件须为新路径。

```sh
python3 -B bench/edit_build/test_debug.py
python3 -B test/debug_source.py --exe build/bit --require-debugger --measure build/debug-new.json
python -B test/debug_source.py --exe build/Release/bit.exe --measure build/debug-win-new.json
```

- 参考 [Rust 调试信息测试指南 2026 年 9 月版](https://rustc-dev-guide.rust-lang.org/debuginfo/testing.html) 和 [LLVM LLDB 测试工具](https://github.com/llvm/llvm-project/blob/main/lldb/packages/Python/lldbsuite/test/lldbutil.py)对停点和变量的检查。本轮用 [LLDB](https://lldb.llvm.org/man/lldb.html) 与 [GDB](https://sourceware.org/gdb/current/onlinedocs/gdb.html/Mode-Options.html) 的批处理命令，关闭初始化脚本，按顺序匹配所需字段，避开地址和整份输出。文本匹配仅用于已知的测试程序。
- 复审时在 GDB 12.1 第 4 行加设另一断点。行号和值仍然吻合，但单步被打断。回归按命令分隔两次暂停，要求 LLDB 报告跨步完成，并拒绝 GDB [信号暂停](https://sourceware.org/gdb/current/onlinedocs/gdb.html/Signals.html)和额外断点。
- 依据 [MSVC 链接符号说明](https://learn.microsoft.com/en-us/cpp/build/reference/debug-generate-debug-info?view=msvc-170)和 LLVM 的 [MSF 7](https://llvm.org/docs/PDB/MsfFile.html)、[PDB Info](https://llvm.org/docs/PDB/PdbStream.html)、[DBI](https://llvm.org/docs/PDB/DbiStream.html) 格式，按逻辑流读取测试生成的文件。按 [LLVM 22.1.4 的 ProcRefSym 结构](https://github.com/llvm/llvm-project/blob/llvmorg-22.1.4/llvm/include/llvm/DebugInfo/CodeView/SymbolRecord.h)匹配完整函数名，避免把 `area_g4` 当作 `calc_area_g4`。无需安装额外调试插件。
- [debug-gym 作者实验](https://www.microsoft.com/en-us/research/blog/debug-gym-an-environment-for-ai-coding-tools-to-learn-how-to-debug-code-like-programmers/)和 [Debug2Fix，2026 年 2 月](https://www.microsoft.com/en-us/research/publication/debug2fix-debug2fix-supercharging-coding-agents-with-interactive-debugging-capabilities/)讨论用交互调试收集证据。这里的实停验证只证明原生工具能观察到目标值，AI 修复效果仍需独立试验。

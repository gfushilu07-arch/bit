# 从第一个测试到独立程序

2026-12-22 · [SUNB-129](https://multica.ai/sunbit/issues/01a2932d-cfa2-700f-8e27-5cbe67f0c886) · [新手示例](../../../README.md#first-project) · [监听设计](../../../docs/design/sunbit-dev.md)

三平台各进行 5 次自动试用，15 次都通过。每次创建新目录和缓存，以同一个应用 `hello` 和本地库 `calc` 完成测试、编辑、定位错误、修复、重命名和交付。尚无独立用户试用反馈。

## 耗时

各列为 5 次实测的中位数，单位为毫秒。平台链接包含每次的纳秒记录、版本和编译器文件摘要。

| 环境 | 首次库测试 | 首次应用测试 | 首次输出 42 | 首条编辑诊断 |
| --- | ---: | ---: | ---: | ---: |
| [macOS 27 arm64](macos-arm64.json) | 35.85 | 32.05 | 25.02 | 172.18 |
| [Ubuntu 22.04 x64，WSL 2](linux-x64.json) | 7.71 | 8.08 | 11.08 | 164.34 |
| [Windows 11 x64](windows-x64.json) | 58.24 | 65.15 | 22.40 | 172.06 |

- 用 `perf_counter_ns` 从启动各条命令前计到读取完整输出行。两个模板分别测量 `bit test` 报告 `1 passed, 0 failed` 的时间。应用接入本地库并更新锁后，测量 `bit run` 输出 `42` 的时间。每条命令还需正常退出，输出必须完全匹配。计时包含进程启动和读取管道的调度开销，排除解包、工程创建、用户操作和退出等待。
- [独立 LSP 客户端](../../../test/first_project_lsp.py)先打开无错误的文件，再从发送首次 `didChange` 计到收到对应文档的诊断，校验 `missing_total`、级别和位置。此列包含服务器等待编辑稳定的时间，排除服务器启动。
- 每次重建工程和工具链缓存，沿用系统文件缓存。样本量小，机器、系统和编译配置不同，不据此比较平台快慢或设定性能门槛。

## 验证范围

使用 `3e8545d3` 的编译器源码和本轮 README。`snapshot-129` 是本地 Release 构建标签。三套工具链用 `scripts/package_release.py` 打包，清空编译时标准库与 TinyCC 路径。macOS 和 Linux 使用 tar.gz，Windows 使用 ZIP，均重新解包到临时目录。Linux 复用带 gfx 和 physics 的构建。没有发布新候选，也没有在独立 Linux 物理机或 Intel Mac 上复验。

1. [回放脚本](../../../test/first_project.py)核对解包后的 README 命令并直接取其中的源码。使用空 PATH、不可用的 C 编译器及禁用 Git 传输的环境，完成模板测试、添加路径依赖、离线锁定、检查、JIT 和监听。用普通写入把加法改成减法，等待所选测试断言失败。
2. 保持监听，在另一个进程[核对调试报告](../../../test/first_project_debug.py)。macOS 使用 Apple LLVM 21 的 LLDB DAP，Linux 使用 GDB 12.1 的 MI2 接口。两者均命中 `logic.goose:7`，读取 `a=19`、`b=23`、`total=-4`，被调试测试退出 1，调试命令退出 0，进程已回收。Windows 校验 `unsupported_backend`、退出 2、未启动目标。Windows 尚无源码调试后端。
3. 原子替换修复断言，再制造编译错误并修复。中断监听后用 LSP 验证未保存的错误及清除诊断，拒绝与参数冲突的改名，应用局部变量的两处合法编辑。保持时间戳替换库文件，观察应用依次输出 42、41、42。
4. 用 JIT 和原生后端重测。原生构建后仅移动可执行文件，在空 PATH 下启动，输出 42。核对应用锁文件从显式更新后内容和修改时间均未变化。

## 复验

[SUNB-147 复审](https://multica.ai/sunbit/issues/01a29dab-7f80-77fb-bbb0-defc211e04ba) 后，计时器只接受标准输出中完整的 LF 或 CRLF 行，单独检查标准错误、退出码和管道结束。可运行 `python3 -IB test/first_project_timing.py` 验证错误流、缺少换行、额外输出和非零退出都会被拒绝。上表保留原测量，本次三平台另各回放一次完整流程。

在源码仓库根目录运行，使用 Python 3.10 或更新版本、原生 C 工具链和[对应调试器](../../../docs/debugger.md#requirements-and-limits)。`--package` 指向含有本轮教程、标准库、TinyCC 和驱动的完整安装目录。输出文件应使用新路径。

```sh
python3 -IB test/first_project.py --package /path/to/unpacked --repeat 5 --output first.json
```

另在三平台各通过以下 11 项回归。`project_dev` 包含多选、目录外调用、路径别名、逐个恢复缺失入口和导入解除。`project_dev_process` 检查端口交接和中断后的进程回收。`project_vendored` 复验三版锁、离线目录与 CLI/LSP 解析，`lsp_protocol` 覆盖原有客户端交互。Windows 用 `bit.exe`，在未预加载 MSVC 环境的普通终端运行 `sunbit_cli`，以便验证自动发现。

```sh
python3 -B test/sunbit_cli.py --bin-dir "$PACKAGE" --unpacked
for name in project_dev project_dev_embed project_dev_process project_library \
    project_test_cli project_test_json project_test_debug project_lsp lsp_protocol project_vendored
do
    python3 -B "test/$name.py" --exe "$PACKAGE/bit" || exit 1
done
```

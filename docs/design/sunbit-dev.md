# 保存后重跑应用和测试

2026-12-21 · [SUNB-133](https://multica.ai/sunbit/issues/01a2932e-302e-7dc3-b381-9efc31f7d3e7) · [命令用法](../command_line.md#bit-dev) · [监听输入与成本](../../bench/edit_build/watch/README.md)

`bit dev` 在清单所在目录运行应用，`bit dev --test` 重跑全部 JIT 测试。两者都会在启动时执行代码，只应在可信工程中使用。只看诊断可沿用 `bit dev --check`。三种模式都要求原锁和离线解析。程序的标准输入立即读到文件结束。

## 一次保存如何生效

1. [监督循环](../../src/project_watch.h)约每 25 毫秒比对已读取的本地输入，最后一次变化后等 20 毫秒再处理。稳定后先结束旧进程组，再发出 `checking`。这让新旧程序可以绑定同一端口，代价是检查和编译期间服务中断。出错时保持停服，修复并保存后重新检查。
2. 主进程复用编译器前端，按本轮依赖重建监听集合。测试模式还调用 [ProjectTestsIn](../../src/project_test.h)，检查每个测试入口及其测试专属依赖。任何入口预检失败都不会启动本轮套件。预检结束再扫一次，已有新编辑就跳过这次启动。
3. 通过后由 [WatchProcess](../../src/process.cpp) 直接启动同一个 `bit` 的 `run` 或 `test`，沿用已有编译、锁校验和执行路径。子进程会再次加载并编译，换来用户代码崩溃时监听仍可继续。启动期间的保存由下一轮扫描接收。各文件没有跨进程的原子快照，连续保存时允许短暂出现中间版本。
4. 正常退出、断言失败或崩溃只报告退出码，等下一次编辑。中断请求取消当前检查并结束受管进程。强制结束不会运行用户的退出钩子，已完成的外部写入无法撤销。

运行和测试模式还跟踪本地 `.build` 声明的 `c_sources` 和 `c_headers`。独立复审时，修改头文件和保留原时间戳的等长 C 文件都能触发重启，但仍加载旧库。[原生构建](../../src/native.h)现在把这些文件的内容摘要纳入本地缓存判断，覆盖对象前先让旧标记失效，写入成功标记前再次检查输入。普通 `bit run` 和 `bit build` 也使用这项校验，首次可能重建。未声明的传递包含文件和 CMake 内部输入不会触发重启。锁定检出目录仍按固定内容处理。

## 中断与回收范围

[Watchexec 2.3.2](https://github.com/watchexec/watchexec/blob/v2.3.2/doc/watchexec.1.md) 将合并事件和重启策略分开，[Air 1.63.0](https://github.com/air-verse/air/blob/v1.63.0/runner/util_linux.go) 在 Linux 向进程组发信号。Sunbit 复用[现有进程组实现](../../src/process_group.h)，无需另装文件监听器。POSIX 保留可等待的组长，结束整组后回收直接子进程。Windows 在创建时把进程分配给[作业对象](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)，关闭作业句柄结束成员。即使组长刚刚自然退出，也会清理同组后代。

[嵌套时限实验](sunbit-projtest-timeouts.md)表明，POSIX 上外层进程组不能终止另起一组的后代。开发命令因此调用普通 `bit test`，不接受 `--timeout-ms`。应用自己调用 `process::run_managed` 或带时限的 `bit test` 仍会建立独立组。macOS 实测让子进程先写标记，等 400 毫秒再写文件，在第一个标记出现后中断监听。普通 `process::run` 没有第二次写入，`run_managed` 仍能写入，见 [SUNB-136](https://multica.ai/sunbit/issues/01a2980d-2720-7d57-99f1-d08ae711b304)。主动脱离组或作业的程序不在回收保证内。

[Sameer Ajmani 的管道取消分析](https://go.dev/blog/pipelines)讨论下游停止读取时上游阻塞的问题。这里让子进程直接继承输出，监督循环无需等待转发线程读到结尾。监督消息按 512 字节分块，POSIX 每次先轮询可写状态，Windows 对管道写入等待 20 毫秒后请求取消。满管道可能截断诊断。Windows 独立复验中，整块取消曾丢掉全部错误文本，分块后仍能读到出错函数名。

## 三平台实测

每格为一次功能回归中的毫秒数。检测从原子保存结束到收到 `checking`，包括合并等待和旧组清理。预检从 `checking` 到收到 `running` 或 `testing`。编译及启动从这条启动消息开始，到观察到程序首条语句写完 5 字节为止，包含子进程启动、编译和约 5 毫秒粒度的轮询。接管从同一条消息量到本机 TCP 首次返回新版本，**已包含编译及启动**。保存到响应按检测、预检和接管之和计算。

| 平台 | 操作 | 检测 | 预检 | 编译及启动 | 接管 | 保存到响应 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| macos-arm64 | 应用保存 | 27.03 | 7.61 | 19.02 | 49.81 | 84.46 |
| macos-arm64 | 错误修复 | 51.71 | 8.67 | 23.44 | 55.74 | 116.13 |
| macos-arm64 | 测试保存 | 50.14 | 9.26 | 30.79 | 56.75 | 116.16 |
| linux-x64 | 应用保存 | 46.73 | 12.81 | 10.62 | 26.84 | 86.38 |
| linux-x64 | 错误修复 | 47.40 | 10.99 | 10.59 | 27.20 | 85.59 |
| linux-x64 | 测试保存 | 41.25 | 6.62 | 17.02 | 33.30 | 81.17 |
| windows-x64 | 应用保存 | 52.80 | 10.50 | 20.49 | 61.27 | 124.58 |
| windows-x64 | 错误修复 | 52.76 | 16.27 | 21.37 | 77.71 | 146.73 |
| windows-x64 | 测试保存 | 69.19 | 11.37 | 52.48 | 108.82 | 189.38 |

停止耗时从发送 SIGINT 或 Windows Ctrl-Break 到监听命令退出。退出后另测端口重新绑定与延迟文件写入。参考 [ICSE 2024 的超时测试研究](https://arxiv.org/abs/2402.05223)，通过条件取决于实际响应、回收与文件状态。单次采样不用于比较平台性能。

| 平台及原始纳秒数据 | 应用等待连接 | 测试等待连接 | 应用两条输出管道满 | 检查诊断无人读取 |
| --- | ---: | ---: | ---: | ---: |
| [macos-arm64](../../bench/edit_build/dev/macos-arm64.json) | 1.29 | 37.66 | 8.88 | 38.49 |
| [linux-x64](../../bench/edit_build/dev/linux-x64.json) | 32.65 | 32.33 | 8.06 | 32.08 |
| [windows-x64](../../bench/edit_build/dev/windows-x64.json) | 18.35 | 19.39 | 64.31 | 63.62 |

三个 Release 构建均使用 `261b3e48` 上的本轮改动。macOS 27 arm64 使用 M1、Apple Clang 21 和 Python 3.12.4。Ubuntu 22.04 x64 使用 WSL 2、GCC 11.4 和 Python 3.10.12。Windows 11 x64 使用 MSVC 19.44 和 Python 3.13.15，原始版本中的 `sunb131-verify` 来自复用的构建目录。Linux 和 macOS 的采样在最后一次仅改 Windows 管道分块的补丁之前完成。

## 复验

在仓库根目录使用 C 工具链和 Python 3.10 以上版本运行。Windows 的程序路径改为 `build/Release/bit.exe`。输出文件应使用新路径。省略 `--output` 时只输出结果。

```sh
cmake --build build --config Release --target bit
python3 -I -B test/project_dev.py --exe build/bit
python3 -I -B test/project_dev_embed.py --exe build/bit
python3 -I -B test/project_dev_process.py --exe build/bit --output build/dev-new.json
```

[命令回归](../../test/project_dev.py)核对原锁、参数、工作目录、测试发现、原生输入和错误恢复。[嵌入资源回归](../../test/project_dev_embed.py)覆盖文件与着色器。[进程回归](../../test/project_dev_process.py)将版本编入程序，通过普通子进程监听系统分配的回环端口。它在连续保存、检查失败、修复和中断时核对实际响应、端口释放与旧进程能否写入标记，另以无人读取的管道复验中断。

## 离线校验与缓存切换复审

在 `f43f68df` 上，真实本地 Git 依赖暴露了两处生命周期问题。启动时选择空缓存，再用 `bit cache dir --reset` 切回已取到包的目录，普通运行输出 42，监听预检仍在旧位置报缺包。另让校验命令停等 2 秒，收到 SIGINT 后仍等待约 2.15 秒才退出。若 Git 一直不返回，监督循环也无法响应中断。

现在每轮预检重新选择一次缓存，同一轮内的应用与测试根共用选择。只改设置不会触发重启。参考 [CPython 3.14 的 Path.absolute](https://github.com/python/cpython/blob/v3.14.0/Lib/pathlib/__init__.py#L824-L843)，在切换工作目录前固定 `SUNBIT_HOME` 的绝对路径，保留符号链接之后的 `..`。校验后遇到含父目录分量的检出路径，先解析真实目录，再交给编译器拼接源码和构建配置。普通测试和升级预览也共用这项工作目录处理。

[Go 1.25 的 Cmd.Cancel 与 WaitDelay](https://github.com/golang/go/blob/go1.25.0/src/os/exec/exec.go#L247-L298) 分别处理取消和管道等待。这里为监督进程自己的 Git 校验复用同一套进程组和作业对象。取消标记随依赖解析进入子模块检查。POSIX 非阻塞读取，Windows 由单个读取方用 [PeekNamedPipe](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-peeknamedpipe) 查询可读字节。空闲时每隔约 2 毫秒查询一次，持续输出时每个块之间也检查取消。普通构建和单次 Git 调用沿用原路径。这个改动只覆盖监督进程直接发起的校验，不改变应用自行创建独立进程组时的回收边界。

[进程单测](../../test/compiler_process.cpp)核对取消、空输入、合并读取 512 KiB 输出和退出码。[命令回归](../../test/project_dev.py)建立本地 Git 仓库并切换缓存，POSIX 还覆盖跨符号链接的相对路径和挂起的 Git 后代。中断后才允许后代写入，用文件是否出现检验回收。

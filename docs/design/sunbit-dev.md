# 保存后重跑应用和测试

2026-12-21 · [SUNB-133](https://multica.ai/sunbit/issues/01a2932e-302e-7dc3-b381-9efc31f7d3e7) · [命令用法](../command_line.md#bit-dev) · [监听输入与成本](../../bench/edit_build/watch/README.md)

`bit dev` 在清单所在目录运行应用，`bit dev --test` 默认重跑全部 JIT 测试，也可以在 `--test` 后列出要重跑的文件。两者都会在启动时执行代码，只应在可信工程中使用。只看诊断可沿用 `bit dev --check`。三种模式都要求原锁和离线解析。程序的标准输入立即读到文件结束。

## 从失败报告选择测试

2026-12-22 · [SUNB-129](https://multica.ai/sunbit/issues/01a2932d-cfa2-700f-8e27-5cbe67f0c886) · [新项目实测](../../bench/edit_build/first/README.md)

从失败报告复制文件路径即可用 `bit dev --test tests/logic_test.goose` 持续验证修复。路径始终相对清单目录。多个文件按文件名排序、去重。若有文件缺失，整组等待恢复，每次报告排序最靠前的缺失项。未指定文件时保留空套件、增删测试自动重跑的行为。

命令行选择贯穿整个会话。每轮重新发现时，[ProjectTestsIn](../../src/project_test.h) 仍检查目录、符号链接及文件名规则，只把选中的普通文件名写入快照。[监督循环](../../src/project_watch.h) 先保存交集再检查缺项，轮询时也使用同一筛选条件。这样即使启动时缺多个文件，逐个恢复也能更新诊断。检查通过后将同一组路径传给 `bit test`，子进程会重新验证。应用及所选入口实际导入的文件照常监听，解除导入后在下轮移出。

[Node.js 22.15.0 的测试监听](https://nodejs.org/docs/v22.15.0/api/test.html#watch-mode)会追踪依赖并重跑受影响的测试。[Go 的子测试设计](https://go.dev/blog/subtests)支持用正则表达式匹配名字，路径分隔符也参与匹配。Gu 和 Mesbah 的[断言级选择研究](https://arxiv.org/abs/2403.16001)进一步分析语句依赖。bit 的独立执行单元是测试文件，现阶段复用已有入口和导入解析，任一相关输入变化都重跑整个选定集合。仍需枚举测试目录，不推断断言覆盖率，也不引入常驻服务。

### 目录错误与空闲扫描复审

[SUNB-147](https://multica.ai/sunbit/issues/01a29dab-7f80-77fb-bbb0-defc211e04ba) 复现了连续两次发现失败时旧诊断不更新的问题。现在预检和轮询都记录文件列表与发现错误。多个非法文件按文件名字节序报告首项，目录遍历顺序变化不会反复触发检查。用 `test/project_dev.py` 复验两次错误切换、等待期间静默和目录恢复。

对照 [Watchexec 2.3.2 的轮询模式](https://github.com/watchexec/watchexec/blob/v2.3.2/doc/watchexec.1.md)，沿用现有轮询周期，只在文件名匹配后查询文件类型。Unix 上仍核对名称含反斜杠的候选是否为普通文件，保证与 `bit test` 的发现规则一致。

在 macOS 27 arm64 对照 `3e8545d3` 的驱动与修复后的 Release 构建。运行 `bit init --with-tests hello`，在应用目录执行 `bit dev --test tests/logic_test.goose`。每次收到 `exited 0` 后等待 1.5 秒再中断，两版交替各跑 4 次。按退出统计的 `idle_cpu_us / idle_us` 取中位数，目录中只有模板入口时从 1.50% 变为 1.40%，另放 4,000 个空 `.tmp` 文件时从 28.94% 降到 8.95%，把它们改名为未选的 `*_test.goose` 后从 28.86% 降到 9.25%。目录枚举仍有开销。这组本机短程结果不设跨平台门槛。

## 一次保存如何生效

1. [监督循环](../../src/project_watch.h)约每 25 毫秒比对已读取的本地输入，最后一次变化后等 20 毫秒再处理。稳定后先结束旧进程组，再发出 `checking`。这让新旧程序可以绑定同一端口，代价是检查和编译期间服务中断。出错时保持停服，修复并保存后重新检查。
2. 主进程复用编译器前端，按本轮依赖重建监听集合。测试模式还检查每个选中入口及其测试专属依赖。任何入口预检失败都不会启动本轮套件。预检结束再扫一次，已有新编辑就跳过这次启动。
3. 通过后由 [WatchProcess](../../src/process.cpp) 直接启动同一个 `bit` 的 `run` 或 `test`，沿用已有编译、锁校验和执行路径。子进程会再次加载并编译，换来用户代码崩溃时监听仍可继续。启动期间的保存由下一轮扫描接收。各文件没有跨进程的原子快照，连续保存时允许短暂出现中间版本。
4. 正常退出、断言失败或崩溃只报告退出码，等下一次编辑。中断请求取消当前检查并结束受管进程。强制结束不会运行用户的退出钩子，已完成的外部写入无法撤销。

运行和测试模式还跟踪本地 `.build` 声明的 `c_sources` 和 `c_headers`。独立复审时，修改头文件和保留原时间戳的等长 C 文件都能触发重启，但仍加载旧库。[原生构建](../../src/native.h)现在把这些文件的内容摘要纳入本地缓存判断，覆盖对象前先让旧标记失效，写入成功标记前再次检查输入。普通 `bit run` 和 `bit build` 也使用这项校验，首次可能重建。未声明的传递包含文件和 CMake 内部输入不会触发重启。锁定检出目录仍按固定内容处理。

## 中断与回收范围

[Watchexec 2.3.2](https://github.com/watchexec/watchexec/blob/v2.3.2/doc/watchexec.1.md) 将合并事件和重启策略分开，[Air 1.63.0](https://github.com/air-verse/air/blob/v1.63.0/runner/util_linux.go) 在 Linux 向进程组发信号。Sunbit 复用[现有进程组实现](../../src/process_group.h)，无需另装文件监听器。POSIX 由可等待的守护进程担任组长，结束整组后回收守护进程和实际命令。Windows 在创建时把进程分配给[作业对象](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)，关闭作业句柄结束成员。即使组长刚刚自然退出，也会清理同组后代。

开发命令调用普通 `bit test`，不接受 `--timeout-ms`。应用或测试可以自行调用 `process::run_managed` 或带时限的 `bit test`。内层超时只结束内层，外层仍能继续执行。保存或中断会结束旧程序，触发[嵌套受管进程](#嵌套受管进程)的清理。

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

[Go 1.25 的 Cmd.Cancel 与 WaitDelay](https://github.com/golang/go/blob/go1.25.0/src/os/exec/exec.go#L247-L298) 分别处理取消和管道等待。这里为监督进程自己的 Git 校验复用同一套进程组和作业对象。取消标记随依赖解析进入子模块检查。POSIX 非阻塞读取，Windows 由单个读取方用 [PeekNamedPipe](https://learn.microsoft.com/en-us/windows/win32/api/namedpipeapi/nf-namedpipeapi-peeknamedpipe) 查询可读字节。空闲时每隔约 2 毫秒查询一次，持续输出时每个块之间也检查取消。普通构建和单次 Git 调用沿用原路径。

[进程单测](../../test/compiler_process.cpp)核对取消、空输入、合并读取 512 KiB 输出和退出码。[命令回归](../../test/project_dev.py)建立本地 Git 仓库并切换缓存，POSIX 还覆盖跨符号链接的相对路径和挂起的 Git 后代。中断后才允许后代写入，用文件是否出现检验回收。

## 嵌套受管进程

2026-12-21 · [SUNB-136](https://multica.ai/sunbit/issues/01a2980d-2720-7d57-99f1-d08ae711b304) · [受管进程 API](../stdlib.md) · [工程和文件时限](sunbit-projtest-timeouts.md)

旧版在 macOS 上可以复现一次丢失的取消。应用启动子进程，子进程写下标记，等 400 毫秒再写第二个文件。看到首个标记后中断监听，普通 `process::run` 没有第二次写入，`process::run_managed` 仍能写入。内层需要独立进程组才能单独超时，但外层发送的组信号到不了它。

[CPython 3.14.0](https://github.com/python/cpython/blob/v3.14.0/Lib/multiprocessing/popen_fork.py#L62-L80) 和 [Kragen Sitaker 的分析](https://dercuano.github.io/notes/cleanup-child.html)展示了通过私有管道观察父进程退出的做法。[Go 1.25.0 的 Pdeathsig](https://github.com/golang/go/blob/go1.25.0/src/syscall/exec_linux.go#L87-L91) 依赖 [Linux 的创建线程退出通知](https://man7.org/linux/man-pages/man2/PR_SET_PDEATHSIG.2const.html)，启动线程可能先于进程退出。这里选用 macOS 和 Linux 都支持的本地套接字对，双向传递建组结果和存活状态。

1. [进程管理代码](../../src/process_group.h)在 POSIX 每次受管启动时额外 `fork` 一个守护进程。它自建组，只保留控制端。macOS 用 [XNU 的 proc_pidinfo](https://github.com/apple-oss-distributions/xnu/blob/main/libsyscall/wrappers/libproc/libproc.c#L94-L103) 分批枚举描述符，Linux 优先用 [close_range](https://man7.org/linux/man-pages/man2/close_range.2.html)。这样不会因守护进程持有输出管道或监听套接字而迟迟收不到 EOF 或无法复用端口。
2. 调用者收到建组成功的确认后才用 `posix_spawn` 启动实际命令。命令仍是直接子进程，组号改为守护进程的 PID。调用者保留两者的等待权，结束整组后分别回收，报告实际命令的状态。建组失败直接报错。嵌入宿主需允许创建和等待子进程，不能代为回收。
3. 调用者提前退出时，守护进程通常直接读到 EOF 并终止本组。若并发 `fork` 继承了控制端，每隔约 50 毫秒还会检查父进程是否变化。逐层清理是异步的，外层返回时不保证所有后代均已退出。不能撤回已完成的写入，也无法保证清理主动脱组、脱离作业或调用者与守护进程同时被强制结束的情形。
4. Windows 沿用[嵌套作业](https://learn.microsoft.com/en-us/windows/win32/procthread/nested-jobs)。创建进程时即分配作业，只继承指定句柄，最后一个作业句柄关闭时结束成员。

普通 `process::run` 仍只管理直接子进程。受管调用保留输出上限、双流捕获、直接子进程退出码和原有时限。CLI、标准库签名和工程锁均未变。升级时一同更新 `bit` 和 `sunbit-io.a`，重新构建调用受管 API 的原生程序。旧版内层执行文件仍会创建缺少守护进程的独立组。

### 验证结果

[监听回归](../../test/project_dev_process.py)在应用和测试中分别用两类 API 启动真实 TCP 服务。短时限到期后，同一调用者要能绑定原端口。提前退出、连续保存、外层中断后，旧服务不能再写放行标记，同一可执行文件启动的无关服务仍须应答。[文件时限回归](../../test/project_test_timeout.py)反过来让外层先到期，旧版出现延迟写入。复验命令见[测试指南](../testing.md#replay-edit-and-build-measurements)。

三平台 Release 均通过 `project_dev_process`、`project_dev`、`project_dev_embed`、`project_test_timeout`、`project_test_cli`、`process_capture` 和 `projtest_cli`。下表为 [process_capture](../../test/process_capture.py) 的 JIT 和原生模式在 `-O0`、`-O2` 下的观察值，含回收开销。资源列比较 1 轮与 8 轮调用后的描述符或句柄数。

| 平台 | 2000 毫秒时限的实测耗时（毫秒） | 资源数 |
| --- | ---: | ---: |
| macOS arm64 | 2001.5–2002.4 | 3 → 3 |
| Ubuntu 22.04 x64（WSL 2） | 2001.7–2019.1 | 3 → 3 |
| Windows 11 x64 | 2006.2–2012.0 | 150 → 150 |

macOS 早期复验中，普通运行路径在快速保存后曾出现迟写标记。最终版本连续 10 轮监听回归未复现，尚未确定该次迟写的原因。[进程单测](../../test/compiler_process.cpp)还检查关闭标准输出时拒绝启动，以及调用结束后没有未回收的直接子进程。

### 受管进程退出状态复审

在 `cd38fca4` 上，macOS 的命令给自己所在的受管组发送 `SIGKILL` 时，单独结束命令得到 `Signaled(9)`，整组退出却得到 `IoError(-1)`。[XNU 12377.1.9 的 killpg1](https://github.com/apple-oss-distributions/xnu/blob/xnu-12377.1.9/bsd/kern/kern_sig.c#L1612-L1622) 会跳过僵尸进程，没有可发送信号的成员时可能返回 `EPERM`。发信号前检查组长有时仍显示运行中。现在保留发送错误到回收守护进程之后，仅在 Darwin 已确认实际命令也退出时忽略这次组信号的 `EPERM`。等待失败仍报错。[捕获回归](../../test/process_capture.py)先核对命令与调用者分组，再验证真实信号。

宿主启动时关闭标准输入，控制通道曾占用描述符 0。宿主重新打开输入会切断控制通道，随后清理还会关掉宿主刚打开的文件。现在持久控制端避开 0、1、2，启动实际命令时先复制输出再重定向输入，允许诊断文件本身占用 0。[进程单测](../../test/compiler_process.cpp)在监听期间重新打开文件，停止后通过它接收另一个命令的输出，同时验证命令仍读到 EOF。

macOS arm64 和 Ubuntu 22.04 x64（WSL 2）重建驱动与运行库后均通过进程单测和上表对应的七组回归。macOS 另外连续 100 次在命令退出后立即清理进程组，均未误报。修改仅涉及 POSIX 实现，Windows 本轮未重测。更新工具链时仍需配套更新运行库和重建原生调用方。

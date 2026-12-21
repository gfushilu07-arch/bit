# 让 AI 用源码调试验证一个猜想

2026-12-21 · 设计提案 · [SUNB-126 原生调试基线](https://multica.ai/sunbit/issues/01a2932b-ea95-7ca4-abc9-fdc5ec3a0b39) · [SUNB-137 AI 调试快照](https://multica.ai/sunbit/issues/01a2987f-b057-73b6-b8ca-95ee5aed3bae)

建议从一个失败测试开始。让 AI 指出想验证的源码位置和变量，工具在本机完成启动、命中断点、单步和回收，返回一份能与源码逐项核对的结果。开发者可以用同一份构建在 LLDB 或 GDB 里复查。AI 修改代码后，仍由原来失败的命令判断修复是否有效。

当前可用的是 [`bit build -g` 和原生调试器](../debugger.md)、[`bit test` 的文件选择与 JSON 报告](../packages.md#reading-a-json-test-report)。本文中的 `bit debug` 和返回格式均为提案。实验使用现有工具手工串联，尚未交付自动接口。

## 从一次错误看 AI 需要什么

在 `tests/area_test.goose` 中故意让高度多算 1。

```goose
fn area(w: i64, h: i64) -> i64 {
    let a = w * (h + 1);
    return a;
}
fn main() {
    let answer = area(6, 7);
    assert(answer == 42);
}
```

已有命令 `bit test --locked --offline --json=2 tests/area_test.goose` 指出失败的测试文件，标准错误指向第 7 行。此时 `area` 已经返回，断言处的栈里找不到它的局部变量。AI 可以从调用处提出一个具体问题，传入的参数是否正确，还是第 2 行的计算有误？

建议一次请求就能回答这个问题。下面的命令仅展示拟议用法。

```sh
bit debug --test tests/area_test.goose --break tests/area_test.goose:2 \
  --watch w,h,a --next 1 --timeout-ms 10000 --locked --offline --json=1
```

拟议输出示例取自这次 macOS 调试的实际值。构建标识和线程标识为示意值。

```json
{
  "format": 1,
  "build": {"id": "demo-1", "mode": "native", "flags": ["-g", "-O0"], "source": "matched"},
  "requested": {"path": "tests/area_test.goose", "line": 2},
  "stops": [
    {
      "stop": 1, "reason": "breakpoint", "thread": "t1",
      "frames": [
        {"function": "area", "path": "tests/area_test.goose", "line": 2},
        {"function": "main", "path": "tests/area_test.goose", "line": 6}
      ],
      "variables": [
        {"name": "w", "type": "i64", "state": "known", "value": "6"},
        {"name": "h", "type": "i64", "state": "known", "value": "7"},
        {"name": "a", "type": "i64", "state": "unknown", "reason": "declaration_line"}
      ]
    },
    {
      "stop": 2, "reason": "step", "thread": "t1",
      "frames": [{"function": "area", "path": "tests/area_test.goose", "line": 3}],
      "changes": [{"name": "a", "type": "i64", "kind": "first_readable", "value": "48"}]
    }
  ],
  "outcome": "observed",
  "program": {"state": "exited", "exit_code": 1},
  "truncated": false
}
```

AI 可以据此说明，实参为 6 和 7，计算结束后首次读到的 `a` 是 48，断言期望 42。多算了 1 是结合源码得到的解释。工具只报告观测，保留文件、行号和停止序号供人复查。整数值按十进制字符串返回，避免客户端舍入 64 位整数。

本次把表达式改成 `w * h`，保留原断言，重跑默认 JIT 和原生 `-g`，两份报告均从失败 1 项变为通过 1 项，`bit.lock` 字节未变。若仅在 JIT、优化构建或原始并发条件下失败，应明确报告调试构建未复现。一次单步成功不能代替原命令通过。

## 哪些问题值得启动调试器

| AI 想知道什么 | 最少需要的操作 | 应返回的证据 |
| --- | --- | --- |
| 失败发生在哪里 | 先读原报告、诊断和已有失败栈 | 测试路径、后端、检查选项、首个相关应用帧。缺少栈时保留诊断行。 |
| 哪一步算错了 | 在可疑表达式前暂停，跨过一次赋值 | 输入参数、首次可读的结果、调用位置以及实际停下的原因。 |
| 为什么只有第 50 次循环出错 | 后续可在本机筛选有限次命中，命中目标再取值 | 实际命中次数、最后一次正常观测和首次偏离预期的观测。预算用完时说明检查到哪里。 |
| 改动是否生效 | 用相同输入重跑原测试，必要时用新构建重复同一观察 | 两次各自的构建标识、测试结果和可比观测。输入或后端不同要突出显示。 |

已经能从诊断确认的错误无需调试器。多次运行各自独立，读写外部状态的测试需要可重置的夹具，不能把再次运行称为确定性回放。

## 为什么要在调试器与 AI 之间处理数据

| 2026-12-21 本机实测 | 接口应怎样处理 |
| --- | --- |
| macOS arm64 上 Apple LLDB 2103.0.37.1 和 LLVM 22.1.4 的 `lldb-dap` 均能在 `area(6, 7)` 的正确版本第 2 行停住。尚未赋值的 `a_g` 显示为 4294969764，单步后为 42。第 2 行只有 18 个字符，调试器却报告第 31 列。 | 只输出已证实的值。保留可信的行号，缺少源码级列映射就省略列号。 |
| 两次 DAP 会话各有 85 条模块事件。断点验证状态来回变化，单步前后首帧编号相同。 | 以实际暂停和栈帧为准。压缩模块事件，每次恢复执行就让旧帧和变量引用失效。 |
| Ubuntu 22.04 x64（WSL 2）上临时解包的 GDB 12.1 不识别 `-i dap`。通过 MI2 可定位相同两帧，赋值前读到的数值在两次运行间变化，单步后都为 42。中文目录以八进制转义字节出现。 | 探测后端能力。MI 先按协议解码，再按工程路径匹配。缺失调试器时明确报错。 |
| macOS 路径依赖 `calc::area` 插入注释、修改公式并重建，断点从第 3 行移到第 4 行，输出从 42 变为 48。再启动旧程序，LLDB 指到新注释，显示新公式却得到 42。 | 可执行文件、调试符号、映射与源码必须来自同一构建。无法确认时返回 `stale_source`，停止提供源码级判断。 |

### 构建与源码

沿用 [`-g` 的生成路径](../../src/main.cpp)和[已有调试映射](../../src/codegen_debugmap.h)。`--debug` 打开运行时检查，`-g` 额外生成源码映射并默认用 `-O0`。显式优化必须如实记录。`dev-fast` 保持独立，暂时保留 `-g` 作为唯一的源码调试构建入口。JIT 可利用现有失败栈做初筛，交互断点先用原生程序。

[工程测试驱动](../../src/project_test.h)当前在同一文件锁内构建并执行 `test-program`。调试入口应复用文件发现、锁、依赖和编译参数，把构建与启动分开。生成调试产物后直接在调试器下启动一次。实验中已经执行过一次的测试可能有外部副作用，工具不得为寻找可执行文件而再执行一次普通测试。

由构建器在成功后交付本次产物的确切位置和内容标识，按会话保留程序、符号和映射。记录编译器版本、目标平台、优化与检查选项、工程锁和实际读取的源文件内容摘要，包括路径依赖。现有缓存目录按[入口路径](../../src/build.h)区分，同一入口下一次构建可覆盖映射。禁止扫描缓存挑最新文件，或仅凭修改时间判断。断点匹配使用工程内相对路径和依赖身份，避免同名文件误命中。启动和每次展示源码前检查一致性。编辑后应结束旧会话、重新构建、重新解析断点，保留旧记录的构建标识。

### 变量何时可读

映射 v1 提供函数实例、C 名、源名、类型和词法作用域。只在同一文件、同一函数实例内用映射匹配变量，过滤 `t0`、`gs_sp` 等生成项。作用域只说明名字是否可见。不能凭行号大于声明行就认定赋值已经完成。

- 首批读取可确认的标量参数，以及经过单步、已越过完整初始化语句的简单局部标量。利用编译器已有语句范围判断。必要时为映射增加可选的声明标识和初始化范围，旧映射缺乏依据时返回 `unknown`。
- 多行初始化、同一行多条语句、循环重入、等候被调函数返回的调用帧都可能存在歧义。区分 `unknown`、`optimized_out`、`out_of_scope` 和 `redacted`。这些状态不携带原始值。数组和切片优先给长度和有限预览，默认不展开引用。
- 只比较同次运行、同线程、同一调用实例内的同一声明。递归、遮蔽、换线程或中途命中其他断点时，如无法确认身份就保留两次独立观测。首次可读与数值改变分开报告。单步仅能说明前后观察到的差异，其他线程也可能修改共享值。

### 控制、退出与数据范围

工具先在本地通过 [LLDB DAP](https://lldb.llvm.org/use/lldbdap.html) 或 [GDB/MI](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI.html) 操作调试器。每种后端把请求和实际暂停事件对应起来。DAP 按文件设置断点，保留请求与解析后的实际位置，等 `stopped` 后按需取线程、栈、作用域和变量。GDB/MI 等对应的 `*stopped`。移动到另一行要明确报告，未命中、信号、提前退出或中途暂停都不能伪装成一次成功单步。

一次性请求运行到指定位置，按要求执行有限步数，然后在剩余预算内继续到退出。再次命中意外断点或收到信号时保存真实原因并结束会话。分别记录观测结果与被调程序结果。后端启动失败、未命中、超时、主动终止和自然退出各有独立状态。只有真实退出才能填写退出码。为避免 AI 等待逐行往返，循环问题可扩展为“跳到第 N 次命中”或“指定标量第一次超过阈值时停下”。由工具比较已读取的值，限制次数和总时间。

首版只启动当前受信任工程选定的测试，不附加已有进程，不接受原始调试命令、执行表达式或修改变量。调试会执行真实代码，`--offline` 只约束依赖解析。默认关闭调试器启动脚本和项目自动加载，按白名单返回请求的变量，隐藏绝对路径、环境和敏感内容。程序文本视为数据。调试协议、程序输出和最终 JSON 分流，GDB/MI 给被调程序独立的 I/O 通道，持续排空并限制字节数。初始建议上限为 8 帧、16 个变量和 16 KiB 报告，超出时省略整项并标注截断，始终保留退出原因。

一个总时限覆盖构建、启动与暂停等待，另留有界清理时间。沿用[受管进程回收](sunbit-dev.md#嵌套受管进程)管理调试器，另验证被调程序是否另建组。取消时先请求终止被调程序，再清理调试器并检查端口和延迟写入。无法确认回收就报告 `cleanup_unconfirmed`。后续若确需交互，沿用同一套结果和权限，用会话号、停止序号和请求号防止重复单步，空闲时自动结束。

## 怎样复验

在临时目录用 `bit init "调试 demo"`，进入工程，创建 `tests` 并保存上面的测试。以下两条是已有命令，都会执行测试。第二条的构建日志会给出原生程序位置。

```sh
bit test --locked --offline --json=2 tests/area_test.goose
bit test --native -g --locked --offline --json=2 tests/area_test.goose
```

在同一工作目录，用 `lldb -x` 打开刚生成的原生测试程序，依次执行 `b area_test.goose:2`、`run`、`bt`、`frame variable`、`next`、`frame variable`、`continue`。上面的错误版本观察到 48 和退出码 1。改成 `w * h` 后重跑原命令。跨平台断点实验则把正确版本存入 `main.goose`，用 `print(answer);` 替换断言，执行 `bit build -g --locked --offline -o ./demo`。GDB 12.1 可用 `gdb -nx -q --interpreter=mi2 ./demo`，依次发送 `-break-insert main.goose:2`、`-exec-run`、`-stack-list-frames`、`-stack-list-variables --simple-values`、`-exec-next`、再次读变量、`-exec-continue`。每次执行后等待停止事件。

以能否定位到第一个与预期不符的值、是否误读变量和原测试是否恢复为主指标。对同一用例记录模型往返、响应字节、构建与调试耗时，分别比较只看失败日志、手动单步和一次请求。当前证据覆盖简单标量和单线程场景，尚无 AI 修复率、复杂类型、Windows 或并发程序的验收结果。

## 参考与取舍

- [仓库已有调研](debugging.md)和 [goose-debugger e0f9c909](https://github.com/SorinS/goose-debugger/tree/e0f9c909fd8e7692d6a3ffd57c7f97faef35ad85)把原生执行与源级名称还原分开。历史文档中的候选方案和补丁以当前 Sunbit 实现为准。
- [DAP 协议概览](https://microsoft.github.io/debug-adapter-protocol/overview)说明设置断点、暂停后取栈及按需展开。[Microsoft DebugMCP 2.4.4](https://github.com/microsoft/DebugMCP/tree/d0b4a334a6a3d8d600c5aa75ec60d9de272af3c4)展示了把调试器暴露给智能体的两种入口。Sunbit 先做可以在终端和 CI 中复验的单次请求，MCP 可在确有多轮需求时复用它，避免第二套调试逻辑。
- [debug-gym 论文](https://arxiv.org/abs/2503.21557)与[作者博客](https://www.microsoft.com/en-us/research/blog/debug-gym-an-environment-for-ai-coding-tools-to-learn-how-to-debug-code-like-programmers/)讨论智能体主动收集运行时信息。[Debug2Fix，2026 年 2 月](https://www.microsoft.com/en-us/research/publication/debug2fix-debug2fix-supercharging-coding-agents-with-interactive-debugging-capabilities/)在 Java 和 Python 上研究了交互调试。这里借用其按问题选择证据的做法，Sunbit 的收益需要单独测量。

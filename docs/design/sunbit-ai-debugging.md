# 让 AI 用源码调试验证一个猜想

2026-12-22 · 首版实现与验证 · [SUNB-126 原生调试基线](https://multica.ai/sunbit/issues/01a2932b-ea95-7ca4-abc9-fdc5ec3a0b39) · [SUNB-137 AI 调试快照](https://multica.ai/sunbit/issues/01a2987f-b057-73b6-b8ca-95ee5aed3bae)

建议从一个失败测试开始。让 AI 指出想验证的源码位置和变量，工具在本机完成启动、命中断点、单步和回收，返回一份能与源码逐项核对的结果。开发者可以按记录的构建选项和源码位置用 LLDB 或 GDB 复查。AI 修改代码后，仍由原来失败的命令判断修复是否有效。

已有的调试入口包括 [`bit build -g` 和原生调试器](../debugger.md)、[`bit test` 的文件选择与 JSON 报告](../packages.md#reading-a-json-test-report)。[SUNB-138](https://multica.ai/sunbit/issues/01a2988e-5fde-7e6b-9b30-6806e5f297aa) 已实现[内部请求和格式 1 报告](../../src/debug_report.h)，[SUNB-139](https://multica.ai/sunbit/issues/01a2988e-727c-79ee-9cd3-b34395953f97) 已实现[本次构建的产物交接](#已实现的构建交接)。[SUNB-140](https://multica.ai/sunbit/issues/01a2988e-8404-7c34-9ac4-1a782e36eeef) 可用真实构建和录制的暂停帧[核对变量](#已实现的变量判定)。[SUNB-141](https://multica.ai/sunbit/issues/01a2988e-8f1a-74a7-beff-1d2295206d43) 已实现[双向会话与回收](#已实现的双向会话)。[SUNB-142](https://multica.ai/sunbit/issues/01a2988e-9baf-7f0d-a926-264ddd1d9fd9) 已在 macOS 接通 [Apple LLDB DAP](#已实现的-apple-lldb-dap-适配器)。[SUNB-143](https://multica.ai/sunbit/issues/01a2988e-a809-7906-928e-5628644585a1) 已在 Linux 接通 [GDB MI2](#已实现的-linux-gdb-mi2-适配器)。

[SUNB-144](https://multica.ai/sunbit/issues/01a2988e-b4db-7302-a201-60e3693012fc) 已在本次源码构建中开放 [`bit debug`](../command_line.md#bit-debug)。可在 macOS 或 Linux 上[复验失败测试](../debugger.md#inspect-a-failing-test)。Windows 可以构建带 PDB 的程序，调试请求会返回 `unsupported_backend`。

**首版决策**　一个请求选择一个测试、一个精确断点和最多一次单步。返回值只说明这次运行看到的事实。先读[观测与退出判定](#调用方如何判读)，再看[接口边界](#首版请求边界)和[复验方法](#怎样复验)。实施依赖及进度见 [SUNB-137](https://multica.ai/sunbit/issues/01a2987f-b057-73b6-b8ca-95ee5aed3bae) 的子任务。

## 从一次错误看 AI 需要什么

在 `tests/area_test.goose` 中故意让高度多算 1。

<!-- check-only -->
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

在工程目录运行以下命令。它会执行测试，请只在受信任的工程中使用。

```sh
bit debug --test tests/area_test.goose --break tests/area_test.goose:2 \
  --watch w,h,a --next 1 --timeout-ms 10000 --locked --offline --json=1
```

下面是[格式 1](sunbit-debug-v1.schema.json)的示例。两次暂停的位置、变量和程序退出码来自相同的失败测试。标识和耗时为示意值。

```json
{
  "format": 1,
  "test": "tests/area_test.goose",
  "build": {"id": "demo-1", "mode": "native", "flags": ["-g", "-O0"], "source": "matched"},
  "adapter": "lldb-dap",
  "requested": {"path": "tests/area_test.goose", "line": 2, "watch": ["w", "h", "a"], "next": 1},
  "resolved": {"path": "tests/area_test.goose", "line": 2},
  "stops": [
    {
      "stop": 1, "reason": "breakpoint", "thread": "t1",
      "frames": [
        {"function": "area", "path": "tests/area_test.goose", "line": 2},
        {"function": "main", "path": "tests/area_test.goose", "line": 6}
      ],
      "variables": [
        {"name": "w", "binding": "v1", "type": "i64", "state": "known", "value": "6"},
        {"name": "h", "binding": "v2", "type": "i64", "state": "known", "value": "7"},
        {"name": "a", "binding": "v3", "type": "i64", "state": "unknown", "reason": "declaration_line"}
      ]
    },
    {
      "stop": 2, "reason": "step", "thread": "t1",
      "frames": [
        {"function": "area", "path": "tests/area_test.goose", "line": 3},
        {"function": "main", "path": "tests/area_test.goose", "line": 6}
      ],
      "variables": [
        {"name": "w", "binding": "v1", "type": "i64", "state": "known", "value": "6"},
        {"name": "h", "binding": "v2", "type": "i64", "state": "known", "value": "7"},
        {"name": "a", "binding": "v3", "type": "i64", "state": "known", "value": "48"}
      ]
    }
  ],
  "changes": [{"binding": "v3", "from": 1, "to": 2, "kind": "first_readable"}],
  "outcome": "observed",
  "observation": "complete",
  "program": {"state": "exited", "exit_code": 1},
  "cleanup": "confirmed",
  "timeout_ms": 10000,
  "elapsed_ms": 820,
  "truncated": false
}
```

AI 从两次暂停读到实参 6 和 7，计算结束后首次读到 `a` 为 48。期望值 42 来自测试源码，调试器没有给出这一结论。多算了 1 是结合源码得到的解释。工具只报告观测，保留文件、行号和停止序号供人复查。整数值按十进制字符串返回，避免客户端舍入 64 位整数。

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

### 这次审计新增的反例

在 macOS arm64 上，以 `38f16184` 对应的源码和上一次编译的 `1da6a27b` 驱动复验。两次提交之间只有文档差异。

| 实验 | 结果 | 约束 |
| --- | --- | --- |
| 在同一个测试文件依次改错算式、传入 6 和 8、把失败断言移到下一行、调用不存在的函数 | 四次 `bit test --native -g --locked --offline --json=2` 的标准输出逐字相同，均为失败且退出码 1。前两次甚至在同一行失败。 | 调试报告记录本次运行。调用方另存原命令、工作目录、源码和输入身份、后端、失败阶段与诊断位置。缺证据时无法比较。 |
| 先成功构建，再移动声明行并让测试用的 C 编译器包装器只在链接 `test-program` 时失败 | 旧程序字节未变，缓存里的映射已经更新。现有测试驱动正确地跳过了执行。 | 只有本次成功链接后交付的清单才能授权启动。禁止从日志或缓存寻找替代程序。 |
| 在同一行的两个分支分别遮蔽外层 `a`，把一个分支的 `w + 2` 改为 `w + 6` | 输出由 9、8 变成 13、8，v1 映射字节相同。LLDB 离开分支后仍列出内层的 13。 | 映射不能代替源码身份。第 3 行绑定不明确时报告 `ambiguous_binding`，第 4 行只能返回外层的 8。 |
| 回看 Linux GDB 12.1 的 MI2 记录 | 程序打印的 42 直接出现在调试协议流中。 | 启动前单独连接被调程序的输入输出，无法隔离时拒绝启动。 |

将以下遮蔽实验保存为 `tests/shadow_test.goose`。用 `bit test --native -g tests/shadow_test.goose` 构建后，在 LLDB 中打开对应测试程序，停在第 3 行，再单步到第 4 行。

```goose
fn triple(w: i64) {
    let a = w + 1;
    if w > 0 { let a = w + 6; print(a); } else { let a = w + 3; print(a); }
    print(a);
}
fn main() { triple(7); }
```

## 首版请求边界

首版只接受本地受信任工程中的一个已发现测试、一个精确源码行断点、首次命中、0 或 1 次跨行单步。默认使用当前清单，可用 `--project` 指定。固定原生 `-g -O0`，默认锁定、离线，接受显式 `--locked --offline`。普通 `bit test`、`bit build`、`--debug`、`dev-fast` 和既有调试映射均保持兼容。`--debug` 启用运行时检查，`-g` 额外生成源码映射。JIT 的失败栈可用于初筛。

| 参数 | 验证与默认值 |
| --- | --- |
| `--test` | 必填。按清单目录下 [ProjectTestsIn](../../src/project_test.h) 的精确路径选择，遵守原有测试发现和符号链接规则。 |
| `--break` | 必填。按最后一个冒号拆出从 1 开始的十进制行号。路径为工程相对路径，直接路径依赖用 `@别名/包内路径`。以编译器实际读取的文件表唯一匹配。拒绝绝对路径、越界、歧义和同名回退。 |
| `--watch` | 必填。1 至 16 个不同的源码标识符，逗号分隔，只看最内层匹配帧。仅返回已确认的整数与布尔标量，禁止表达式、解引用、通配符与调试器命令。 |
| `--next`、`--timeout-ms` | 默认分别为 0 和 10000。时限为 1 至 2147483647 的十进制整数。未知、重复或冲突选项在启动前拒绝。 |
| `--json=1` | 首版必填，唯一机器格式。缺失或不支持的格式在启动前退出 2，仅写标准错误。调用者须同时验证文档和进程退出状态。 |

沿用[测试报告的路径约定](../packages.md#reading-a-json-test-report)，调用方保留 `path_bytes` 的原始字节。首版遇到调试器或映射无法无损往返的路径，启动前返回 `unsupported_source_path`，不输出该路径。禁止把 [JsonQuote](../../src/json.h) 的替换字符当作文件身份。GDB/MI 的八进制转义先解码为字节再比对。中文、空格和路径中的冒号要有正例。

## 架构与可信边界

[请求解析器](../../src/debug_report.h)与 [`bit test` 共用测试文件名和词法规则](../../src/project_names.h)。它检查参数拼写、范围和相对路径结构。测试是否存在、源码行是否属于本次构建、变量是否已初始化，需要分别由测试发现、构建清单和暂停事件证明。内部用例提供模拟记录，不会根据请求自动认定断点命中。

[工程调试入口](../../src/project_debug.h)在参数校验后选择一个本地后端。构建前单独保存带 `CLOEXEC` 的报告通道，把编译器、测试程序和后端的原始输出与对外报告隔离。正常格式请求只向标准输出写一份报告，标准错误为空。缺失或未知格式只向标准错误写简短提示。只有单独的 `bit debug --help`、`bit debug -h` 和 `bit help debug` 返回帮助文本。调用方应核对进程状态，并拒绝缺失或不完整的报告。

### 只启动本次构建

1. 驱动在工程检查前建立单调时钟截止时间。复用[工程测试驱动](../../src/project_test.h)的应用检查、测试专属依赖、文件发现和锁校验，把测试编译与执行分开。每次请求至多启动一次被调程序。缺少调试器、构建失败或启动前发现输入变化时为零次。禁止先跑一次测试来查路径，禁止切换后端后自动重试。
2. `test.lock` 只覆盖测试驱动。编译进程在 [program.lock](../../src/main.cpp) 内为本次请求选定独立目录，生成 C、映射、程序和符号。仅当 [BuildExecutable](../../src/build.h) 真正完成链接且产物齐全，才原子发布包含请求标识的私有清单。调用者在 `test.lock` 内核对并取得这套产物，调试期间不占用共享构建锁。取消和失败时删除未发布的中间文件。
3. 清单记录编译器与运行库版本、平台、实际选项、工程清单和锁、编译时读取的源码字节摘要、依赖身份、程序、符号及映射摘要。路径依赖不能仅靠锁文件判断。对外只给本次构建标识和相对位置。普通调试映射继续在原位生成。不要用时间戳、相同映射或文件名证明构建相同。
4. 启动前、每次读帧以及发布结果前核对构建、源码与缓存选择。任何失配均返回 `stale_source`，丢弃已取的变量与差异，清理本次会话。调用者需要重新发起请求。此检查只能保证核对点的一致性，无法撤销发生过的外部写入。

#### 已实现的构建交接

[SUNB-139](https://multica.ai/sunbit/issues/01a2988e-727c-79ee-9cd3-b34395953f97) 的[内部测试入口](../../src/debug_artifact_probe.h)在一个进程中复用工程检查与测试编译。它用固定的 `launch`、`stop`、`report` 三个检查点模拟后续调用者，不启动测试程序。内部消息含本机绝对路径，供[集成测试](../../test/debug_artifacts.py)读取，仅用于核验构建过程。公开命令直接接收内存中的构建产物，输出脱敏后的报告。

[DebugArtifacts](../../src/debug_artifacts.h) 持有本次构建的输入快照。应用检查、测试解析、编译期嵌入读取同一份原始字节，去除 BOM 只作用于解析副本。快照还包括可能遮蔽已有导入的缺失文件、清单、锁、声明的原生输入和缓存选择。选取断点时遍历测试编译单元实际加载的文件表，工程文件相对清单目录，直接路径依赖相对其包根。只接受唯一匹配且行号在文件范围内的条目。源行能否真正停住由后续适配器确认。

编译器在 `test.lock` 和 `program.lock` 内独占创建调试目录。程序、原生依赖中间文件和映射留在这里，避免普通构建覆盖它们。生成的 C 携带本次构建标识，链接后从程序核对该标识。仅核对程序与符号的对应关系，仍可能接受上次构建留下的完整一对。Windows 在调试专用的 C 文件头写入 UTF-8 BOM，供 MSVC 正确读取中文头文件路径。

| 平台 | 发布前的符号检查 |
| --- | --- |
| macOS | 64 位 Mach-O 程序与 dSYM 的 UUID 相同，DWARF 包含非空的行号和调试信息节，字符串节能找到本次标识变量。 |
| Linux | 64 位小端 ELF 中存在非空的 `.debug_line` 和 `.debug_info`，并在 `.debug_str` 核对本次标识变量。 |
| Windows | 核对 PE32+ 的 CodeView 路径、GUID 和 age，检查最终 PDB 中的 DBI 和本次标识变量的符号记录。编译阶段的 PDB 另存。 |

链接成功且输入与产物复核通过后，在私有目录中原子替换 `manifest.json`。清单含请求、平台和版本、实际链接命令、所选依赖图摘要、源码表和文件摘要。调用方在释放 `test.lock` 前用内存中的原件核对清单。每到一个检查点，重新比较清单、输入字节、物理路径、缓存选择和输出摘要。失配即终止本次请求，禁止回退到共享目录。取消和常规失败都回收本次目录。

所有读入的文件都记录实际指向。保留嵌入路径里的 `..`，否则先经过符号链接再返回上一级，可能把别的文件写入清单。显式工程路径化简前后的父目录和清单都必须等价。两个工程可能硬链接同一份清单，却具有不同源码和锁文件。预检时拒绝这种歧义，每次交接及发布前重验，发现原路径已改指另一工程时撤销快照。驱动和编译线程共用截止时间与取消信号，包括首次编译运行库的锁等待。核对和清理时都用保留的目录句柄检查归属。同名目录被替换时保留替代目录，返回 `unconfirmed`。

边界为可信的本地工程与工具链。构建标识用来排除误用旧程序，不能认证编译器或保证每个局部量可读。检查点间改完即还原的写入、核对和删除之间的并发换名、系统 SDK、任意 CMake 脚本的全部间接输入不在证明范围内。外部工具卡住时的强制中断和调试器回收由进程管理层实现。

### 怎样证明变量可读

[映射 v1](../../src/codegen_debugmap.h)记录函数实例、C 名、源名、类型和词法行范围。原生调试器能看到整个函数的 C 局部量。必须过滤临时量、运行时参数及未请求的名字。

- 编译器在调试专用清单中补充声明起始位置、初始化语句结束位置、词法结束行和绑定序号。从 [VarDef::declaration 与 Node::Origin()](../../src/ast.h) 取原始范围，缺失的 `end` 不作推断。构建、文件、特化实例、声明位置和序号共同确定声明，报告中用短标识 `binding` 引用。旧映射缺少证明时保守降级。
- 可读取已核对的值参数。简单局部量还需证明初始化已执行，例如在同一调用中从单一赋值语句跨到紧邻的返回行。声明当行、多行初始化未结束、多个声明同一行、循环重入、上层帧等待返回均不能单靠行号判定。无法确定时返回 `unknown` 和原因。缺映射不能推定 `optimized_out`。
- 只允许 `known` 带值。整数用规范十进制字符串，布尔用 `true` 或 `false` 字符串。其余状态为 `unknown`、`optimized_out`、`out_of_scope` 或 `redacted`，给出受限原因码。未支持的复合值只说明类型不可用。默认不输出内存地址、宿主绝对路径、环境、程序文本或调试器控制台。被允许的标量也可能敏感，调用者应仅请求必要的名字。
- 每次暂停按请求顺序独立列出观察项。观察项绑定首帧，首帧须是本次暂停的源码帧。仅在同一运行、线程、调用实例和声明都可证明时生成 `changes`。从不可读到可读标 `first_readable`，两次可信且数值不同才标 `changed`。帧号复用、递归或换线程不能证明连续性，保留独立观测并省略差异。缺差异不代表值相同。观察项被隐藏时同步删除对它的差异引用。

#### 已实现的变量判定

[编译器](../../src/codegen_debugmap.h)遍历原始语法树，按声明身份关联本次特化的 C 名和折叠常量。作用域内没有 C 存储的同名声明也参与消歧。私有清单的 `declarations` 使用从 1 开始的行号和字节列，`init_col` 指向初始化语句末尾之后。普通 `.debug.json` 保持版本 1，缺失的证据不从 C 名或地址猜测。

每次暂停调用 `DebugArtifacts::Verify()` 核对产物。新建的[视图](../../src/debug_values.h)借用本次构建的声明与请求，恢复执行后丢弃。适配器必须核对构建、运行和暂停次序，确认首帧是原生栈顶，不能跳过运行库选取正在等待返回的调用者。只把已解析的槽名、类型、状态和标量文本交给视图，不执行表达式。构建失配时撤回所有暂停，发布前再次核对输入与输出。

`Read` 只接受值参数和函数最外层、单行独占且初始化完成的简单局部量。即使原生记录有值，声明当行也返回 `declaration_line`。同一行有多个候选声明时返回 `ambiguous_binding`。缺少可证明的初始化边界、循环内声明和不支持的类型分别保留原因。`Compare` 还要求相邻两次暂停具有独立的同一调用凭据、相同线程与完整一致的调用者栈，拒绝递归。只有从声明行走到紧邻下一行首次读到值时才标 `first_readable`。两次值都可读且不同时标 `changed`。缺失调用凭据时仍可独立读取两次观测。

复审后，生成方和报告校验器都检查整条调用者栈。任意两帧来自同文件同函数时，按可能递归处理。隐藏、无法取得和类型不明都不能作为首次可读的起点。多行常量在初始化最后一行仍为 `unproven_init`，之后才可标记为 `optimized_out`。

### 调试器与暂停事件

macOS 先接 [LLDB DAP](https://lldb.llvm.org/use/lldbdap.html)，Linux 先接 [GDB/MI2](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI.html)。适配器负责协议编解码、命令关联与能力探测，公共层决定来源、变量、预算和最终报告。启动前检查本地能力，关闭项目脚本、自动加载和可执行求值。无法满足限制时返回 `unsupported_backend`。不附加外部进程。

- 分开记录请求位置、后端解析位置和实停首帧。DAP 的 `verified` 可以变化，设置成功不代表命中。关联请求号、断点、线程和实际位置，允许事件先于响应。只在真实 `stopped` 或 `*stopped` 且精确匹配时采集。断点偏移、无法唯一映射或无此行时给出 `breakpoint_unresolved`，不得自动换行。
- 首次命中后先撤销本次断点，再执行可选的 `next`。恢复即丢弃旧帧和变量引用。单步后必须重新读取停止原因、线程、源码位置和作用域。信号、其他断点、线程变化或提前退出都不能当作期望的单步。单步进入无法映射的运行库时停止，禁止无限自动跳过。意外暂停或提前退出使用 `interrupted`，以 `interruption.reason` 说明原因，有可靠位置时填写 `interruption.actual`。只把符合请求的暂停写入 `stops`。
- 完成采集后在剩余时间内继续至程序退出。只收到 DAP `terminated` 不能证明程序退出，需独立的 [`exited` 事件](https://github.com/microsoft/debug-adapter-protocol/blob/221bcb97ed3202abae2056dbc241e08ed02cb5c4/debugAdapterProtocol.json#L263-L310) 或等价的 MI 终态。主动停止时不把清理产生的信号或调试器退出码当作原程序结果。

#### 已实现的 Apple LLDB DAP 适配器

[命令入口](../../src/project_debug.h)复用测试构建、源码表与截止时间。[适配器](../../src/debug_dap.cpp)只接受 `/usr/bin/xcrun --find lldb-dap` 选出的 Apple LLVM 21.x。版本限制来自对初始化扩展、作用域和事件时序的依赖。目前实际验证的是 macOS arm64 上的 LLVM 21.0.0、LLDB 2103.0.37.1。其他工具链在编译前返回 `unsupported_backend`。

- 调试器以私有产物目录为工作目录，程序仍在工程目录执行。初始化禁用 LLDB 启动文件，只发送固定的设置和回读命令。确认工程初始化文件、符号脚本和动态值加载已关闭，并确认支持配置完成和终止程序，才允许发送一次 `launch`。关闭标准输入输出、终端、参数展开和自动摘要。项目测试实际读到 EOF，可向两个输出流写入伪协议文本且报告不受影响。适配器不发送 `evaluate`，也不使用响应里的 `evaluateName`。
- 同时只发一个请求，以 `request_seq` 和命令配对。事件可以先于响应，模块和控制台事件不会产生暂停。首停需关联本地启动的程序、断点编号、线程、栈顶符号及本次构建的精确路径与行号。若断点被移行，保留解析位置并拒绝采集。仅在精确断点已验证、没有命中且程序自然退出时报告 `not_hit`。
- 读完首停立即撤销断点。Apple LLDB 的 `next` 需有同线程的 `continued` 再有 `stopped`。每停重新请求线程、栈、局部作用域和变量。同一次暂停内遇到重复帧号或冲突的作用域引用则拒绝采集。只映射从原生栈顶开始连续匹配的源码帧。遇到换线程、信号或其他断点，另记 `interruption` 和可验证的实际位置。
- [DAP 的虚拟源码引用](https://github.com/microsoft/debug-adapter-protocol/blob/221bcb97ed3202abae2056dbc241e08ed02cb5c4/debugAdapterProtocol.json#L3632-L3641)优先于显示路径。只接受无引用或引用为 0 的本地源码，帧的模块还要匹配本次程序。原线程退出后即使新线程复用编号也要单独报告中断。指令地址不变而行号改变时拒绝认定单步成功。
- 单字节整数和布尔量按声明类型解读 LLDB 的单字符与转义显示。差异只在单步跨过编译器确认的单行初始化且到达紧邻下一行时尝试生成。还需同线程、同函数、完整的原生调用者栈、稳定的模块、调用者指令位置和互异的观察槽。缺证据时仍分别报告各停的可读值。原生地址和内部名称均不进入报告。

#### 已实现的 Linux GDB MI2 适配器

[MI2 适配器](../../src/debug_mi.cpp)与 DAP 共用[构建目标和变量投影](../../src/debug_native.h)。只在 Linux 上从 PATH 选取绝对路径的本地 GDB。验证环境为 Ubuntu 22.04 x86_64、WSL 2 内核 6.18.33.2、GDB 12.1。调试器从私有产物目录启动。使用 `--nx --nh` 和固定的 `-iex "set auto-load off"`，逐项确认初始化脚本、Python 与 GDB 脚本、libthread-db 的自动加载已关闭。关闭函数调用、启动 shell 和 debuginfod，不向使用者开放命令或表达式。被调程序的工作目录仍是工程目录。装入程序前先把独立 I/O 设为 `/dev/null` 并回读，不符合时以 `unsupported_backend` 拒绝启动。程序读到 EOF，写出的内容会丢弃。

- [解析器](../../src/debug_mi_parser.h)按 [MI 输出语法](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI-Output-Syntax.html)识别记录，区分元组字段和可重复的结果列表。路径按字节还原八进制转义，只匹配构建表内的完整路径。仅用带相同十进制请求号的结果确认命令。控制台、日志和目标输出均不能产生暂停或退出证据。
- 断点允许 PIE 加载后更新地址，仍须匹配同一组、编号、源码和行号。一次恢复需有匹配的运行确认、`*running` 与 `*stopped`。停止原因可以先于命令回复到达。命中后比对停止事件、本组的活动线程、断点函数、线程详情和栈顶。读取时断点地址必须保持一致。按 GDB 的[变量记录](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI-Stack-Manipulation.html)核对形参标记，标记不符的值降为不可读。撤销断点后仅接受 `end-stepping-range` 为单步。线程重用、指令地址不变或切到共享库都不会产生有效单步。相邻直线初始化还须有完整且不变的调用者、两次唯一且类型与标量表示都有效的原生变量记录，才能产生差异。
- GDB 12.1 报告的带前导零退出码按八进制解码，例为 `0174` 对应 124。进程组退出与停止原因必须一致。按[异步事件](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI-Async-Records.html)区分信号暂停与信号终止。收到无退出码的进程组退出和 `exited-signalled` 时才用已知信号名填写 `program.state=signaled` 与 `program.signal`。只收到组退出时保留 `unknown`。清理期间的终止事件不覆盖先前的中断。退出后发现源码已改时，保留已证实的退出码并撤回快照。
- GDB 另建进程组。会话用 pidfd 固定进程身份，核对调试器的直属父子关系、组号和可执行文件身份。快速退出可在取得句柄前结束，暂停采集必须有存活证明。缺失或冲突的 PID 不能授权发送信号。断线时只按系统记录补查调试器的直接子进程和本次新收养的同一程序，归属冲突保留 `unconfirmed`。单次请求临时接管孤儿进程，结束时恢复原有设置。[Linux 6.9 起支持按 pidfd 向组发送信号](https://www.man7.org/linux/man-pages/man2/pidfd_send_signal.2.html)。旧内核只能终止已固定的组长，仍有成员就报告 `unconfirmed`。缺少 pidfd 或无法设置接管时在运行前拒绝。验收机以普通用户启动本次子进程，`ptrace_scope=1`，没有附加到其他进程或修改宿主权限。

### 输出、时限与回收

被调程序的 I/O、调试器协议、调试日志和最终 JSON 分开。对 [GDB 的被调进程](https://sourceware.org/gdb/current/onlinedocs/gdb.html/Input_002fOutput.html)使用单独的通道，验证不会误读形似协议的输出。保留测试的标准输入 EOF，记录终端造成的行为差异。无法隔离时在启动前失败。`--offline` 只限制依赖解析，调试会在宿主上执行真实代码。

以异步读写持续排空，按单条 1 MiB、待处理消息合计 4 MiB 限制协议内存，先检查长度再分配。过大帧或积压失控返回 `protocol_error` 并回收。最终标准输出仅含一份最多 16384 字节的 UTF-8 JSON，含末尾换行。每停最多 8 帧和 16 个观察项。先删较深帧。一旦裁剪就撤回全部差异，避免调用者栈残缺造成误读。仍超限时按完整观察项删减，记录 `truncated` 与 `omitted` 数目。首帧或请求仍放不下时，撤回快照，返回 `report_limit` 简报，保留程序状态、清理结果和省略计数。限额只约束报告，程序输出量不得改变命中判定。缺失、破损的 JSON 或写出失败一律当作结果不可用。

报告写出与调试器通信分别计时。调用方可能保持管道打开却不再读取，直接阻塞写会让已经完成回收的命令无法退出。参照 Go 1.24 的 [WaitDelay](https://github.com/golang/go/blob/go1.24.0/src/os/exec/exec.go) 对输出等待单独设限。驱动完成资源回收后，用单独线程写最终报告或格式错误提示，最多再等一秒。超时直接以 1 退出，避免退出时再次刷新同一条阻塞管道，也不改动与父进程共享的文件状态标志。用写满且不关闭的管道分别验证格式缺失、请求无效和后端不可用三种路径。

同一预算覆盖预检、等待锁、编译链接、调试器握手、暂停和后续执行，输出不断时也检查截止时间。超时或取消先请求终止被调程序，再终止调试器并回收本次创建的资源。另留最多 2000 毫秒清理预算，独立记录总耗时。沿用[受管进程](sunbit-dev.md#嵌套受管进程)的归属检查，针对另建进程组的被调程序验证清理。只结束己方拥有的进程。超限或证据缺失必须标记 `unconfirmed`，不得假报成功。主动脱离、宿主被强杀和内核阻塞不提供同步清理保证。

#### 已实现的双向会话

[DebugSession](../../src/process.h) 由一个适配器持有，接收本次构建的绝对截止时间和取消标记。[进程层](../../src/debug_session.inc)只拆分带 `Content-Length` 的消息或以 LF、CRLF 结束的记录。后台读线程轮流排空调试器标准输出、调试器错误流和程序输出。只有第一路进入协议队列，另外两路仅计字节。写入端在管道满时仍能响应取消。单条载荷最多 1 MiB，待处理载荷最多 4 MiB、65536 条。EOF 前到达的完整回复仍可读，发现 EOF 后拒绝发送新命令或启动程序。调试器已经退出而子进程仍持有写端时，先读完缓冲区里的回复，后续读取报协议错误。资源回收依旧要求管道真正关闭。按 [DAP 传输约定](https://microsoft.github.io/debug-adapter-protocol/overview)合并分片后再验证 UTF-8，收发两端均拒绝未转义的 NUL，程序输出不进入此检查。

`StartProgram` 只管理本次直接启动的独立程序，标准输入为 EOF。POSIX 以守护子进程保留进程组，Windows 以 Job Object 管理进程树。`Finish()` 先终止程序组，再终止调试器组，等待退出并排空管道，共用 2000 毫秒。调用者要检查它的返回值及收尾后的 `ProtocolError()`，避免忽略最后一条有效回复之后的坏帧。继承写端仍未关闭、归属或回收未确认时禁止成功。主动脱离进程组且关闭全部继承管道的进程无法靠此机制追踪。

同一截止时间从工程预检前开始。编译线程在解析声明、检查函数与语句以及阶段交接时协作检查。外部构建工具受同一预算约束，合并诊断最多保留 8 MiB，溢出后继续排空并拒绝使用残缺结果。系统调用或单次编译步骤本身可能晚于检查点返回。普通构建、`bit dev` 和 `bit test` 继续走原来的调用路径。

LLDB 可把被调程序放到另一进程组。正常结束、超时或取消后，`BeginCleanup` 只允许追加一条固定的 `disconnect(terminateDebuggee=true)`，给握手最多 1700 毫秒，给进程回收至少预留 300 毫秒。半写的消息禁止再追加命令。缺少启动后的断开确认或进程未消失时报告 `unconfirmed`。Apple 后端对已匹配的本地 PID 及同号进程组仅检查存活，绝不根据协议提供的编号强杀。主进程退出后子进程仍可能写文件，超过清理时限仍存活时返回 `unconfirmed`。配置开始后若缺少或出现互相矛盾的程序归属证据，同样不能确认回收。主动断开后 Apple LLDB 可能补发退出事件，不能补作自然退出。已有自然退出记录时再次收到退出事件则拒绝成功。发布前即使请求已取消，也再次核对构建输入和产物。发现变更时撤回暂停与差异，保留终态。

## 调用方如何判读

[JSON Schema](sunbit-debug-v1.schema.json)验证字段形态。[读取端](../../test/debug_validate.py)同时核对跨记录的身份、顺序、数值范围、路径、字节上限和进程退出码。绑定不明时不允许带 `binding`。声明变量变化时，两次暂停中可对照的上层调用帧必须一致。即使帧一致，生成方仍须独立证明调用实例相同。报告有四个独立维度。

| 字段 | 判读 |
| --- | --- |
| `outcome` | 调试请求的终止原因。正常采集完并收到自然退出为 `observed`，程序未碰到断点就退出为 `not_hit`。阶段失败按发生处记录。保留首个导致停止的原因，后续清理不能覆盖它。源码失配与报告无法容纳时优先保证撤回错误或不完整的观测。 |
| `observation` | `none`、`partial` 或 `complete`。按是否取得请求的暂停判定。缺少某个变量值仍须给出其状态。发生源码失配时撤回观测。 |
| `program` | `not_started`、`exited`、`signaled`、`terminated` 或 `unknown`。仅自然退出带 `exit_code`，仅确认被信号终止带 `signal`。工具主动终止单列。 |
| `cleanup` | 无资源时为 `not_needed`，已确认清理为 `confirmed`，其余为 `unconfirmed`。 |

`bit debug` 退出码只表达调试请求。仅当 `outcome=observed`、取得完整观测、收到程序自然退出且确认清理时返回 0，即使测试程序退出 1 或 124。请求无效、路径不支持或后端不可用返回 2。其他失败返回 1。清理不确定或报告写出失败优先返回 1。程序退出码 124 不触发超时判定。以下按结果独立验收。

| 场景 | outcome / observation | program / cleanup | bit 返回 |
| --- | --- | --- | ---: |
| 成功采集后断言失败 | observed / complete | exited 1 / confirmed | 0 |
| 链接失败，无程序启动 | build_failed / none | not_started / confirmed | 1 |
| 无可用后端，无资源 | unsupported_backend / none | not_started / not_needed | 2 |
| 未命中就返回 124 | not_hit / none | exited 124 / confirmed | 1 |
| 期望单步但先退出 | interrupted / partial | exited 0 / confirmed | 1 |
| 采集后继续执行超时 | timeout / complete | terminated / confirmed | 1 |
| 采集完只收到会话结束 | protocol_error / complete | unknown / unconfirmed | 1 |
| 程序结束，仍无法确认清理 | observed / complete | exited 0 / unconfirmed | 1 |

调用者单独保存原测试命令与经过筛选的输入身份。对照原始和修复后同一测试的报告、退出状态及必要诊断。原命令未运行、输入无法重置或报告损坏时报告无法验证。调试配置不同、错误阶段不同或断言不同都不能仅凭相同的退出码宣称已复现。工具不自动修复代码，不接收期望答案。

## 怎样复验

在临时目录用 `bit init "调试 demo"`，进入工程，创建 `tests` 并将本文首段源码保存为 `tests/area_test.goose`。以下两条是已有命令，都会执行测试。第二条的构建日志会给出原生程序位置。

```sh
bit test --locked --offline --json=2 tests/area_test.goose
bit test --native -g --locked --offline --json=2 tests/area_test.goose
```

在同一工作目录，用 `lldb -x` 打开刚生成的原生测试程序，依次执行 `b area_test.goose:2`、`run`、`bt`、`frame variable`、`next`、`frame variable`、`continue`。上面的错误版本观察到 48 和退出码 1。改成 `w * h` 后重跑原命令。跨平台断点实验则把正确版本存入 `main.goose`，用 `print(answer);` 替换断言，执行 `bit build -g --locked --offline -o ./demo`。GDB 12.1 可用 `gdb -nx -q --interpreter=mi2 ./demo`，依次发送 `-break-insert main.goose:2`、`-exec-run`、`-stack-list-frames`、`-stack-list-variables --simple-values`、`-exec-next`、再次读变量、`-exec-continue`。每次执行后等待停止事件。

### 复验公开命令

运行 `python3 -B test/debug_cli.py --exe build/bit --require-debugger`。[真实调试用例](../../test/debug_cli_live.py)保留原始 JIT 命令，先确认第 7 行断言失败，再用原生调试报告验证实参和计算结果。把返回值硬编码为 42 时，原输入通过，保留输入 `area(2, 9)` 失败。改正算式后两个输入都通过，锁文件逐字节不变。另验重复调用、执行期间改源、构建失败和已取得快照后的超时。

[故障用例](../../test/debug_cli_failure.py)在 Linux 用脚本模拟拒绝启动和通信中断，核对启动记录与真实测试写入的计数文件。两种情形都只选择一个后端、发送一次启动请求，分别执行零次和一次测试。跨平台运行方式见[测试指南](../testing.md#verify-bit-debug)。

### 复验内部报告

按[测试指南](../testing.md#verify-the-internal-debug-report)准备 C++20 编译器、当前构建的 `bit` 和 Python 测试环境，从仓库根目录运行。测试专用的 `jsonschema` 不进入编译器或发行包。

```sh
python3 -B test/debug_report.py --exe build/bit
python3 -B test/project_test_cli.py --exe build/bit
```

第一条命令编译[临时测试入口](../../test/debug_report.cpp)，检查本文示例和判读表，在 16384 字节边界两侧核对报告，再用实际的 `bit test` 重放[四种失败及修复](../../test/debug_legacy.py)。第二条检查原有测试命令。调试器实停另见[原生调试检查](../testing.md#verify-native-source-debugging)。

### 复验构建交接

运行 `python3 -B test/debug_artifacts.py --exe build/bit`，核对私有清单、实际文件和构建标识。用例会先运行一次普通测试，留下已知可运行的程序，再检查调试构建是否误用它。各平台的符号验证和故障模拟见[测试指南](../testing.md#verify-native-debug-artifacts)。

### 复验变量判定

运行 `python3 -B test/debug_values.py --exe build/bit`。用三个真实构建的清单重放暂停，检查本例的 6、7 和 48、分支遮蔽、类型边界、调用切换及栈裁剪。原生调试器能否在这些位置停住并提供相应的槽，由适配器另验。

### 复验通信与回收

运行 `python3 -B test/debug_session.py --exe build/bit`。对端模拟握手、阻塞写、半包、最后继续与输出洪流。检查超时、取消、端口、延迟写入标记和多轮句柄数量，同时验证同名无关服务存活。独立编译入口覆盖预检和卡住的外部编译器。配套进程回归见[测试指南](../testing.md#verify-debug-session-cleanup)。

### 复验 Apple LLDB DAP

运行 `python3 -B test/debug_dap.py --exe build/bit --require-debugger`。先在不可用后端下确认不会构建，再通过[协议回放](../../test/debug_dap_replay.py)复验错序、重复响应、1024 条模块事件、意外暂停与收尾。跨平台 CI 可单独使用 `--replay-only`。默认模式单列真实后端缺失原因。

[真机用例](../../test/debug_dap_live.py)在中文目录把断点放在 `tests/area_test.goose:2`。首停读到 `w=6`、`h=7`、`a=declaration_line`。单步至第 3 行首次读到 `a=48`，测试自然退出 1。两个同名依赖先后执行时只采集 `@calc/calc.goose:3`，撤销后跑完三次循环。另验字节与布尔参数、注释移行、未命中退出 124、改源后退出或取消、信号中断、独立取消、超时和同组子进程延迟退出。详见[测试指南](../testing.md#verify-the-lldb-dap-adapter)。

### 复验 Linux GDB MI2

在 Linux 运行 `python3 -B test/debug_mi.py --exe build/bit --require-debugger`。[回放](../../test/debug_mi_replay.py)用固定记录验证令牌、停止顺序、栈和退出冲突，并检查隔离失败时没有发出启动命令。[真机用例](../../test/debug_mi_live.py)与 Apple LLDB 共用失败测试，逐项核对两次暂停、首次可读的 48 和退出码 1。普通原生测试先输出 42、49、56 和仿 MI 记录，调试时用同一测试写出的文件核对三次结果及启动次数。另验程序改源、SIGABRT 暂停、SIGKILL 自行终止、超时、取消、强制断开本次 GDB，以及父进程先自然退出时的同组子进程回收。运行条件见[测试指南](../testing.md#verify-the-gdb-mi2-adapter)。

### 如何评价 AI 收益

[SUNB-145](https://multica.ai/sunbit/issues/01a2988e-c048-78cf-ac4f-db7b7ea1930c) 的[基准与实测](../../bench/debug/README.md)把固定探针和模型决策分开。手动基线在同一个 LLDB 进程依次执行固定命令。模型逐步组自行指定首次暂停位置和观察项，看到首停后决定是否单步。快照组自行指定位置和观察项，一次请求采集两停。日志组只读诊断。三组各用相同的三轮推理预算。首轮测量和仅增加标识符语法约束的补充测量各自计分。

先用已指定断点和预期的夹具验证工具正确性。另设盲测，至少包含同一断言下的算式错误和上游输入错误、看日志即可解决的编译失败、仅在原配置出现的故障、无故障对照。只给模型相同的源码版本、失败报告和必要诊断，不提供正确断点、变量、答案或补丁。

分别比较只看日志、逐步调用调试器、单次快照。同一模型版本、相同预算和起始材料，独立重置工作区和输入，区分冷热缓存。统计定位正确、变量误读、误报修复、原测试与保留回归通过的次数，列出所有样本、未复现和超时。记录往返次数、总字节及端到端耗时。没有真实模型对照时只能报告工具开销。

复审发现，补丁可以对全部采样输入给出正确答案，却改变原本通过的原生分支。参照下文 SWE-bench 对已有通过项的检查和 EvalPlus 的扩展输入，本实验把通过测试与修复判定分开。夹具的编辑范围只含整数加减乘，因此还能逐分支比较展开后的多项式系数。该检查仅适用于这组夹具。真实程序仍须复跑原命令和相关回归。交互组与快照组都按编译器记录的函数起止行闭区间核对调用帧，单独计量含模型等待和清理的调试耗时。

首版不含条件筛选、第 N 次命中、数组预览、常驻会话、MCP、Windows 调试后端或 JIT 交互断点。是否扩展取决于盲测中实际缺少的证据。当前已有的手工实验不能证明 AI 修复率提升。

## 参考与取舍

- [SWE-bench 3.0.0 评分器](https://github.com/SWE-bench/SWE-bench/blob/v3.0.0/swebench/harness/grading.py)分开考察原失败项和既有通过项。[EvalPlus 0.3.1](https://github.com/evalplus/evalplus/releases/tag/v0.3.1)扩展测试输入。[Precise Debugging Benchmark 预印本](https://arxiv.org/abs/2604.17338)讨论局部定位与大范围重写的差异。这里用自带的五个小工程，独立记录定位行、原命令复验和隐藏输入的结果。只允许替换实现里一条整数赋值的右侧，保留断言。不给模型文件系统、评测脚本和工具命令权限。不使用外部任务集，也不把小样本结果外推到通用编程任务。

- [Delve 1.24.2 的 dlv test](https://github.com/go-delve/delve/blob/v1.24.2/Documentation/usage/dlv_test.md)在调试前编译专用的测试程序。[Cargo 0.89.0 的 cargo test --no-run](https://github.com/rust-lang/cargo/blob/0.89.0/src/doc/src/commands/cargo-test.md)将构建和执行分开。[debugpy 1.8.14](https://github.com/microsoft/debugpy/blob/v1.8.14/README.md)提供可连接的调试服务。Sunbit 复用测试发现与构建，在驱动内直接交接本次产物，只进行一次本地观测，不监听端口。原测试可能使用不同的后端或优化级别，仍要单独复验。

- 对照 [pygdbmi 0.11.0.0 的解析器](https://github.com/cs01/pygdbmi/blob/v0.11.0.0/pygdbmi/gdbmiparser.py)、[MIEngine 的命令层](https://github.com/microsoft/MIEngine/blob/main/src/MICore/MICommandFactory.cs)和 GNU GDB 的[执行事件](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI-Program-Execution.html)、[栈命令](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI-Stack-Manipulation.html)。本次按 GDB 12.1 实录把有界解析、请求关联、来源判定分开，只发固定的 MI 命令，沿用 C++ 会话和 JSON 容器，运行时无需 Python 或 .NET。

- LLVM 21.1.8 的[初始化扩展](https://github.com/llvm/llvm-project/blob/llvmorg-21.1.8/lldb/tools/lldb-dap/Handler/InitializeRequestHandler.cpp#L37-L55)、[启动选项](https://github.com/llvm/llvm-project/blob/llvmorg-21.1.8/lldb/tools/lldb-dap/Handler/RequestHandler.cpp#L139-L175)与[断开逻辑](https://github.com/llvm/llvm-project/blob/llvmorg-21.1.8/lldb/tools/lldb-dap/DAP.cpp#L831-L861)用于选取控制项。Apple 构建的实际行为用上述真机测试另验。[Delve 1.24.2](https://github.com/go-delve/delve/blob/v1.24.2/service/dap/server.go#L2080-L2120)会合并参数与局部量，作用域名还可能带后缀。Sunbit 按 LLDB 的 `presentationHint` 选取局部作用域，以编译器给出的绑定恢复源码变量名。

- [Go 1.24.0 的 WaitDelay](https://github.com/golang/go/blob/go1.24.0/src/os/exec/exec.go)处理子进程退出与继承管道尚未关闭之间的差异。[Go 团队关于取消的说明](https://go.dev/blog/pipelines)讨论了下游停止消费时的阻塞。[libuv 1.51.0](https://github.com/libuv/libuv/blob/v1.51.0/src/unix/process.c)展示了分别配置子进程标准流的方法。Sunbit 复用现有进程组和 Job Object，用独立读线程排空三路数据，不额外启动事件循环。以保留写端的孙进程和停止读取输入的调试器检验。

- [LLVM 20.1.0 源码调试](https://releases.llvm.org/20.1.0/docs/SourceLevelDebugging.html)与[赋值跟踪](https://releases.llvm.org/20.1.0/docs/AssignmentTracking.html)区分变量位置和赋值。[Delve 1.24.2](https://github.com/go-delve/delve/blob/v1.24.2/service/dap/server.go)会标记被遮蔽的局部量。Sunbit 在生成 C 前保留声明身份，无法选定唯一绑定时不展示值，无需引入 LLVM 或 Delve 依赖。
- [CC 2024 对调试信息覆盖率的研究](https://arxiv.org/abs/2402.04811)和 [PLDI 2025 对控制流与调试信息一致性的研究](https://doi.org/10.1145/3729267)提供了两种核对角度。这里分别测试缺少值与给出错误值的情形，用未赋值的 C 槽和循环重入验证拒绝规则。

- [Go 1.24 的路径处理说明](https://go.dev/blog/osroot)与 [CPython 3.13.3 的目录移除实现](https://github.com/python/cpython/blob/v3.13.3/Lib/shutil.py)分别说明链接与上级目录的语义、打开目录后核对身份的办法。用符号链接改指同内容文件和替换私有目录复验。Windows 符号流布局见 [LLVM DBI](https://llvm.org/docs/PDB/DbiStream.html)。

- [Go 1.24.0 的构建标识](https://github.com/golang/go/blob/go1.24.0/src/cmd/go/internal/work/buildid.go#L22-L64)区分构建输入和产物内容。[Cargo 0.89.0 的指纹实现](https://github.com/rust-lang/cargo/blob/0.89.0/src/cargo/core/compiler/fingerprint/mod.rs#L15-L49)记录了时间戳检测的局限和内容比较的取舍。Sunbit 对单次调试同时保留输入与输出证据，用时间戳不变的编辑和旧产物重放检验。普通构建仍可复用原有缓存。
- [Russ Cox 的 Go 工具链复现记录](https://go.dev/blog/rebuild)和 [2024 年构建环境复现研究](https://arxiv.org/abs/2402.00424)讨论了环境对产物的影响。这里验证同一次本机构建的交接，跨机器逐字节复现不在本项范围。
- [符号检查实现](../../src/debug_symbols.h)按 Apple SDK 的 `mach-o/loader.h`、[ELF 节表](https://gabi.xinuos.com/elf/03-sheader.html)、[PE 调试目录](https://learn.microsoft.com/en-us/windows/win32/debug/pe-format)、[LLVM MSF](https://llvm.org/docs/PDB/MsfFile.html) 与 [PDB Info](https://llvm.org/docs/PDB/PdbStream.html) 读取必要字段。用真实链接文件、已去除符号的文件和不匹配的符号身份复验。

- 格式验证采用 [JSON Schema Draft 2020-12](https://json-schema.org/draft/2020-12/json-schema-validation)，保留原有工程测试报告格式。
- [DAP 的会话终止和进程退出事件](https://github.com/microsoft/debug-adapter-protocol/blob/221bcb97ed3202abae2056dbc241e08ed02cb5c4/debugAdapterProtocol.json#L263-L310)与 [GDB/MI 的异步停止原因](https://sourceware.org/gdb/current/onlinedocs/gdb.html/GDB_002fMI-Async-Records.html)都要求区分会话结束、暂停和程序退出。用 GDB 12.1 的额外断点和只收到 DAP `terminated` 的模拟记录检查误判。
- [仓库已有调研](debugging.md)和 [goose-debugger e0f9c909](https://github.com/SorinS/goose-debugger/tree/e0f9c909fd8e7692d6a3ffd57c7f97faef35ad85)把原生执行与源级名称还原分开。历史文档中的候选方案和补丁以当前 Sunbit 实现为准。
- [DAP 协议概览](https://microsoft.github.io/debug-adapter-protocol/overview)说明设置断点、暂停后取栈及按需展开。[Microsoft DebugMCP 2.4.4](https://github.com/microsoft/DebugMCP/tree/d0b4a334a6a3d8d600c5aa75ec60d9de272af3c4)展示了把调试器暴露给智能体的两种入口。Sunbit 先做可以在终端和 CI 中复验的单次请求，MCP 可在确有多轮需求时复用它，避免第二套调试逻辑。
- [debug-gym 论文](https://arxiv.org/abs/2503.21557)与[作者博客](https://www.microsoft.com/en-us/research/blog/debug-gym-an-environment-for-ai-coding-tools-to-learn-how-to-debug-code-like-programmers/)讨论智能体主动收集运行时信息。[Debug2Fix，2026 年 2 月](https://www.microsoft.com/en-us/research/publication/debug2fix-debug2fix-supercharging-coding-agents-with-interactive-debugging-capabilities/)在 Java 和 Python 上研究了交互调试。这里借用其按问题选择证据的做法，Sunbit 的收益需要单独测量。

# 日志时间与固定 UTC 偏移

[标准库 S03 · SUNB-86](https://multica.ai/sunbit/issues/01a272ee-52d3-7419-8956-1bbe3bc8fb71) · 2026-12-15 · [接口和示例](../stdlib.md#datetime) · [实现](../../stdlib/datetime.goose)

## 两种时间的用途

日志、协议字段和文件元数据需要在不同进程间传递一个时刻。等待、超时和取消需要在同一个执行器内比较先后。沿用 [Rust SystemTime](https://doc.rust-lang.org/std/time/struct.SystemTime.html) 与 Instant 的分工。新模块通过 `os` 已有的 `time_ns()` 读取可能回拨的宿主时间，精度取决于平台。`task::Instant` 仍来自原有的 `time`，运行时和 C 接口保持原样。将两种类型互传会在类型检查期间报错。

[Go 的时间测试实践](https://go.dev/blog/testing-time)讨论了用受控时间复现超时。Sunbit 的[服务用例](../../test/stdlib_contract/fixtures/calendar.goose)在同一个请求中记录墙钟并设定 3 毫秒虚拟期限，延迟 1 毫秒时验证日志可以跨暂停点往返，延迟 4 毫秒时要求取消。实际网络另用 [TCP 回环](../../test/async_io/tcp_datetime.goose)核对带 +05:45 偏移的消息。

## 转换与边界

- 参考 [Jiff 0.2.15 的 Timestamp](https://github.com/BurntSushi/jiff/blob/0.2.15/src/timestamp.rs) 将秒与小数分开。Sunbit 以向下取整的秒和非负纳秒规范化，所以负 1 纳秒表示为 `(-1, 999999999)`。转为 `i64` 纳秒前比较上下界的秒及小数。负数用 `(seconds + 1) * 10⁹ + (nanosecond - 10⁹)`，避免最小值的中间乘积溢出。超界返回零和失败标志，日历转换仍可单独成功。
- 采用前推格里高利历。对照 [Hinnant 的日历算法](https://howardhinnant.github.io/date_algorithms.html)和 [Neri 与 Schneider 的欧几里得除法研究](https://arxiv.org/abs/2102.06959)，以整除和非负余数拆分负时间。四百年有 146097 天。用从 0000 年起的天数乘 400 再整除 146097，估算年份。年首公式中两个向上取整的正项和一个负项合计误差小于两天，比较本年与下年年首即可校正最多一年，再查月长。只用整数，便于复查 0000 年、世纪年和跨日偏移。验证输入后才执行偏移运算，要求本地和 UTC 均落在 0000 至 9999 年。
- [RFC 3339 §5.6](https://www.rfc-editor.org/rfc/rfc3339.html#section-5.6) 的小数位数没有上限，并允许特定闰秒。Sunbit 接受可精确表达的子集。按固定位置核对 ASCII 日期、T、时间和必填的 Z 或正负时差，接受小写 t/z。小数只能有 1 至 9 位，拒绝闰秒和自动进位。固定偏移为向东的分钟数，范围 −1439 至 1439。对照 [Go 1.25.0 的专用解析与通用回退](https://github.com/golang/go/blob/go1.25.0/src/time/format_rfc3339.go)，这里只有一个解析入口，错误直接返回失败。
- 按时刻比较往返结果。`Z`、`+00:00` 和 `-00:00` 代表同一时刻。需要区分原始偏移含义的应用应保留输入，参见 [RFC 9557 §2](https://www.rfc-editor.org/rfc/rfc9557.html#section-2)。默认以 Z 输出，去掉小数末尾的零。最长长度为 19 字节日期时间、10 字节的小数点与小数部分、6 字节偏移，返回可跨 `await` 的自有 `u8[..35]`。不推断本机时区，不加载时区数据库，不处理夏令时或地区名。

## 升级与回退

旧工程保留原锁和 `time::after_ms`。需要可读日志时用 `datetime::from_unix_ns` 包装原有纳秒值，或者直接调用 `datetime::now()`，检查格式化结果的成功标志。需要纳秒计数时也要检查范围。回退到缺少此模块的版本时，恢复原先的日志代码及配套工具链。

本地复现过一次旧开发版误通过。它在安装目录中缺少 `datetime`，却继续查找构建时指向的源码目录，读到了更新后的文件。历史开发二进制仍有该行为，不能用这种成功结果证明旧版支持新接口。使用已归档的工具链，或从原提交以空的 `GOOSE_STDLIB_PATH` 重建并在源码树外隔离验收。

参考 [Go 1.25.0 的 GOROOT](https://github.com/golang/go/blob/go1.25.0/src/go/build/build.go)、[Zig 0.15.1 的库目录选项](https://github.com/ziglang/zig/blob/0.15.1/src/main.zig)和 [rustc 的 sysroot](https://doc.rust-lang.org/rustc/command-line-arguments.html#option-sysroot)，按 [§11.1](../goose_spec.md) 在解析前选定一个标准库。显式目录优先，自动搜索以首个含 `std.goose` 的目录为准。CLI、文档查询和 LSP 共用同一选择逻辑。本地文件和声明包的优先级不变。原先靠多个目录拼出标准库的用户应在一份完整配套库上应用修改，或清除旧的 `GOOSE_STDLIB`。[具体顺序](../command_line.md#12-environment-and-files)

## 验证办法

[MSR 2025 的日期时间缺陷研究](https://rohan.padhye.org/files/datetimebugs-msr25.pdf)提示关注时区依赖和日期构造。[日志测试](../../test/datetime_cli.py)用 Python 整数日历独立计算期望结果，覆盖 400 年周期内每月末日、0001 至 9999 每年的 6 月 1 日和所有允许的分钟偏移。分别设置 UTC0、EST5，逐行比较 UTC 文本、秒、纳秒及原消息。Python 无法构造的 0000 年、纳秒极值和非法输入由[标准库回归](../../test/stdlib/stdlib_datetime.goose)单独覆盖。

```sh
python3 test/datetime_cli.py --exe build/bit --stdlib stdlib
python3 test/project_doc.py --exe build/bit
python3 test/release_retries.py --exe build/bit
python3 test/stdlib_contract.py --exe build/bit --stdlib stdlib
```

在 Windows x64、Linux x64、macOS arm64/x64 使用同一组样例。源码构建按实际路径替换编译器，解包验证用包内 `bit` 并省略 `--stdlib`。平台验收以[对应工作流](../../.github/workflows/ci.yml)的实际结果为准。

2026-12-15 在 macOS arm64 的本地实测中，14,799 条日志在两种 TZ 设置、JIT 与原生、`-O0` 与 `-O2` 的八组输出全部一致。服务样例、TCP 回环、原有虚拟时钟与超时清理用例通过。对照 `snapshot-039c79b` 和按发行路径配置重建的 `65266421`，两者均能用原锁运行共用工程，均在检查日历工程时报告缺少 `datetime`。新版保留上一版 820 条公开声明，新增 19 条。LSP 指向旧库时报告缺模块，指向新库时可以跳转到 `datetime::now`。清空编译期标准库及 TinyCC 路径后重新构建，新包通过解包 CLI 检查。以上为本机验证，未生成托管候选。

### 2026-12-15 复审

自动查找以普通文件 `std.goose` 为标志。复现时 macOS 可以打开同名目录，导致真正的标准库被跳过。现在目录探测与诊断都检查文件类型。对照 [LSP 3.17 的配置通知](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/#workspace_didChangeConfiguration)，Sunbit 约定省略 `stdlib` 保持当前设置，空字符串恢复启动参数或默认查找。[协议回归](../../test/project_lsp.py)在同一打开文档内更换、保留和清除覆盖目录，检查报错和定义跳转。

[逐日验证](../../test/datetime/fixtures/all_dates.goose)从公元 0000 年 1 月 1 日开始，按独立的年月日循环检查全部 3,652,425 个 UTC 午夜，纳入日志测试的原生 `-O2` 构建。已有跨时区日志继续分别核对两个后端。

macOS arm64 上，使用同一份编译器和 `bit build -O2 --stdlib <目录>` 分别编译上述逐日验证程序，旧库取自 `f2589c96`。两个原生程序各预热一次，再交替执行各 11 次，包含进程启动、日期转换及逐项断言的中位耗时由 358.97 毫秒降至 51.72 毫秒。机器负载会影响绝对耗时，这一结果只反映该逐日用例。

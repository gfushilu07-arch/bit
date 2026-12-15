# 分块字节记录与超长恢复

2026-12-14 · [SUNB-85](https://multica.ai/sunbit/issues/01a272ee-479c-7319-bec8-c4555b07bc52) · [标准库接口与示例](../stdlib.md#records) · [实现](../../stdlib/records.goose)

## 选择接口

`std` 的 `split` 和 `each_split` 对已到齐的输入返回或传递借用切片，尾部分隔符还会产生一个空段。`os::read_line_status` 从标准输入读行，带上限的重载吞到本行末尾后返回 -2。文件分块、TCP 读取和已在内存中的数据都需要控制下一次读取的时机。为此 `records::next` 每次只接受当前块，返回本次消耗字节数和一个事件。现有 API 维持原行为。

| 对照 | 采用的行为与边界 |
| --- | --- |
| [Go 1.25.0 Scanner 与 ScanLines](https://github.com/golang/go/blob/go1.25.0/src/bufio/scan.go) | 沿用分块与完整记录之分。这里由调用者提供固定缓冲区，超限后可以接着读。只有紧邻 LF 的 CR 才被移除，末尾孤立的 CR 与原 logq 文件处理一致。 |
| [Rust 1.90.0 BufRead](https://github.com/rust-lang/rust/blob/1.90.0/library/std/src/io/mod.rs) | 参考 `read_until` 和 `skip_until` 的显式消耗语义。输入源自行处理系统错误，切分器不会增长输出容器。 |
| [Tokio Util 0.7.16 LinesCodec](https://github.com/tokio-rs/tokio/blob/tokio-util-0.7.16/tokio-util/src/codec/lines_codec.rs) | 保留超长记录的丢弃状态。这里在分隔符或正常 EOF 处报告一次，调用者可直接处理剩余字节。若对端迟迟不发分隔符，应用仍应自行设置超时。 |
| [Go 团队关于流水线取消的说明](https://go.dev/blog/pipelines)与 [VLDB 2026 分块 CSV 研究](https://db.in.tum.de/people/sites/ellmann/papers/csveee.pdf#page=6) | 分别核对停止读取与跨块边界。逐流顺序扫描，无后台任务，无并行边界推断。带引号、允许内嵌换行的 CSV 仍由语法解析器处理。 |

## 存储与恢复

- `lines()` 接受 LF 和 CRLF，允许零字节和任意非 UTF-8 字节。`split(delimiter)` 匹配 1 至 32 字节的字面量，构造时报告是否有效。32 是这版为固定大小协程状态选取的上限。分隔符及其前缀回退表按值保存，多字节匹配逐块延续，完整匹配后从零重新开始。单字节路径直接扫描。
- 缓冲区长度就是净载荷上限，可为零。扫描器把当前记录中能放下的前缀复制到缓冲区，多出的字节数在 33 处饱和。确认边界时再扣除分隔符，因而恰好放满的载荷加上跨块 CRLF 仍成功，超长记录无需累计完整长度。整个过程所需存储为一份固定状态和调用者的缓冲区。
- `NeedMore` 时保持原缓冲区及内容，不保存输入借用。中途更改容量是调用错误。只有 `Record` 可读出记录内容。读完一条或收到 `TooLong` 后，应立刻用同一块内尚未消费的后缀继续。末尾无换行的非空记录只发一次，连续换行产生空记录，最后一个换行之后没有多余的空记录。
- 正常结束才传 `eof = true`，持续处理到 `End`。错误和取消保留生产者的语义，不能把未完成的前缀当成最后一条。切片只参与同步调用，跨 `await` 保存扫描器与自有数组。

## 实测与复验

[参考搜索对照](../../test/stdlib/stdlib_records.goose)枚举从逐字节到整块的输入宽度、零至八字节的载荷上限、最后一块同时结束或另送 EOF 两种方式。覆盖重叠前缀、最大长度分隔符、尾部残缺分隔符、长记录后正常记录和输入被覆盖。[回环 TCP](../../test/async_io/tcp_records.goose) 每次只读一个字节，在一条记录中途用无效读取长度得到原始错误码，再继续接收，检查超长恢复、空行和无换行末条。

[文件用例](../../test/records_cli.py) 复用 logq 的原清单、原锁、文件读取与 JSON 查询模块，在临时目录替换为[有界入口](../../test/records/fixtures/logq_bounded.goose)。该入口以 65,535 字节为上限，统计 warn。发行的 logq 继续支持更长的行。macOS arm64 上，同一编译器的 JIT 和原生在 `-O0`、`-O2` 均通过，固定旧候选 `snapshot-039c79b` 导入新模块时报缺失。使用新模块时应同步升级标准库和 bit，回退时恢复原分块逻辑与工具链。

```sh
python3 -I test/records_cli.py --exe build/bit --measure
python3 -O test/stdlib_contract.py --exe build/bit --stdlib stdlib
build/bit run -O0 test/stdlib/stdlib_records.goose
build/bit run -O2 test/async_io/tcp_records.goose
```

本次测量采用 macOS 27 arm64，Clang 21.0.0，原生 `-O2`。文件按 64 KiB 读取，分别整块和逐字节送给切分器。每条 JSON 含 LF 共 64 字节，每 16 条命中一次。每组运行三个独立进程，吞吐按耗时中位数计算，峰值 RSS 取三次最大值。完整计入进程启动、文件读取与 JSON 查询。小文件的启动开销占比较高。

| 文件 | 每次传入 | 命中 | 三次耗时，毫秒 | MiB/s | 峰值 RSS，字节 |
| --- | --- | ---: | --- | ---: | ---: |
| 64 KiB | 整块 | 64 | 4.247 / 3.279 / 2.693 | 19.06 | 2,048,000 |
| 64 KiB | 逐字节 | 64 | 3.295 / 3.253 / 3.293 | 18.98 | 2,064,384 |
| 8 MiB | 整块 | 8,192 | 20.067 / 20.083 / 20.062 | 398.66 | 2,048,000 |
| 8 MiB | 逐字节 | 8,192 | 68.885 / 68.890 / 69.138 | 116.13 | 2,064,384 |

### 2026-12-15 复审

分块对照保留当前块的实际末尾，处理完块内剩余记录才读下一块。补测跨 32 字节分隔符的超长记录和随后同块的有效后缀。验收脚本检查目标标准库的四个直接和间接输入，清除外部标准库与 TinyCC 覆盖，JIT 运行时隐藏系统编译器。[缺件回归](../../test/release_retries.py)在临时工具链中移除 records，同时把环境变量指回完整源码，要求在编译前拒绝。

LF 搜索复用 [std 的 find_any](../../stdlib/std.goose) 与[运行时既有 16 字节块扫描](../../src/runtime/runtime_impl.h)。仅在行模式且剩余输入至少 16 字节时使用。普通单字节载荷直接写入输出，分隔符、超限和 EOF 仍走共用逻辑。没有新增运行时接口，字面多字节分隔符继续用前缀表。

在同一台 macOS arm64 机器上使用同一个编译器，分别以 d1d7aefa 和本次标准库原生构建有界入口，优化级别为 -O2。8 MiB 文件每行 64 字节，全部命中 warn。交替执行两个版本，每版预热一次后取 11 次中位数。64 KiB 整块输入从 22.22 毫秒降至 20.43 毫秒，逐字节从 81.75 毫秒降至 59.83 毫秒。与上表的匹配密度不同，数据仅供本轮同机比较。

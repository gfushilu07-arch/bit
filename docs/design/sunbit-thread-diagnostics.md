# 跨线程复制失败时定位到字段

[SUNB-89](https://multica.ai/sunbit/issues/01a278bc-524a-7a92-8e66-413285b278c8) · 2026-12-15 · 源码版。沿用 [Goose 基线](../goose_spec.md) §1.1、§3.11 和 §11.2。可通过检查的程序、线程 ABI、队列和线性资源的规则均不变。

## 从 logstore 查询复现

```goose
struct Filter { level: const u8[:] }
struct Query { filter: Filter }
thread_fn worker(q: Query) {}
fn main() {}
```

在 macOS arm64 上用 [snapshot-6196c60](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281) 检查这段代码，主错误落在第 3 行第 1 列，只说明 `Query` 不满足扁平类型规则。加入一次 `thread_spawn` 后，启动处和声明还会各报一次。

源码版把主错误标在参数 `q`，第 3 行第 18 列。消息保留原有的 §11.2 前缀，并指出 `Query.filter.level (const u8[:]) is a borrowed slice`。相关位置依次指向 `filter` 和 `level` 的声明。若从队列传值，主位置是 `qput`、`qget`、`qpoll` 或 `qlimit` 的调用。只显示主消息的客户端也能读到完整路径。

切片只借用原存储。可以在发送前复制数据，让工作线程在收到的副本上创建局部切片。[可运行的查询样例](../../test/runtime/fixtures/logstore_query.goose) 用 `u8[32]` 和实际字节数保存条件，区分短前缀、空串和恰好用满缓冲区的值。输入超过 32 字节时在启动线程前返回 2。这个上限只用于演示，应用需要接受更长的条件时可选用按值拥有的 `u8[]`。文件句柄等线性资源依然不可通过队列复制。

## 诊断怎样生成

- [线程入口](../../src/typecheck_calls.h)和[队列内建函数](../../src/typecheck_builtins.h)继续使用 [IsFlat 和 HoldsIndexT](../../src/typecheck_types.h)。只在判定失败后查找原因。线程入口与启动路径检查同一声明时，按文件、行、列和已报告的消息去重。一次被丢弃的试探检查不会吞掉后续错误。
- 从已实例化的字段按声明顺序找第一条失败路径，跳过填充。枚举包含变体名，指定变体只看自己的载荷，数组用 `[]` 表示任一元素。遇到借用或相对引用即停止。句柄组合可定位到具体成员，单个句柄保留公开类型。数组索引沿用 §3.11 的独立检查时机。
- 复用现有错误和关联位置。JSON 的行号和 UTF-8 字节列从 1 开始，结束列不含末端。LSP 从 0 开始，按协商使用 UTF-16 代码单元或 UTF-8 字节。调用链仍跟在字段声明之后。读取编译器输出的工具应使用结构化位置，避免依赖整条旧文案或重复次数。

## 设计参照

[Rust 1.90.0 的类型约束错误](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_trait_selection/src/error_reporting/traits/fulfillment_errors.rs#L304)在主错误上补充约束来源。[Zig 0.15.2 的 Sema](https://github.com/ziglang/zig/blob/0.15.2/src/Sema.zig#L24169-L24189)在结构体和联合体需要编译期求值时指向引发要求的字段。Sunbit 的扁平性已经由类型实例记录，沿第一条失败路径附注即可，无需引入依赖或改变检查器。

[Rust 诊断设计说明](https://blog.rust-lang.org/2016/08/10/Shape-of-errors-to-come/)区分主位置与辅助位置。[Gray 等人的 Argus 研究（2025）](https://arxiv.org/abs/2504.18704)讨论用交互方式探索类型约束。此处只有一条路径需要解释，沿用现有 CLI 和 LSP 协议即可在没有专用编辑器插件时查看原因。若多个字段都不合规，修复第一处后重新检查会揭示下一处。

## 复验

```sh
build/bit check --diagnostics json test/errors_tc/thread_query_borrow.goose
build/bit run test/runtime/fixtures/logstore_query.goose -- error warn error err error
python3 -I test/thread_diagnostics.py --exe build/bit
```

第一条应返回 1，第二条输出 2。最后一条核对终端、JSON、独立 LSP 的范围和内容，检查修复后的编辑清除诊断，并在 JIT 和原生的 `-O0`、`-O2` 上比较输出、标准错误和退出码。

2026-12-15 在 macOS arm64 上，旧候选和源码版对 19 个反例的拒绝结果一致，诊断总数从 20 条降为 19 条。两版各跑 7 组查询、2 个优化级别和 2 个后端，均通过。多字节输入按字节计数，11 个三字节汉字与 33 个 ASCII 字符均触发长度错误。

# 两种错误传播写法 · SUNB-61

2026-12-13 · [Multica 验收条件](https://multica.ai/sunbit/issues/01a26e9d-7afd-7070-87a7-af154ac307cc)

Sunbit 0.1 继续使用现有语法。调用返回同一种状态时，用具名函数界定错误返回的位置。调用会移交资源、报告部分进度或要求处理取消时，保留结果枚举，先结算这次操作，再决定是否返回。两个示例均沿用原清单和锁。应用无需迁移，使用新版 `blobput` 时一并取用它的 `sqlite` 路径包。

## 按操作结算文件复制

基线版本在写入循环内匹配 `Written`、`WriteError`，出错后再匹配 `Known`、`Unknown`。[当前实现](../../examples/filecopy/main.goose)在同一个等待点取回值，交给同步函数处理。

```goose
let result = await io::write_at(writer, confirmed, part.bytes[done..part.len]);
let code = record_write(result, done, part.len);
if code != 0 { return code; }
```

`record_write` 只借用块内计数器，不接触句柄。成功就按实际字节数推进两个位置。出错时只增加已确认的部分，进度未知就记下本次请求长度，禁止重试。恢复到下一个暂停点前先结算已提交的写。Reader 和 Writer 仍由原来的 `match` 分支领取并登记关闭，退出时先关目标再关源。目标已存在时不覆盖。读写出错时保留首错，只有复制完成后目标关闭失败才以关闭错误退出。

## 把首错交还给 SQLite 事务

基线版本逐行写入时每次复用 `result` 后都检查 `if result.code != 0 { return result; }`，另行判断 `sqlite::step` 的结束码。现将文件大小和 NULL 分支放进 `bind_value`，用 `step_done` 把非查询语句的 `SQLITE_DONE` 转成成功状态。下例可放在已有语句回调内，写入一行并复用语句。

```goose
fn put_null(s: sqlite::Statement, key: const u8[:]) -> sqlite::Status {
    return sqlite::steps() {
        sqlite::require_ok(sqlite::bind_text(s, 1, key));
        sqlite::require_ok(sqlite::bind_null(s, 2));
        sqlite::require_ok(sqlite::step_done(s));
        sqlite::reset(s)
    };
}
```

[路径包实现](../../examples/blobput/sqlite/sqlite.goose)中，`steps` 直接转交回调的最终 `Status`，最后一步的失败也会传给调用者。`require_ok` 只检查已经计算一次的值，失败就执行 `return result from steps;`。后面的操作不执行，已登记的 `defer` 逆序运行。批量版本每次 reset 后还有循环，因此也用 `require_ok` 检查 reset。

复审 `7b996809` 时，在事务外包一层 `steps` 并从事务中调用 `require_ok`，发现跨层返回执行了 defer，却跳过了追加回滚错误的代码。现在 `with_statement`、`transaction` 和 `with_database` 各自在回调周围建立 `steps` 边界。即使外层也有 `steps`，首错也会先回到最近的回调边界，随后才能完成清理并合并错误。连接关闭返回 BUSY 的用例也会保留原始错误和关闭码。

嵌套调用时应把内层返回的 `Status` 作为尾表达式，或显式调用 `require_ok` 检查它。若忽略语句回调返回的错误并主动返回成功，事务就会尝试提交。其他目标的跨层返回仍可能跳过清理后的业务逻辑。不要从 defer 内发起跨层返回。

## 对照结果

同一 macOS arm64 主机、Clang 22.1.4、同一份 Sunbit 0.1 编译器和标准库。旧源码来自本地提交 `1dcdb0dc`，新源码见 [filecopy](../../examples/filecopy/main.goose) 和 [blobput](../../examples/blobput/main.goose)。下表按旧 → 新列出。

| 项目 | 文件复制 | SQLite 批量写入 |
| --- | --- | --- |
| 主函数内显式错误分支 | `copy` 5 → 5，打开、创建、读、写、关闭 | `insert_rows` 5 → 0，循环里保留 4 个显式传播调用 |
| 包含所提取函数的错误判断数 | 5 → 6，新增从写入结果转成状态码的一处分支 | 5 → 3，分别位于 `bind_value`、`step_done`、`require_ok` |
| 最大控制流嵌套 | 7 → 6，其中嵌套 `match` 5 → 3 | 3 → 1 |
| 运行诊断位置 | 路径错误 25、29 → 43、47 行，目标关闭 57 → 68 行，进度汇总 73 → 84 行 | 文件读取 16 → 10 行，命令行报告首错 41 → 40 行 |
| 每次运行的堆分配请求，成功 / 失败 | 11 / 6 → 11 / 6 | 3 / 3 → 3 / 3 |
| 数据栈和全局栈区域数，`-O0` / `-O2` | 9 / 10 → 9 / 10 | 8 / 8 → 8 / 8 |
| 源码协程帧，`-O0` | 24,823 → 24,814 字节 | 同步程序，无协程帧 |

分支按源代码位置计，限于表中函数及本次抽出的辅助函数。进度的两种明细、正常 EOF 和 NULL 选项不算新的错误。嵌套逐函数统计 `match`、循环和条件语句，函数体与分支花括号不另计层。写入处降低了嵌套，总判断数增加一处。SQLite 的四次检查仍会执行到首错为止。

[测量脚本](../../bench/error_propagation.py)在原生 `-O0/-O2` 下分别复制 4,352 字节后重试同一目标，或写入一条二进制和一条 NULL 后用重复键触发回滚。在独立生成的 C 中计数 malloc、calloc、realloc 和 aligned_alloc 调用。两个优化级别计数一致。统计范围包含内联运行时，排除外部 SQLite、libuv 和系统库内部的分配。栈区域数来自原锁工程的 `--stacks`。这些数字不代表常驻内存或内存复制次数。错误消息跨层返回时仍需复制到接收方的数据栈。

## 复验

从有基线提交的仓库根目录在 macOS 或 Linux 运行。对照源码解到临时目录，工作区和锁文件保持原样。

```sh
before=$(mktemp -d)
git archive 1dcdb0dc examples/filecopy examples/blobput | tar -x -C "$before"
python3 bench/error_propagation.py build/bit --examples "$before/examples"
python3 bench/error_propagation.py build/bit
python3 test/filecopy_cli.py --exe build/bit
python3 test/sqlite_batch_cli.py --exe build/bit
build/bit check --offline test/errors_tc/async_io_writer.goose
```

最后一条应失败，第 25 行重复消费，第 62 行重复关闭已经登记的 Writer。SQLite 验收还构造一个没有外层 `steps` 的调用，诊断指出包内返回语句及调用者 `main.goose` 第 3 行。两组 CLI 在 JIT 和原生的 `-O0/-O2` 运行。文件故障由原生测试驱动注入，等写请求已提交再取消，检查两字节短写、四字节未知和已知零进度，跟踪句柄顺序 `+r +w -w -r`。[SQLite 探针](../../test/runtime/fixtures/sqlite_bind_lifetime.goose)用事件 1、2、4、5 验证每个操作只执行一次、跳过操作 3 及清理逆序。再在 BEGIN 后调低该连接的 SQL 长度上限，令 ROLLBACK 失败，核对首错和追加的回滚消息，恢复上限后完成回滚。

2026-12-13 在 macOS arm64、Windows x64（MSVC 19.44）和该机 WSL Ubuntu 22（GCC 11.4）跑过两组 CLI 与 SQLite 探针。单独验证了只导入 `sqlite` 的调用方可以打开数据库。原先两个应用都导入了 `os`，掩盖了包本身没有导入 `starts_with` 所在的 `std` 模块的问题。

## 设计依据

- [Goose 052dc6ff §7.9](https://github.com/aardappel/goose/blob/052dc6ff8d749decc0346ee1bb73dc2772385115/docs/goose_spec.md) 和 [Sunbit 的 exception 模块](../../stdlib/exception.goose)已提供具名返回与处理边界。`guard` 可提前退出，但仍要逐一检查状态。`exception` 用空数组或单元素数组承载结果。SQLite 已有携带消息的 `Status`，直接返回即可。
- 对照 [Rust 1.90 的 Result](https://github.com/rust-lang/rust/blob/1.90.0/library/core/src/result.rs)、[Kas 2024 年的错误传播研究](https://essay.utwente.nl/essays/100758) 和 [Rob Pike 对错误值的讨论](https://go.dev/blog/errors-are-values)。本例先用调用表达式标出传播点，保留需要分别处理的进度分支。若只在函数内部忽略后续调用，传给它的实参仍会被求值。
- [rusqlite 0.40.2 的事务实现](https://github.com/rusqlite/rusqlite/blob/v0.40.2/src/transaction.rs)区分显式结束与作用域退出。[SQLite 的错误消息有效期](https://sqlite.org/c3ref/errcode.html)和[自动提交状态](https://sqlite.org/c3ref/get_autocommit.html)决定了保存首错和判断是否需要回滚的时机。测试使用[连接级限制](https://sqlite.org/c3ref/limit.html)，运行时沿用系统 SQLite。

# SQLite 的连接、语句和列数据 · SUNB-62

2026-12-13 · [验收条件](https://multica.ai/sunbit/issues/01a26e9d-87b2-71b8-b28e-a5981bdca0b7) · [示例路径包](../../examples/blobput/sqlite/sqlite.goose)

## 给应用开发者

连接只在 `with_database` 回调内使用，语句只在 `with_statement` 回调内使用。跨出回调时带走所需的字节或错误状态。正常使用这两个接口无需写 `linear`，也无需自己关闭句柄。

```goose
import sqlite;

fn main() {
    var bytes: u8[>..] = [];
    var missing = true;
    let result = sqlite::with_database("scratch.db", true) {
        sqlite::with_statement(it, "SELECT x'610062'") {
            let rc = sqlite::step(it);
            if rc == sqlite::row { sqlite::column_blob(it, 0, bytes, missing, 3) }
            else { sqlite::checked(it.db, rc) }
        }
    };
    assert(result.code == 0 && !missing && bytes == "a\0b");
    print(bytes.len);
}
```

将程序放入依赖该包的工程，运行后输出 `3`。此时语句和连接都已释放。[blobget](../../examples/blobget/main.goose)在关闭后才做 Base64 编码。[另一个调用方](../../test/runtime/fixtures/sqlite_bind_lifetime.goose)在同一语句中重置、重新绑定并读取 NULL，仍能在关闭连接后检查第一行的副本。

## 从旧接口迁移

基线 `35a990ae` 的 `Database`、`Statement` 存放普通 `u64`。把语句推入全局数组的程序可以通过检查。对基线只运行了 `bit check`，没有使用已释放的地址。

| 原来的操作 | 现在的写法 |
| --- | --- |
| 在回调内调用 bind、step、reset、column_blob | 保持现有调用，原清单和锁文件无需更新 |
| 把收到的 `it` 存进全局数组，稍后使用 | 在回调内完成查询，把 `column_blob` 复制的字节保存在调用方 |
| 将 `db.handle`、`s.handle` 交给额外的 C 接口 | 普通应用优先用包装函数。确需原始 ABI 时分别取 `db.owner.handle`、`s.owner.handle`，只在原回调有效期内使用 |
| 复用上一次结果的列地址 | 每次 step 返回 `sqlite::row` 后重新复制。调用 reset 再绑定时不得沿用旧地址 |

包内结构布局及字段已变更。升级时同步替换路径包并重新编译所有使用它的程序。两个命令行工具的参数、输出和事务约定保持不变。

## 三层约束

**编译期。** `with_database` 和 `with_statement` 各自在取得非零句柄后，用局部 `trusted fn` 创建一个线性所有者，随即用 defer 登记消费。连接和语句使用不同的所有者类型。回调只得到含 `const ConnectionOwner&` 或 `const StatementOwner&` 的值。复制该值时仍保留借用来源，不能存入更长寿的容器。借用值不能传给要求线性所有者的释放函数。同一所有者消费两次也会被拒绝。规则沿用 [Goose 052dc6ff §5.5、§9.2](https://github.com/aardappel/goose/blob/052dc6ff8d749decc0346ee1bb73dc2772385115/docs/goose_spec.md) 及 [Sunbit 的线性检查](../../src/typecheck_linear.h)。本次未添加关键字或 SQLite 专用编译器规则。

**运行期。** 语句可以有多个别名，任何别名都可能推进或重置游标。每次读取先按 [sqlite3_data_count](https://www.sqlite.org/c3ref/data_count.html) 确认当前行和列号。没有当前行或列号越界返回 25，保留输出参数。符合要求的 BLOB 按长度复制，超过上限返回 18。空 BLOB 与 SQL NULL 分开处理。空指针可能表示零长度或内存不足，先检查错误码，再查询长度。包没有对外返回借用的列指针。别名在下一次 step 成功后读取的是当前行。

**原生调用方。** C 库决定句柄和列指针的真实有效期。显式取出整数、自己构造所有者或调用原始 extern 都超出包装接口的保证。不能提前释放包装层管理的对象，也不能在其他线程同时改变正在读取的语句。额外创建的原始语句由创建者释放。连接因外部未释放语句返回 BUSY 时，包装层保留该错误并调用 `sqlite3_close_v2` 请求延迟回收。此分支与正常关闭的计数分开验证。

## 清理和复验

先 finalize，随后结束事务，最后关闭连接。打开失败但返回非空句柄时仍需关闭。prepare 失败或输入只有空白时没有语句需要释放。回调首错和回滚、关闭结果的合并见[错误传播方案](sunbit-error-propagation.md)。

```sh
python3 test/sqlite_batch_cli.py --exe build/bit
python3 test/safety_boundaries.py --exe build/bit
```

[SQLite 的 finalize](https://sqlite.org/c3ref/finalize.html) 可能再次报告最后一次 step 的错误。回调成功时以 finalize 的错误为准。回调也失败时保留原始错误，只有错误码和文本完全相同时才去重，其他情况在消息末尾追加 finalize 的错误码和文本。真实数据库用 `SELECT abs(-9223372036854775808)` 触发[整数溢出](https://sqlite.org/lang_corefunc.html#abs)，核对单独失败、重复报告、同码不同文本及不同错误码四种组合。

第一条命令从复制的原锁工程运行。使用 [CLI 与独立 LSP 客户端](../../test/sqlite_scopes.py)核对六个错误的位置及原因，并验证改回合法源码时诊断消失。覆盖带出连接、带出语句、重复关闭连接、重复释放语句、把借用当所有者释放、混用两类所有者。所有拒绝用例仅作静态检查。

[ABI 替身](../../test/runtime/fixtures/sqlite_scopes.c)只接受整数编号 41 和 42。列缓冲区是静态存储，重绑和 finalize 会改写内容。检查专用符号后才运行[探针](../../test/runtime/fixtures/sqlite_scopes.goose)。开连接记 O，准备语句记 P，检查当前行记 D，读取列类型记 V，重绑记 B，释放语句记 F，关闭连接记 C，开始事务和回滚分别记 T 和 R。

| 路径 | 期望顺序 |
| --- | --- |
| 读取两行、重绑、拒绝过期行和越界列 | `OPDDDVBDDVDFC` |
| 从语句回调直接跨层返回 | `OPFC` |
| 打开失败且没有句柄 | `O` |
| 打开失败但返回待关闭句柄 | `OC` |
| prepare 失败、空白 SQL，分别执行 | 各 `OPC` |
| 事务内返回错误 | `OTPFRC` |

动态库映射只写入测试工程副本中的 `main.build` 和 `sqlite.build`。直接导出独立 C 时须单独确认链接的库，不能假定它带有工程的动态库映射。真实数据库用系统 SQLite 另行验收。

## 设计取舍

[rusqlite 0.40.2 的 Statement](https://github.com/rusqlite/rusqlite/blob/v0.40.2/src/statement.rs) 与 [Row](https://github.com/rusqlite/rusqlite/blob/v0.40.2/src/row.rs)分别约束连接和行数据的借用。[Go 1.25 database/sql](https://github.com/golang/go/blob/go1.25.0/src/database/sql/sql.go)区分需要及时使用的 RawBytes 和可保留的副本。这里继续使用系统 SQLite 和既有 FFI，按 [SQLite 列值契约](https://sqlite.org/c3ref/column_blob.html)复制列，依据 [finalize](https://sqlite.org/c3ref/finalize.html) 和 [close](https://sqlite.org/c3ref/close.html) 的返回值报告错误。

[Rust 团队的 NLL 回顾](https://blog.rust-lang.org/2022/08/05/nll-by-default/)讨论引用活跃范围。[PLDI 2025 的 Tree Borrows](https://plf.inf.ethz.ch/research/pldi25-tree-borrows.html)研究别名和访问的动态语义。这里将存储期限与游标状态分开验证。仅靠线性消费次数无法证明某行仍有效。将来若要暴露零复制视图，需要同时处理通过其他别名进行的重置与重新绑定。

<a id="sunb-66"></a>
## 独立 Git 包与系统库交付 · SUNB-66

2026-12-14 · [验收条件](https://multica.ai/sunbit/issues/01a26e9e-9608-771b-8db4-ac69f6da1224) · [可复制的命令](../packages.md#try-the-sqlite-git-package) · [独立库说明](../../examples/blobput/sqlite/README.md)

保留 `examples/blobput/sqlite` 这一份实现，在同目录添加库清单、锁、两个测试和说明。原有两个应用的路径和锁保持原样。[本地建库脚本](../../scripts/setup_sqlite_projects.py)只把指定的库文件纳入新仓库。使用库的工程各自保存 Git URL、完整提交和自己的空 BLOB 测试，升级时不能让新依赖重写消费方的预期。

### 接口与事务

[SQLite 内存数据库](https://www.sqlite.org/inmemorydb.html)的专用名称由 `with_memory` 在库内传入。每次调用建立新连接。文件入口继续拒绝空路径和内嵌零字节，对特殊前缀加 `./`。两个入口共用打开、错误传播和关闭逻辑。连接或语句不能从回调带出。

[rusqlite 0.37.0](https://github.com/rusqlite/rusqlite/blob/v0.37.0/src/transaction.rs)将事务退出动作放在事务对象上，缺省回滚。这里保持原有回调 API 和 [BEGIN IMMEDIATE](https://www.sqlite.org/lang_transaction.html)，由 `defer` 清理未结束的事务。给只读连接增加写锁会影响并发，读端继续直接查询。依据 [SQLite 绑定约定](https://www.sqlite.org/c3ref/bind_blob.html)，零长 BLOB 通过 zeroblob 传递，SQL NULL 单独绑定。测试在写入含单引号的键和内嵌零字节的数据后制造主键冲突，验证失败事务没有留下第一行。

### 装载与交付

[go-sqlite3 v1.14.32 的系统库模式](https://github.com/mattn/go-sqlite3/blob/v1.14.32/sqlite3_libsqlite3.go)用 cgo 链接选项选库。Sunbit 复用 [sqlite.build](../../examples/blobput/sqlite/sqlite.build) 的平台映射，无须把 SQLite 源码或编译好的库提交到包中。下表是本次主机探测值，版本号来自 [sqlite3_libversion_number](https://www.sqlite.org/c3ref/libversion.html)。其他主机的补丁版本和实际路径可以不同。

四种进程均从对应库解析到包声明的全部 20 个 SQLite 函数。macOS arm64 另用应用的 dyld 日志核对实际加载路径。

| 目标 | 请求的库 | 实际装载位置 | 版本与验证范围 |
| --- | --- | --- | --- |
| macOS arm64 | `/usr/lib/libsqlite3.dylib` | `/usr/lib/libsqlite3.dylib` | 3.54.0，dladdr 与完整工程回归 |
| macOS x64 | `/usr/lib/libsqlite3.dylib` | `/usr/lib/libsqlite3.dylib` | 3.54.0，Rosetta 下 x86_64 进程的 dladdr |
| Windows x64 | `winsqlite3.dll` | `C:\WINDOWS\SYSTEM32\winsqlite3.dll` | 3.53.4，GetModuleFileNameW |
| Linux x64 | `libsqlite3.so.0` | `/usr/lib/x86_64-linux-gnu/libsqlite3.so.0.8.6` | 3.37.2，Ubuntu 22.04 WSL 的 /proc/self/maps |

构建机需有 Git、原锁、可访问该提交的仓库和本机 C 编译器。先用 `bit fetch --locked` 取得完整检出，再用同一缓存执行 `bit build --locked --offline -o app`。带 `.build` 的包超出当前 vendor 导出范围。把生成的应用交给同一平台的运行机，在运行机确认上表对应的系统库可用，再实际读写。仅运行 `--help` 无法证明 SQLite 已加载。动态库探测不代表对应平台的候选归档已经验收。

### 升级与回退

[Cargo 的版本要求](https://doc.rust-lang.org/cargo/reference/specifying-dependencies.html)用于筛选候选，[Go 的模块兼容性讨论](https://go.dev/blog/module-compatibility)强调调用方依赖的行为。这里用一个独立的本地测试索引演练。版本号均为夹具，不代表正式发布。

1. 完整提交和精确的 `1.4.0` 保持锁定。显式改成 `^1.4.0` 后，正常锁定仍保留原版。
2. `1.4.1` 增加可选状态查询。预览不改锁，检查、构建、JIT 和原生测试通过后用 `bit upgrade sqlite --apply ID` 采纳，再用 `bit doc` 核对新接口。
3. `1.6.0` 把空 BLOB 写成 NULL。签名没变，检查和构建仍成功。两个后端的消费方测试都失败，不生成采纳 ID，保留 `1.4.1` 的锁。
4. 在清单未变的前提下从 Git 恢复之前的 `bit.lock`，逐字节比对后离线复测 `1.4.0`。若清单也有变化，需一并恢复。

```sh
python3 test/sqlite_batch_cli.py --exe build/bit
python3 test/sqlite_package.py --exe build/bit
```

### 建库中断后重试

2026-12-14 复审时复现了两个问题。第一次 `bit init` 失败会留下仓库，重试被已有目录挡住。提前解析输出路径还会把悬空链接的目标当成新目录。[Git 2.51.0 的 clone 清理](https://github.com/git/git/blob/v2.51.0/builtin/clone.c#L390)区分已经交付与未完成的检出，[CPython 3.14 的临时目录清理](https://github.com/python/cpython/blob/v3.14.0/Lib/tempfile.py#L916)单独处理只读文件。这里的两个锁包含最终位置的文件 URL，不能先在随机目录生成再改名。脚本先排他创建输出目录，随后解析路径。建库抛出异常时清理本次创建的目录，在 Windows 上对只读 Git 文件重试删除。已有目录和末级链接在清理范围之外。强制结束进程或断电不保证执行清理。

`test/sqlite_package.py` 在 Git 写入对象后模拟编译器缺失，在同一位置重试，再核对两份锁和 Git 工作区。POSIX 另测悬空链接的目标保持不存在。

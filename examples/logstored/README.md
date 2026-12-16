# logstored 本机只读日志查询

2026-12-16 · [SUNB-94](https://multica.ai/sunbit/issues/01a278bc-770b-77f7-972e-adc42c3370f3) · Sunbit 0.1 源码示例

[logstore CLI](../logstore/README.md) 负责导入。[logstored](main.goose) 只监听 IPv4 回环地址，用[同一个查询库](../logstore/store/logstore.goose)读已有数据库。适合在自己的电脑上验证日志和开发工具。服务没有 TLS、用户认证和访问隔离，同一台机器的其他进程也能查计数。请勿转发端口或用于敏感数据。

## 在仓库外运行

使用含 `io::wait_thread` 的同版 `bit`、标准库和原生 I/O 后端。需要 64 位目标、构建原生程序的 C 工具链和系统 SQLite 3，见 [SQLite 包的平台依赖](../blobput/sqlite/README.md)。只运行已构建程序时需要对应系统库。在源码根目录或含此示例的解包目录将 `bit` 加入 PATH。下面的 POSIX 命令在临时目录中保留相对路径和所有原锁。

```sh
work=$(mktemp -d)
mkdir -p "$work/blobput"
cp -R examples/logstore examples/logstored examples/logq examples/http1server examples/http1 examples/url "$work/"
cp -R examples/blobput/sqlite "$work/blobput/"
cd "$work"
bit test --project logstore/store/bit.project --locked --offline
bit test --project logstored/bit.project --locked --offline
bit doc --project logstored/bit.project --locked --offline --package logstore count
bit build --project logstore/bit.project --locked --offline -O2 -o import-cli
bit build --project logstored/bit.project --locked --offline -O2 -o server
printf '%s\n' '{"level":"error"}' '{"level":"info"}' '{"level":"error"}' > input.jsonl
./import-cli import logs.db input.jsonl
./import-cli count logs.db --level error
bit run --project logq/bit.project --locked --offline -- --level error --count input.jsonl
./server logs.db 2
```

应导入 3 行，两次计数均为 2。最后一条命令打印 `READY` 和动态端口，然后等待两个连接。在另一终端把下面的端口换成实际数值。

```sh
port=12345
curl --noproxy '*' "http://127.0.0.1:$port/health"
curl --noproxy '*' "http://127.0.0.1:$port/count?level=error"
```

响应依次为 `ok` 和 `2`，各带一个换行。服务端打印 `STOP 2 2 1 1 0` 后退出。再次运行服务无需重新导入。也可用 `bit run --project logstored/bit.project --locked --offline -- logs.db 2`。Windows 的输出文件名加 `.exe`，使用 `curl.exe` 和系统 `winsqlite3.dll`。

## 请求和停机

`logstored DATABASE [--trace] [positive-request-count]` 启动时只读预编译带级别筛选的计数语句，缺表或缺少 level 列时在 `READY` 前退出，不扫描全部记录。这一步只检查语句能否准备，不保证数据库的完整性或后续可用性。数据库路径固定，网络请求只能选择日志级别。参数错误退出 2，无法查库、启动或完成服务时退出 1。有限模式按接受的连接数计数，包括无效或中途断开的连接，无需控制台。达到上限后先关闭监听端口，再等已接受的连接完成。

| 请求 | 结果 |
| --- | --- |
| `GET /health` | `ok`。只反映执行器能处理请求，数据库繁忙或失效时也可返回 |
| `GET /count` | 所有记录数，含缺少 level 的记录 |
| `GET /count?level=error` | level 为字符串且逐字节等于 error 的记录数 |
| `GET /count?level=` | 只匹配空字符串。先拆分再按 UTF-8 解码一次，`+` 保持原样，`%26` 表示值中的 & |
| 其他输入 | 重复、未知、缺少等号或无效的查询参数返回 400，未知路径返回 404。其他方法返回 405 |

沿用 [http1server 的预算与接收规则](../http1server/README.md)，每个连接只处理一条无正文 HTTP/1.1 GET，响应后关闭。Host 必须为 `127.0.0.1` 或 `localhost` 加实际端口。未完成的连接从接受起最多等待 4 秒，届时取消网络操作，可能收不到响应。对端断开不代表阻塞调用能被中断。

[连接处理](main.goose)沿用 [countd](../countd/README.md) 的四个在途名额，满载后其他连接留在系统监听队列。每条请求最多开启一次工作线程。[查询调度](queries.goose)最多同时使用两个线程，没有额外查询队列，满载立即返回 503。每个线程复制请求参数，在本线程打开、使用和关闭只读连接。遇到 SQLITE_BUSY 时再用独立连接重试一次，SQLite 忙等待设为 4000 毫秒。数据库操作出错返回 500，持续繁忙时返回 503。查询等待超过 1500 毫秒时尝试发送 504，连接总期限仍有效。

超时只取消观察，工作线程返回前仍占用查询及处理名额。每个回复都带请求编号和位置。先收到其他请求的结果时把它保存在对应位置，直到执行器确认该线程已退出，才可交付或丢弃并复用位置。SQLite 的忙等待限制只约束锁冲突，无法限制慢盘、长扫描或系统调用的总耗时。

省略请求数时用 Ctrl+C、POSIX SIGTERM 或 Windows 控制台 Ctrl+Break 停机。执行器取消监听和在途连接，再等待尚未完成的工作线程，清空结果。若底层调用一直阻塞，进程也会等下去。`STOP` 后五项依次是已接受连接数、结束的处理任务数、启动线程数、回收线程数、丢弃的查询结果数。加 `--trace` 时标准错误打印接收、真实锁冲突、停机等待和丢弃事件，只记录编号及状态，不输出查询值。

## 复验

在源码根目录执行 `python3 test/logstored_service.py --exe build/bit`。也可加 `--examples /path/to/package/examples` 并用同包的 `bit`。脚本在空缓存下重建三个工程锁，核对共享库路径和接口，按 JIT、原生与 `-O0`、`-O2` 运行。样本含中文、空字符串、百分号、零字节和缺失字段，导入坏行后复核原数据。用真实排他锁把查询阻塞到 504，再让另一条查询等待并释放锁，分别核对迟到与当前结果。在途停机时先验证连接已关闭，再释放写锁并等待服务退出。设计依据见[应用验证记录](../../docs/design/sunbit-0.1-workloads.md#logstored-的只读查询)。

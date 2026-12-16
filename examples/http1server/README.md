# 面向本机服务的 HTTP/1.1 请求解析与响应编码

2026-12-16 · [SUNB-93](https://multica.ai/sunbit/issues/01a278bc-6f9e-712b-9aa7-09f6c4a7856d) · [源码](http1server.goose)

`http1server` 是独立的纯 Sunbit 源码包。原有 `Parser` 入口每条连接只接受一次无正文 GET。要接收带正文的请求，使用下文的 `Request`。应用负责回环监听、读写、总期限、Host 许可范围、路由和关闭。解析和编码不需要 TLS 后端、SQLite 或网络连接。

## 从独立工程使用

把 `http1server`、[http1](../http1/README.md)、[url](../url/README.md) 与应用目录并列放置。使用同一份源码中的三个包，`http1server` 需要本次提取的 `http1::parse_field`。只解析响应的旧工程可以保留原来的清单和锁。

在应用目录写入 `bit.project`。

```text
format = 1;
name = "probe";
entry = "main.goose";
paths = [["http1server", "../http1server"], ["http1", "../http1"], ["url", "../url"]];
```

将下例保存为 `main.goose`。这里用固定时间和模拟计数验证消息边界。服务发送时传入 `datetime::now()`。

```goose
import datetime;
import http1server;
import os;

fn main() {
    var p = http1server::Parser {};
    let first = "GET /count?level=error HTTP/1.1\r\nHo";
    let second = "st: localhost\r\n\r\nNEXT";
    assert(http1server::feed(p, first) == first.len);
    let used = http1server::feed(p, second);
    assert(p.state == http1server::State.Done && second[used..] == "NEXT");
    assert(http1server::target(p) == "/count?level=error");
    assert(http1server::host(p) == "localhost");
    let wire, ok = http1server::response(200, "2\n", datetime::Timestamp {});
    assert(ok);
    write_stdout(wire);
}
```

```sh
bit lock --offline
bit run --locked --offline
bit doc --package http1server feed --locked --offline
```

输出的响应以 `HTTP/1.1 200 OK` 开头，`Content-Length` 为 2，正文为数字 2 和换行。应用直接导入 `http1server`，锁中由它引入另外两个包。

## 带正文的请求和 JSON 响应

[SUNB-98](https://multica.ai/sunbit/issues/SUNB-98) 增加 `Request`、`feed_request` 和 `finish_request`。使用同版源码重新构建即可，路径依赖和旧调用方式不变。以下规则在原有头部限制之上执行。

- 每条消息创建一个 `Request {}`。POST、PUT 使用唯一的 Content-Length（允许为零）或单个 Transfer-Encoding 为 chunked 的字段。其余语法有效的方法只接受空正文，保留方法名供路由判定 404 或 405。拒绝重复或溢出的长度、重复或空的 Content-Type。拒绝同时出现长度与传输编码。收到错误后关闭连接，不再把剩余字节解释为下一条消息。
- `body_limit` 可设为 0 至 4096。先判断长度再复制正文，按字节计数。每次 `feed_request(r, bytes)` 返回本片已消费长度。遇到正常 EOF 时调用 `finish_request(r)` 判断截断。网络错误单独报告。
- 只有 `r.state == State.Done` 时才分派请求。此时读取 `method(r)`、`target(r.head)`、`host(r.head)`、`content_type(r)` 和 `r.body`。头部单独完成时可能仍缺正文。所有字节由请求持有，返回的视图在重用请求前有效。
- `json_response(status, body, at, allow)` 接收已经编码的 JSON。204 必须为空且不附长度。405 必须指定不超过 48 字节的有效方法列表，其他状态省略 allow。原 `response` 的文本编码和状态范围不变。

[分片测试](tests/body_test.goose)覆盖每一处切分、复用输入内存、跨等待读取、连续两条请求、上限和截断。消息边界对照 [RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3)，采用 [axum 0.8.6](https://github.com/tokio-rs/axum/blob/axum-v0.8.6/axum-core/src/extract/default_body_limit.rs) 中按入口限制正文的思路。旧解析器无需携带正文缓冲区。

### 有界分块请求与连接复用

[SUNB-105](https://multica.ai/sunbit/issues/SUNB-105) · 对照 [RFC 9112 分块编码](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1)、[连接管理](https://www.rfc-editor.org/rfc/rfc9112.html#section-9)和 [hyper 1.7.0](https://github.com/hyperium/hyper/blob/v1.7.0/src/server/conn/http1.rs)。分块大小行复用响应包的 `http1::chunk_size`，请求和响应采用各自的存储和预算。更新时将两个源码包一起更新。

- 解码后正文仍受 `body_limit` 限制。`framing_limit` 默认及最大 8192 字节，单独计算长度行、扩展、分隔 CRLF、末块和尾字段。每行不含 CRLF 最多 1024 字节。扩展验证后丢弃。只接受 X- 开头的自定义尾字段，计入总字段数但不参与分派。这里不实现摘要校验或通用尾字段语义。
- 响应默认要求关闭。只有消息完整且客户端未要求关闭、下一次接收仍有预算时，才传入 `json_response(status, body, at, allow, true)`。应用按返回长度留存后缀。为下一请求新建解析器和期限。遇到分帧错误、截断、超限或不支持的传输编码时停止处理，丢弃后缀并关闭。

## 原有 GET 接收规则

每条连接构造一个 `Parser`。只在构造时设置 `limits`，保留其余字段的默认值。`feed` 返回本片已消费字节数，`p.text.len` 为累计消费量。解析器持有一份容量固定的请求头副本和位置，接收缓冲可以立即复用。解析器本身可跨 `await` 保存，缩小逻辑预算不会减少其 16 KiB 字节区。

| 条件 | 行为 |
| --- | --- |
| `State.More` | 等待下一片。正常 EOF 时调用 `finish`，未完成的请求得到 `Truncated`。传输失败和超时由应用处理。 |
| `State.Done` | 仅此时 `target(p)` 和 `host(p)` 返回有效的借用视图。需要带出作用域时复制字节。丢弃未消费的后缀，发送一次响应后关闭。 |
| 其他状态 | 不再消费输入。可用 `error_status(p.state)` 选择错误响应，随后关闭。拒绝方法时使用空正文，避免给 HEAD 发送正文。 |
| `Limits.header_bytes` | 默认及最大 16384 字节，含请求行、各行 CRLF 和终止空行。最后一字节恰好完成时成功。预算用尽仍需数据时立即返回 `HeaderLimit`，不消费超额字节。 |
| `Limits.fields` | 默认 64 个，包含 Host。达到上限仍可读终止空行，下一字段首字节不消费。 |
| `Limits.target_bytes` | 默认及最大 8192 字节，含问号和原始查询，在请求行结束时检查。非法预算返回 `BadLimits`。 |

- 严格使用 `GET SP origin-form SP HTTP/1.1` 和 CRLF。方法区分大小写。这个受限子集不处理绝对 URI、代理转发、协议升级、流水线或第二条请求。
- 使用 `url::check_target` 检查 ASCII 原始路径和查询。拒绝片段、空白、反斜线和非法百分号转义。保留双斜线和原始转义。应用先按 `?` 分开路径和查询，再用 `url::each_param` 和 `url::decode` 逐项解码一次，`+` 保持原样。参数重复和空值由路由决定。
- 字段名按 ASCII 忽略大小写。拒绝折行、非法控制字节和冒号前空白。必须有且仅有一个 Host，使用 URL 包的主机及端口规则。保存去掉两端空白的原文，包含 IPv6 方括号和显式端口。语法通过并不证明主机属于本机。
- 可以省略 Content-Length 或给出一次十进制零。拒绝非零长度、重复长度、溢出、Transfer-Encoding、Trailer、Expect 和 Upgrade。Connection 只接受 close 和 keep-alive 的列表，响应总会声明关闭。其他语法有效的字段不参与路由。

## 发送规则

`response(status, body, at)` 返回自有的 `u8[..4096]` 和成功标记，可交给 `net::write_all`。正文最长 3840 字节，须为 UTF-8 文本。编码器按字节计算 Content-Length，固定写入 Connection、Content-Type 和以 GMT 表示的 Date。405 还带有 `Allow: GET`。调用方不能向字段中插入自定义文本。

支持 200、400、404、405、408、413、414、417、431、500、503、504 和 505。其他状态、无效时间或无效正文得到空数组和 `false`。`error_status` 对 `More` 和 `Done` 返回 0，应用须自行决定成功请求的响应。

## 设计与验证

在 `b3ca73c8` 上，若请求头恰好用完预算却缺少最后一个 LF，解析器会继续等待读取，直到收到多余字节或 EOF。参照 [hyper 1.7.0 的缓冲区判断](https://github.com/hyperium/hyper/blob/v1.7.0/src/proto/h1/io.rs#L181-L201) 和 [Go 1.25.0 的请求头超限响应](https://github.com/golang/go/blob/go1.25.0/src/net/http/server.go#L1918-L1927)，现在按剩余容量切取输入，完成本片解析后只把仍需字节的状态转成 431。测试覆盖整片、每种切分、零预算、最后一字节才出现语法错误及 16 KiB 真实上限。

按 [RFC 9112 §3](https://www.rfc-editor.org/rfc/rfc9112.html#section-3)、[§6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3)、[RFC 9110 的 Date](https://www.rfc-editor.org/rfc/rfc9110.html#section-6.6.1) 和 [Allow](https://www.rfc-editor.org/rfc/rfc9110.html#section-10.2.1) 核对解析及输出。仅接收 origin-form 和无正文 GET 是本机服务的取舍，通用 HTTP 源服务器还需支持其他形式。

[httparse 1.10.1](https://github.com/seanmonstar/httparse/blob/v1.10.1/src/lib.rs) 和[作者说明](https://seanmonstar.com/blog/httparse-v1-0/)描述了在调用方缓冲上解析并返回部分结果的方式。这里每个字节只追加一次，在行结束时解析，避免重用接收缓冲后字段失效。[hyper 1.7.0](https://github.com/hyperium/hyper/blob/v1.7.0/src/proto/h1/role.rs) 单独约束字段数，[Go 1.25.0](https://github.com/golang/go/blob/go1.25.0/src/net/http/server.go) 在服务端检查 Host。这里复用现有字段和 URL 实现，原有响应包继续独立使用，无需额外路径依赖。

参考 [Nizipli 与 Lemire 的 URL 解析研究](https://lemire.me/en/publication/arxiv231110533/)区分定位组件和解码。[Gareau 与 Lemire 的流式解析研究](https://www.jaelgareau.com/en/publication/gareau_lemire-vldb26/)研究的是 JSON，这里只借鉴改变分片方式后对照输出的一致性检查。

从仓库或含此包的解包根目录运行以下命令。

```sh
bit test --jit -O0 --locked --offline --project examples/http1server/bit.project
bit test --native -O2 --locked --offline --project examples/http1server/bit.project
```

[请求测试](tests/request_test.goose)覆盖切分、复用、截断、上限与非法输入。[响应测试](tests/response_test.goose)逐字节交给原有 `http1` 回读。源码仓库还提供 `python3 test/http1server_cli.py --exe build/bit`，可加 `--examples` 指向解包后的 examples 目录。它在隔离目录用空缓存离线建锁，验证跨暂停点读取、借用逃逸诊断及 CPython 生成和消费的 HTTP 字节。

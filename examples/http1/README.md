# http1 单条 GET 响应

[Sunbit 0.1 独立源码包](../../docs/design/sunbit-standard-packages.md) · [SUNB-70](https://multica.ai/sunbit/issues/01a26e9e-c26d-7c9b-b41c-044a39b663fe)

接收 GET 请求并生成文本响应请使用 [http1server](../http1server/README.md)。两包共用 `http1::parse_field` 检查单行字段，分别处理请求与响应的消息边界。

本包只解析字节。应用负责传输、总期限和决定何时到达可信的流末尾。每个 `Parser` 处理一条 HTTP/1.1 GET 响应。每次 `feed` 返回本片已消费的字节数，`consumed` 累计全部输入片的消费量。返回 `Done` 或出错后不再消费。只有 `Done` 的字段和正文可以交给业务处理。

- 状态行使用 HTTP/1.1、三位 100–599 状态码、一个空格和可空原因短语。行尾仅接受 CRLF。字段名按 ASCII 忽略大小写。拒绝折行、名称后的空格、无效控制字符及重复的长度，即使值相同。长度只接受十进制数字，允许前后空格或制表符。
- 1xx、204 和 304 在头部结束时完成。1xx 和 204 拒绝长度或传输编码。304 允许用 Content-Length 和 Content-Encoding 描述缓存中的表示，不读取或解压正文。遇到 100 或 103 等临时响应，由调用方新建解析器继续处理剩余字节。拒绝实际切换协议的 101。普通响应中的 Upgrade 字段可以提示未来的协议选项，426 也按普通响应处理。未实现协议切换或隧道。205 要求内容为空，仍按长度、分块或连接关闭确定边界。
- 接受单个 `Content-Length` 或单个 `Transfer-Encoding: chunked`，两者同时出现报错。校验十六进制块长、扩展、数据后的 CRLF 和尾字段。扩展和尾字段只校验和计数，不并入响应头。没有显式长度时由调用方在正常 EOF 调用 `finish`。其他未完成状态收到 EOF 报截断。
- 3xx 只返回状态和字段，不跟随重定向。有正文时仅接受未编码的内容或 `identity`，不解压，不支持多重传输编码，未实现 HTTP/1.0、HEAD、CONNECT 或 HTTP/2。TLS 错误、超时及取消均不得当作 EOF。
- 头部预算包含状态行、各头字段、尾字段及结束空行，字段预算包含尾字段。正文预算只计去掉分块封装后的字节。分块大小行、扩展和数据后的 CRLF 另计分块开销。头部或分块开销耗尽时不消费超出预算的首字节。字段数耗尽时仍接受结束空行，遇到下一个字段则在字段开始前停止。预算按实际协议字节计，分配器容量和程序内存另计。

## 调用

[httpread](../httpread/README.md) 是一个独立的消费工程。复制两份工程时保留同级目录布局。在其他工程的 `bit.project` 中按实际相对位置添加 `paths = [["http1", "../http1"]];`，然后运行 `bit lock --offline`。这个路径锁随源码一起交付，尚无单独发布的 Git 版本。

```goose
import http1;

fn main() {
    var p = http1::Parser { limits: http1::Limits { body_bytes: 4096 } };
    let a = http1::feed(p, "HTTP/1.1 200 OK\r\nContent-Len");
    let b = http1::feed(p, "gth: 2\r\n\r\nokNEXT");
    assert(p.state == http1::State.Done && p.consumed == a + b);
    assert(p.status == 200 && p.body == "ok");
    let length, found = http1::header(p, "content-length");
    assert(found && length == "2");
}
```

每次读取后按 `feed` 的返回值推进输入位置。状态为 `State.More` 时继续输入。正常 EOF 时调用 `http1::finish(p)`，它会返回最终状态。只有完成后才能用 `http1::header(p, name)` 取第一个同名值，返回的布尔值区分缺失与空值。字段值会去除首尾水平空白。视图借用 `p.text`，有效期受 `p` 限制。函数返回前需要长期持有的值应复制到调用方自己的数组。

在构造时设置 `Limits`，解析过程中不要修改解析器字段。默认 `header_bytes` 为 32 KiB，`fields` 为 100，`body_bytes` 为 16 MiB，`framing_bytes` 为 1 MiB。长度和分块大小须能由非负 i64 表示。应用应根据可用内存下调上限。正文保存在内存中，增量输入适合重复使用读取缓冲。解析器使用 `root struct` 持有多个可增长数组，当前工具链不能将这个值跨 `await` 保存。可在同步代码中分片喂入，或在异步取数完成后解析。

## 离线验证

从仓库或解包根目录运行以下命令。

```sh
bit test --locked --offline --project examples/http1/bit.project
bit test --native -O2 --locked --offline --project examples/http1/bit.project
bit doc --locked --offline --project examples/httpread/bit.project --package http1 header
```

源码仓库另提供 `python3 test/http1_cli.py --exe build/bit`。独立对照使用 CPython 的 `http.client.HTTPResponse` 读取内存字节流，比较共同支持的 14 组响应在每个拆分点和逐字节输入时的状态码、正文、消费量与剩余数据。严格拒绝项以本包测试为准。测试还验证短生命周期输入缓冲被覆盖后仍可查字段，且不能把字段视图带出解析器的作用域。

在 Apple M1 上用 64 KiB 正文比较整条、4096 字节和逐字节输入。连续片段可用时建议整片传入，逐字节调用的函数开销明显。测量脚本和结果在源码仓库的 `bench/http1/`。

## 设计依据

[消息长度优先级](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3)、[分块格式](https://www.rfc-editor.org/rfc/rfc9112.html#section-7.1)及 [205 语义](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.3.6)决定边界。参照 [RFC 9110 §7.8](https://www.rfc-editor.org/rfc/rfc9110.html#section-7.8) 和 [Go 1.25 的协议切换判断](https://github.com/golang/go/blob/go1.25.0/src/net/http/response.go#L329)，区分升级提示与 101。对于重复长度或编码冲突，本包采用严格拒绝策略，不做容错合并。

[httparse 1.10.1](https://github.com/seanmonstar/httparse/blob/v1.10.1/src/lib.rs) 和[作者说明](https://seanmonstar.com/blog/httparse-v1-0/)展示了从连续输入借用字段并报告数据不足的做法。整块输入适用，但网络反复复用接收缓冲时需要另行保留已读字节。[Go 1.25](https://github.com/golang/go/blob/go1.25.0/src/net/http/transfer.go) 把正文边界与头解析分开。本包采用可暂停的解析状态，保存字段偏移与自有字节，避免每片从开头重扫。编译和运行无需上述实现或本机库。[Gareau 与 Lemire 的流式 JSON 测量](https://www.jaelgareau.com/en/publication/gareau_lemire-vldb26/)涉及另一种输入格式，这里只借鉴区分输入组织和吞吐的实验思路。

## 适用于协程的定长存储

[SUNB-106](https://multica.ai/sunbit/issues/SUNB-106) 增加 `Bounded`。原 `Parser` 的动态存储不能跨越 await。两种存储现在共用同一状态机。Bounded 可保留 8192 字节正文、64 个字段、8192 字节头部与尾字段、8192 字节块封装。构造时可缩小预算。两种类型都可以用 `feed_final(p, data, interim)` 跳过临时响应；interim 从零开始，超过 max_interim 时调用方必须拒绝。状态转换与字段清空由解析器负责。使用完整示例见 [httpclient](../httpclient/README.md)。

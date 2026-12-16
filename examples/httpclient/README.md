# HTTP/1.1 JSON 客户端

[Sunbit 0.1 · SUNB-106](https://multica.ai/sunbit/issues/SUNB-106) · 仅依赖 [http1](../http1/README.md) 和 [url](../url/README.md)。不需要 TLS 或 SQLite。需要证书校验时使用独立的 [httpsclient](../httpsclient/README.md)。

~~~goose
import httpclient;

fn main() {
    let req = httpclient::make(httpclient::Method.Get, "http://127.0.0.1:8123/health");
    let reply = httpclient::request(req);
    if reply.error == httpclient::Error.Ok { print(reply.status, " ", reply.body); }
}
~~~

`make(method, address, body, authorization)` 的后两个参数可省略。仅接受 HTTP/HTTPS 绝对 URL、ASCII 主机名或 IPv4，当前不接收片段或 IPv6 字面量。地址、原样发送的 JSON 正文和授权值分别最多 2048、4096、512 字节。GET 和 DELETE 无正文。POST 和 PUT 固定发送 JSON 类型和字节长度。调用方负责生成 JSON。授权值拒绝控制字符；纯 HTTP 不加密，只应在合适的测试环境使用合成数据。

`request` 在执行器外调用。默认期限 5 秒，范围 1 至 60000 毫秒。只有同时检查 `error` 和 HTTP 状态才能判定业务结果。回复正文最多 8192 字节，头部与尾字段合计最多 8192 字节和 64 个字段，块封装另外限制为 8192 字节。允许最多八条临时响应。读取直到定长结束、末块及尾字段完成、无正文状态或正常 EOF。拒绝截断和同一次读取的额外字节。

在协程中可用 `await httpclient::run_until(batch, deadline)` 顺序处理同源的 1 至 4 项请求，`batch.requests.push(req)` 添加一项。先完整接收一项，才发下一项。明确要求关闭或正常 EOF 后，后续尚未发送的请求会新建连接。传输错误、过期空闲连接或截断会结束整批，结果只含已完成的前缀。超时取消整个操作，不能据此推断远端没有执行写入。批处理没有隐式重试或重定向。

## 重放与重定向

`Policy` 默认将 retries 和 redirects 设置为零。开启后只处理 GET。最多重试两次，仅限连接失败或无响应即正常关闭。301、302、303、307、308 最多跟随五次。使用 URL 包解析相对位置，检测重复地址和循环，拒绝协议变化。跨主机或端口后移除授权值，返回原站也不会恢复。重试和跳转共用原始期限和重试次数。POST、PUT 和 DELETE 都只发一次，写入后中断时通过 `unknown` 提醒调用者先查询实际状态。

依据 [RFC 9110 幂等语义](https://www.rfc-editor.org/rfc/rfc9110.html#section-9.2.2)、[重定向](https://www.rfc-editor.org/rfc/rfc9110.html#section-15.4)、[reqwest 0.12.24 的重定向处理](https://github.com/seanmonstar/reqwest/blob/v0.12.24/src/redirect.rs)和 [Go 1.25.0 客户端](https://github.com/golang/go/blob/go1.25.0/src/net/http/client.go)。这里限定同一协议，按完整来源判断是否保留授权。独立测试端记录路径、字段、正文、连接与请求次数。只需运行 `python3 test/httpclient_cli.py --exe build/bit`。

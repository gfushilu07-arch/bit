# 本机用户资料服务的协议

[Sunbit 0.1 · SUNB-97](https://multica.ai/sunbit/issues/SUNB-97) · 仅限回环地址和合成数据。接口只管理资料，不处理登录、口令或授权。独立源码包仅导入标准库，供服务和客户端共用。原有 logstored 仍只处理无正文 GET。

## 请求与响应

| 请求 | 输入 | 成功响应 |
| --- | --- | --- |
| GET /health | 无正文 | 200 和 {"ok":true} |
| GET /ready | 无正文 | 有空余排队位置时为 200，已有排队时为 503 |
| POST /users | {"id":7,"name":"李明"} | 201 和 {"id":7,"name":"李明","version":1} |
| GET /users/7 | 无正文 | 200 和当前资料 |
| PUT /users/7 | {"name":"李华","version":1} | 200 和 {"id":7,"name":"李华","version":2} |
| DELETE /users/7 | 无正文 | 204，无正文和长度字段 |

调用方给出正整数编号。路径使用规范十进制，无前导零。编号和版本上限为 2147483647。显示名解码后为 1 至 128 个 UTF-8 字节，拒绝 ASCII 控制字符和 DEL。写入要求 application/json，字段不能重复或多余。响应使用 UTF-8 紧凑 JSON，资料字段依次是 id、name、version。每次更新按版本比较并递增，版本已达上限时拒绝更新。删除后再次查询或删除返回 404。

错误正文只有 error 字段。400 区分 invalid_request、invalid_id、invalid_name、invalid_version。404 为 not_found。405 为 method_not_allowed，附 Allow。重复新建为 409 duplicate_id，旧版本更新为 409 version_conflict。超正文限制为 413 too_large，类型错误为 415 media_type。503 busy 表示未接单或确认没有提交。500 internal 不返回数据库细节。执行中超时且无法确定提交结果时用 504 outcome_unknown 或断开连接，调用方应先查询原编号，不能假设写入已回滚。

每条 HTTP/1.1 连接默认顺序处理最多 16 条请求，每条响应带服务端编号 X-Request-Id。请求头上限 16384 字节、64 个字段、目标 8192 字节，解码后正文上限 4096 字节。请求默认总期限 4000 毫秒，包含收包、排队和处理，使用单调时钟。请求只接受本站 Host。长连接逐条执行这些限制，详见[运行配置](../userd/README.md)。

## 验证

在包内运行 bit test --locked --offline。仓库根目录执行下列命令。第一条在临时工程验证协议值及旧入口拒绝 POST 的行为，第二条复验原只读服务。实际数据库和网络交换由服务集成测试复用同一组用例验证。

~~~sh
python3 test/user_contract.py --exe build/bit
python3 test/logstored_service.py --exe build/bit
~~~

方法和状态按 [RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html#section-9) 和 [RFC 9112 §6.3](https://www.rfc-editor.org/rfc/rfc9112.html#section-6.3) 定义。参考 [axum 0.8.6 的正文限制](https://github.com/tokio-rs/axum/blob/axum-v0.8.6/axum-core/src/extract/default_body_limit.rs) 与 [hyper 1.7.0 的连接选项](https://github.com/hyperium/hyper/blob/v1.7.0/src/server/conn/http1.rs)，将实际字节预算交给传输层，将解码后字段大小留给业务层。通过固定容量值传递资料，工作线程不持有解析器的借用。

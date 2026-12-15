# URL 源码包

这个纯 Sunbit 包处理 HTTP(S) 地址、相对引用和已编码的请求目标。解析只读输入字节，不查询 DNS，也不建立连接。只依赖配套标准库的 `std` 和 `net::parse_ip`。独立工程可参照 [urlresolve 清单](../urlresolve/bit.project) 声明 `url` 的位置。从仓库或解包根目录执行以下命令。

```sh
bit test --locked --offline --project examples/url/bit.project
bit run --locked --offline --project examples/urlresolve/bit.project -- 'https://example.org/a/b' '../docs?q=a%26b#top'
```

第二条命令输出 `https://example.org/docs?q=a%26b#top`。

## 解析与合成

```goose
import url;

fn main() {
    let base, err = url::parse("https://example.org:00443/a/b");
    assert(err.kind == url::Kind.Ok && base.port == 443);
    let text, resolved = url::resolve(base, "../x%2Fy?k=a%26b&k#");
    assert(resolved.kind == url::Kind.Ok);
    let view, parsed = url::parse(text);
    assert(parsed.kind == url::Kind.Ok && view.has_fragment);
    assert(view.path == "/x%2Fy" && url::render(view) == text);
    url::each_param(view.query) { key, value, equals =>
        let bytes, status = url::decode(value);
        assert(status.kind == url::Kind.Ok);
        if equals { print(key, "=", bytes); }
        else { print(key); }
    };
}
```

- `parse` 返回借用输入的 `View` 和 `Error`。请先检查 `err.kind == url::Kind.Ok`。成功时 `at` 是 −1，失败时是从零开始的字节位置，缺失内容可指到末尾。无法识别的协议指向开头，非法 IPv6 地址指向方括号内的起始位置。
- `scheme`、`host`、`port_text` 保留大小写和拼写。`host` 去掉 IPv6 方括号，`ipv6` 标记该形式。省略端口时 `port_text` 为空，`port` 取 80 或 443。显式端口限十进制 1 至 65535。
- `path`、`query`、`fragment` 保留原始转义。后两项不含起始分隔符，`has_query`、`has_fragment` 区分缺省和空值。`render` 按原样拼回成功解析的视图，`resolve` 接受解析好的基址和引用，错误位置相对于引用。返回的文本自有存储。
- `each_param` 对非空查询按原顺序以 `&` 分字段、以第一个 `=` 分键值，保留重复、空字段和等号存在性。`decode` 只解码一层百分号转义，失败时返回空数组和出错的百分号位置。`+` 保持原样。任意字节可用 `encode_component` 编码为单个组件，仅字母、数字和 `-._~` 保持原样。先切分再解码，解码结果未必是 UTF-8。
- `check_name` 检查 ASCII 主机标签，最长 63 字节、全名最长 253 字节，数字标签也按原文保留。标签末尾有连字符时报在该连字符上，主机名末尾有点时报在该点上。例如 `parse("https://a-.test")` 报第 9 字节（从零计）。
- `check_target` 检查以斜线开始、可附查询的 HTTP 请求目标。调用方设长度上限。[getjson](../getjson/README.md) 保持 8192 字节限制和独立的主机、端口参数。

## 范围

仅支持 ASCII 输入。路径等组件中的其他字节须预先百分号编码。拒绝用户信息、转义主机、末尾根点、IPv6 区域标识、空端口、反斜线、空白和非法转义。主机只作词法检查，不做 IDNA、地址规范化或可达性判断。采用 [RFC 3986 §5](https://www.rfc-editor.org/rfc/rfc3986.html#section-5) 的相对解析规则。只有字面量 `.` 和 `..` 参与路径合并，保留重复斜线和转义的点。双斜线起始的相对引用会替换主机，双斜线起始的 HTTP 请求目标属于路径。

[设计取舍与离线 Git 验证](../../docs/design/sunbit-url.md)

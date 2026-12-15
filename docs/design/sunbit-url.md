# HTTP(S) 地址与相对引用

2026-12-15 · [SUNB-87](https://multica.ai/sunbit/issues/01a272ee-5e20-7135-8304-bfaa19596355) · [URL 包接口](../../examples/url/README.md) · [源码](../../examples/url/url.goose)

## 两个应用需要什么

[getjson](../../examples/getjson/README.md) 接收分开传入的主机、端口和已编码请求目标。它需要检查 [HTTP origin-form](https://www.rfc-editor.org/rfc/rfc9112.html#section-3.2.1)，保留路径与查询字节，禁止片段。文件大小、8192 字节目标上限、CA 和截止时间仍由应用决定。原命令和退出码不变。新清单增加到 `../url` 的路径依赖，移动工程时要带上同版清单、锁及相邻源码。回退到旧应用时恢复原清单和锁。

[urlresolve](../../examples/urlresolve/README.md) 在离线环境中合成绝对地址，也可按解码后的键名筛选原始查询字段。它不加载 TLS 库。两个应用验证了显式依赖的可用性。URL 是协议层能力，可以独立演进。本轮保留独立源码包，通过 `examples/` 提供配套样例，未加入标准库或预选包。编译器和运行时接口保持不变。

## 依据与取舍

| 查阅对象 | 用于 Sunbit 的决定 |
| --- | --- |
| [Boost.URL 1.89.0 的 url_view](https://github.com/boostorg/url/blob/boost-1.89.0/include/boost/url/url_view.hpp) | 用切片借用输入，解析成功后可逐项访问。需要带出输入作用域时，调用 `render` 或 `resolve` 取得独立存储。用编译失败样例核对借用约束。 |
| [Go 1.25.0 net/url](https://github.com/golang/go/blob/go1.25.0/src/net/url/url.go) | 转义的斜线和路径分隔符可能解码成相同字节。保存原始组件，按需解码一次。查询先按 `&` 及首个 `=` 拆分，保留重复键和空值。未采用表单编码的加号规则。 |
| [rust-url 2.5.7](https://github.com/servo/rust-url/blob/v2.5.7/url/src/parser.rs) 和 [WHATWG URL](https://url.spec.whatwg.org/#double-dot-url-path-segment) | 浏览器对特殊协议、编码点段、主机和默认端口有自己的归一化规则。这里以 [RFC 3986 §5.2](https://www.rfc-editor.org/rfc/rfc3986.html#section-5.2) 为相对解析依据，限定 HTTP(S) 和 ASCII 输入。 |
| [Nizipli 与 Lemire 的 URL 解析论文](https://arxiv.org/abs/2311.10533)及[作者的实测说明](https://lemire.me/blog/2024/07/10/benchmarking-arm-processors-graviton-4-graviton-3-and-apple-m2/) | 分开考虑解析和生成新文本的成本。一次分离组件，按需分配结果。解析复用标准库 `std` 和 `net::parse_ip` 的数值地址处理，没有外部解析器、IDNA 库或新增原生依赖。没有测得需要引入 SIMD 的负载。 |

原始主机保留大小写，数字标签保留原文。IPv6 要求方括号，拒绝区域编号。转换不查询 DNS，不打开套接字，不跟随重定向。协议、端口、查询和片段的完整范围见[接口说明](../../examples/url/README.md)。Git 来源比较仍按[工程包身份](sunbit-project-packages.md)中的原文和完整修订处理，不将 HTTP 解析结果用于缓存键或仓库身份。

在 macOS arm64 上对比 `319cd3bb` 的 getjson 和这次接入 URL 包的版本。两者使用同一份本地打包的编译器与标准库。在各自的工程目录执行 `bit check --locked --offline`，每版先预热一次，再交替执行各 11 次，含启动时间的中位数分别为 74.21 和 75.68 毫秒。`bit build -O2 --locked --offline` 生成的原生文件都约为 345 KiB，未计独立 TLS 动态库。新包源码、清单、锁、说明与测试共 18,277 字节，未压缩。小幅时差可能来自系统负载，不能据此推断稳定的性能差异。

## 解析差异

用基址 `http://a/b/c/d;p?q#old` 对照本机 Node.js 24.18.0 的 `new URL(reference, base).href`。Node.js 仅用于本次人工对照，未引入构建依赖。

| 引用 | Sunbit 结果 | WHATWG 实现结果 |
| --- | --- | --- |
| `%2E%2e/%2f` | `http://a/b/c/%2E%2e/%2f` | `http://a/b/%2f` |
| `//OTHER:80` | `http://OTHER:80` | `http://other/` |
| `\x` | 第 0 字节路径错误 | `http://a/x` |
| `http:g` | 第 5 字节缺少主机前缀 | `http://a/b/c/g` |
| 空引用 | `http://a/b/c/d;p?q` | `http://a/b/c/d;p?q` |

空引用保留原路径和查询，片段只取自引用。[CPython 3.14 的 urljoin](https://github.com/python/cpython/blob/v3.14.0/Lib/urllib/parse.py) 遇到空引用会直接返回原基址。对照测试只用双方语义一致的输入，空引用、空分隔符、重复斜线和错误位置由 [Sunbit 解析用例](../../examples/url/tests/resolve_test.goose)单独断言。

## 验收与回退

[独立验收](../../test/url_cli.py)先执行包和工具的路径锁测试。用 Python 生成 4,674 组相对解析对照和全部 256 种字节的单组件编码，再检查局部缓冲区的借用视图不能被返回。然后将包移入临时本地 Git 仓库，两个修订只改变测试模块返回的版本号。两个工程各用独立缓存，在各自清单固定相同的完整提交。每次离线验证都移走源仓库、禁用 Git 传输，核对实际导入版本、原生重建输出和锁文件字节。升级到第二版后，恢复第一版清单和原锁重建。临时修订只用于验证，没有发布公共包。

在源码根目录准备 [getjson 后端](../../examples/getjson/README.md)，让 `TLS_LIBRARY` 指向生成的共享库文件，再运行以下命令。检查解包件时将编译器替换为包内路径，追加 `--examples "$package/examples"`。

```sh
python3 test/url_cli.py --exe build/bit --backend "$TLS_LIBRARY"
python3 test/getjson_cli.py --exe build/bit --backend "$TLS_LIBRARY"
```

macOS arm64 本地验证覆盖 JIT、原生及 `-O0`、`-O2`。四种组合的 HTTPS 回环各通过 27 组用例和 3 组超时关闭后重试。服务端逐字节核对 `/a%2Fb?x=1&x=a%26b+c` 的实际请求。四平台结果以 CI 和候选验收各自的实际运行记录为准。

### 2026-12-15 复审

按 [RFC 3986 §5.2.3–4](https://www.rfc-editor.org/rfc/rfc3986#section-5.2.3) 的顺序处理目录合并和点段。对照 [Go 1.25 的 resolvePath](https://github.com/golang/go/blob/go1.25.0/src/net/url/url.go) 和 [rust-url 2.5.7 的 shorten_path](https://github.com/servo/rust-url/blob/v2.5.7/url/src/parser.rs)，将基址目录和引用逐段写入同一结果缓冲区，省去临时合并路径。`..` 可退回基址目录，最多退到主机和端口之后。`%2E` 和空段仍按原字节保留。

用原生 `-O2` 对比 `a8f1f1da`，基址和引用各取三段，每段从空串、`x`、`.`、`..`、`%2E` 选取，排除以 `//` 开头的引用。15,000 组输出逐字节一致。主机名错误位置改为指向实际违规的尾连字符或末尾点，依赖旧偏移的断言需更新。两个消费工程的清单和锁保持原样。

[离线验收](../../test/url_cli.py) 逐文件核对 `bit test --json` 的状态和退出码。移走解包件的 `tests/errors_test.goose` 后，即使其余用例全部通过，验收也必须报告缺少该文件。

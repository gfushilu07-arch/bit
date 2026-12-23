# 原生应用轻量交付

[SUNB-153](https://multica.ai/sunbit/issues/01a2a208-e48b-755d-a57f-971e075099b1) 验证同一目标平台上的 ZIP 交付。接收者用系统库和包内程序运行，无需安装 bit、编译器、SDK 或包管理器。当前使用仓库脚本，格式 1 用于内部试验。发行前还需分别复核各依赖的许可和平台签名要求。

## 打包已有程序

在仓库根目录使用 Python 3.10+。下例假定已经构建 Linux x64 的 dbtables。只交付程序时可省略资源和配置参数。

```sh
python -B scripts/package_app.py pack --target linux-x64 --exe out/dbtables \
  --system libsqlite3.so.0 --system libc.so.6 \
  --resource sample.sql --config app.example.json --output dbtables.zip
python -B scripts/package_app.py unpack dbtables.zip --sha256 "$EXPECTED_SHA256" --out app
app/dbtables --sqlite-version
```

将第一条命令输出的 JSON 中的 `sha256` 通过可信渠道交给接收者，设置为 `EXPECTED_SHA256`。摘要可检测错误传输，无法证明发布者身份。只运行可信构建。解包脚本只需 Python 标准库与仓库内的 `test/release_target.py`。也可在核对摘要后使用系统 ZIP 工具并确保程序可执行。输出父目录须已存在，打包所在文件系统须支持硬链接，归档文件和解包目标须为新路径。

| 输入 | 包内位置和约束 |
| --- | --- |
| `--exe` | 顶层唯一的原生程序，文件头与目标匹配 |
| `--library` | `lib/`，目标架构的 .dll、.so 或 .dylib。程序须自行从相对安装位置加载 |
| `--resource` | `resources/`，显式选择 txt、sql、csv、json、png、jpg、webp 公共样本 |
| `--config` | `config/`，只接收 *.example.json，顶层为对象，例如 `{"tables":200}`。规范化 JSON 后计算大小和摘要 |
| `--system` | 主机提供的直接依赖名，仅列入清单 |

除程序外，上述参数可重复。脚本不遍历目录。保留输入文件的基本名，拒绝符号链接、重名、路径穿越和 Windows 保留名。最多 128 个文件，总计 256 MiB。固定 ZIP 顺序、时间和权限，顶层 `manifest.json` 列出目标、程序、系统库，以及每个载荷的路径、类型、字节与 SHA-256。解包前先核对外部摘要、成员集合、文件头和完整清单，再在临时目录写入并改名。脚本检查常见本地构建路径、私钥标记和敏感配置字段，无法识别全部私密值，输入必须逐项审阅。不要选入生产配置、密钥、数据库或缓存。

## 两台机器复演

每个目标单独运行。构建机使用受测完整 SDK、主机 C 工具链及 CMake 3.22+。Windows 使用 VS x64 开发环境，Linux 还需 readelf，macOS 需 otool。两端从相同源码版本读取脚本。

| `TARGET` | `TLS` | 主机 SQLite |
| --- | --- | --- |
| linux-x64 | libsunbit_tls.so | libsqlite3.so.0 |
| macos-x64 | libsunbit_tls.dylib | libsqlite3.dylib |
| macos-arm64 | libsunbit_tls.dylib | libsqlite3.dylib |
| windows-x64 | sunbit_tls.dll | winsqlite3.dll |

构建机将 `BIT` 指向候选 bit 可执行文件，`TARGET` 和 `TLS` 按表设置。以下使用 POSIX shell 变量语法。

```sh
python -B test/package_app_tls.py --out backend
python -B test/package_app.py build --exe "$BIT" --target "$TARGET" \
  --backend "backend/lib/$TLS" --out transfer
```

TLS 构建器复用[现有客户端后端](../examples/tlsecho/tls/backend/CMakeLists.txt)固定的 Mbed TLS 4.1.2 下载与 SHA-256 校验，也接受 `--archive /path/to/mbedtls-4.1.2.tar.bz2`。通过官方用户配置关闭含绝对源码路径的调试日志，保留证书验证，Windows 使用静态 CRT。打包时检查直接导入的库，另外显式列出动态加载的 SQLite 和 TLS。私有配置诱饵、坏摘要、篡改成员及错误架构都必须被拒绝或排除。

构建脚本先对示例执行 `bit check --locked --offline` 并检查锁图。当前路径依赖在本机诊断中可留下绝对路径，因此只对这两个已知工程，将白名单中的模块原样放入同一临时目录，并将唯一构建声明命名为 main.build。两档分别执行 `bit build --offline main.goose` 和追加 `--profile small` 的命令。锁图变化需要复审文件列表。通用打包器不会改写应用或自动解析依赖。

只把 `transfer/` 下的四个 ZIP 和 `build.json` 交给同目标的全新验证机。验证脚本需要 Python、sqlite3 模块和 cryptography。后者仅供回环 HTTPS 测试临时生成证书。无需将工具链、后端构建目录、CA 或私钥转交验证机。

```sh
python -B test/package_app.py verify --target "$TARGET" --input transfer --out report.json
```

脚本解压到含空格的新路径，从另一目录运行，清空子进程 PATH 和库路径覆盖。读取包内 SQL 和配置创建 200 张表，验证 dbtables 输出与数据库字节未变。用包内 JSON 为本地 HTTPS 服务生成响应，验证 getjson 输出整数 `9007199254740993`。删除 TLS 动态库时必须退出 1 并打印库名和 `cannot load tls`，从已验证归档恢复后重新请求成功。样本由测试驱动读取，应用接口保持原样。

`build.json` 记录工具链版本和摘要、锁文件摘要、清单、归档大小、归档摘要和单次构建耗时。`report.json` 记录首次 `--help` 进程耗时、五次完整进程的纳秒样本与每秒调用次数。每次请求包含进程启动，HTTPS 还包含握手，排除建库、证书和服务准备时间。安装字节包括清单，排除系统库和运行时生成的数据。节省量按默认减 small 计算。短时样本只供复演和发现异常，不推断稳定的性能排序。

构建和接收报告各自记录 `perf_counter_ns` 使用的计时器和分辨率。启动测量包括创建进程、读取 `--help` 到退出，吞吐取五次独立调用的总次数除以耗时之和。Windows Python 3.12 的旧版 `monotonic_ns` 可能将快速调用记作零，不能用这种记录比较吞吐。复验拒绝非正的时间。

## 设计依据与限制

- [Cargo 0.90.0 的 include 与 exclude](https://github.com/rust-lang/cargo/blob/0.90.0/src/doc/src/reference/manifest.md) 和 [cargo-dist v0.28.0 的归档配置](https://github.com/axodotdev/cargo-dist/blob/v0.28.0/book/src/reference/config.md) 分别处理源码选择和产物分发。这里选择后者的显式附件思路，避免自动携带工作区内容。
- [CMake 3.31 运行库发现](https://cmake.org/cmake/help/v3.31/command/file.html#runtime-dependencies) 可分析平台链接依赖。这里的运行时加载还需审阅应用声明，并通过实际缺库测试验证。直接导入清单不覆盖系统内部的传递依赖。
- [Python 3.12 zipfile](https://docs.python.org/3.12/library/zipfile.html) 支持固定条目元数据和逐项读取，便于先核对再写入。相同输入下复核当前环境内重复打包，编译时间戳与 zlib 版本会影响跨机器字节一致性。

现有默认和 small 足以分开测量编译与随包依赖成本。暂不添加 `bit build --release` 或 `bit package`。只有白名单、运行库定位和项目图对更多实际应用仍可复用时，才适合固定命令与配置契约。

# bit lang 与 Rust 的同机工程对照

[SUNB-151](https://multica.ai/sunbit/issues/01a2a208-cc8b-70da-b692-6ef69e735899) · [比较范围](../../docs/design/bit-rust-roadmap.md) · [既有编辑基线](../edit_build/README.md)

这项基准回答三个问题。用两个工具链交付相同的日志过滤和 TCP 计数任务，编译及编辑后首次得到正确结果各需多久？部署时要带多少文件？同一批输入的运行代价如何？结论只适用于给定的编译器、依赖、机器和负载，不计算语言总分。

[四平台托管实测](hosted-49df6ca/README.md)使用相同预热步骤和 Rust 1.95.0，每平台 186 条记录。另有[四平台首轮测量和原始记录](49df6ca/README.md)固定了同一版编译器。区分原生、WSL 与 Rosetta 环境。

[SUNB-179 的 countd 专项复测](countd-179/README.md)在同机轮换旧版、新版和 Rust。每轮清空构建缓存，分开验证 SDK 预编运行时、热缓存和完整程序命中。保留两档请求量的延迟、服务端 CPU、可执行文件大小和编译阶段数据。

## 复跑

使用完整源码检出、Python 3.10 或更高版本、rustup 的本机 stable 工具链、解包后的 `bit` 和系统 C 工具链。支持的目标组合为 macOS arm64、macOS x64、Linux x64 和 Windows x64。Windows 使用 MSVC，计时前进入 x64 Developer Command Prompt。Linux 需要 `cc`、`readelf`、`nm`、`ldd` 和 GNU time（`/usr/bin/time`），macOS 需要 Xcode 命令行工具。只运行可信的本地程序。对照脚本已在 rustc 和 Cargo 1.94.1、1.95.0、1.99.0 上运行，运行记录会保存实际版本。

从仓库根目录运行。第一条命令只在首次取依赖时需要网络。对照本身使用 `--locked --offline`，缺少依赖直接失败。将路径换成本机已解包的候选，Windows 使用 `python` 和 `bit.exe`。

```sh
cargo fetch --locked --manifest-path bench/rust_compare/Cargo.toml
python3 -B bench/rust_compare/test_compare.py
python3 -B bench/rust_compare/measure.py --bit /path/to/sdk/bit --output build/paired.json --rounds 3
python3 -B bench/rust_compare/report.py build/paired.json
```

`--output` 必须是新文件。要记录 20 轮热编辑，将 `--rounds` 改为 `20` 并另取文件名。`report.py` 接受多个文件，逐个校验和展示。一个文件对应一台机器上的两种语言，不将不同机器或不同运行合并。记录含运行时版本、编译器摘要、源码及锁文件摘要、主机、安装大小、缓存、每次耗时和执行结果。重放时检查同一工具的多轮首诊行号是否一致。Cargo 报告命中整个程序时，命中数量必须包括它，文件摘要也必须和上次构建相同。输入或命令失败时保留终端日志，修正原因后从头重跑，不用失败样本填零。

## 先验收行为

- [logq](../../examples/logq/README.md) 从工程原锁构建。Rust 版用 [Serde 的逐项访问接口](https://serde.rs/deserialize-map.html) 和 `serde_json` 1.0.157 解析完整对象，按第一个 `level` 字段比较并保留原始行。直接读入普通映射会丢失重复键顺序。每端执行 22 个例子，比较过滤、计数、帮助、选项错误、空输入、CRLF、跨 64 KiB 的 UTF-8、损坏和截断输入、错误行号以及退出码。坏行前的已输出记录保留，计数遇错不输出。解析器错误措辞允许不同。
- [countd](../../examples/countd/README.md) 用现有 [协议回归](../../test/countd_service.py) 验证空流、分段读取、65,536 字节边界、超限后读至 EOF、三秒超时和恢复，要求 `STOP 7 3`。用[并发回归](../../test/countd_concurrency.py) 同时占满四个槽，释放最后一个后才允许接受第五个，要求 `STOP 5 0`。双方都绑定本机 IPv4 回环地址。Rust 使用标准库的有界工作线程，bit 使用任务执行器，两者均从接受连接时开始计时。

**适用边界。** Rust 版只支持有限批次。信号驱动的持续服务、停机与 48 小时可靠性由 [SUNB-41](https://multica.ai/sunbit/issues/01a25f16-c038-7b45-b225-b353926351cd) 独立验证。Rust 进程默认忽略 SIGPIPE，提前关闭输出管道时它会报告写入错误，bit 在父进程保留默认信号时可被 SIGPIPE 终止。该场景、极深 JSON 嵌套和所有数字边界均不纳入吞吐对照。两个程序采用各自库的解析和存储策略，数据反映完整应用成本。

## 计时和缓存

| 场景 | bit | Rust |
| --- | --- | --- |
| 原生默认 | `bit build`，默认内联和宿主优化 | `cargo build --release` |
| 开发 | `bit build --profile dev-fast`，保留运行时优化 | `cargo build`，默认开发增量和调试信息 |
| 体积 | `bit build --profile small` | `cargo build --profile small`，继承 release，`opt-level="s"`，剥离符号 |
| 首次诊断和检查 | `bit check` | `cargo check` |
| 修改到首个正确结果 | `bit run` 的 TinyCC JIT | `cargo run --quiet`，独立的原生开发缓存 |
| 修复到测试完成 | `bit test --json` 的 JIT | `cargo test --quiet` |

固定预设以比较开发者实际调用，优化等级、调试符号和运行时策略有差异。标准库随 bit 交付，Rust 日志工程额外编译已锁定的 Serde 依赖，TCP 工程无第三方依赖。Windows 对 Rust 使用 `-C target-feature=+crt-static`。独立缓存永远从空目录开始，保留文件系统页缓存和预先取得的包源码，禁用外部编译缓存包装器。

1. 每种应用、语言和预设分别冷构建一次，后续按轮次交错顺序做无改动重建。bit 从 `-v` 输出区分运行时对象复用和应用重新链接，Cargo 从 `compiler-artifact.fresh` 区分整程序命中和其他产物命中。三个预设均在搬迁后用启动样本的相同输入预热一次，验证输出并丢弃该次计时。每轮记录从启动至首个完整结果或 `READY` 的时间，不能推断全新机器上的首次启动。[49df6ca 历史样本](49df6ca/README.md)采用了不同的预热方式。
2. `logq` 编辑采用[原夹具](../edit_build/workloads.py)的两行日志和可观察修改。先让入口中的函数调用不存在，核对错误标识、源码行与失败码，修复后两端都要实跑一项重复键测试。再逐次改变计数起点或本地查询模块的匹配权重，分别验证输出 `10002 + i` 和 `2 × (30000 + i)`。这里的依赖指本地模块，锁定的第三方版本始终不变。切换编辑类型前恢复并预热。CLI 视角的首诊为 stderr 中含目标名的完整错误行，不含编辑器消抖。
3. `logq` 吞吐测量按文件读 100,000 条固定日志，筛选并计数 100 个告警。`countd` 每轮串行进行 64 次 4 KiB 回环请求，逐次验证大端长度与 EOF，报告从建连到收到完整回复和关闭的延迟及其总耗时换算的吞吐。单客户端数据包含驱动和回环开销，四连接并发只做正确性验收。
4. 用[现有应用检查器](../app_size/inspect_binary.py)核对本机目标和系统依赖，要求无额外动态库。实测交付字节包含必需的可执行文件，Rust 的调试伴随文件和构建缓存不随应用发放。另记 bit 解包目录与 rustup sysroot 的常规文件大小，均排除符号链接。两者预装的示例、目标与文档不同，不能据此推算最小工具链大小。源码构建缺少独立 SDK 时工具链占用留空。
5. 用高精度单调时钟 `perf_counter_ns` 计时，从创建进程之前到观察完整行或回收进程。POSIX 使用 `wait4`，macOS 峰值单位为字节，Linux 按 KiB 换算。Windows 使用 `GetProcessTimes` 和峰值工作集。CPU 和内存的跨语言对照只使用原生应用，构建器及子进程不得按这些值相加。Linux 的 `wait4` 峰值可能包含 exec 前从 Python 继承的高水位。对原生吞吐样本另用 GNU time 复跑相同命令、输入和断言，取子进程的 `%M` 换算为 `peak_bytes`。保留初次的 `wait4_peak_bytes` 供排查。计时、CPU 和 TCP 延迟只用无包装器的初次运行。只在同机、同样本组比较。P95 使用最近秩，少于 20 对的记录仅作短程观察。冷编译一次不估计稳定差异。

Windows 上，Git Bash 会把 Git 的同名 `link.exe` 放到 MSVC 前面。在开发者终端确认 `where.exe link.exe` 首项属于 Visual Studio。Windows 的 [CPython 3.12.10 实现](https://github.com/python/cpython/blob/v3.12.10/Python/pytime.c#L977-L1198) 对 `monotonic_ns` 使用 GetTickCount64，对 `perf_counter_ns` 使用 QueryPerformanceCounter。前者可能把快速启动和回环请求记为零。测量器改用后者，仍拒绝缺失首条结果或零时长的样本。历史记录的驱动版本见各组数据说明。

## 依据与取舍

[Cargo 0.90.0 预设](https://github.com/rust-lang/cargo/blob/0.90.0/src/doc/src/reference/profiles.md)和 [rustc-perf 收集器](https://github.com/rust-lang/rustc-perf/blob/main/collector/README.md) 将工作负载和编译配置分开。[Rust 团队 2025 编译性能调研](https://blog.rust-lang.org/2025/09/10/rust-compiler-performance-survey-2025-results/)为选择日常编辑任务提供依据。[hyperfine 1.19.0](https://github.com/sharkdp/hyperfine/blob/v1.19.0/README.md) 提供预热与重复测量，本文另需验证首个正确输出、缓存命中和 TCP 行为，因此沿用仓库的 Python 驱动方式。[Henning 等，FSE 2025](https://arxiv.org/abs/2504.11826) 讨论了云上性能波动。这里保留每轮样本和交错顺序，不把一次托管作业的差值当作长期保证。

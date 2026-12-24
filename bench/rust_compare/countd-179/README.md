# countd 为何慢，优化后还差多少

2026-12-24 · [SUNB-179](https://multica.ai/sunbit/issues/01a2a7a8-f120-7147-9ae9-2e67230732b0) · [实现](https://github.com/gfushilu07-arch/bit/commit/62b970072e1cd63226eef4557119ce75d8d38452) · [兼容性修正](https://github.com/gfushilu07-arch/bit/commit/775947c9e3deb5e8fd2607576a604e81a7f7d780) · [Ubuntu 复测](https://github.com/gfushilu07-arch/bit/actions/runs/51573738002)

**空缓存原生构建缩短约 70%。** 旧版每次从空缓存构建都先编译一份运行时。新版在匹配的机器上直接使用随工具链携带的对象。构建应用本身仍要编译生成的 C 并链接。这部分现在占主要时间。

**短连接吞吐提高 6% 到 7%。** 在同一台 Ubuntu 构建机上，标准负载每秒多处理 288 次请求，服务端每请求 CPU 时间降低约 11%。加长负载下，吞吐仍比 Rust 低 21.6%。此次未更改任一方的应用源码、编译优化级别、协议或连接上限。

## 原始数字和复测口径

[原始 Linux 数据](../hosted-49df6ca/linux-x64.md)中，bit 和 Rust 的冷构建分别为 1840 和 256 ms，各测一次。吞吐分别为 5969 和 8684 请求/秒，各取三轮中位数。云主机之间的绝对速度差异明显。以下百分比一律用本次同一作业内的旧版、新版计算。不能将本次 4240 与旧作业的 5969 直接相减。

本次使用 Ubuntu 22.04 x64、AMD EPYC 7763、4 个逻辑 CPU、GCC 11.4.0 和 Rust 1.95.0。旧版为校验过的 `snapshot-49df6ca`，新版为 `775947c9` 的 Release 构建。bit 使用默认原生 `-O2`，Rust 使用 `cargo build --release`。每个负载做 24 轮，每轮三种程序各冷构建一次，六种顺序各出现四次。每次冷构建都从空的 bit 或 Cargo 目标缓存开始，保留工具链、已下载的依赖源码和操作系统页缓存。每次冷构建后再测一次无改动重建，运行搬迁后的冷构建产物。

| 每轮连接数 | 版本 | 冷构建 ms | 无改动 ms | 请求/秒 | P95 ms | CPU μs/请求 | 交付 B |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 64 | 旧版 bit | 2286.8 | 634.5 | 3952 | 0.377 | 160.3 | 406192 |
| 64 | 新版 bit | 681.9 | 635.1 | 4240 | 0.329 | 143.2 | 406232 |
| 64 | Rust | 312.9 | 56.4 | 5148 | 0.267 | 115.5 | 522424 |
| 512 | 旧版 bit | 2272.1 | 630.1 | 4471 | 0.304 | 132.7 | 406192 |
| 512 | 新版 bit | 675.2 | 632.4 | 4744 | 0.285 | 113.4 | 406232 |
| 512 | Rust | 309.6 | 55.5 | 6052 | 0.197 | 83.3 | 522424 |

[64 次原始记录](linux-64.json)中，新版 18/24 轮吞吐更高，中位数提高 7.3%，P95 降低 12.6%。[512 次原始记录](linux-512.json)中，新版 22/24 轮更高，中位数提高 6.1%，P95 降低 6.1%。[首轮实现的独立复测](https://github.com/gfushilu07-arch/bit/actions/runs/51571917198)在另一台构建机上分别提高 4.2% 和 3.3%。收益会随调度和主机负载波动。Linux 应用增加 40 字节，仍比同组 Rust 产物小 22.2%，无新增外部动态库。工具链额外携带的运行时对象单独核算。

每个请求新建一个回环 TCP 连接，客户端串行发送 4096 字节并半关闭写端，逐次检查四字节大端计数、EOF、最终 STOP 统计和退出状态。单连接延迟包含客户端和回环开销。吞吐取各轮请求数除以请求耗时之和的中位数，P95 取全部单请求延迟的最近秩。CPU 取服务端进程整轮用户态加内核态时间的中位数除以请求数，含启停。启动、吞吐和并发能力是不同指标。四连接同时在途仅做正确性检验。

## 冷构建的时间去了哪里

[Rust 版本](../countd/src/main.rs)只依赖已经安装的标准库。[bit 应用](../../../examples/countd/main.goose)由编译器生成 C，原先首建需要系统编译器分别处理运行时和应用。旧版无改动构建已能复用运行时，应用仍从 C 重建。Cargo 无改动时可复用整个程序，所以这次无改动重建的差距基本不变。

[阶段重放脚本](../countd_phases.py)在同一新版编译器上取实际 C 命令，另用构建预览取相同配置下的运行时编译命令。逐次验证本机编译和预编对象的 SHA-256 一致，原程序和拆分链接的程序都须正确应答。以下为预热后 12 轮中位数。拆开编译和链接会多启动进程，预处理也未计驱动哈希和发布开销。各列用于辨认主要成本，不能相加代替整次构建。

| 主机 | 编译运行时 ms | 预处理探测 ms | 编译应用 C ms | 链接 ms | 预编对象 B |
| --- | ---: | ---: | ---: | ---: | ---: |
| [WSL2 Ubuntu x64](wsl-phases.json) | 996.8 | 22.0 | 317.7 | 16.1 | 158344 |
| [macOS arm64](mac-phases.json) | 706.3 | 49.8 | 212.5 | 42.2 | 117920 |

[生成器](../../../cmake/bundle_runtime.py)和[驱动](../../../src/bundled_runtime.cpp)共用运行时源码。首次使用默认 `-O2` 运行时时核对 `/usr/bin/cc`、预处理内容（含宏和系统头）及对象摘要。在原有的文件锁内原子发布，保持普通缓存的目录和并发行为。缓存按驱动、目标、运行时、参数及 SDK 和头文件搜索环境区分。相对搜索路径计入工作目录。在同一路径下直接替换头文件而不改变环境或编译器版本，已有热缓存仍可能需要清理。

自定义编译器路径、编译器包装器、`--debug`、Linux `--profile small`、非匹配的环境或缺失预编对象都走本地编译。macOS 的 small 仍用 `-O2` 运行时。Windows 和交叉构建没有嵌入这份对象。可用 `-DSUNBIT_BUNDLE_RUNTIME=OFF` 构建不携带对象的工具链。旧 SDK 不会自动获得此优化。使用新版时，可在全新的缓存下运行 `bit build --cc /usr/bin/cc -v`，首次出现 `using bundled runtime` 表示命中。普通热缓存无需再次输出该行。

## TCP 的额外工作

两边都实行四连接上限、三秒时限、65536 字节边界和超限时继续读到 EOF 的约定。Rust 的有限批次实现用四个阻塞工作线程。bit 在单个执行器中使用异步任务、计时、取消和 libuv，还支持常驻服务。计时只使用双方都有的有限批次模式。

- [执行器](../../../src/runtime/runtime_tasks.h)原来在存在未完成 I/O 时，每轮就绪任务都轮询宿主。新版让最多四次就绪调度共用一次轮询。每轮仍检查截止时间。容量耗尽、虚拟时钟或没有就绪任务时及时处理事件。
- [TCP 驱动](../../../src/async_tcp_uv.h)在支持 `MSG_DONTWAIT` 的 Unix 上、没有挂起读操作时先尝试非阻塞读取。有数据或已到 EOF 时保留取消检查点，省去一次异步注册。暂时无数据仍交给 libuv。连接重置与 EOF 分开处理，半关闭后仍可回复。虚拟时钟保留原先的截止时间顺序。Windows 保留 IOCP 读取路径。
- WSL2 上单独用 `strace -c` 跟踪一组 64 次请求，`epoll_pwait` 从 636 次降至 256 次，`epoll_ctl` 从 192 次降至 65 次。跟踪会扰动调度，表中耗时均来自未插桩轮次。
- 在同一台 WSL2 主机用链接器 `--wrap` 累计 `gs_task_save_bytes` 与 `gs_task_take_bytes` 的长度参数，每请求共 126141 字节。其中 12510 字节的状态保存和恢复各 5 次。单独实验将该状态改成原地恢复后，30 轮各 512 次请求的吞吐中位数从 3370 变为 3421 请求/秒。幅度约 1.5%，不足以解释托管主机上的全部差距。临时生成的 C 未纳入实现。

## 交叉核验与适用范围

[macOS 27.0、M1、Clang 21](mac-256.json) 与 [WSL2、i7-13700F、GCC 11.4](wsl-256.json)各跑 12 轮，每轮 256 次。下表每格依次为旧版 bit、新版 bit、Rust。macOS 二进制在兼容性修正提交前构建，版本带 dirty 标记。WSL2 使用源码副本，版本为 unknown。两端记录均保留编译器摘要，运行时为 `9ef07ad10513`。正式提交以 Ubuntu 托管记录为准。

| 主机 | 冷构建 ms | 请求/秒 | P95 ms |
| --- | --- | --- | --- |
| macOS | 1015.5 / 350.3 / 277.9 | 4826 / 5138 / 5159 | 0.332 / 0.304 / 0.321 |
| WSL2 | 1353.5 / 390.0 / 153.2 | 3225 / 3341 / 3391 | 0.418 / 0.390 / 0.388 |

在这两台机器上，原生与 JIT 的 `-O0`、`-O2` 均通过服务用例，覆盖超限、超时恢复、并发、空闲与在途停机。重复信号、取消、资源释放和虚拟时钟用例通过。打开、关闭及回调各为 6 次和 45 次。预编运行时单独覆盖并发首建、头文件路径变化、部署目标切换与回退。这里没有测 Windows 性能、跨机网络或 48 小时耐久性。

## 复跑

在仓库根目录按[对照指南](../README.md)准备系统 C 编译器、Rust 1.95.0 和旧版解包目录。使用[托管流程](../../../.github/workflows/countd.yml)可自动核对旧版来源。以下为手动命令，输出目录须没有同名样本。

```sh
cmake -B build/ab -DCMAKE_BUILD_TYPE=Release
cmake --build build/ab --target bit check-host-connect --parallel 4
python3 -B test/bundled_runtime.py --exe build/ab/bit --require-bundled
export RUSTUP_TOOLCHAIN=1.95.0
cargo fetch --locked --manifest-path bench/rust_compare/Cargo.toml
for n in 64 512
do
  python3 -B bench/rust_compare/countd_ab.py --before /path/to/snapshot-49df6ca/bit \
    --after build/ab/bit --rounds 24 --requests "$n" --require-bundled --output "build/ab/$n.json"
done
python3 -B bench/rust_compare/countd_phases.py --bit build/ab/bit --rounds 12
python3 -B bench/rust_compare/countd_report.py build/ab/64.json build/ab/512.json
```

仅核对已归档记录时无需编译器或网络。

```sh
(cd bench/rust_compare/countd-179 && shasum -a 256 -c SHA256SUMS)
python3 -B bench/rust_compare/countd_report.py bench/rust_compare/countd-179/*-[0-9]*.json
python3 -B -m unittest discover -s bench/rust_compare
```

## 参考与取舍

[ccache 4.12.1 预处理模式](https://ccache.dev/manual/4.12.1.html#_the_preprocessor_mode)和 [GCC 预处理参数](https://gcc.gnu.org/onlinedocs/gcc/Preprocessor-Options.html)提供了校验编译输入的依据。只携带一种常用对象，遇到不匹配时保留原有编译路径。

[Go 1.25 的 Unix 读取](https://github.com/golang/go/blob/go1.25.0/src/internal/poll/fd_unix.go)、[libuv 1.53.0 流处理](https://github.com/libuv/libuv/blob/v1.53.0/src/unix/stream.c#L1025-L1118)和 [uv_fileno 约束](https://docs.libuv.org/en/v1.x/handle.html#c.uv_fileno)用于检查尝试读取、等待和句柄所有权。实现不改变文件描述符的阻塞设置，不与挂起读取争用。[Tokio 1.48 的当前线程调度](https://docs.rs/tokio/1.48.0/tokio/runtime/index.html#current-thread-runtime-behavior-at-the-time-of-writing)和[作者的调度器分析](https://tokio.rs/blog/2019-10-scheduler)说明了事件检查频率需要和公平性一起检验。本次保守采用四次调度上限。

[Jasny 等的 io_uring 研究，作者稿](https://www.informatik.tu-darmstadt.de/media/systems/pdf_publications/iouring_vldb.pdf)讨论了批量处理和端到端收益之间的条件。数据库工作负载的结果不外推到 countd，本次保留 libuv。[Henning 等，FSE 2025](https://arxiv.org/abs/2504.11826)讨论了托管环境的性能波动，因此每台机器独立报告，保留顺序和原始记录。

构建侧后续测量见 [SUNB-155](https://multica.ai/sunbit/issues/01a2a208-fe0e-7708-9c38-ce0f5dfefadd) 和 [SUNB-156](https://multica.ai/sunbit/issues/01a2a209-09e4-756d-b48d-45a2730bfbff)，TCP 差距跟踪见 [SUNB-180](https://multica.ai/sunbit/issues/01a2a7cb-9f9a-7314-92a1-4b148a102fed)。

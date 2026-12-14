# TCP 定长读和完整写

2026-12-14 · [SUNB-68](https://multica.ai/sunbit/issues/01a26e9e-aa97-723d-a702-47d87afe75fb) · [接口和返回值](../stdlib.md#tcp-frame-transfers) · [实现](../../stdlib/net.goose) · [countctl](../../examples/countctl/main.goose)

## 协议与资源

TCP 可以将一个计数拆成四次交付，也可以一次交付多帧。读端每次最多请求剩余长度。收到 EOF 时，尚未收到数据为 `Eof`，已经收到部分数据为 `Truncated`。完整的一帧交给协议层后，连接仍能继续读取下一帧。`countctl` 的协议只允许一个四字节回复，所以另读一字节，必须得到 EOF。两次等待与连接、发送、半关闭共用原有的五秒期限。

[Go 1.25 io.ReadFull](https://github.com/golang/go/blob/go1.25.0/src/io/io.go#L321) 区分空流和短帧，返回有效字节数。[Rust 1.90 Write::write_all](https://github.com/rust-lang/rust/blob/1.90.0/library/std/src/io/mod.rs#L1835) 在短写后推进切片，遇到零进展退出。Sunbit 还需要记录错误前已确认的总量，区分最后一次写入量可知和未知。对端收到多少字节需要应用协议确认。

[协程帧](../../src/coroutine.h)只能保存固定大小且不含借用的数据。输入切片在暂停前复制到选定容量的值数组中。读取的结果也拥有自己的数组。无类型参数的接口容量为 4096，协议已知固定长度时可以选择 `u8[N]`。显式容量超过 4096 时仍然每次只提交至多 4096 字节，每个操作同时最多有一个宿主请求。临时读取数组只在同步收取时存在。容量超限会在提交前返回 `InvalidSize`，零长度直接成功。对于大文件，`countctl` 继续分块，避免让单个帧常驻 65536 字节。

[接口可见性](../../src/typecheck_calls.h)与[所有权检查](../../src/ownership.h)沿用标准库模块身份。调用者必须持有命名套接字并直接等待新操作，不能保存待执行的借用。原有 `read_some` 和 `write_some` 的签名、4096 字节的宿主接口、libuv 1.53.0 和锁文件格式都保持不变。使用新 API 时需同步更新编译器与标准库。既有候选仍配套使用自己的示例。

## 取消时怎样交付进度

[Tokio 1.48 的写入取消说明](https://github.com/tokio-rs/tokio/blob/tokio-1.48.0/tokio/src/io/util/async_write_ext.rs#L293)讨论了重启写入时重复发送前缀的风险。[Yoshua Wuyts 的取消分析](https://blog.yoshuawuyts.com/async-cancellation-1/)、[RustConf 2025 的取消实践](https://github.com/sunshowers/cancelling-async-rust)与 [Sethi 等人在 OSDI 2022 的实证研究](https://www.usenix.org/conference/osdi22/presentation/sethi)为观察取消时机和清理结果提供参考。这里沿用 Sunbit [既有写入交付顺序](sunbit-coroutines.md#c4-的-tcp-接口)，没有增加执行器或依赖。

- 已确认正数的短写只推进对应字节数。下一次提交前检查取消原因。收到取消时返回 `Interrupted`，保留已确认总量和原因。仅在确实继续时由内部循环确认本次交付。
- 最后一笔已提交写入的标志保留到父协程取到结果。若驱动回调只报告错误，`WriteError` 带有原始码、已确认前缀和 `Unknown`，不自动重试。调用者可同步记录结果。后续取消仍通过 `task::Outcome.Cancelled` 区分主动请求和期限到达。
- 等待读取时允许宿主晚于取消才确认。执行器排空未完成的操作，取消后不恢复读结果的正常分支。取消前已经读走的字节不会回到流中。示例通过登记的 `defer` 关闭连接。

## 复验

在仓库根目录运行。物理关闭计数需要与编译器同版本的 libuv 头文件，默认 CMake 构建路径如下。

```sh
python3 test/tcp_cli.py --exe build/bit --driver --check-stop-owner
python3 test/countctl_cli.py --exe build/bit
python3 test/countd_service.py --exe build/bit --check-stop --check-concurrency --uv-include build/_deps/sunbit_libuv-src/include
python3 test/project_doc.py --exe build/bit
python3 bench/async_io/countctl.py --exe build/bit --before 16c9737f --runs 11
```

- [真实回环](../../test/async_io/tcp_exact.goose)单次传输 8193 字节，再用一段写入交付两帧和一个短帧。另测零长度、越界拒绝和空流。[独立对端](../../test/countctl_cli.py)逐字节发送四字节计数，检查截断、额外字节、两帧、读到一半停顿、四字节后不关闭和连接失败。
- [可控驱动](../../test/runtime/mock_tcp_driver.c)逐次比对发送的剩余字节，验证零进展、部分成功后已知或未知的失败、读取有效前缀后出错、取消后的迟到及重复通知。[语言用例](../../test/runtime/fixtures/tcp_write_progress.goose)覆盖显式取消和提前离开任务组。真实背压仍由[原生探针](../../test/runtime/fixtures/tcp_backpressure.c)验证。
- macOS arm64 上，JIT 和原生的 `-O0/-O2` 都通过真实收发、客户端和并发停机。原生可控驱动也通过两个优化级别。并发服务报告 `STOP 5 0` 和 `STOP 44 4`，八次空闲采样保持 11 个文件描述符。另用[测试专用原生驱动](../../test/runtime/fixtures/tcp_close_counts.c)在 `-O2` 统计初始化、发起关闭和回调次数，分别为 6/6/6 和 45/45/45，包含一个监听句柄。测试计数器不编入产品。

### 本机开销

同一个 Release 编译器、标准库、回环服务和 65536 字节输入。旧版取自 `16c9737f`，新版使用当前工作树。[脚本](../../bench/async_io/countctl.py)用 Clang 读取 `-O0 -g` 生成的 C 布局。两种执行方式共用帧定义。耗时在 `-O2` 下按进程测量，每种先预热一次，然后交替次序取 11 次的中位数，校验每次输出和服务端总数。原生编译在计时前完成，JIT 计时包含每次运行时的编译。

| 指标 | 原版 | 新版 |
| --- | ---: | ---: |
| exchange 帧字节数 | 16,622 | 4,472 |
| query 帧字节数 | 17,062 | 4,912 |
| 原生耗时（毫秒） | 9.010 | 9.028 |
| JIT 耗时（毫秒） | 60.909 | 63.310 |

两层帧各减少 12,150 字节。该组进程耗时没有显示出提速。这次测量只覆盖 macOS arm64，未生成跨平台候选。

### 2026-12-14 复审

对照 [libuv 1.53.0 流接口](https://github.com/libuv/libuv/blob/v1.53.0/docs/src/stream.rst#L182)、[Go 1.25 对异常写入量的处理](https://github.com/golang/go/blob/go1.25.0/src/io/io.go#L427)和本仓库文件写回收路径，用测试驱动模拟四字节请求回报五字节。原先定长读在复制时越界，完整写将错误数量当作零进度。现在[运行时](../../src/runtime/runtime_task_io.h)在收取结果时按本次提交的长度检查。读端拒收异常的一段，写端对超额或自相矛盾的数量报告进度未知。两端均返回 `-EIO`，先前已确认的前缀仍可用。真实负错误码与零进展语义不变。该情形由可控驱动注入，未在 libuv 实际连接上观测到。

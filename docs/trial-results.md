# 四平台工具链安装和应用交付记录

2026-12-23 · [验收作业](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575) · [脚本版本](https://github.com/gfushilu07-arch/bit/tree/56219464f40f426e7cf644865f4dc0c17082960f) · [原件](https://github.com/gfushilu07-arch/bit/actions/runs/51296588716) · [旧版](https://github.com/gfushilu07-arch/bit/actions/runs/49773690542)

本轮用 [56219464 的试验工作流](https://github.com/gfushilu07-arch/bit/blob/56219464f40f426e7cf644865f4dc0c17082960f/.github/workflows/trial.yml) 单独固定四份候选的来源与摘要，逐一对照完整下载件。这样可在源码 CI 排队时复验安装与交付。正式回退版本只由[版本验收记录](design/sunbit-v1-review.md)确定。

每个目标在两台独立托管机间移交。构建机安装旧版和新版完整 SDK，生成可移交的应用。接收机先以空 PATH 运行五个 ZIP 内的程序，然后才下载工具链，安装新版精简包并从移交源码重建。两端均保留系统工具，接收端不依赖预装 bit。`--offline` 限制依赖获取。验证使用临时目录、回环服务和测试数据，未模拟物理断网。参考[工作流](../.github/workflows/trial.yml)与[性能记录](../bench/rust_compare/hosted-49df6ca/README.md)。

## 安装与回退

[SUNB-152](https://multica.ai/sunbit/issues/SUNB-152) · [复跑方法](toolchains.md)。同一份完整包重复生成两次精简包，核对内容、执行权限、架构和摘要。下表按完整包 → 精简包列出字节数。安装统计不含缓存和安装器元数据。

| 目标 | 下载 B | 安装 B | 下载减少 | 精简文件数 | 构建与接收步骤 |
| --- | ---: | ---: | ---: | ---: | ---: |
| linux-x64 | 20,058,333 → 6,020,075 | 49,990,083 → 14,830,376 | 70.0% | 61 | 59 + 5 |
| windows-x64 | 20,126,173 → 5,525,955 | 53,638,546 → 13,498,569 | 72.5% | 150 | 56 + 5 |
| macos-arm64 | 17,649,976 → 5,054,583 | 43,173,968 → 12,682,991 | 71.4% | 61 | 59 + 5 |
| macos-x64 | 18,672,023 → 5,531,101 | 46,076,618 → 13,972,177 | 70.4% | 61 | 59 + 5 |

`bit-toolchain` 的最近目录选择优先于用户默认值。实测本地文件、HTTP 回环镜像、错架构、缺件、摘要错误、中断、用户修改保护、旧版回退、解除旧版保护和卸载。Unix 另检查执行权限丢失。原 `packidx` 工程经升级、回退和换机后，24 项索引结果与 Git 一致，`bit.lock` 的 SHA-256 保持 `df7d3fcfcce3e0838208a0f7a74f00522374d77f560f401c4389b0f783808d62`。

## SQLite 和 HTTPS

[SUNB-153](https://multica.ai/sunbit/issues/SUNB-153) · [复跑方法与系统库](app-package.md)。下表按默认 → `small` 列出。启动为首次执行帮助命令到退出，吞吐为五次各自启动程序完成一次查询的平均速率。SQLite 使用宿主库，HTTPS 携带 TLS 客户端。逐项配置样本、资源、已安装字节和依赖名见末表的详细记录。

| 目标 | 应用 | 程序 B | 随带库 B | ZIP B | 启动 ms | 操作/秒 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| linux-x64 | dbtables | 139,752 → 33,832 | 0 → 0 | 60,509 → 12,627 | 1.42 → 1.31 | 519.7 → 532.7 |
| linux-x64 | getjson | 433,656 → 337,808 | 837,424 → 837,424 | 560,684 → 519,630 | 1.35 → 1.68 | 19.9 → 20.3 |
| windows-x64 | dbtables | 185,856 → 173,056 | 0 → 0 | 103,978 → 91,851 | 11.49 → 11.97 | 220.2 → 219.4 |
| windows-x64 | getjson | 406,528 → 394,752 | 603,648 → 603,648 | 535,614 → 531,629 | 33.24 → 18.51 | 40.8 → 46.6 |
| macos-arm64 | dbtables | 135,416 → 55,464 | 0 → 0 | 50,249 → 11,183 | 2.89 → 2.56 | 271.2 → 277.2 |
| macos-arm64 | getjson | 353,912 → 193,144 | 641,440 → 641,440 | 456,358 → 387,350 | 4.12 → 3.76 | 110.0 → 124.8 |
| macos-x64 | dbtables | 113,856 → 30,352 | 0 → 0 | 54,864 → 10,699 | 12.08 → 9.36 | 74.7 → 83.1 |
| macos-x64 | getjson | 340,608 → 184,144 | 636,872 → 636,872 | 484,617 → 408,190 | 10.94 → 8.35 | 34.9 → 46.8 |

四平台 `small` 均减小了 ZIP。Windows 的 `dbtables` 减少 12,127 B（11.7%），`getjson` 只减少 3,985 B（0.7%）。后者仍需随带相同的 603,648 B TLS 库。选择预设时应按完整交付物核算。

SQLite 返回 200 张表，输入数据库保持不变。回环 HTTPS 精确读出整数 `9007199254740993`，删除后端得到 `cannot load tls` 和缺失库名。按原摘要恢复后重新请求成功。配置样本与测试数据按清单交付，测试证书及私钥在接收机临时生成。

## 日志工具自动试用

[SUNB-154](https://multica.ai/sunbit/issues/SUNB-154) · [中英文教程](trials/logfilter/README.md)。依维护者决定采用自动回放。每个平台 45 步构建、5 步验证。表中时间为记录的子进程耗时之和，不含排队、下载或人工学习时间。

| 目标 | 构建机秒 | 接收机秒 | 日志工具 ZIP B | 证据 |
| --- | ---: | ---: | ---: | --- |
| linux-x64 | 6.98 | 0.01 | 8,154 | [构建](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575/job/158511393539) · [接收](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575/job/158516925153) · [详细记录](../bench/rust_compare/hosted-49df6ca/linux-x64-delivery.json) |
| windows-x64 | 15.15 | 0.02 | 87,404 | [构建](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575/job/158511393530) · [接收](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575/job/158516925060) · [详细记录](../bench/rust_compare/hosted-49df6ca/windows-x64-delivery.json) |
| macos-arm64 | 4.91 | 0.01 | 6,587 | [构建](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575/job/158511393451) · [接收](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575/job/158516925159) · [详细记录](../bench/rust_compare/hosted-49df6ca/macos-arm64-delivery.json) |
| macos-x64 | 11.47 | 0.05 | 6,225 | [构建](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575/job/158511393401) · [接收](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575/job/158516925158) · [详细记录](../bench/rust_compare/hosted-49df6ca/macos-x64-delivery.json) |

去掉 `ERROR ` 末尾的空格会误报 `ERRORISH`。`tests/logic_test.goose:5` 断言失败，退出 1，恢复分隔空格后退出 0。新、旧、新三次分别使用独立缓存，JIT、原生测试和构建均保留两份原锁。旧版拒绝新模板与预设，回退时使用原生默认构建。移交后验证空输入、近似前缀、混合换行与中文、无末尾换行和长行。这里没有独立用户的求助或可用性反馈。

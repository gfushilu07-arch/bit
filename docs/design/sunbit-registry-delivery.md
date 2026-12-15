# 从 Git 投稿到跨机离线重建

2026-12-14 · [SUNB-81](https://multica.ai/sunbit/issues/01a26eb8-973e-76b3-8709-f38948943229) · [四个应用的回归](../../test/registry_delivery.py) · [基准脚本](../../bench/registry_delivery.py) · [原始记录](../../bench/registry_delivery_results.json)

## 结论

在隔离工程中，`packstat` 和 `packwhere` 从不同只读索引安装了相同的 `packindex`。同样验证了 `blobput` 和 `blobget` 对 SQLite 的依赖。客户端从作者仓库直取源码。官方索引、两个副本都只保留索引历史，客户端源码流量没有经过它们。回环服务模拟三个索引站点，真实平台仍待 [SUNB-14](https://multica.ai/sunbit/issues/01a25588-e910-7871-ab01-940c11909ecf) 验证。

基准逐项核对冷搜索访问主站和指定副本、热搜索仅访问主站、冷取仅访问作者。各规模和轮次的同类搜索必须有可用的 Git 进程计数且数量一致，全部通过后才替换旧报告。

在 1 万条发布记录下，联网热搜索仍需确认主站，Git 调用次数没有随包数量增长。当前保留 Git 浅裸库和批量对象读取。试验中的 SQLite 表适合比较同一提交上的重复前缀查询，不能直接替代多版本排序、部分匹配或撤回核验。未把 SQLite 加入 `bit` 的依赖。

## 随包复验

2026-12-15 · [SUNB-82](https://multica.ai/sunbit/issues/01a26eb8-a2d6-7d28-8fdf-27f37f62ad5d) · [运行命令与环境要求](../packages.md#running-the-packaged-registry-drill)

在新工具链根目录运行 `python3 -I -B test/registry_release.py`。Windows 使用 `python`。仅比较两版时追加 `--previous` 和旧版 `bit` 的绝对路径。使用独立的临时目录及临时密钥，脚本不更改用户的 Git 设置、镜像配置或包缓存。运行结束后删除临时目录。

1. 新版用随包的 `packindex` 创建作者仓库，签名提交 1.4.0 提案，独立复核后写入临时主索引，同步两个只读副本。签名撤回前后都检查三个索引的完整对象清单。
2. 旧版先在第一个副本查包，用原版 `packstat` 分别验证路径、直接 Git、私有文件索引、公共 HTTPS 索引和 `vendor` 交付目录。旧缓存单独保留。单版本运行时由当前工具链准备工程。
3. 在同一用户目录切换到第二个副本，确认查包访问主站和指定副本。撤回后，新工具链用不同空缓存按锁取回依赖。公共索引工程和直接 Git 工程均只访问作者。禁用 Git 传输后运行五组用例，并原生编译运行公共索引工程。空 SHA-256 索引应显示 0 个对象、0 个宽偏移、1096 字节。
4. 恢复原镜像文件并由原工具链读回，模拟站点离线。两版对照时由旧工具链使用自己的缓存重跑五组。逐次核对清单、锁、应用源码、路径库和交付目录。每种来源的锁摘要在同一轮的三个阶段须一致。临时文件 URL 和签名会随轮次变化。

### 四平台候选复验

2026-12-15 · [`snapshot-6196c60` 下载](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281) · [归档摘要与架构核对](sunbit-v1-review.md#snapshot-6196c60-四平台验收) · [对照下载件 `snapshot-69be123`](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590)

在每台托管机器上，旧工具链、候选和回退各运行五组，合计 60 次离线检查。每种来源的三次锁摘要一致，原镜像配置已恢复。签名提案在临时主索引复核，两个副本只保存元数据。回环请求日志确认按公共索引原锁冷取时只访问作者。日志中的工具版本是本次运行环境的实测值。

| 目标 | Git | Python | OpenSSH | OpenSSL | 完整日志 |
| --- | --- | --- | --- | --- | --- |
| windows-x64 | 2.56.1.windows.2 | 3.15.2 | OpenSSH_10.6p2 | 4.1.0 | [三阶段与锁摘要](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152392639112) |
| linux-x64 | 2.56.1 | 3.15.2 | OpenSSH_8.9p1 | 3.0.2 | [三阶段与锁摘要](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152392639123) |
| macos-arm64 | 2.56.1 | 3.15.2 | OpenSSH_9.9p2 | 1.1.1w | [三阶段与锁摘要](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152392639104) |
| macos-x64 | 2.55.0 | 3.15.2 | OpenSSH_9.9p2 | 1.1.1w | [三阶段与锁摘要](https://github.com/gfushilu07-arch/sunbit/actions/runs/49498896281/job/152392639040) |

另用相同下载件在 Windows 11 x64 实机和 Ubuntu 22.04 WSL 各重跑 15 次，前者使用 Git 2.49.0.windows.1，后者使用 Git 2.34.1。macOS arm64 也从下载件复验了整套工程。测试未访问真实的第三方索引服务。若要回退，请恢复 `snapshot-69be123` 整套工具链和原工程、锁、镜像设置及旧缓存。Git 2.34.1 上的运营人员需保留新版副本和恢复脚本，或升级 Git。

旧版能力对照基于 macOS arm64 归档。`snapshot-039c79b` 支持 `vendor`，缺少 `search`、`info`、`registry mirror`、`publish` 和 `yank`。本次比较中，最早能用原配工具和外加脚本运行五组检查的是 [`snapshot-54c07c9`](https://github.com/gfushilu07-arch/sunbit/actions/runs/49469272440)。`snapshot-6196c60` 首次内置演练脚本。

### 本地验证范围

| 运行环境 | Git / Python / OpenSSH | 已验证的组合 |
| --- | --- | --- |
| macOS arm64 | 2.52.0 / 3.14.4 / 10.3p1 | [原始 B09 归档](https://github.com/gfushilu07-arch/sunbit/actions/runs/49485985590) → 本地打包 → 原始 B09，五组各三次 |
| macOS x64，Rosetta | 2.52.0 / 3.14.4 / 10.3p1 | B09 的 x64 编译器与新脚本，单版 |
| Windows x64 实机 | 2.49.0.windows.1 / 3.13.15 / 10.0p2 | B09 编译器与新脚本，单版。另用四工程回归验证 CRLF 升级预览 |
| Linux x64，Ubuntu 22.04 WSL | 2.34.1 / 3.10.12 / 8.9p1 | B09 编译器与新脚本，单版。另验 SHA-1 和 SHA-256 副本与恢复 |

B09 指 `snapshot-69be123`。已经包含 `search`、`info`、`registry mirror`、`publish` 和 `yank`。本轮增加包内演练和旧版 Git 适配，工程格式、命令和锁均不变。B09 的运营脚本遇到不支持 `--no-recurse` 的 Git 时，可使用支持此选项的 Git，或整套换用新工具链的运营脚本。消费者仍可保留原版编译器与缓存。托管验收结果见上表。公开站点部署和 v1 决策分别记录。

### 验证依据

[Go 1.25.0 distpack](https://github.com/golang/go/blob/go1.25.0/src/cmd/distpack/test.go)提供归档成员检查的参考，[Cargo 0.91.0 打包验证](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/cargo_package/verify.rs)提供解包后重新构建的参考。Sunbit 同时验证归档内的工具和实际重建结果，旧归档可省略 `--require-registry`。对照 [Git 2.34.1](https://github.com/git/git/blob/v2.34.1/builtin/symbolic-ref.c) 和 [Git 2.52.0](https://github.com/git/git/blob/v2.52.0/builtin/symbolic-ref.c)，旧版遇到不支持的选项时，额外检查裸库的 `HEAD` 文件直接指向 `refs/heads/main`，再由 Git 确认。两条路径均拒绝经别名间接指向主分支的配置。

## 从源码复验

使用带 SSH 签名支持的 Git、OpenSSH、Python 3、OpenSSL、系统 SQLite 和原生编译工具链。从仓库根目录运行。下例在新目录构造两个作者仓库、临时签名身份、主索引、两个只读副本和四个消费工程。每个索引请求都经过本地 Git smart HTTPS，HTTPS 代理只接收夹具域名。没有 npm、Node.js 或公网服务依赖。

```sh
set -eu
work=$(mktemp -d)
python3 -I test/registry_delivery.py --exe build/bit --handoff "$work/apps"
python3 -I test/registry_handoff.py --exe build/bit --handoff "$work/apps"
python3 -I bench/registry_delivery.py --exe build/bit --output "$work/results.json"
```

首条命令加 `--previous /完整旧工具链/bit` 可复验跨版本回退。省略时仅验证当前编译器回退到旧锁。第二条命令也可以在另一台机器执行，复制 [消费端验收脚本](../../test/registry_handoff.py) 和 `apps` 即可。交接目录只包含四个应用的入口、测试、清单、锁，使用方保存的两个作者 Git bundle 和一份覆盖这 18 个文件的 `SHA256SUMS`。它与[官方索引备份](sunbit-registry-recovery.md)分开，不含编译器、签名身份或预热缓存。

发送端在原锁恢复、撤回和库存核对成功后才导出，并打印 `SHA256SUMS` 自身的 SHA-256。跨机时通过独立渠道取得该值，接收端在第二条命令末尾追加 `--expected-sha256 摘要`。不传该参数时只能发现交接内容与随附清单不一致。摘要不证明发布者身份。旧演练目录缺少清单时请重新导出。

接收端只复制约定路径到临时目录，先验摘要，再从两个独立的 [Git 2.52.0 bundle](https://github.com/git/git/blob/v2.52.0/Documentation/git-bundle.adoc) 恢复作者仓库。逐工程锁定冷取，禁用 Git 传输后构建应用、检查 `--help` 中的命令名，并分别核对两种后端的测试汇总。最后再验 18 份输入。CI 另对合法锁追加空白，要求在冷取前拒绝。

### 交付与回退

- 发布者依次运行 `--dry-run` 和 `--prepare`。维护者先复核，再指定完整提交号确认写入。只读副本从同一主索引同步。消费工程使用 `bit search` 和 `bit info` 的精确添加参数，分别验证 `bit.lock`、`bit deps --json`、LSP 定义位置和应用输出。请求日志同时证明查询没有接触作者仓库。
- 只在测试中使用的包未进入应用锁图。另一索引的同名同版本可以指向不同提交。传递依赖要求另一提交时，解析失败且保留原锁。
- 精确 1.4.0 保持固定。改成 `^1.4.0` 后已有锁保持不变，预览并采纳 1.4.2。1.6.0 保留接口但不再接受 SHA-256。检查和构建能通过，两个后端的应用测试均拒绝升级，原锁不变。撤回 1.6.0 和 1.4.0 后，新范围选中 1.4.2，指定已撤回版本的更新失败。
- 老版本提交仍在作者仓库时，旧锁冷取只访问作者仓库。作者离线后空缓存明确失败，已有缓存可断网测试。纯源码包还可用 `bit vendor` 跨目录交付。SQLite 的 `.build` 声明平台动态库，vendor 会拒绝这类原生依赖。需要另行提供 macOS 的 `libsqlite3.dylib`、Linux 的 `libsqlite3.so.0` 或 Windows 的 `winsqlite3.dll`，其他外部库也要自行满足运行时加载条件。
- [回退操作](../packages.md#preparing-an-offline-rollback)要保留旧源码、锁、工具链及旧版可读缓存。实测 `snapshot-cad2e06` 在当前版缓存上提示缺少包。提前用旧版执行 `fetch --locked`，回退后断网检查和 JIT 测试通过。旧版的检查不会改写锁。

### 实机结果

macOS arm64 使用 `1cdd7c36` 对应的本地编译器及随附标准库、脚本与 TinyCC 文件，在仓库外独立目录运行，PATH 中没有 Node.js。Git 测试索引包含 24 个 SHA-256 对象和 24 个宽偏移，共 2,248 字节。首个对象偏移与 Git 给出的 12 相同。SQLite 写入一行，读取两个字节的结果为 `blob AP8=`。

第二台电脑为用户指定的 Windows 主机，使用 WSL Linux x86-64、Git 2.34.1、GCC 11.4.0、已有 `sunbit-feature-validation` 编译器。两个平台分别从空缓存读取同一份使用方交接目录。Git 在进程内配置中将两个作者 URL 指向本机恢复的 Git 仓库，只允许文件传输。四个工程均通过 JIT 和原生离线测试。此处验证跨机重放能力。WSL 端未测试新版发布命令、真实公网下载或 Windows 原生工具链。

| 应用 | 两机复验前后相同的 bit.lock SHA-256 |
| --- | --- |
| packstat | `1d1f60f4da31430e5e37fc1dc66eb88193ca88602fac1b42238585c28f38c22b` |
| packwhere | `62c0ff20d5580fa91f7400e7f979316c8600409e7afdc7dbb80ae117f668bff0` |
| blobput | `9fff947c9b92e0796acc5229d87850b353d08b1840689998bc904f9d001d2226` |
| blobget | `f2f68e92b7bd827afe65ce566b2b4c04a5ee54c3c61ec2bc5c35af74fb4e625b` |

本轮索引提交为 `a8eac50d77ad97bff54042856cde6c8c9c44e27f`。每次演练重新签名，新的索引提交和锁摘要会改变。两机比较必须使用同一份交接目录。

## 性能与成本

macOS arm64、Git 2.52.0、Python 3.14.4、SQLite 3.53.3。三档使用同一真实 `packindex` 提交 `d6a0a17226446e58bb663217b6db99342a1a0940`，其余是预置的单版本模拟记录。各档用一次新发布达到目标数量，未模拟上万次独立签名的长历史。主站与副本用相同索引对象。先完成作者预检、投稿及一个种子工程的锁定。各轮搜索使用新的客户端目录，再复用该目录测热查询。冷取使用另一空缓存，随后执行允许联网的 `check --locked`。不清理操作系统页缓存。

每格为 3 次的中位耗时，单位毫秒。最后两列是每次命令的顶层 Git 启动数与回环 HTTP 请求数，三档相同。启动数取自 Git Trace2，不含服务端进程。请求数含协商。运行环境存在调度波动，少量样本仅供同机对照。

| 操作 | 100 条 | 1,000 条 | 10,000 条 | Git | 请求 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 投稿复核 | 668 | 1,031 | 1,745 | 31 | 5 |
| 冷搜索 | 356 | 245 | 372 | 10 | 4 |
| 在线热搜索 | 177 | 116 | 143 | 7 | 2 |
| 离线搜索 | 57 | 40 | 56 | 5 | 0 |
| 按锁冷取源码 | 480 | 292 | 346 | 9 | 3 |
| 热缓存检查 | 79 | 41 | 47 | 4 | 0 |

### 1 万条记录的分项成本

- **索引维护方**　主库 2,112,707 字节，每个只读副本 1,855,911 字节。单份完整 bundle 为 1,214,332 字节。生成备份、校验历史并初始化两个副本共 1.63 秒。确认写入一次用时 3.49 秒，临时目录每隔约 10 毫秒抽样，观测峰值 3,654,810 字节。两个副本及主库的 Git 对象均等于主索引可达集合，作者提交和入口源码对象均未进入其中。
- **作者**　确认新发布时维护者从作者端临时读取源码，响应体 1,448 字节。冷取时使用方直接从作者端读取 1,513 字节。两者均不计入官方长期存储。使用方冷取期间索引响应体为零。
- **使用方**　索引浅裸库 1,855,669 字节，在线热搜索仅确认主站，响应体 283 字节。独立源码缓存 31,312 字节，vendor 目录 3,327 字节。目录大小统计普通文件逻辑字节，网络量统计 HTTP 响应体，不含头部、上传或 TLS 封装。
- **局部查询对照**　按同一提交批量读取全部记录后写入独立 SQLite 表，额外占用 1,249,280 字节，建表中位 261 毫秒。打开表并读前十条前缀匹配约 0.22 毫秒。逐条核对返回值与 CLI 一致。这个数字不含命令启动、主站确认、通用排序、缓存失效和 JSON 输出，不能作为完整搜索时延。

### 设计依据

[Cargo 0.91.0 索引缓存](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/sources/registry/index/mod.rs)与 [Go 1.25.0 模块缓存](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modfetch/cache.go)提供了区分元数据和源码缓存的对照。[crates.io 团队 2026 年 7 月记录](https://blog.rust-lang.org/2026/07/13/crates-io-development-update/)讨论了预计算重复查询。这里仅在基准中试验派生表。[锁文件研究 v3](https://arxiv.org/abs/2505.04834v3)和 [Package Managers à la Carte v5](https://arxiv.org/abs/2602.18602v5)分别用于梳理锁定与解析、外部系统依赖的验证边界。Git 进程计数使用 [Git 2.52.0 Trace2](https://github.com/git/git/blob/v2.52.0/Documentation/technical/api-trace2.adoc)。

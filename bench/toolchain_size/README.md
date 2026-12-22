# 离线精简工具链

[Multica SUNB-128](https://multica.ai/sunbit/issues/01a2932c-18d4-7022-bdd3-81e405629a70) · 2026-12-22 · [四目标逐字节结果](results/summary.md) · [归档摘要](results/SHA256SUMS) · [离线使用与恢复](../../docs/minimal.md)

这份试制包适合用 `bit` 开发只依赖标准库的项目。解包后占用 12.23–14.35 MB，较完整包少 69.9%–75.0%。归档为 4.88–5.82 MB，比原下载少 70.3%–72.8%。这里的 MB 为百万字节。两种安装都沿用 [snapshot-949caaa](https://github.com/gfushilu07-arch/sunbit/actions/runs/49773690542) 的同一个编译器。默认发行流程仍只生成完整包，精简归档在本地生成。

本次只计开发机上的工具链。交付应用时，另见 [当前源码的 `bit build --profile small`](../app_size/README.md)。旧候选没有这个选项。另用本地 macOS arm64 开发版完整包生成精简目录，在仓库外移动后实测 `init`、`check`、`run`、`build --profile small` 和原生程序，保留原锁。该次验证不计入四平台结果。

## 哪些文件值得保留

[分组数据](results/sizes.json)按顶层文件或目录汇总。下表各行从大到小排列。压缩列用每个文件独立的 zlib 级别 1 长度之和估计贡献，避免用整包字节差反推某个目录的大小。实际归档另测。

| 目标 | 安装字节前五 | 独立压缩前五 |
| --- | --- | --- |
| macOS 两架构、Linux x64 | bit、goose、pkg、samples、docs | bit、goose、pkg、docs、samples |
| Windows x64 | pkg、bit.exe、goose.exe、samples、docs | pkg、bit.exe、goose.exe、docs、samples |

- 保留 `bit`、全部 29 个标准库文件、TinyCC 的头文件、`libtcc1.a` 和 `runmain.o`，以及 Windows 系统库定义。`tcclib/async` 保留 libuv 后端描述、许可、两种链接参数和平台静态库。原生构建需要宿主 C 工具链和 SDK。
- 完整包的 `goose` 是编译器副本，单独占 10.49–13.44 MB。精简包只提供 `bit`。示例及其可执行文件、手册、编辑器扩展、仓库工具、样例资产和测试留给完整包。精简包附独立的 `README.md`。
- 去掉 `pkg` 的源码和链接材料，保留全部第三方许可，另将 `pkg/{gfx,physics}/LICENSE` 移到 `licenses/` 下对应目录。编译进 `bit` 的部分仍在，`bit toolchain` 列出的模块不能证明其外部文件齐备。实测空缓存下导入 `gfx` 或 `physics` 会报告包未获取及 `--offline fetches nothing`。把同版本同架构的完整包另解到新目录，用其 `bit` 重试即可。切回精简目录时原锁不变。`audio` 和 `ui` 也依赖完整包，未单独验证这两项的诊断。

[rustup 1.28.2](https://github.com/rust-lang/rustup/blob/1.28.2/doc/user-guide/src/concepts/profiles.md) 把编译器和标准库放进最小安装。Sunbit 还要让首次 JIT 和回环服务直接可用，因此保留全部 TinyCC 和异步资源。参考 [Go 1.24.0 distpack](https://github.com/golang/go/blob/go1.24.0/src/cmd/distpack/pack.go) 与 [Go 团队的复现方法](https://go.dev/blog/rebuild)，固定路径顺序、权限、时间和压缩设置。结合 [FEAST 2024 的软件精简综述](https://www.csl.sri.com/users/gehani/papers/FEAST-2024.Debloat.pdf)，单个程序的执行轨迹不足以决定通用 SDK 的边界。这里按组件取舍，同时检查原生链接、语言服务和旧工程。

## 复验

只复算记录时，在本仓库根目录运行以下命令。单元测试无需编译器或下载。它也检查表格与留存结果一致。

```sh
python3 -B -m unittest discover -s bench/toolchain_size
python3 -B bench/toolchain_size/report.py
```

复验实物时用完整 Git 检出、Python 3.12 和原始下载。设置 `ASSETS` 为解开外层下载后的目录，包含四份工具链、四个独立 logq 和原 `SHA256SUMS`。`SOURCE` 是提交 `949caaaf2a53e3ff7f793099e0c75a2fe34d0235` 的干净源码，含第三方文件。`OUT` 是另一个尚不存在的目录。基线使用 macOS arm64、Python 3.12.4、zlib 1.2.12。切换压缩库后，字节级比较需重采。

```sh
python3 -B bench/toolchain_size/package.py --assets "$ASSETS" --out "$OUT"
python3 -B test/release_inventory.py --assets "$ASSETS" --version snapshot-949caaa \
  --require-registry --logstore-source "$SOURCE" --require-rest --minimal-dir "$OUT"
python3 -B bench/toolchain_size/report.py --assets "$ASSETS" --packages "$OUT"
```

打包先验证 [已接受的原始摘要](../../test/release_preview.py)，每个目标独立打包两次，核对字节数和 SHA-256。统一重打包使用级别 6、固定时间、同一排序和权限规则。完整包原始下载量与重打包量分别列出。安装量是解包后普通文件的逻辑长度之和，未计文件系统块、目录、压缩或去重。`sizes.json` 和 `SHA256SUMS` 保存在归档外。

完整包检查仍核对每个目标的 151 份工程输入和 libuv 元数据。精简包检查直接从固定完整归档读取预期文件及内容，另核对使用说明、架构、执行位和专属摘要清单。带归档的 `report.py` 会重新统计归档及安装字节，并从实际解包的摘要映射中每次删除一个成员，验证 333 个缺失反例。独立的 tar 和 zip 单测覆盖实际缺件和内容变化。

每台目标机准备对应的两份归档和本次源码。在可写的仓库外临时目录中解包和测试。选择与目标同架构的 Python，Windows 使用 MSVC x64 开发环境。`RESULT` 指向新文件。复采时将四台输出按 `<目标>.json` 命名，与新 `sizes.json`、`SHA256SUMS` 放在同一目录，再传给 `report.py --results DIR`。

```sh
python3 -B bench/toolchain_size/exercise.py --assets "$ASSETS" --packages "$OUT" --output "$RESULT"
```

每轮为完整和精简安装分别创建空缓存与项目。在 `init` 后、第一次 `run --locked --offline` 前取基准。两轮都没有新增缓存或工程文件字节。此数不含初始化本身、系统临时文件、内存及后续原生构建。每轮检查安装文件内容保持不变。

将精简安装移到带空格的路径，清空 PATH，指向不存在的 C 编译器。检查 `check`、JIT 运行和测试、`format --check`、LSP 报错与修改后清除，以及原生构建失败诊断。恢复系统 C 工具链后验证原生程序输出，并用原包的 `countd` 和原锁分别测试 JIT、原生 TCP 回环、应答和停止。两种安装来回切换，再核对新旧工程的锁文件。

目标为 [macOS 27 arm64](results/macos-arm64.json)、[Rosetta x64](results/macos-x64.json)、[Linux x64，WSL 2](results/linux-x64.json) 和 [Windows 11 x64，MSVC 19.44](results/windows-x64.json)。各端禁用 Git 传输并使用离线选项。macOS 额外用 `sandbox-exec` 禁止非回环 IP 出站，Linux 另用 `unshare -Urn` 只启用 `lo` 重跑，结果一致。Windows 未实施操作系统级断网。未在 Intel Mac 实机和裸机 Linux 复测。

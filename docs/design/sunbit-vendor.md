# 凭原锁核对离线源码

2026-12-12 · [SUNB-51](https://multica.ai/sunbit/issues/01a26a5b-2237-71f3-84cf-87c92456cb6f) · Sunbit 0.1，源码起点 `459fb267`

**采用原锁里的完整提交号核对源码。** 随源码带上必要的 Git 提交和目录树对象。读取者直接从文件重算 blob，逐层核对到原锁指定的提交，无须 Git、注册表索引副本或预热缓存。锁格式 1、2、3 原文不变。[全局快照实验](sunbit-dependency-cache.md)保持默认关闭。

源码版已接入 [`bit vendor --locked`](../../src/project_vendor.h) 和 [`--vendored`](../packages.md#using-exported-sources)。[参考读取器](../../bench/vendor_format.py)调用已有的 `bit deps` 读锁，[真实工程回归](../../test/project_vendor_format.py)比较两次命令导出和独立生成的目录。

## 两种办法如何区分原件与改件

原锁和工具链来自可信的工程交付渠道。验证对象是另行复制的目录。若工程和锁本身也被替换，以下两种办法都需要另一个可信来源来确认工程修订。

| 方案 | 随工程保留的依据 | 离线检查与成本 |
| --- | --- | --- |
| 从 Git 对象反算 | 现有锁内的对象格式、完整提交号和依赖关系 | 保存每个引用到的 commit 和 tree 的原始内容。读取全部文件，保留原仓库采用的 SHA-1 或 SHA-256。 |
| 项目另外提交 SHA-256 | 在导出目录之外，随工程独立评审并提交覆盖锁和全部源码的 32 字节摘要 | 无须携带 commit 和 tree。仍需读取全部文件。换锁时多一个需要同步、可信分发的输入。 |

测试的 `inventory` 用锁原文的 SHA-256 和按相对路径排序的记录计算第二种摘要。记录包括目录和文件类型、文件执行位及内容摘要。结果写到样例外的 `report.json`，仅用于对照。将 `extra.goose` 的 `return 1` 等长改成 `return 9` 并恢复时间戳，再为新内容重写 tree 和 commit，导出件内部可以自洽。新的独立摘要与原先保存的不同，新的 commit 也无法匹配原锁。把可重算的摘要和源码放在同一可改写目录里，无法单独确认原件。

选用第一种办法省去第二份项目级锁定输入。已有 SHA-1 提交仍按 SHA-1 检查，目录标记里的 SHA-256 只识别锁的字节。验证不会提升原提交算法的强度，也不证明提交作者或注册表发布者的身份。[Git 2.52.0 对象格式过渡](https://git-scm.com/docs/hash-function-transition/2.52.0)

## 目录与字节约定

下面是格式 3 的例子。显示时缩短了对象名，磁盘上一律使用 40 或 64 位小写十六进制全名。目录版本与语言版本独立。

```text
registry-app/
  bit.project
  bit.lock
  main.goose
  tests/value_test.goose
  vendor/
    FORMAT
    objects/
      e1f7a21d…   # extra 的原始 commit 内容
      f17116a9…   # helper 的原始 commit 内容
      …           # 两个 commit 各自引用的 tree 内容
    src/
      e1f7a21d…/extra.goose
      f17116a9…/helper.goose
```

- `FORMAT` 固定为 94 个 ASCII 字节，内容为 `sunbit-vendor-v1\nlock-sha256 <hex>\n`。两处 `\n` 均表示单个 LF。`<hex>` 为原始 `bit.lock` 全部字节的 SHA-256 小写十六进制。拒绝未知版本、额外字节及不匹配的锁。锁内空白改变也要重新导出。
- `objects/<id>` 保存未压缩的对象正文，不加 Git 头、尾换行或文本转换。保留根提交、递归子模块提交及所有可达目录树，每个对象存一次。无需父提交历史、索引仓库和 blob 副本。提交正文含作者、邮件地址和提交说明，源码中可能有 `.gitmodules` 地址，分发前应审阅。导出器不得新增本机路径。
- `src/<commit>/` 保存按 Git blob 原文展开的完整源码。不同仓库出现相同提交时，按原锁中不同 URL 的 UTF-8 字节升序分配目录。首个 URL 使用原目录名，其余依次使用 `<commit>-2`、`<commit>-3`。同一 URL 和提交只占一个目录。[工程锁](../../src/project_lock.h)继续决定 URL、索引修订、精确版本、包名和导入权限。格式 3 中应用直接使用 `extra@1.4.0`，测试通过 `helper` 传递依赖同一个 `extra`。两份图共享一个 `extra` 目录，应用没有获得 `helper` 的导入权限。
- 参考读取器调用 `bit deps --locked --offline --tests --json` 解析两份图。对每个锁定根，以 `类型 + ASCII 空格 + 十进制正文字节数 + NUL + 正文` 重算提交 ID。只从已验证的 commit 首行取得根 tree ID。按同样方式验证 tree，再解码每条记录的八进制模式、空格、UTF-8 文件名、NUL 和 20 或 32 字节的二进制 ID。递归核对目录、子模块或 blob。目录项和对象集合必须完全一致。检查前后比较原锁字节。
- 目录只提供文件和校验材料，不产生新的依赖边。生产读取器还要沿用正常工程加载时的清单、导入及锁有效性检查。参考读取器仅验证静止的导出件，不处理并发写入。

### 可移植范围

| 输入 | 处理 |
| --- | --- |
| 工程内路径包、工程外路径包 | 继续按清单解析，不复制进 `src`。工程内路径随工程交付，外部路径需另行提供并保持相对关系。锁没有固定这些文件的内容，验证结果只覆盖 Git 和注册表源码。 |
| 目录 `40000` 和子模块 `160000` | 递归展开到原路径，依次核对子模块提交及其树。缺失对象即报错。读取时不解析 URL 下载子模块。 |
| 文件 `100644` 和 `100755` | POSIX 严格核对三组执行位。Windows 拒绝需要执行位的文件。跨盘复制丢失或新增执行位时拒绝使用。 |
| 符号链接、重解析点及特殊文件 | 拒绝链接模式 `120000`、Windows 重解析点以及与预期文件类型不符的条目。 |
| 名称与检出转换 | 逐字比较名称。同目录按 Unicode casefold 后 NFC 检查冲突，保留原名。拒绝非 UTF-8、路径分隔符、保留设备名、尾点或尾空格、`.git` 和 `.gitattributes`。文件系统无法原样表示时拒绝。 |
| 依赖 `.git` 的构建、原生包和系统库 | 不携带仓库元数据。首版保守拒绝带 `.build` 的包，提示继续使用普通 Git 检出。编译器、C 工具链和所需系统库另行安装。 |

## 命令约定

[导出实现 SUNB-52](https://multica.ai/sunbit/issues/01a26a5b-2d72-7b40-9a3f-a5d795afe6de) 使用 `bit vendor --locked [--project FILE] [--offline] [--output DIR]`。默认位置是清单旁的 `vendor/`。显式相对目录也以清单所在目录为基准，允许绝对路径。按锁导出生产和测试实际可达的包，不重新选版。先写同盘临时目录，复核输入和结果后再切换，保留之前可用的导出件及用户文件。

[读取实现 SUNB-53](https://multica.ai/sunbit/issues/01a26a5b-38af-704f-bba3-7a064c1d1c97) 使用 `--vendored` 选择默认目录，`--vendored=DIR` 指定其他目录，路径基准相同。测试子进程及显式启用的 LSP 要使用同一个解析后的目录。未选择时继续原有缓存流程。选择后发现缺件、错锁或格式不支持，须给出路径、受影响的包与提交（若可知），提示使用匹配的工具链或从原锁重新导出，不回退缓存或联网。

## SUNB-52 导出实现与取舍

[驱动](../../src/main.cpp)与 `bit fetch` 共用 `ResolveProjectGraphs`。只有两张图均与原锁一致才继续。从已解析的包取得实际检出目录，包括缓存修复后选中的那一代。保留首次解码的锁字节，按提交号去重。纯路径工程生成空的 `src` 和 `objects`，不调用 Git。

[目录写入和读取](../../src/vendor.cpp)按仓库调用 [Git 2.52.0 的 `cat-file --batch`](https://github.com/git/git/blob/v2.52.0/Documentation/git-cat-file.adoc#L99-L114)，逐对象读取原文。标准错误单独排空，避免进度文本混入二进制内容。子模块按 gitlink 指定的提交另开批处理，每个文件不再单独启动进程。二进制文件按 64 KiB 分块写入并从磁盘重算摘要。离线读者保留独立的 Python 实现，以便发现两端编码分歧。

[Go 1.25.0 的导出流程](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modcmd/vendor.go#L90-L102)会清理目标目录。[Cargo 0.91.0](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/vendor.rs#L130-L213)管理已有来源和校验记录。Sunbit 允许用户指定任意磁盘目录，无法假设目录里的其他文件可以删除。本版选择保留已有目录。相同的锁和源码通过完整复验后直接复用。更新锁或检测到额外文件时要求使用新的 `--output`。

新导出件先写入目标旁的独立临时目录。在申请工程写锁后复核原清单、锁和源文件，遍历磁盘上的完整产物，再复核输入。最后使用系统的排他改名操作发布，避免覆盖并发创建的目录。常规错误会清理暂存目录。进程被强杀后可留下未发布的临时目录，重跑使用新目录。本阶段未承诺断电后的持久性。

[摘要实现](../../src/vendor_hash.h)使用 macOS CommonCrypto、Windows CNG 或 Linux OpenSSL。Linux 源码构建需要 OpenSSL 开发包，运行时需提供对应的 libcrypto。构建时由 [Python 标准库生成](../../cmake/vendor_names.py) Unicode 折叠及分解表，NFD 与 NFC 判断规范等价的结果相同。原始文件名保留，只有碰撞检查使用折叠结果。不同构建环境中的 Unicode 数据版本可能不同。已构建的命令不需要 Python 参与导出。

[命令回归](../../test/project_vendor.py)覆盖空缓存按原锁获取、未使用包、二进制文件、中文空格路径、并发发布、等待工程锁期间的输入和暂存目录变化、强杀后重试，以及 POSIX 文件大小上限触发的写入失败。[格式回归](../../test/project_vendor_format.py)还会移开注册表索引，以全新缓存导出原锁选定的 `~1.4.0`，核对结果仍与精确 `1.4.0` 一致。

## SUNB-53 从导出目录解析工程

[工程解析器](../../src/project_lock.h)对 `check`、`run`、`build`、`test` 和独立 LSP 使用相同的读取流程。只有显式选择目录才启用。目录的存在不改变工程行为，`--offline` 单独使用时仍读普通缓存。路径依赖仍按清单相对位置交付。原生编译另需本机工具链与可写的构建目录。

1. 在合并测试图之前，从原锁的两个作用域收集 Git 和注册表包，复用导出时的完整目录检查。读完核对原锁是否变化。即使只检查应用，测试包的损坏也会使整份导出失效。应用的导入权限仍只来自应用图。
2. 只记录导出目录中各个 `.goose` 文件的路径与对象号。解析器对实际读入的字节再算一次摘要，核对后才去除 BOM。编辑器中未保存的依赖文本不能替换已核对的内容。代价是每次工程分析都要遍历导出件，实际导入的源码还要再读一次。
3. [测试驱动](../../src/project_test.h)在切换工作目录前固定导出路径，传给应用预检和每个测试进程。列举和普通 JIT 测试不预先解析全局缓存配置。原生测试沿用原有的构建目录锁。

[语言服务](../../src/lsp_workspace.h)支持 `bit lsp --vendored[=DIR]` 和 `initializationOptions.vendored`。协议值为 `true`、`false` 或非空目录字符串，每个工程按自己的清单定位目录。参考 [Rust 1.90.0 的 rust-analyzer 配置入口](https://github.com/rust-lang/rust/blob/1.90.0/src/tools/rust-analyzer/crates/rust-analyzer/src/config.rs)，客户端可用 [LSP 3.17 配置变更](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/#workspace_didChangeConfiguration)更新 `settings.sunbit.vendored`。客户端应为整个导出目录发送[文件变更事件](https://microsoft.github.io/language-server-protocol/specifications/lsp/3.17/specification/#workspace_didChangeWatchedFiles)，以便仅改动证明文件时也能撤销过期的定义跳转。切换工作区会重新关联测试入口与清单。

运行 `python3 test/project_vendored.py --exe build/bit` 可重放[消费端验收](../../test/project_vendored.py)。该入口先运行完整的格式回归，再使用同一批原锁。macOS arm64、Windows x64 和 Ubuntu 22 WSL x64 上，移开仓库与旧缓存、禁用 Git 传输且 PATH 无 Git 后，三种锁的 JIT 和原生程序都输出 `1`，两种测试后端均报告 `1 passed, 0 failed`。LSP 分别定位应用和测试依赖，损坏证明后撤销跳转，恢复文件后重新定位。保留普通缓存再损坏导出件仍报错，移除选项后原锁可用。测试约束的是包获取过程，未封锁用户程序的网络访问。

### 2026-12-13 · SUNB-53 复审

在 `20091101` 上，分别从两个仓库的同一提交导入包 `one` 和 `two`，普通模式输出 `2`，导出后却报告两个包共用一个根目录。[Cargo 0.91.0](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/vendor.rs)按包名和版本检查冲突，[Go 1.25.0](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modcmd/vendor.go)按包导入路径选取目标位置。Sunbit 沿用 [普通检出](../../src/project_git.h)的 URL 和提交号组合，从原锁同时计算两种作用域的目录，避免按导入顺序分配。提交和目录树对象仍按内容去重。

[镜像仓库回归](../../test/project_vendored.py)检查两个独立目录共用一套对象，重复使用同一仓库仍被拒绝，改写第二个目录可定位包名。此前同一提交涉及多个仓库的导出件需要从原锁重新导出到新位置，单一来源的目录和锁格式不变。

## 重放与测量

用正常构建的 `build/bit` 运行。第一条需要 Git 和原生工具链，输出目录必须尚不存在。后两条只需 Python、普通 `bit` 和对应样例。参考脚本的 `--vendored DIR` 可覆盖读取目录。

```sh
python3 test/project_vendor_format.py --exe build/bit --keep build/vendor-replay
python3 bench/vendor_format.py --exe build/bit --project build/vendor-replay/format3/bit.project
python3 bench/vendor_format.py --exe build/bit --project build/vendor-replay/changed/bit.project
```

第二条输出 `verified 2 source roots and 4 commit/tree objects`，退出 0。第三条应报告 `extra` 的 `commit does not match`，退出 1。`format1`、`format2`、`format3` 分别保留原锁字节。`report.json` 记录完整来源、提交、锁摘要、字节数、应用输出和两种测试结果。临时仓库 URL 随目录改变，重新生成样例时锁的长度和摘要会变化。

macOS arm64 的一次实测如下。源码和对象列是文件正文逻辑字节，不含 94 字节的标记和文件系统分配开销。

| 原锁 | 来源与提交前缀 | 锁字节 | 源码根数 | 源码字节 | commit 和 tree 数量 | 对象字节 |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Git `direct 7fb3c9a8`，两层子模块 | 372 | 1 | 240 | 6 | 850 |
| 2 | 注册表 `extra@1.4.0 e1f7a21d` | 518 | 1 | 49 | 2 | 233 |
| 3 | 同一发布版及 Git `helper f17116a9` | 1379 | 2 | 130 | 4 | 490 |

macOS arm64、Windows x64 和 Ubuntu 22 WSL x64 各自生成两份工程，注册表工程分别保留添加测试依赖前后的锁。普通缓存下，三个版本的 `bit run --locked --offline` 均输出 `1`，JIT 和原生测试各为 `1 passed, 0 failed`。每份锁导出两次，目录内容、文件类型及执行位一致。

移开源仓库和原缓存，使用找不到 Git 的 PATH、禁用 Git 传输并指向新缓存。三个原件均通过离线验证，未产生 Git Trace2 事件或创建包缓存。另行验证了错误锁、未知版本、对象增删、文件改名、嵌套子模块改写及源码与对象同时改写。此处测得的是离线完整性验证。直接从导出件编译和跨盘验收分别由 SUNB-53 与 [SUNB-54](https://multica.ai/sunbit/issues/01a26a5b-43e8-78bd-ad47-177b718e3e5c) 覆盖。

## SUNB-54 跨盘交付与回退

2026-12-13 · [SUNB-54](https://multica.ai/sunbit/issues/01a26a5b-43e8-78bd-ad47-177b718e3e5c) · [逐项测量](../../bench/vendor_delivery_results.json) · [交付脚本](../../test/project_vendor_delivery.py)

三种环境使用相同的编译器源码 `6e7388a4e9f231fcb77d8f0d5006773fa7bf3f66`。macOS 使用 Apple clang 21.0.0 Release，版本字符串的 dirty 来自工作区其他改动。Windows 使用 MSVC 19.44.35224 Debug，Ubuntu 22 WSL 使用 GCC 11.4.0 Debug。回退使用已核对[各平台归档摘要](sunbit-v1-review.md#snapshot-10d9ee0-四平台验收)的 `snapshot-10d9ee0` 和原配标准库。

独立 Git 工程使用两层子模块，锁格式 1。注册表工程使用 `extra@1.4.0` 和仅测试可用的 `helper`，锁格式 3。还保留后者增加测试依赖之前的格式 2 用于回退。每次在当地重新建仓，因此本地 URL 和锁摘要会变化。交付前后按字节比对原锁、清单和源码。

| 环境与工程 | 直接复制 ms | 普通缓存运行 ms | 导出件运行 ms | 导出件检查 ms | Git 启动数，普通 / 导出 | 导出件字节，逻辑 / 分配 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| macOS arm64 · Git | 5.95 | 702.13 | 16.07 | 9.27 | 7 / 0 | 1184 / 49152 |
| macOS arm64 · 注册表 | 7.76 | 48.95 | 18.26 | 10.85 | 4 / 0 | 714 / 28672 |
| Windows x64 · Git | 25.54 | 3061.55 | 29.69 | 50.48 | 7 / 0 | 1184 / 1224 |
| Windows x64 · 注册表 | 16.30 | 203.47 | 27.79 | 23.50 | 4 / 0 | 714 / 744 |
| Ubuntu WSL x64 · Git | 290.53 | 83.06 | 7.66 | 4.69 | 7 / 0 | 1184 / 49152 |
| Ubuntu WSL x64 · 注册表 | 389.39 | 13.56 | 7.82 | 4.78 | 4 / 0 | 714 / 28672 |

**这些是小工程的单次验收记录。** 耗时包括启动进程，未清空操作系统文件缓存。运行列比较 `bit run --locked --offline` 与 `bit run --vendored`。用单独一次普通 `check` 验证 Git Trace2 能捕获直接启动，再在 PATH 无 Git、禁用 Git 传输、包缓存全新的条件下运行接收端全套操作。分配量按系统报告的文件分配大小统计，不含目录和文件系统元数据。

macOS 从外接 APFS 卷复制到内置 APFS 卷，测试进程及子进程禁网。Windows 从 E 盘复制到 D 盘。两者都直接在含中文和空格的接收目录内验证。WSL 从 ext4 复制到 `/mnt/d` 时，普通源码的模式从 `0644` 变成 `0777`，两个副本均被拒绝。表中 WSL 的复制列是失败副本的直接复制耗时。随后在 D 盘写入 tar，解到 `/dev/shm`，分别耗时 29.11 和 29.03 ms，运行和检查列取自恢复后的工程。临时内存文件系统仅用于验收，持久交付可解到保留文件模式的 ext4 目录。

两个工程的 JIT 和原生程序均输出 `1`，两种测试后端均为 `1 passed, 0 failed`。消费端拒绝缺件、多余项、时间戳复原的等长改写、嵌套子模块改写、源码和校验对象同时变化、POSIX 符号链接与执行位变化，以及 Windows 目录联接。逐项恢复后复查，并重新使用原始导出件。三种原锁均可在旧工具链用普通缓存离线运行和执行 JIT 测试。[导出回归](../../test/project_vendor.py)另行验证并发发布、强杀中断、重试及原件保留。

### 重放交付验收

```sh
python3 test/project_vendor.py --exe build/bit
python3 test/project_vendored.py --exe build/bit --delivery
python3 test/project_vendored.py --exe build/bit --other-volume /path/to/other/volume --previous-exe /path/to/previous/bit
```

[CI](../../.github/workflows/ci.yml) 运行前两条，使用独立临时目录。第三条要求接收目录与系统临时目录位于不同文件系统。Windows 指定两个工具链的 `bit.exe` 路径。仅当目标盘会丢失执行位时，附加 `--restore-to` 指定另一个保留模式的 POSIX 文件系统。脚本先要求直接副本报错，再核对归档恢复结果。跨盘、旧版本和下载件验收分别记录，源码 CI 通过不代表候选包已经验收。

## SUNB-50 候选验收

2026-12-13 · [SUNB-50](https://multica.ai/sunbit/issues/01a26976-6517-77f5-b43b-1c800cc41c96) · [工作流](../../.github/workflows/release.yml) · [重放命令](../testing.md#running-the-suite)

Linux 用解包后的 `bit` 导出两份工程。格式 1 包含嵌套的 Git 子模块，格式 3 同时使用精确版本 `1.4.0` 和仅供测试导入的 `helper`。把清单、原锁、程序、测试和 `vendor/` 存入一个 tar，保留执行位。生产端计算 SHA-256，汇总任务复核，各接收端对打开的同一文件先核对摘要和成员再解压。摘要用于检测传输差异，信任起点是同一次工作流的生产任务。

四个接收任务只检出验收脚本、测试输入和固定版本的旧工程。[接收脚本](../../test/release_vendor.py)在独立空缓存、PATH 无 Git、禁用 Git 传输的环境里读取同一份导出件。核对依赖版本和测试作用域，执行检查、JIT 和原生构建与测试，检查可执行文件架构，破坏副本后恢复并比较原件。各平台还要分别导出本机工程，验证缓存换目录、依赖增删和升级。精确版本保持 `1.4.0`。放宽范围后，行为不兼容的 `1.6.0` 须在两种测试后端失败，原锁字节、时间戳和清单均保持不变。

启用 `compare_previous` 后，按已验收的工具链摘要选择旧包。用普通缓存对三种原锁运行旧版、新版、旧版，旧版不需要理解 `--vendored`。这份交付格式没有增加锁版本。仅持有导出目录而没有普通缓存时，旧版无法据此离线重建。

| 前序任务 | 解包后验证 | 额外条件 |
| --- | --- | --- |
| SUNB-34、35 | 目录名称与类型、进程参数、二进制输出、超时与清理 | 本机文件系统和进程 |
| SUNB-36、37 | 归档内的 `projtest`、资源移动、线程和 C 借用的正反例 | 原生构建需要系统工具链 |
| SUNB-38、39 | TCP 回环，`tlsecho` 按 `localhost` 连接、验签、截断及超时 | 按包内 CMake 项目另建 Mbed TLS 4.1.2 后端，Python `cryptography` 生成测试证书。解析回调晚到的模拟只在源码 CI 的 `check-host-connect` 中运行 |
| SUNB-40 | 包内 `blobput`、`blobget` 的事务、绑定、回滚和重试 | Linux 使用 `libsqlite3.so.0`，macOS 使用 `libsqlite3.dylib`，Windows 使用 `winsqlite3.dll` |

参考 [Actions download-artifact v4](https://github.com/actions/download-artifact/blob/v4/README.md) 的合并下载规则与 [GoReleaser 2.12.0](https://github.com/goreleaser/goreleaser/blob/v2.12.0/internal/pipe/checksums/checksums.go) 的清单生成方式。单列测试归档和摘要，发行清单仍严格要求四份工具链和四份 `logq`。[Git 2.52.0 Trace2](https://github.com/git/git/blob/v2.52.0/Documentation/technical/api-trace2.adoc) 用于统计进程启动，本机以普通缓存检查作为正对照。

## 设计对照

- [Git 2.52.0 对象实现](https://github.com/git/git/blob/v2.52.0/object-file.c)与[树读取逻辑](https://github.com/git/git/blob/v2.52.0/tree-walk.c#L14-L54)提供对象编码依据。生成样例时复用 [SUNB-45 对象读取](../../bench/snapshot.py)，由 Git 提供实际对象。接收端只需解析受限的对象类型。
- [Cargo 0.91.0 导出](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/vendor.rs#L204)及[目录源验证](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/sources/directory.rs#L213-L232)展示了逐文件校验的做法。本项目还要处理源码与随包记录一起被更换的情形，因而将校验追溯到原锁。
- [Go 1.25.0](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modload/vendor.go#L128-L178)检查工程声明和导出清单的一致性。[Bazel 8.4.0](https://github.com/bazelbuild/bazel/blob/8.4.0/src/main/java/com/google/devtools/build/lib/bazel/commands/VendorCommand.java#L324-L367)按校验信息处理注册表文件。Sunbit 原锁已有索引修订和选中包提交，离线读取无须恢复选版环境。
- [锁文件设计空间研究 v3](https://arxiv.org/abs/2505.04834v3)及 [Andrew Nesbitt 的格式分析](https://nesbitt.io/2026/01/17/lockfile-format-design-and-tradeoffs.html)用于区分来源、解析结果与完整性。这里将导入权限留在原锁，避免新增同步维护的第二份依赖图。

# Sunbit 0.1 依赖缓存、磁盘选择与版本验证

2026-12-12。源码基线 `0275ef39d204d49d7a09d2667176a7166b47862f`。普通检出优化、Windows 中文路径修复、独立缓存目录、依赖图和升级预览已集成到本地编译器，无 Git 快照已完成实验，默认关闭。开发顺序和状态见 [Sunbit 开发路线图](https://multica.ai/sunbit/projects/7634060e-9eb7-403a-939a-b561f0a35fe2?tab=issues)。现行命令见[包指南](../packages.md)。

建议先减少已有 Git 检出的验证开销，同时允许用户把缓存放到容量充足的磁盘。缓存命中只回答能否取得已锁定的源码。选版由清单和锁决定，替换版本后还要验证应用依赖的行为。

## 先优化普通检出的热检查

[SUNB-43](https://multica.ai/sunbit/issues/01a26962-cb5b-74c4-af10-9e7785208e13) · 高优先级 · 无前置依赖

`ProjectResolution::Load` 经 `LockedGitRoot` 调用 `CleanGitCheckout`。优化前，对一个已经下载且没有子模块的 Git 包，仍分别查询仓库 URL、HEAD、对象格式、工作区状态、索引标记和子模块状态。离线执行也会走这条路径。路径包可编辑，验证成本不同。[解析入口](../../src/project_lock.h) · [检出校验](../../src/project_git.h)

### 优化前的测量与原型

在 Windows 电脑的 Ubuntu 22 WSL x64 上使用 Git 2.34.1，源码和缓存均在 Linux 文件系统内。每个仓库只含一个普通源码文件。两套实验均先预热，交替运行方案与对照，计时包含进程启动。实验期间同机有回环服务负载。

| 测量对象 | 8 个包的直接 Git 调用 | 中位耗时 | 测量范围 |
| --- | ---: | ---: | --- |
| 路径包 | 0 | 2.9 ms | 5 轮完整 `bit check --locked --offline` |
| 原版锁定 Git 包 | 48 | 130.1 ms | 5 轮完整命令，另用 Git Trace2 计数 |
| 原版 Git 命令序列 | 48 | 121.03 ms | 7 轮独立 Python 调用，仅校验普通检出 |
| 合并后的 Git 命令序列 | 32 | 25.35 ms | 同一批 8 个仓库，7 轮独立 Python 调用 |

后两行只用于验证减少进程调用的可行性。下文的集成对照用同一轮实测的新旧工具链计算收益。

### 修改范围

1. 保留 `git config --local --get remote.origin.url` 的完整来源比较。
2. 将两次查询合并为 `git rev-parse --show-object-format --verify HEAD^{commit}`，分别比较对象格式和完整提交号。对不支持组合输出的 Git 版本使用原校验。
3. 保留工作区状态检查，包括未跟踪文件、被忽略文件和子模块变动。
4. 用 `git ls-files -v --stage -z` 读取索引。每条记录以 NUL 分隔，检查普通标志、零阶段、模式及完整对象 ID 的格式和长度。文件名允许空格、制表符和换行。发现 gitlink 模式 `160000` 或根目录下的 `.gitmodules` 时，继续递归检查子模块。索引缺失、记录截断或标志异常时拒绝复用，沿用现有错误与修复路径。

沿用 `--no-optional-locks` 和按仓库、提交隔离的缓存。未修改的锁无需升级。离线或 LSP 读取发现异常时报告包、提交及恢复命令。联网修复继续在旁边发布新目录，已选定旧目录的读者可完成原操作。[Git rev-parse](https://git-scm.com/docs/git-rev-parse) · [Git ls-files](https://git-scm.com/docs/git-ls-files) · [子模块与 gitlink](https://git-scm.com/docs/gitsubmodules) · [Git 2.49 子模块实现](https://github.com/git/git/blob/v2.49.0/builtin/submodule--helper.c)

### 集成对照

用相同构建选项分别编译基线和仅更换 `src/project_git.h` 的版本，保留两个目录中的原文件名 `bit` 或 `bit.exe`。直接更改文件名会切换驱动。运行[基准脚本](../../bench/project_cache.py)时，原版创建锁和缓存，新旧版各预热一次，再交替先后顺序测量 7 轮完整的 `bit check --locked --offline`。Git Trace2 在计时外单独统计顶层调用。每组结束核对锁字节。

```sh
python3 bench/project_cache.py --previous /path/to/before/bit --candidate /path/to/after/bit
```

三套环境的普通包每包均从 6 次直接 Git 调用降到 4 次，嵌套两层子模块的包从 8 次降到 7 次。8 个普通包的目标是中位耗时至少降低 50%。大仓库用一个包额外加入 4,096 个独立小文件。各行耗时单位为毫秒，箭头左侧是原版，右侧是优化版。[逐轮记录](../../bench/project_cache_results.json)

| 系统与 Git | 1 包 | 8 包 | 8 包降幅 | 32 包 | 大仓库 | 嵌套子模块 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| macOS arm64 · 2.52.0 | 212.92 → 47.47 | 1301.94 → 251.74 | 80.7% | 5218.96 → 979.26 | 219.76 → 114.23 | 531.54 → 516.90 |
| Ubuntu 22 WSL x64 · 2.34.1 | 25.61 → 6.06 | 155.08 → 28.95 | 81.3% | 546.08 → 104.97 | 30.65 → 19.46 | 66.53 → 66.83 |
| Windows x64 · 2.49.0.windows.1 | 817.96 → 167.16 | 6417.93 → 1185.72 | 81.5% | 25849.31 → 4698.67 | 881.54 → 241.28 | 2443.87 → 2387.83 |

macOS 使用 Release 构建。Windows 和 WSL 使用各自的 Debug 构建，共用一台运行回环服务的电脑。WSL 使用 Linux 文件系统，部分轮次与其他回归测试重叠。表中 Windows 两版编译器均在 D 盘，临时仓库和缓存在 E 盘。早先全放 D 盘时，创建大仓库的 `git add` 超过 180 秒，该轮未纳入结果。复测把准备阶段的超时单独设为 600 秒，保留检查命令的 180 秒上限，每组完成后立即把结果写到标准错误流。

各行应在同一台机器上比较新旧版本。表中列出每个平台首组完整结果。macOS 另做两组独立复测，8 包中位耗时分别降低 79.0% 和 79.5%，绝对时间受机器负载影响。嵌套子模块仍需逐层验证，WSL 和 macOS 最后一轮分别慢了约 0.4% 和 2.5%，不承诺此场景提速。脚本以完整路径启动两个 `bit`，同一源码基线的构建可能显示相同版本号，逐轮记录另列可执行文件的 SHA-256。

回归覆盖 SHA-1、SHA-256、特殊文件名、同树不同提交、隐藏改动的索引标志、忽略文件、等长改写和未初始化子模块。POSIX 用例模拟不接受组合查询的 Git，以及成功退出却输出截断记录的 Git。另在 macOS 验证了真实稀疏索引、符号链接、可执行位和仅含空 `.gitmodules` 的检出。四个并发修复者只发布一个新目录。LSP 对应用和测试先拒绝损坏的依赖，在 CLI 修复后重新定位到新目录。[缓存](../../test/project_cache.py) · [工程锁](../../test/project_lock.py) · [并发](../../test/project_transactions.py) · [LSP](../../test/project_lsp.py)

## 允许用户选择缓存磁盘

[SUNB-42 中文路径](https://multica.ai/sunbit/issues/01a25f89-87f5-77e5-9d3c-f05183986e61) → [SUNB-44 独立缓存目录](https://multica.ai/sunbit/issues/01a26963-015e-7ba0-b062-c5b2a0a53a26) · 高优先级

**今天即可使用。** `SUNBIT_HOME` 会同时改变配置和缓存的根目录。下面的命令在当前终端生效。目标盘和路径由用户选择，可用 `bit toolchain --json` 中的 `home` 核对。需要长期生效时将变量写入用户环境或 shell 配置。新目录为空时，先为项目运行 `bit fetch --locked` 准备远程依赖。离线机器应先准备好对应源码再切换。

```powershell
$env:SUNBIT_HOME = 'D:\Sunbit'
bit toolchain --json
```

```sh
export SUNBIT_HOME="/Volumes/DevDisk/Sunbit"
bit toolchain --json
```

WSL 和 Windows 原生 MSVC 均已验证中文与空格路径。当前 `$SUNBIT_HOME/config` 只接受 `cc` 键。[路径与配置](../../src/toolchain.h)

### Windows 中文路径验收

在 Windows x64 中文环境、MSVC 19.44.35224 上，使用 `2628bc0d` 构建同一个锁定离线工程，单独把 `SUNBIT_HOME` 改为含“批次”的目录就会退出 3，标准错误为空。旧探测把 `cmd` 输出的整个环境存入缓存。中文路径被写成 GBK，驱动又按 UTF-8 导入。只从实验缓存移除 `SUNBIT_HOME` 一行后再构建，程序输出 `42`。

[CPython 3.11.9](https://github.com/python/cpython/blob/v3.11.9/Lib/distutils/_msvccompiler.py#L115-L118) 和 [setuptools 80.9.0](https://github.com/pypa/setuptools/blob/v80.9.0/setuptools/_distutils/compilers/C/msvc.py#L150-L155) 用 `cmd /u` 获取 UTF-16LE 输出。Sunbit 在 Visual Studio 工具目录中运行 [`cmd /d /u`](https://learn.microsoft.com/en-us/windows-server/administration/windows-commands/cmd)，把路径作为工作目录单独传递。在缓存锁内探测编译器和 SDK 变量，转成 UTF-8 后原子替换缓存文件。旧格式、非法 UTF-8 或继承的搜索路径变化会触发重新探测。命中缓存时仍使用本次调用的 `SUNBIT_HOME` 或 `GOOSE_HOME`。无需清空缓存或重写工程锁。

带 C 源码的路径包还会遇到 `LNK1181`。固定同一份对象文件和响应文件内容，未标记的 UTF-8 失败，加 BOM 的 UTF-8 和 UTF-16 都成功。[rustc 1.90.0](https://github.com/rust-lang/rust/blob/1.90.0/compiler/rustc_codegen_ssa/src/back/link.rs#L1510-L1526) 在 MSVC 目标使用 UTF-16 BOM。Sunbit 保留已有 UTF-8 文本，只给含非 ASCII 字符的 MSVC 响应文件加 UTF-8 BOM，并让旧的 MSVC 原生包构建记录失效一次。[原生包](../../src/native.h) · [随包库](../../src/builtin.h)

在 Windows 上运行 `python test/sunbit_cli.py --bin-dir build/Debug`，按实际构建配置调整目录。[用例](../../test/windows_toolchain_home.py) 覆盖双驱动、最小工程与带 C 源码的路径包、缓存命中、原锁字节、子进程、旧缓存、目录冲突和只读文件。另用 [LSP 回归](../../test/project_lsp.py) 核对编辑器和 CLI 定位到同一份 Git 依赖。实机另测了 C 盘 4 个工程并发冷构建，共用 E 盘含中文和空格的目录，运行时只编译一次，4 个程序均输出 `42`。CMake 包在中文目录的原生构建和 JIT 均输出 `12`、`-15`。

### 独立缓存目录与跨盘验收

[SUNB-44](https://multica.ai/sunbit/issues/01a26963-015e-7ba0-b062-c5b2a0a53a26) 以 `4dacc37d` 为升级对照。当前源码版用 `bit cache dir` 查看生效目录和来源。按下表从上到下选取，选定后发生错误就报告实际路径和原因。[用户操作和离线搬迁](../packages.md#5-the-cache)

| 优先级 | 来源 | 生效范围 |
| --- | --- | --- |
| 1 | 非空的 `SUNBIT_CACHE_DIR` | 当前环境，绝对路径，允许在已有父目录下按需创建最后一级 |
| 2 | `bit cache dir --set PATH` | 当前 Sunbit 主目录，绝对路径，保存前验证写入 |
| 3 | `SUNBIT_HOME` 或默认的 `~/.sunbit` | 保持原目录结构 |

**调研与取舍。** [Go 1.25.0](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modfetch/cache.go#L740-L775) 要求模块缓存使用绝对路径，[go env](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/envcmd/env.go#L378-L396) 在进程环境覆盖持久配置时提示用户。[Cargo 0.91.0](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/util/context/mod.rs#L630-L675) 单独解析构建目录。[uv 0.9.5](https://github.com/astral-sh/uv/blob/0.9.5/crates/uv-cache/src/lib.rs#L355) 使用缓存目录标记，[uv 缓存文档](https://docs.astral.sh/uv/concepts/cache/) 也说明硬链接跨文件系统时的限制。Sunbit 把依赖、构建和探测数据放在一个可移动根目录下，临时文件和目标放在同一目录，沿用现有文件锁和原子改名逻辑。无需跨盘硬链接或新增依赖。

**目录规则。** [统一入口](../../src/cache.h) 决定 `pkg/`（含索引）、`build/`（含原生依赖、测试程序和运行时对象）和 `toolchain/` 的位置。`bit toolchain --json` 保留 `home`，新增 `cache_dir` 与 `cache_source`。编译器选项仍取自主目录下的 `config`，旧驱动能继续读取。兼容驱动 `goose` 继续使用 `GOOSE_HOME`。路径仅保存在用户设置中，清单和锁没有新字段。每次编译或 LSP 分析使用一次选择，保存新设置后下一次分析重新解析。测试进程在切换工作目录前固定主目录，检查每个子进程前后的解析结果。

**换盘与回退。** 保存时先验证目标和已有缓存子目录是否可写，再把目标的 `.sunbit-cache-id` 标识和绝对路径原子写入主目录的 `cache-dir`。盘脱离后即使同名挂载点仍在，标识缺失或不符也会停止访问。环境变量直接指定路径，适合临时覆盖。使用可拔出磁盘时建议保存选择，并在切换磁盘前结束写入。`--reset` 只删除持久选择，两边的缓存都保留。没有自动复制、清理或后台下载。

**复验记录。** [跨盘用例](../../test/cache_dir.py) 支持 `--previous` 和 `--disk`。在 macOS arm64 的系统盘和外接卷、Windows x64 的 C 盘和 E 盘、Ubuntu 22 WSL 的 Linux 文件系统和 `/mnt/e` 之间，用旧编译器生成原锁和缓存，断开源仓库后只复制 `pkg/`。两工程复用一份已锁源码，新旧编译器离线重建均输出 `42`，原锁和原 `config` 逐字节不变。WSL 复制到当前 NTFS 挂载点时，Git 检测到文件权限从 `100644` 变为 `100755`。确认只有模式差异后在普通检出副本内运行 `git init -q` 让 Git 重新检测目标文件系统，随后离线重建成功。篡改源码仍会被拒绝。此步骤不适用于丢失符号链接或子模块的副本。

macOS 另用独立 20 MiB 测试卷验证卸载、只读挂载和剩余 0 字节。设置与构建失败均显示路径及原因，旧设置仍可用，恢复空间后重建成功。自动回归还覆盖并发切换、同名空目录、其他盘标识、Windows 只读设置、POSIX 文件大小限制、损坏配置、[编辑器切换](../../test/project_lsp.py) 和[注册表依赖](../../test/project_registry.py)。这些结果针对源码构建，未更新已有下载件。

## 再评估无 Git 的热检查

[SUNB-45](https://multica.ai/sunbit/issues/01a26963-3e82-7e01-beab-e80251d0e5c0) · 2026-12-12 · 基线 `1797e05e` · 已完成评估

**决定保留实验开关，默认继续校验 Git 检出。** 多个小包和嵌套子模块的热检查明显提速。只有一个包却有几千个文件时，每次遍历并读取所有内容可能更慢。导出还要保留旧检出，首次迁移需要额外空间。后续 [SUNB-49 离线交付](https://multica.ai/sunbit/issues/01a26976-248f-7b59-bea2-3946ebd6dd79) 已将这套完整性测试用于[原锁和离线源码格式评审](sunbit-vendor.md)。在处理好跨文件系统表示、原生包依赖声明和旧缓存回收之前，普通用户无须改锁或迁移。

### 设计依据与边界

[Go x/mod v0.28.0](https://github.com/golang/mod/blob/v0.28.0/sumdb/dirhash/hash.go#L37-L65) 对文件名排序再汇总内容摘要，按行编码会限制文件名。[Cargo 0.91.0](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/sources/directory.rs#L213-L232) 逐个验证清单所列文件。Sunbit 同时检查新增文件和目录，需要从磁盘重新枚举整个集合。[Nix 2.31.2](https://github.com/NixOS/nix/blob/2.31.2/src/libutil/archive.cc#L44-L93) 对普通文件、可执行属性、目录和符号链接分别编码。这里另加 Git 提交和递归 gitlink。参考[七种包管理器的锁文件研究 v3](https://arxiv.org/abs/2505.04834v3) 和 [Andrew Nesbitt 的锁文件设计分析](https://nesbitt.io/2026/01/17/lockfile-format-design-and-tradeoffs.html)，保留既有来源、索引提交、精确版本与依赖图，验证摘要随工程交付。

- **冷导出。** [独立导出器](../../bench/snapshot.py) 在已有检出上执行 `bit fetch --locked --offline`。通过 [git cat-file --batch](https://git-scm.com/docs/git-cat-file) 直接读取固定提交、树和 blob，禁用替换对象，按 SHA-1 或 SHA-256 逐个重算 Git 对象 ID。遇到 gitlink 就在对应子模块中核对指定提交，递归构造源码。工作区文件、索引时间和缓存内清单均不能提供预期摘要。
- **实验锁。** 仅向试验副本写出 `sunbit-snapshot-v1`，`graph` 为原锁对象，`sha256` 将包名映射到预期摘要。常规构建拒绝实验锁。实验构建也拒绝用 `bit lock` 改写它。没有摘要的包沿用原校验，格式 1 至 3 的旧锁继续走原路径。[读取与选包](../../src/project_lock.h)
- **摘要。** 以版本行、长度前缀的 URL、完整提交号和递归子模块表的 SHA-256 开头。随后按 UTF-8 相对路径的字节序排列，路径用十进制字节长度、冒号和原始字节表示。每项记录目录、链接目标摘要，或文件执行位与原始内容摘要。保留换行，不做路径大小写、Unicode 或换行转换。[编译器验证器](../../bench/snapshot.cpp) 每次从实际目录重算。拒绝改名、增删、类型变化和内容不符，即使文件大小和时间戳相同。
- **发布与恢复。** 在 `pkg/snap-v1` 内准备只读副本，独立重读并核对摘要后同盘改名。实验锁通过同目录临时文件和排他硬链接发布，目标文件系统需支持硬链接。并发导出者复验已发布目录。修复时追加 `.repairN`，已有读者继续使用原目录。若 Git 检出也丢失，先在保留原锁的工程运行 `bit fetch --locked`，再用相同参数运行导出器。导出器拒绝覆盖不同内容的旧锁。
- **适用范围。** 带 `.gitattributes` 的包保留 Git 检出。含 `.build` 的包默认也保留检出，测试中仅对已确认不读取 `.git` 的纯 C 夹具显式授权。符号链接仅试验 POSIX 同目录目标。Windows 不接受 POSIX 可执行文件或链接，验证时拒绝重解析点。文件系统改变名称或权限会导致校验失败。实验按文件读入内存，不支持超大单文件。只读权限用于避免误写，验证后并发改写文件、锁本身被改动和断电持久性不在这次保证范围内。

### 导出器复审

以 `cf9f17c6` 复现了两处问题。导出器原先逐包遍历所有来源标记，其他目录中的重复标记也会阻断导出。现在与 [ProjectRepoKey](../../src/project_git.h) 一样，按 [Hex8](../../src/toolchain.h) 选目录，再按槽位比对完整 URL。在本地生成的 256 个无冲突来源中查询 8 个包，读取标记的次数从 2,048 降到 8。遇到同一目录中的哈希冲突仍会继续读取后面的槽位。

原始快照移走、`.repair1` 损坏时，旧导出器只重建原始目录，读者仍会选中损坏的副本。现在按读者能访问的最新连续编号修复。若补齐断号后暴露出另一个损坏的副本，导出器继续修复。[回归](../../test/project_snapshot.py) 同时覆盖了两种情况、并发写入和旧读者。非 UTF-8 路径与链接目标保留 Git 检出，Windows 上导出器和编译器都拒绝重解析点。下面保留首次评估的原始数据，导出耗时对应复审前的实现。

### 快照对照结果

三套 Debug 构建各用同一份 `bit` 比较两种锁。每组使用本地 Git 源，先用 Trace2 在计时外计数，再各预热一次，交错测量 7 轮完整的 `bit check --locked --offline`。两种锁计时时的 PATH 和环境相同，另在无 Git 的 PATH 上复验快照。普通、原生和大仓库每包原有 4 次直接 Git 调用，两层子模块原有 7 次，快照均为 0 次。下表为中位毫秒，左侧为原锁，右侧为实验锁。[测量脚本](../../bench/project_snapshot.py) · [逐轮数据与二进制摘要](../../bench/project_snapshot_results.json)

| 平台 | 1 包 | 8 包 | 32 包 | C 源码包 | 两层子模块 | 另加 4,096 个小文件 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| macOS arm64 | 79.61 → 43.82 | 426.51 → 76.12 | 2694.51 → 84.11 | 102.44 → 41.69 | 778.41 → 38.95 | 370.41 → 433.96 |
| Ubuntu 22 WSL x64 | 6.19 → 3.80 | 30.51 → 5.02 | 117.84 → 9.63 | 6.23 → 3.81 | 69.47 → 3.88 | 20.96 → 46.60 |
| Windows x64 | 181.58 → 19.09 | 1285.59 → 21.30 | 5140.80 → 55.54 | 178.47 → 18.41 | 2530.51 → 19.01 | 285.90 → 196.09 |

8 包时，macOS 和 WSL 的子进程 CPU 时间中位数分别从 323.36 降至 42.61 ms、从 9.22 降至 3.39 ms。4,096 个小文件时 WSL 从 14.17 增至 44.31 ms。Windows 仅统计墙钟时间。macOS 测量时系统负载高，Windows 和 WSL 共用一台主机，部分测量与回归重叠。各组适合在同一系统内对照，不能直接与 SUNB-43 的构建成绩相减。

**冷启动与磁盘。** 8 包从空缓存执行一次 `bit lock`，macOS、WSL、Windows 分别耗时 3,666、298、9,050 ms。保留旧检出再核验和导出额外耗时 701、48、1,554 ms。计时包含进程启动和本地 Git 传输。实验没有自动清理旧检出。

| 4,096 个小文件 | Git 检出文件分配量 | 快照文件分配量 | 初次导出两者并存 |
| --- | ---: | ---: | ---: |
| macOS | 17,469,440 B | 16,785,408 B | 34,254,848 B |
| WSL Linux | 17,444,864 B | 16,785,408 B | 34,230,272 B |
| Windows | 670,832 B | 32,832 B | 703,664 B |

快照内文件的逻辑大小合计只有 15,325 字节。POSIX 用 `st_blocks × 512`，Windows 用 [FILE_STANDARD_INFO.AllocationSize](https://learn.microsoft.com/en-us/windows/win32/api/winbase/ns-winbase-file_standard_info)。表中峰值是单写者首次导出、同盘改名时两份源码的文件分配量之和，未计入目录、NTFS 文件记录、构建产物和并发修复副本。尤其不能用 Windows 的数值推算整盘剩余空间变化。

### 复验方法

默认构建不增加依赖。实验构建在 macOS 使用 CommonCrypto，Windows 使用 BCrypt，Linux 需要 OpenSSL Crypto 开发库。导出和基准使用 Python 标准库及 Git，热检查由编译器直接完成。以下命令从仓库根目录运行，`build/bit` 为常规驱动。在 Windows 多配置构建中改用相应的 `Debug/bit.exe`。

```sh
cmake -S . -B build/snapshot -DCMAKE_BUILD_TYPE=Debug -DGOOSE_BUILTIN_LIBS= -DSUNBIT_SNAPSHOT_EXPERIMENT=ON
cmake --build build/snapshot --target bit --config Debug
python3 test/project_snapshot.py --exe build/snapshot/bit --previous build/bit
python3 bench/project_snapshot.py --exe build/snapshot/bit
```

[验收脚本](../../test/project_snapshot.py) 在隔离目录生成工程和锁。移走 Git 检出、隐藏 Git 并禁用 Git 传输，使用 `--offline` 验证检查、JIT、原生程序、两种测试后端以及 LSP 从应用和测试跳转到实际快照。另验证注册表索引与源码提交、测试专用依赖、等长改写后恢复时间戳、额外目录、链接目标、执行位、子模块源码与身份表、发布失败和三个并发修复者。可传 `--disk PATH` 指定第二块磁盘。macOS 和 Windows 实机跨盘复验成功，WSL 拷贝到 `/mnt/e` 后因执行位变化被拒绝，原缓存仍可用。

## 选版与兼容性分开验证

[SUNB-15](https://multica.ai/sunbit/issues/01a25588-ee18-770e-b631-f468aee58d6b) · [六组双路径实验](#两条依赖路径的复验)已完成，保留根清单选版，暂未引入独立的传递版本约束

当前格式 3 由根清单声明版本需求，普通 `bit lock` 保留满足声明且来源一致的旧选择。首次选择或 `bit lock --update 包名` 会根据索引选版。工程模式的检查、构建、测试和缓存换盘只消费锁定结果。[`bit add`](../packages.md#adding-and-removing-dependencies) 收到 `--version 1.4.0` 时保持精确版本，显式写出 `^`、`~` 才采用范围。[现行规则](sunbit-host-bundles-and-package-scopes.md#包版本如何选择) · [复用旧锁](../../src/project_lock.h)

| 两条将来可能出现的需求 | 声明允许的候选 | 拟议处理 |
| --- | --- | --- |
| `1.4.0` 和 `^1.6.0` | 无 | 显示两条来源链和声明位置，保留原锁 |
| `^1.4.0` 和 `^1.6.0` | `[1.6.0, 2.0.0)` 内的稳定版本 | 只标记为候选，列出与旧锁的差异 |
| `~1.4.0` 和 `^1.6.0` | 无 | 不得自动放宽上界 |

**行为反例。** 在临时注册表构造 `demojson`，两版都导出 `accepts_depth(depth: i64) -> bool`。1.4.0 的上限是 64，1.6.0 改成 16。应用测试断言深度 32 可用。这个人为构造的例子验证了工具链能判断什么。

| 操作 | 实际选版 | `bit check` | JIT 测试 | 原生测试 |
| --- | --- | --- | --- | --- |
| 精确 `1.4.0`，显式更新 | 1.4.0 | 通过 | 通过 | 通过 |
| `^1.4.0`，已有 1.4.0 锁，普通重新入锁 | 1.4.0 | 通过 | 通过 | 通过 |
| `^1.4.0`，两版均可选时创建新锁 | 1.6.0 | 通过 | 失败 | 失败 |
| `^1.4.0`，显式更新原锁 | 1.6.0 | 通过 | 失败 | 失败 |

现有显式更新成功解析后会写锁，应用行为要另跑测试。版本号和 API 检查只能回答部分兼容性问题。上例的函数签名相同，必须运行使用该函数的程序才能发现行为变化。[Go 兼容性指南](https://go.dev/blog/module-compatibility) · [Go 生态实证研究](https://arxiv.org/abs/2309.02894) · [cargo-semver-checks 作者的 2025 年回顾](https://predr.ag/blog/cargo-semver-checks-2025-year-in-review/) · [Package Calculus v5](https://arxiv.org/abs/2602.18602v5)

### 两条依赖路径的复验

2026-12-13 · [SUNB-15](https://multica.ai/sunbit/issues/01a25588-ee18-770e-b631-f468aee58d6b)。从 `a5f20bff` 跟踪的 14 个工程读取原锁，用 `bit deps --json --tests` 检查应用和测试依赖。13 份锁为格式 1，1 份为格式 3。所有外部依赖都是路径包。例如 `packidx`、`packwhere` 和 `packstat` 各自引用 `packindex`，没有在同一工程中独立要求两个版本。

**保留根清单选版规则。** 下面是合成的双路径实验。应用经 `bridge`、测试经 `helpers` 导入同一个 `demojson`。两条路径取自真实的 `bit deps` 输出，分别按作用域还原。独立约束来自[测试输入](../../test/project_constraints.tsv)的两列，只有[回归脚本](../../test/project_upgrade.py)读取它们。现行清单和源码导入语法不支持各包分别声明版本范围。

在同一个本地 Git 索引提交上，脚本为 `1.4.0` 和 `1.6.0` 分别生成精确锁。每项需求单独写入隔离工程的根清单，用 `bit check --locked --offline` 查询当前锁能否满足它。只有明确指向 `demojson` 的过期锁诊断才算不匹配。对两边都通过的版本求交集，不自动升级。不同注册表即使包名和版本相同，也会在合并应用与测试来源时被拒绝。

从仓库根目录运行以下命令。保留目录必须是新路径，内含示例、两个本地 Git 仓库及缓存。若只想运行回归并自动清理临时文件，去掉 `--keep-constraints` 及路径即可。

```sh
bit="$PWD/build/bit"
work="$(mktemp -d)/case"
python3 test/project_upgrade.py --exe "$bit" --keep-constraints "$work"
app="$work/示例 app"
"$bit" deps --project "$app/custom.project" --json --why demojson
"$bit" deps --project "$app/custom.project" --json --why demojson --tests
(
  export SUNBIT_HOME="$work/home" SUNBIT_CACHE_DIR="$app/local cache"
  export GIT_ALLOW_PROTOCOL=file GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
  "$bit" check --project "$app/custom.project" --locked --offline
  "$bit" upgrade demojson --project "$app/custom.project"
)
```

脚本验证六组输入并返回 0。以下两行是脚本输出，行号指向测试数据。实验索引只有两个版本，因此共同候选 `1.6.0` 只说明它在这份索引上满足两项声明。

```text
project_constraints.tsv:3  application -> bridge -> demojson 1.4.0 | tests -> helpers -> demojson ^1.6.0 | candidates: none
project_constraints.tsv:4  application -> bridge -> demojson ^1.4.0 | tests -> helpers -> demojson ^1.6.0 | candidates: 1.6.0
```

最后一条 `bit upgrade` **预期返回 1**。保留工程的根清单为 `^1.4.0`，原锁为 `1.4.0`。升级预览对 `1.6.0` 的检查和构建通过，JIT、原生都在 `tests/depth_test.goose` 中拒绝深度 32。没有采纳 ID，原清单和原锁不变。另一个隔离用例用 `^2.0.0` 触发真实的选版失败并核对旧锁字节与修改时间。

**适用边界。** 单个包的两项固定需求可以比较候选集合。若今后不同版本本身引入不同的依赖，某个局部选择可能令下游无解。到时应保留实际依赖图，再评估跨包回溯和冲突推导。[Cargo 0.91.0 解析器](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/reference/resolver.md) 与 [PubGrub 0.3.0 推导树](https://docs.rs/pubgrub/0.3.0/pubgrub/) 提供了这两类参考。[Go 最小版本选择](https://research.swtch.com/vgo-mvs) 假设最低版本需求，无法直接表达这里的精确固定和范围上界。实验依照 [Package Managers à la Carte v5](https://arxiv.org/abs/2602.18602v5) 区分约束满足和选择策略，复用现有驱动，不增加求解器依赖。

**验证范围。** 使用 [`snapshot-039c79b` 下载件](https://github.com/gfushilu07-arch/sunbit/actions/runs/49072606464) 运行本次新增的测试脚本，macOS arm64、macOS x64（Rosetta）、Windows x64（MSVC）和 Linux x64（Ubuntu 22.04 WSL）六组结果一致。macOS arm64 另跑完整升级、注册表、依赖查询、离线导出和独立 LSP 回归，格式 1、2、3 的原锁均可离线重建。这里记录的是用已有二进制复验，未生成新候选。

## 隔离预览与显式采纳

[SUNB-47](https://multica.ai/sunbit/issues/01a26975-ae3c-782c-bbe6-e909045b6ae3) 基于 `35df2e10`，面向已有根清单和锁的单包升级。[命令与适用范围](../packages.md#previewing-one-dependency-update) · [驱动实现](../../src/project_upgrade.h)

[Cargo 0.91.0](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/cargo_update.rs#L170-L183) 在解析后报告变动，dry run 跳过写锁。[uv 0.9.5](https://github.com/astral-sh/uv/blob/0.9.5/crates/uv/src/commands/project/lock.rs#L355-L391) 让预览和写入共用解析器。[Go 1.25.0](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modload/init.go#L1871-L1886) 在文件锁内检查读入时的原文，拒绝覆盖并发编辑。Sunbit 沿用已有的 Git、编译器和原生工具链，以独立工程副本复用 `bit lock --update` 和项目测试，无需增加另一套选版器或引入包管理器运行时。

1. 先用原锁说明目标包的来源和生产、测试两条路径。复制工程及当前清单已声明且存在的外部路径目录，让新版本能首次引入这些依赖。源码直接声明的路径沿用原锁位置，跳过 Git 元数据、写锁协调文件和当前缓存。拒绝链接、特殊文件、位于工程外的入口和包含整个工程的祖先目录包。临时目录放在用户选定的缓存盘中。
2. 用原清单在副本中重新选择一个 Git 或注册表依赖，展示旧、新提交与版本，并逐作用域列出额外变动的节点和边。根清单未授权的新传递依赖仍会报错。随后离线运行检查、原生构建及 JIT 与原生两套测试。一套测试断言失败时继续跑另一套。两套使用不同目录，避免生成的相对路径文件影响另一次测试。没有用例就显示未验证，不提供采纳 ID。
3. 对包名、清单原文、原锁和完整候选锁逐段加字节长度，调用 [Git hash-object --no-filters](https://git-scm.com/docs/git-hash-object) 生成比较用 ID，不写入 Git 对象库。ID 便于核对选择，不能证明代码来源可信。显式采纳时重新解析，ID 一致才按当前源码重跑验证。最后取得 `.bit.lock.guard`，重新核对测试列表、已复制的源码及构建配置、原清单和锁字节，调用现有的同目录原子替换。网络访问与测试期间不占用原工程写锁。未使用协调文件的外部编辑器仍应避免在最终替换瞬间保存。
4. 正常退出回收副本和工程专用的构建产物，复用共享 Git 检出与运行时缓存。强制终止后可能遗留工作目录和仍在运行的子进程。重试使用新目录，旧子进程只持有副本，不能代替驱动发布锁。副本没有限制测试进程的系统权限，运行前需信任项目、依赖与构建脚本。

执行 `python3 test/project_upgrade.py --exe build/bit`。用例覆盖上表反例、撤回 1.6.0 后验证 1.5.0、标签移动、离线缺包、测试缺失、原清单或锁被并发编辑、终止采纳进程后重试、新增和迁移外部路径包、等待写锁期间修改源码、传递包授权和失败位置。Windows 另验证诊断经两层子进程转发后保持原有换行，按 [MSVC 的流模式说明](https://learn.microsoft.com/en-us/cpp/c-runtime-library/reference/setmode?view=msvc-170) 在转发期间切换为二进制并恢复。

## 依赖声明增删与中断恢复

[SUNB-48](https://multica.ai/sunbit/issues/01a26975-e6fb-7169-afce-ae9846659865) 从 `ec1145e5` 开始，沿用清单、锁格式 1 至 3。[用法](../packages.md#adding-and-removing-dependencies) · [编辑与恢复](../../src/project_edit.h) · [端到端用例](../../test/project_edit.py)

### 对照与选择

| 参考实现 | 取舍 |
| --- | --- |
| [Cargo 0.91.0 的 cargo add](https://github.com/rust-lang/cargo/blob/0.91.0/src/cargo/ops/cargo_add/mod.rs#L35-L43) 使用可编辑的 TOML 清单 | Sunbit 清单已有独立语法。让已有解析器记录值与分隔符的字节范围，只替换要变动的词法单元，保留注释、原换行与 BOM，无需引入 TOML 依赖。 |
| [uv 0.9.5 的 add](https://github.com/astral-sh/uv/blob/0.9.5/crates/uv/src/commands/project/add.rs#L659-L709) 在中断和错误路径使用快照回退 | 直接结束进程时无法依靠清理回调。在内存中解析候选，尽量缩短磁盘上两个文件不同步的时间。 |
| [Go 1.25.0 的 modload](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modload/init.go#L1871-L1886) 在写文件前比较旧内容，[SQLite 单文件回滚日志](https://www.sqlite.org/atomiccommit.html#the_rollback_journal) 保存恢复所需的原始信息 | 复用 `.bit.lock.guard` 和同目录原子替换。必须更新两个文件时记录新旧字节，恢复只针对同一清单旁的 `bit.lock`。这里没有数据库引擎，也不提供跨文件的瞬时原子读取。 |

[锁文件设计研究 v3](https://arxiv.org/abs/2505.04834v3) 与 [Andrew Nesbitt 的格式取舍分析，2026-01-17](https://nesbitt.io/2026/01/17/lockfile-format-design-and-tradeoffs.html) 提供了比较声明、选版结果和可审阅差异的视角。Sunbit 保留用户输入的精确版本。只有显式的 `^` 和 `~` 参与范围选择。选中更高的版本仍需由项目测试验证行为。

### 读写顺序与边界

1. 保存原始清单和可缺失的锁。校验原清单后进行局部编辑。增加路径或固定 Git 修订沿用格式 1，注册表至少需要格式 2，测试授权和范围至少需要格式 3。移除时保留共享的索引别名和格式号。
2. 重新读取内存中的清单，复用 `ResolveProjectGraphs` 及现有锁定选择。未导入的普通包只写入声明，不查询远端。测试授权本身是测试图的根。移除时还要用候选图解析实际测试入口，避免删除授权后漏掉真实引用。根据当前解析的首次导入路径报告位置和链。这里只解析依赖，不执行测试或改写源码。
3. 取得工程写锁后重新核对清单、原锁及读过的源码，移除时还要复核测试列表。若锁字节不变，只替换清单。否则先完整写入 `.bit.edit.pending`，再依次原子替换锁、清单，最后删除记录。网络访问不占用工程写锁。
4. 日志包含以 NUL 结尾的六段原始字节，依次为 `sunbit-edit-v1`、清单文件名、旧清单、新清单、旧锁、新锁。有效输入不包含 NUL，旧锁空段表示原本无锁。读者发现记录时提示重试。写进程正常返回错误会撤销自己的锁变动。
5. 强制中断后，使用同一清单执行 `bit lock --recover`。旧清单配新锁时还原旧锁或移除本次新建的锁。原配对或已完整替换的配对只清除记录。内容不匹配、日志不完整或选错清单时保留现场并停止。编辑器没有参加写锁，最终替换瞬间仍要避免外部并发保存。进程被杀时可能留下同目录的临时文件。

用 `python3 test/project_edit.py --exe build/bit` 在两个独立工程验证声明、删除、固定版本与范围、测试隔离、LSP 跳转、冷缓存填充后离线原生构建。回归还覆盖改动清单、锁或源码时的并发拒绝，第二次替换失败，以及发布前、仅锁更新和整对更新三种恢复状态。Windows 通过打开清单阻止第二次替换，观察到新锁后终止写进程，再执行本地恢复。

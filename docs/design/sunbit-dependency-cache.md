# Sunbit 0.1 依赖缓存、磁盘选择与版本验证

2026-12-12。源码基线 `0275ef39d204d49d7a09d2667176a7166b47862f`。普通检出优化和 Windows 中文路径修复已集成到本地编译器，独立缓存盘、无 Git 快照和升级预览仍是提案。开发顺序和状态见 [Sunbit 开发路线图](https://multica.ai/sunbit/projects/7634060e-9eb7-403a-939a-b561f0a35fe2?tab=issues)。现行命令见[包指南](../packages.md)。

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

### 独立缓存目录提案

**拟议接口。** 保留 `SUNBIT_HOME` 和默认的用户主目录 `.sunbit`。统一计算缓存根，按下列顺序取第一项有效配置。

1. 当前进程显式设置的 `SUNBIT_CACHE_DIR`。
2. 由 `bit cache dir --set PATH` 持久保存的用户选择，存入当前 Sunbit 主目录下单独的设置文件，避免旧工具链拒绝未知配置键。
3. 当前 Sunbit 主目录。未配置时沿用原来的磁盘布局。

`bit cache dir` 显示实际目录、设置来源与环境变量覆盖情况。`--reset` 只清除持久选择。显式设置的盘不可用、目录不可写或容量不足时报告实际路径和原因，禁止静默写回系统盘。设置使用绝对路径，写入前先检查目标，原子更新用户设置。

`pkg/`、`build/`、`toolchain/` 缓存跟随选定根目录，用户配置仍由 `SUNBIT_HOME` 定位。CLI、LSP、测试子进程、索引、运行时对象和原生依赖使用同一个路径解析入口。工程清单和锁不保存机器缓存路径。`bit toolchain --json` 保留 `home`，另报实际缓存路径及其来源。检查现有 JSON 消费端能读取新增字段。[测试子进程](../../src/project_test.h) · [原生包](../../src/native.h) · [构建目录](../../src/build.h) · [Go 的 GOMODCACHE](https://go.dev/ref/mod#module-cache) · [Cargo 环境变量](https://doc.rust-lang.org/cargo/reference/environment-variables.html)

**换盘与回退。** 第一版切换设置时保留旧目录。可联网时按锁重新获取。离线搬迁时，在没有写入者的情况下复制完整的 `pkg/` 到空目标，保留符号链接和子模块结构，切换后用原锁离线验证。构建缓存及编译器探测缓存由目标盘重新生成。验证失败时切回原根且保留原数据。跨盘复制和空间不足要单独演练，临时文件与最终发布目录放在同一文件系统。验收包括盘符、挂载点、中文、空格、只读、磁盘移除、空间不足与两工程共享，覆盖 Windows 原生、Linux 和 macOS。

## 再评估无 Git 的热检查

[SUNB-45](https://multica.ai/sunbit/issues/01a26963-3e82-7e01-beab-e80251d0e5c0) · 中优先级 · 依赖 SUNB-43、SUNB-44

若跨机器离线交付或多包校验仍有明显成本，试验只读源码快照。先对固定提交和递归子模块做完整验证，再按规范化相对路径、文件类型、可执行位、源码内容、符号链接目标和子模块身份生成版本化摘要。定义跨平台文件名、换行和检出过滤规则，无法保证可复现的包先保留 Git 路径。需要读取 `.git` 的原生构建也保留原路径。

来源、提交和快照摘要由明确升级的锁记录。校验时从实际文件集合重新计算，与锁中的预期值比较。缓存目录里的清单和时间戳只能辅助定位。旧锁沿用原 Git 验证，日常命令不得暗中改锁。导出摘要与快照的发布都要能经受并发和写入中断。[Go 1.25 的校验实现](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/modcmd/verify.go) · [Cargo 1.90 的目录来源](https://github.com/rust-lang/cargo/blob/rust-1.90.0/src/cargo/sources/directory.rs)

目标是支持快照的包在已缓存、断网、隐藏 Git 时仍可运行检查、JIT、原生构建、测试和 LSP，直接 Git 调用为零。加入等长改写后恢复时间戳、额外文件、篡改缓存清单、子模块变化和换盘的回归。比较 CPU、冷启动、热检查、磁盘常驻和迁移峰值。对容量紧张的用户，避免长期同时保留完整 Git 检出、归档和同一份展开源码。

## 选版与兼容性分开验证

[SUNB-15](https://multica.ai/sunbit/issues/01a25588-ee18-770e-b631-f468aee58d6b) · 多约束解析仍以真实冲突工程为启动条件

当前格式 3 由根清单声明版本需求，普通 `bit lock` 保留满足声明且来源一致的旧选择。首次选择或 `bit lock --update 包名` 会根据索引选版。工程模式的检查、构建、测试和缓存换盘只消费锁定结果。将来若加入快捷加包命令，建议用户输入 `1.4.0` 时保持精确版本，显式写出 `^`、`~` 才采用范围。[现行规则](sunbit-host-bundles-and-package-scopes.md#包版本如何选择) · [复用旧锁](../../src/project_lock.h)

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

现有显式更新成功解析后会写锁，应用行为要另跑测试。拟议的升级预览可在隔离副本中生成候选锁，报告版本、来源、提交和受影响的依赖链，再执行应用测试及相关平台的原生 ABI 检查。验证失败保留工程原锁；通过也只说明所跑用例覆盖的行为。应用层面的兼容性不能从版本号直接推断。[Go 兼容性指南](https://go.dev/blog/module-compatibility) · [Go 生态实证研究](https://arxiv.org/abs/2309.02894) · [cargo-semver-checks 作者的 2025 年回顾](https://predr.ag/blog/cargo-semver-checks-2025-year-in-review/) · [Package Calculus v5](https://arxiv.org/abs/2602.18602v5)

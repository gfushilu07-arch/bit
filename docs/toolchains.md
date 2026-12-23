# 选择、安装和回退 bit 工具链

[安装试点 SUNB-152](https://multica.ai/sunbit/issues/SUNB-152) · [四平台交付 SUNB-119](https://multica.ai/sunbit/issues/SUNB-119) · [随应用交付的文件](app-package.md)

## 从一个工程开始

拿到完整包时，可以直接解压并运行其中的 `bit`。保留旁边的标准库和运行时目录。仅在需要并存多个工具链或固定工程版本时使用仓库内的 [bitup.py](../scripts/bitup.py)。它只用 Python 3.10 及以上版本的标准库。源码仓库提供启动器，历史下载件内的原生 `bit` 仍负责环境探测。

1. 从[四平台验收记录](design/sunbit-v1-review.md)选择主机对应的工具链。下载 GitHub Actions 产物，先解开外层 ZIP。保留内层的 `sunbit-snapshot-…-平台.tar.gz` 或 `.zip` 及原文件名。Windows x64、Linux x64、macOS arm64 和 macOS x64 分别安装。Mac 上按运行 Python 的架构选包。
2. 从可信的验收记录取得内层文件的 SHA-256。设置 `ARCHIVE` 和 `SHA256`。可以把 `ARCHIVE` 换成指向同名文件的 HTTPS 地址。安装器只接受本地文件、HTTPS 与回环 HTTP 测试镜像。不会从工程配置推导下载地址。
3. 在检出目录运行下面的命令，或把单文件脚本复制到工作目录。示例只调整当前终端的 PATH。

```sh
python3 -I scripts/bitup.py setup
export PATH="$HOME/.bitup/bin:$PATH"
bit toolchain install "$ARCHIVE" --sha256 "$SHA256"
bit toolchain show
bit version
bit toolchain --json
```

Windows PowerShell 使用以下命令。环境变量使用本次下载对应的实际路径和摘要。

```powershell
py -3 -I scripts/bitup.py setup
$env:Path = "$HOME\.bitup\bin;$env:Path"
bit toolchain install "$env:ARCHIVE" --sha256 "$env:SHA256"
bit toolchain show
bit version
```

`setup` 写入专用目录 `~/.bitup/bin`，不会更改 shell 配置或系统设置。通过 `BITUP_HOME` 指定其他绝对路径时，在安装和运行时保持同一设置。使用 `command -v bit` 或 `Get-Command bit` 核对启动器位置。无需设置 PATH 也能把示例中的 `bit` 换成 `python3 -I scripts/bitup.py`。Windows 需要逐字传递复杂参数时，可直接运行 `py -3 -I "$HOME\.bitup\bin\bitup.py"` 并附上参数，绕开 `cmd.exe` 的元字符处理。

## 工程与机器分别选择版本

首次安装会设置用户默认值。后续 `install` 让另一版本共存，`update` 在安装并试运行成功后才切换默认值。`list` 每行输出一条安装记录，`show` 输出实际生效的工具链、摘要、字节数和选择来源。以 `snapshot-949caaa` 和新一代快照为例，`NEXT_ARCHIVE`、`NEXT_SHA256` 对应另一个完整包。

```sh
bit toolchain use snapshot-949caaa
bit toolchain update "$NEXT_ARCHIVE" --sha256 "$NEXT_SHA256"
bit toolchain list
bit toolchain rollback
bit toolchain rollback
cd path/to/project
bit toolchain pin snapshot-949caaa
bit toolchain show
bit check --locked --offline
bit toolchain unpin
```

- `use ID` 改用户默认值。`rollback` 交换上一次与这一次的默认值。工程固定版本仍然优先。它们不还原应用数据或源码。在 macOS 和 Linux 上，如果目标版本的 `bit` 缺少执行权限，选择或回退会报错并保留原默认值。请检查安装目录的执行权限和所在卷的挂载选项。
- `pin ID` 在当前目录写入仅含版本号的 `bit-toolchain`。从当前工作目录向上寻找最近的固定文件。进入子工程后可覆盖父工程的选择，`unpin` 仅移除当前目录的固定文件。`--project` 仍由编译器解释，使用其他工程的固定值前请切换到其目录。找不到指定版本会报错，绝不静默切换。可将固定文件提交给同事。
- `bit.lock` 固定项目依赖。工具链管理器不改写它。换机时同时带上源码、路径包、原锁和所需的缓存或 [vendor 目录](packages.md#exporting-locked-sources)。先安装对应版本，再运行 `bit check --locked --offline` 和 `bit build --locked --offline -o app`。构建原生应用还需要宿主 C 工具链。
- `uninstall ID` 仅限非当前默认、非上次默认的受管安装。先将改过的示例等文件另存为独立工程，安装目录有增删改动时会拒绝移除。卸载前停止使用该版本的进程。管理器不会扫描磁盘寻找引用此版本的其他工程，其他工程下次运行时会指出缺少的版本。保留旧版时请备份安装归档及可信摘要。

如果只安装了两个版本，且已确认无需一步回退，可先用 `forget-rollback ID` 解除上次默认版本的保护。该命令只清除回退记录，保留文件、工程固定值和当前默认值。参数必须与上次默认版本一致。清除后，下一次切换默认版本前无法使用 `rollback`。以下示例假定升级前的版本是 `snapshot-949caaa`。

```sh
bit toolchain forget-rollback snapshot-949caaa
bit toolchain uninstall snapshot-949caaa
```

## 分发范围与验证

完整包带示例、文档和包资源。精简包保留编译器、标准库、TinyCC、异步运行库及许可文件，版本标识在快照号后加 `-minimal`。参见[精简范围](minimal.md)。使用完整包验收的工程须另外检查它依赖的可选模块。安装统计按解包归档中的普通文件求和，排除管理器元数据、系统 SDK 及构建缓存。

试用 `snapshot-49df6ca` 精简版时，从[四平台试用作业](https://github.com/gfushilu07-arch/bit/actions/runs/51311291575)下载名为 `minimal` 的产物。解开外层 ZIP，把本机对应的 `sunbit-minimal-snapshot-49df6ca-平台` 归档路径填入 `ARCHIVE`，保留扩展名。在[四平台结果表](trial-results.md#日志工具自动试用)中打开同一平台的“详细记录”，用 `install.builder.small_sha256` 填写 `SHA256`，再运行上面的安装命令。完整包和精简包的摘要不同。两者可并存，运行 `bit toolchain use snapshot-49df6ca-minimal` 切换默认版本。

镜像可以离线复制相同归档。安装先在目标文件系统写入临时目录，核对外部摘要、成员类型和路径、关键组件、编译器架构与版本，再从空缓存执行 `init` 和 `run --locked --offline`。成功后才改名并原子替换默认配置。摘要验证依赖可信的来源，不提供发布者签名。GitHub Actions 下载需要登录，也有保留期。免登录的持久分发可使用不可变版本路径、独立签名索引与保留旧包的对象存储，本轮未开启公共镜像或无人值守更新。

[四目标工作流](../.github/workflows/trial.yml)从 [release_preview.py](../test/release_preview.py) 取已验收的版本与摘要，在 Linux 上重复打包两次。完整包和精简包由 [minimal_inventory.py](../test/minimal_inventory.py) 独立逐文件比对。每个目标的构建机演练本地安装、回环镜像下载、损坏和截断、双版本选择与回退，并移交旧版 `packidx` 和原锁。第二个作业先验证应用，再安装精简工具链，重建并与 Git 生成的索引逐项核对。测试回环镜像与 `--offline` 模式，不模拟拔网线。

```sh
python3 -B bench/toolchain_size/package.py --assets full --out minimal --version "$VERSION"
python3 -B test/toolchain_install.py build --assets kits --home "$PWD/test-home" --out handoff
python3 -B test/toolchain_install.py verify --assets kits --input handoff --out verify.json
```

`full` 包含四个完整内层归档。`kits` 包含本机的两个完整归档和一个新精简归档。`test-home` 为新路径，`handoff` 在第二台主机上使用第一台移交的原件。

## 设计依据

- [rustup 1.28.2 的选择规则](https://github.com/rust-lang/rustup/blob/1.28.2/doc/user-guide/src/overrides.md)按目录距离处理工程覆盖。本试点保留工程文件和用户默认值两层，避免工程间的隐式切换。
- [Go 1.25.0 的工具链选择](https://github.com/golang/go/blob/go1.25.0/src/cmd/go/internal/toolchain/select.go)和 [Russ Cox 的设计说明](https://go.dev/blog/toolchain)将工具链切换与兼容性结合。bit 预览版尚无版本范围保证，采用精确版本和显式下载。
- [Python tarfile 解包过滤](https://docs.python.org/3/library/tarfile.html#extraction-filters)提示解包可能只完成一部分。这里限制普通文件和目录，统一 ZIP 与 tar 的路径规则，不在生效目录直接解包。[download-artifact v4](https://github.com/actions/download-artifact/blob/v4/README.md)提供按工作流编号取件的接口，仍须逐项验证原始归档。

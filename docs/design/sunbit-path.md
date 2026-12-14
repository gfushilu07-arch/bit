# Sunbit 路径文本与工程路径

2026-12-14 · [SUNB-67](https://multica.ai/sunbit/issues/01a26e9e-a0ea-7466-9700-fb39d0220f22) · [标准库接口](../stdlib.md#path) · [实现](../../stdlib/path.goose)

## 同一个应用里的两种路径

对 `projtest`，扫描时打开的是本机上的目录，报告中保存的是从扫描根开始的相对名称。例如 Windows 上收到 `E:\工作 区/suite` 时，打开子目录可以使用反斜杠，报告仍写 `a/bit.project`。在 POSIX 上，目录名 `a\b` 是一整个名称。把其中的反斜杠换成斜杠会让测试进程进入另一个目录。

[目录队列](../../examples/projtest/main.goose)只保存用 `/` 连接的相对字节串。遍历顺序仍然是广度优先，同级按名称字节排序，只进入目录类型的条目。每次访问文件系统时用 `path::join(root, relative)` 从原始根生成主机路径。将名称加入队列或报告时显式使用 `path::Style.Posix`，不重新编码已有字节。报告继续用 `project_base64` 保留非 UTF-8 名称。

驱动在宿主路径上只识别本机分隔符。`bit test --project`、读取清单、计算工作目录等入口必须一致。清单内声明的相对路径与 `bit test` 的单文件选择器继续接受两种分隔符，锁内使用 `/`。原有 `bit init` 对含字面反斜杠目录的限制和 `tests/` 下单个测试文件的命名限制保持不变。受影响的是以前把 POSIX 上的反斜杠当作目录分隔符传给 `--project` 的命令，层级分隔符应改为 `/`。

## 接口与取舍

- 默认 `native()` 只向运行时查询目标程序使用的路径语法。`gs_os_windows_paths` 由编译目标的 `_WIN32` 决定，不读取当前目录、环境变量或磁盘。其余实现使用 Sunbit 的字节切片和构造器。
- `join` 接受完整基址和相对后缀。两边都通过检查才写入新缓冲区。空后缀保留基址，空基址接受相对名称，两边都空也成功。绝对后缀、带盘符的后缀和含零字节的输入失败并返回空结果。已有的分隔符保留原样。`C:` 加 `a` 得到 `C:a`，不会意外变成盘根路径。
- `file_name`、`parent` 和 `split` 都借用输入。切分时忽略尾部分隔符，保留根和盘符，根本身没有父目录或文件名。`a` 有合法的空父目录。POSIX 的前导斜杠序列原样保留。Windows 的 `C:`、`C:\`、`\` 和 `\\server\share` 各自构成不可继续拆分的前缀。缺少服务器或共享名的双分隔符前缀、设备命名空间及盘符之外的冒号不在支持范围内。
- POSIX 仅将 `/` 当作分隔符，并接受非 UTF-8 字节。Windows 校验 UTF-8 并接受混用的分隔符。`utf8::valid` 与 `each_utf8` 使用同一个解码循环，前者遇到首个错误即失败，后者仍按最大有效子序列输出替换字符。输入本身编码的 U+FFFD 合法。`projtest` 不再构造一份重编码数组比较内容。
- `.`、`..` 仅是文本组件。该接口不折叠点段、不解引用链接、不判定最终位置，也不保证名称符合卷上的全部约束。打开文件时仍以操作系统的返回值为准。

### 调研依据

[Go 1.25 的 Windows join](https://github.com/golang/go/blob/go1.25.0/src/path/filepath/path_windows.go#L69)单独处理盘符后的分隔符，[CPython 3.14 的 splitroot](https://github.com/python/cpython/blob/v3.14.0/Lib/ntpath.py#L172)分开表示卷、根和剩余部分。这里借鉴前缀判断，在原字节串上保留根的结束位置，避免先替换整条路径。[Rust 1.90 的 Path](https://github.com/rust-lang/rust/blob/1.90.0/library/std/src/path.rs#L2457)用视图返回父路径。Sunbit 也让切分结果借用输入，拼接则交付独立数组。Rust 允许绝对后缀替换基址。Sunbit 的目录扫描器需要发现错误的子路径，遇到绝对后缀时会返回失败。实现没有引入外部依赖。

[Go 团队 2025 年的文件系统文章](https://go.dev/blog/osroot)讨论点段和符号链接对路径解析的影响。[SibylFS 论文](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/102-ridge.pdf)将路径解析和文件操作的行为分开建模。测试相应拆为纯文本和真实文件系统两层。[WG21 P3904R0](https://www.open-std.org/jtc1/sc22/wg21/docs/papers/2025/p3904r0.html)是关于无损路径格式化的提案。Sunbit 沿用现有 Windows UTF-8 接口及 POSIX 原始字节报告，未引入 WTF-8 编码。

## 验证与迁移

`path` 需要与源码配套的运行时。使用同一构建的 `bit`、标准库和运行时，原有工程清单及锁无需迁移。旧候选仍应配合它原有的标准库和 `projtest`。

```sh
build/bit doc --std path join
build/bit run test/stdlib/stdlib_path.goose
build/bit check --project examples/projtest/bit.project --locked --offline
python3 test/dir_entries.py --exe build/bit
python3 test/projtest_cli.py --exe build/bit
python3 test/project_cli.py --exe build/bit
python3 test/project_test_cli.py --exe build/bit
python3 test/project_lock.py --exe build/bit
python3 test/project_lsp.py --exe build/bit
python3 test/project_doc.py --exe build/bit
```

[词法矩阵](../../test/stdlib/stdlib_path.goose)在每台机器上覆盖两种语法和字节所有权。[借用负例](../../test/errors_tc/path_component_escape.goose)必须拒绝从局部数组返回文件名。真实文件用例在 Windows 覆盖带盘符的混合分隔符、中文、空格和目录联接，在支持原始名称的 POSIX 卷覆盖非 UTF-8、反斜杠、排序和链接。UNC 用例仅作文本切分和拼接，不需要网络共享。

### 2026-12-14 复验

macOS arm64（Clang）、Windows x64（中文版 MSVC）和 Ubuntu 22.04 WSL x64（GCC）使用同一份运行时源码，标识为 `268dbc0a6f4f`。三端均通过路径、UTF-8 解码、目录枚举和 `projtest` 的 JIT 与原生 `-O0/-O2` 对照，借用负例、命令行路径、工程清单与锁、测试选择、独立 LSP 和 `bit doc` 回归也通过。WSL 在 Linux 文件系统上实际创建了非 UTF-8 工程名和测试文件名。macOS 本地打包后，用包内的 `projtest` 验证 SQLite 工程，结果为两项通过。此次未生成托管候选。

### 2026-12-14 源文件名复审

在 POSIX 上，编译 `one\two.goose` 时，原先的 `src_file()` 返回 `two.goose`，`embed_file("data")` 会选中同目录下的 `one\data`。默认构建目标也会与 `two.goose` 的产物重名。对照 [Go 1.25 filepath](https://github.com/golang/go/blob/go1.25.0/src/path/filepath/path.go#L5) 和 [CPython 3.14 posixpath](https://github.com/python/cpython/blob/v3.14.0/Lib/posixpath.py#L86)，驱动、源码位置、嵌入资源和 JIT 栈统一按宿主分隔符取目录及文件名。POSIX 上依赖旧截断结果的脚本可以用 `bit build -o` 显式指定产物名称。Windows 保留两种分隔符。

复验时还发现重复生成内容相同的运行时头文件会导致下一次构建重新编译驱动。参照 [CMake 4.1 configure_file](https://cmake.org/cmake/help/v4.1/command/configure_file.html)，生成器在内容相同时保留时间戳。内容有变时复用缓存设置的同目录临时文件写入和替换逻辑，检查写入、关闭和替换结果。[命令行回归](../../test/cli_paths.py)在隔离目录核对同名资源、原有相邻程序、重复生成、修复过期内容和替换失败后的清理。

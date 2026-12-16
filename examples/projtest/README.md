# projtest

当前源码需要带 [`path` 标准库](../../docs/stdlib.md#path) 的 `bit` 和配套运行时。调用系统时使用本机路径语法，报告里的工程层级统一以 `/` 分隔。POSIX 目录名中的反斜杠是名称的一部分。原有工程无需更新 `bit.lock`。

`projtest ROOT ABSOLUTE_BIT [--timeout-ms N] [--file-timeout-ms N]` 在源码目录中寻找 `bit.project`，使用指定的 `bit` 逐个执行锁定、离线的工程测试。构建这个工具需要提供 `each_dir_entry` 和 `process::run_managed` 的 Sunbit 工具链。

```sh
bit build --project examples/projtest/bit.project --locked --offline -O2 -o projtest
./projtest ./projects "$(command -v bit)" > results.json
```

Windows 使用 `-o projtest.exe`，在 PowerShell 中运行 `./projtest.exe .\projects (Get-Command bit -CommandType Application).Source`。标准输出是 JSON 数组，诊断和子进程的标准错误写到标准错误流。

工具先扫描整棵目录树，再启动第一个测试。广度优先枚举目录，同级条目按名称字节排序。目录符号链接和 Windows 目录联接会被跳过。每项的 `project` 是相对于 ROOT 的清单路径，`report.tests[].path` 则相对于该工程。POSIX 上无法表示成 UTF-8 的清单路径使用 `project: null` 和 `project_base64` 保存原始字节。

默认报告使用格式 1。测试文件名沿用 [`bit test --json` 格式 1](../../docs/packages.md#reading-a-json-test-report)。当文件名无法解码为 UTF-8 时，`path` 为 `null`，`path_bytes` 包含整个相对路径的字节，包括 `tests/`。重跑时直接用这些字节作参数，避免把两个不同名称都转换成替换字符。即使某项测试失败，`projtest` 也会保留完整报告中的路径、顺序、退出码和计数。

```json
[{"project":"app/bit.project","status":"exited","code":0,"report":{"format":1,"mode":"run","tests":[{"path":"tests/ok_test.goose","status":"passed","exit_code":0}],"passed":1,"failed":0}}]
```

## 两级时限

每个工程默认有 5 分钟运行时间，文件没有独立时限。两个选项各允许出现一次，顺序不限，取值均为 1 到 2147483647 的十进制毫秒数。

| 参数 | 计时范围 | 到期后 |
| --- | --- | --- |
| `--timeout-ms N` | 每个工程共用 N 毫秒 | 外层 `status` 为 `timed_out`，`code` 为 0，`report` 为 `null`，继续下一个工程 |
| `--file-timeout-ms N` | 每个文件单独计时，包括此次启动 `bit`、检查工程和执行文件 | 文件 `status` 为 `timeout`，`exit_code` 为 `null`，记入失败数并继续 |

只设置工程时限仍然使用格式 1。下面的命令给每个工程 30 秒，每个文件 5 秒，并选择格式 2。工程剩余时间小于或等于文件时限时，先按工程时限处理。

```sh
./projtest ./projects "$(command -v bit)" --timeout-ms 30000 --file-timeout-ms 5000
```

例如第一个文件超时，第二个主动退出 124，最后一个通过。工程测试已完成，外层 `code` 为 1。

```json
[{"project":"app/bit.project","status":"exited","code":1,"report":{"format":2,"mode":"run","tests":[{"path":"tests/a_test.goose","status":"timeout","exit_code":null,"timeout_ms":5000},{"path":"tests/b_test.goose","status":"failed","exit_code":124},{"path":"tests/c_test.goose","status":"passed","exit_code":0}],"passed":1,"failed":2}}]
```

格式 2 需要本次更新的 `projtest` 和支持 `bit test --list --json=2` 的编译器。在 `snapshot-6196c60` 上可用原锁重建新版工具。若指定的编译器不支持格式 2，工具给出升级或移除选项的提示，该工程不生成报告。旧版 `projtest` 仍可按原命令读取格式 1。

启用文件时限后，工程目录下的 `bit.project` 和 `bit.lock` 都须为可读的普通文件。此模式会跳过锁是链接或命名管道的工程并报告失败。工具先列出测试，再为每个文件独立调用一次 `bit test --json=2`。列举时间计入工程时限。每次启动都会重新检查应用，大量小测试的总耗时会增加。工具保留首次列举的文件顺序和路径字节，并在列举及每次执行后核对清单和锁的原始字节。检查失败时丢弃该工程的部分结果。[设计依据和清理验证](../../docs/design/sunbit-projtest-timeouts.md)

每次调用的标准输出和合并后的报告各限 4 MiB，每个工程的标准错误共用 1 MiB。超时或超限时，工具终止同一进程组或 Windows 作业中的进程。主动脱离进程组的程序在回收范围以外。子进程启动错误或 I/O 错误的 `code` 是负的 libuv 错误码。锁无效、工程超时、输出超限或报告格式无效时，保留工程路径和状态，`report` 为 `null`。零测试工程保留空报告，空目录得到 `[]`。所有扫描和测试成功时返回 0，遇到失败返回 1，用法错误返回 2。

可在同一目录直接运行以下命令核对单项结果。工具复用 `bit test` 的报告和锁校验规则。Go 的 test2json 也将测试事件与所属包关联，本工具在每个工程的完整报告外记录其清单路径。[Go 1.25 test2json](https://github.com/golang/go/blob/go1.25.0/src/cmd/test2json/main.go) · [SUNB-36](https://multica.ai/sunbit/issues/01a25f16-99b7-7695-a6b8-d8344fd88463)

```sh
bit test --project ./projects/app/bit.project --locked --offline --json
```

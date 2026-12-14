# projtest

当前源码需要带 [`path` 标准库](../../docs/stdlib.md#path) 的 `bit` 和配套运行时。调用系统时使用本机路径语法，报告里的工程层级统一以 `/` 分隔。POSIX 目录名中的反斜杠是名称的一部分。原有工程无需更新 `bit.lock`。

`projtest ROOT ABSOLUTE_BIT [--timeout-ms N]` 在源码目录中寻找 `bit.project`，使用指定的 `bit` 逐个执行锁定、离线的工程测试。构建这个工具需要提供 `each_dir_entry` 和 `process::run_managed` 的 Sunbit 工具链。

```sh
bit build --project examples/projtest/bit.project --locked --offline -O2 -o projtest
./projtest ./projects "$(command -v bit)" > results.json
```

Windows 使用 `-o projtest.exe`，在 PowerShell 中运行 `./projtest.exe .\projects (Get-Command bit -CommandType Application).Source`。标准输出是 JSON 数组，诊断和子进程的标准错误写到标准错误流。

工具先扫描整棵目录树，再启动第一个测试。广度优先枚举目录，同级条目按名称字节排序。目录符号链接和 Windows 目录联接会被跳过。每项的 `project` 是相对于 ROOT 的清单路径，`report.tests[].path` 则相对于该工程。POSIX 上无法表示成 UTF-8 的清单路径使用 `project: null` 和 `project_base64` 保存原始字节。

测试文件名沿用 [`bit test --json` 格式 1](../../docs/packages.md#reading-a-json-test-report)。当文件名无法解码为 UTF-8 时，`path` 为 `null`，`path_bytes` 包含整个相对路径的字节，包括 `tests/`。重跑时直接用这些字节作参数，避免把两个不同名称都转换成替换字符。即使某项测试失败，`projtest` 也会保留完整报告中的路径、顺序、退出码和计数。

```json
[{"project":"app/bit.project","status":"exited","code":0,"report":{"format":1,"mode":"run","tests":[{"path":"tests/ok_test.goose","status":"passed","exit_code":0}],"passed":1,"failed":0}}]
```

每个工程默认有 5 分钟运行时间。追加 `--timeout-ms 30000` 可把每个工程的总时限改为 30 秒，允许的毫秒值为 1 到 2147483647。这个时限覆盖该工程从启动 `bit test` 到两条输出流关闭的全过程。标准输出上限为 4 MiB，标准错误上限为 1 MiB。超时或输出超限时，工具会终止仍在组内的进程，然后继续下一个工程。主动脱离进程组的程序不在回收范围内。

子进程正常退出时 `code` 是退出码，启动错误或 I/O 错误时是负的 libuv 错误码。超时时 `status` 为 `timed_out`，`code` 为 0。锁无效、子进程超时、输出超限或报告格式无效时，结果保留清单路径和进程状态，`report` 为 `null`。零测试工程保留原始空报告，空目录得到 `[]`。所有扫描和测试成功时返回 0，遇到失败返回 1，用法错误返回 2。

可在同一目录直接运行以下命令核对单项结果。工具复用 `bit test` 的报告和锁校验规则。Go 的 test2json 也将测试事件与所属包关联，本工具在每个工程的完整报告外记录其清单路径。[Go 1.25 test2json](https://github.com/golang/go/blob/go1.25.0/src/cmd/test2json/main.go) · [SUNB-36](https://multica.ai/sunbit/issues/01a25f16-99b7-7695-a6b8-d8344fd88463)

```sh
bit test --project ./projects/app/bit.project --locked --offline --json
```

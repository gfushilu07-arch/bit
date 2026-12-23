# 用 bit lang 写日志过滤器 · Build a log filter

[SUNB-154](https://multica.ai/sunbit/issues/01a2a208-f06a-7736-87a1-413aad6b6c36) · [语言规范 / Language reference](../../sunbit-spec.md) · [Goose 052dc6ff](https://github.com/aardappel/goose/tree/052dc6ff8d749decc0346ee1bb73dc2772385115)

从标准输入逐行读取，只输出以大写 `ERROR` 加一个空格开头的行。[库](levels/levels.goose)比较字节前缀，[应用](logfilter/main.goose)负责读写，[过滤规则](logfilter/logic.goose)决定保留哪些行。

Read standard input line by line. Keep only lines starting with uppercase `ERROR` followed by a space. The [library](levels/levels.goose) compares byte prefixes. The [application](logfilter/main.goose) handles I/O and calls a [filter](logfilter/logic.goose).

## 选择版本 · Choose a toolchain

在仓库根目录开始，按[源码构建说明](../../../README.md#build-from-source-and-explore-examples)生成 `bit`，或解包同平台的新版候选。回退用 [snapshot-949caaa](https://github.com/gfushilu07-arch/bit/actions/runs/49773690542)，下载需登录 GitHub。核对[旧版摘要](../../design/sunbit-v1-review.md#snapshot-949caaa-四平台验收)。保留各版编译器、标准库和运行时的原目录结构。原生构建需要本机 C 工具链。

Start in the repository root. [Build from source](../../../README.md#build-from-source-and-explore-examples) or unpack a recent candidate for the same target. Sign in to GitHub for the [rollback build](https://github.com/gfushilu07-arch/bit/actions/runs/49773690542) and check its [published hashes](../../design/sunbit-v1-review.md#snapshot-949caaa-四平台验收). Keep each toolchain together. Native builds need a system C compiler.

以下是 POSIX shell 示例。换成两个可执行文件的绝对路径。Windows 可直接使用末尾的 Python 流程。
Use absolute paths in this POSIX shell example. On Windows use the Python workflow below.

```sh
ROOT="$PWD"
BIT="$ROOT/build/bit"
OLD=/absolute/path/to/snapshot-949caaa/bit
WORK="$(mktemp -d)"
"$BIT" version
"$OLD" version
cd "$WORK"
"$BIT" init --lib levels
"$BIT" init --with-tests logfilter
```

只用旧版时，将 `BIT` 设为 `"$OLD"`，把最后一条换成 `"$BIT" init logfilter`。下方复制操作会补齐测试。旧版构建去掉 `--profile small`。
With only the old snapshot set `BIT="$OLD"`, replace the last command with `"$BIT" init logfilter` and omit `--profile small` when building. The next copy supplies the missing tests.

## 建立本地依赖 · Add a local dependency

先声明依赖，再写入带 `import levels` 的源码，最后生成锁。添加时提示 `not reachable` 表示模板还没使用这个库。
Declare the dependency, copy in the source that imports `levels`, then lock it. A `not reachable` message during `add` is expected until the import exists.

```sh
(cd logfilter && "$BIT" add levels --path ../levels --offline)
cp -R "$ROOT/docs/trials/logfilter/levels/." levels
cp -R "$ROOT/docs/trials/logfilter/logfilter/." logfilter
"$BIT" test --project levels/bit.project --locked --offline
cd logfilter
"$BIT" lock --offline
"$BIT" check --locked --offline
```

## 复现误报并修复 · Reproduce and fix a false positive

在工作目录的 `logic.goose` 中，把 `"ERROR "` 改为 `"ERROR"`，运行下面的测试。它应退出 1，[第 5 行断言](logfilter/tests/logic_test.goose#L5)发现 `ERRORISH retry` 也通过了过滤。
In your working copy of `logic.goose` change `"ERROR "` to `"ERROR"`. Expect exit 1. The [assertion on line 5](logfilter/tests/logic_test.goose#L5) catches `ERRORISH retry` passing the filter.

```sh
"$BIT" test --locked --offline --json=2
```

恢复空格，再运行。测试应通过，样例应只输出 `ERROR disk`。回退时原样保留两个项目和锁文件。
Restore the space and rerun. Expect a passing test and only `ERROR disk` from the sample. Keep both projects and their lock files intact during rollback.

```sh
"$BIT" test --locked --offline --json=2
printf 'INFO ready\nERROR disk\nERRORISH retry\n' | "$BIT" run --locked --offline
"$BIT" build --locked --offline --profile small -o logfilter
"$OLD" test --locked --offline --native
"$OLD" build --locked --offline -o logfilter-old
"$BIT" test --locked --offline --native
```

## 自动打包与换机 · Automate a clean build and transfer

使用 Python 3 和两个版本。`TARGET` 可选 `macos-arm64`、`macos-x64`、`linux-x64`、`windows-x64`。Windows 请在 Visual Studio 开发者终端用 `python` 和 `bit.exe`，传入实际路径。输出目录须为空。
Use Python 3, both versions and one target from the list above. On Windows run `python` from a Visual Studio developer shell and pass full paths to the two `bit.exe` files. Choose a fresh output directory.

```sh
cd "$ROOT"
TARGET=macos-arm64
python3 -B test/trial_log.py build --exe "$BIT" --previous "$OLD" \
  --target "$TARGET" --out "$WORK/handoff"
```

构建端使用仓库内的 [app_imports.py](../../../test/app_imports.py) 检查原生程序依赖，将系统库名称写入清单。脚本在全新临时目录重做上述流程，用独立缓存依次运行新版、旧版、新版，检查锁文件内容和修改时间。`handoff/build.json` 记录平台、版本、各步耗时、失败断言、修复结果和包摘要。`--offline` 限制依赖解析。需要验证物理断网时先断开网络。

The build host inspects system imports and records them in the manifest. This repeats the exercise in a new temporary directory with separate caches for current, rollback and restored builds. It checks both lock files for changes to bytes or timestamps. `handoff/build.json` records the platform, versions, timings, failing assertion, fix and package digest. `--offline` controls dependency resolution. Disconnect the host to test network isolation.

把 `handoff/` 和同一提交中的 `test/trial_log.py`、`test/release_target.py`、`scripts/package_app.py` 按原相对路径复制到同目标的第二台机器，无需 bit SDK。仅运行可信来源的程序，先通过独立可信渠道核对 `build.json` 的 SHA-256。在包含 `handoff/` 的目录执行下面的命令，将目标值改为构建时的值。

Transfer `handoff/` and the three Python files named above from the same revision, preserving their relative paths. Use another machine with the same target. No bit SDK is required. Run only trusted code and confirm the SHA-256 of `build.json` independently before executing. From the parent of `handoff/`, substitute the build target below.

```sh
python3 -B test/trial_log.py verify --input handoff --target macos-arm64 --out verify.json
```

验证器检查 ZIP 摘要、清单和程序架构，在空 `PATH` 下测试混合换行与中文、空输入、相似前缀、末尾无换行和长行。原机运行只验证迁移到新目录。自动测试不计作真人反馈。

The verifier checks the ZIP digest, manifest and architecture. With an empty `PATH` it tests mixed line endings and Chinese text, empty input, near misses, missing final newline and long lines. Running locally covers relocation only. Automated results do not measure user experience.

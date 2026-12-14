# 公共 Git 注册表的备份、恢复与回退

[SUNB-14](https://multica.ai/sunbit/issues/01a25588-e910-7871-ab01-940c11909ecf) · 2026-12-13 · 离线演练。公共服务尚未部署。

**2026-12-14 更新**　[官方包中心](sunbit-project-packages.md#源码由谁保存和分发)计划仅备份和恢复索引及其信任记录。包作者维护源码，消费者直接取回。恢复索引后应分别报告最后确认的授权与撤回、所测版本的源码可取性。索引恢复成功不保证作者仓库仍然可用。

## 官方索引的同步、切换和恢复

2026-12-14 · [SUNB-80](https://multica.ai/sunbit/issues/01a26eb8-8481-72f9-9039-89992ff91e12) · [副本工具](../../scripts/registry_replicas.py) · [隔离演练](../../test/registry_replicas.py)

GitHub 主索引向 Gitee、GitCode 分别单向提供同一份已确认的 `main`。两个副本站点对消费者只读，禁止互相同步和反向提交。当前工具只读写运营方指定的本地裸仓库，URL 用于标识站点和生成配置示例。平台接入和只读权限仍待 SUNB-14 实测。本轮没有启用快照标签。选版始终要求原站确认。

### 准备和执行

用独立保管的记录提供初始可信提交 `TRUSTED_ROOT`、最后确认的完整 `CHECKPOINT`、确认时的 Unix 秒数 `CONFIRMED_AT`，以及运营方允许的有效秒数 `MAX_AGE`。确认记录须来自已审核的主索引和发布日志，不能取自待验副本或其报告。窗口过期后，重新核对主站和最新授权、撤回再更新记录。主站不可用且没有有效记录时暂停切换。不要用当前时间替换旧记录的确认时间。

`INDEX` 是独立、完整的主索引裸库。首次演练用相同对象格式在两个**新目录**创建空裸库，后续保留原库。每轮为 `BACKUP` 准备一个新的空目录。发布前在两个副本站点单独关闭消费者写权限，复验推送被拒绝。Git bundle 不带接收钩子。只在受控本地目录执行，冻结写入并串行运行。主索引从初始树起仅保存注册表元数据和授权策略。管理员另行保存受审的工具摘要、端点配置、对象格式、确认记录和备份摘要。签名私钥始终单独保管。

```sh
set -eu
INDEX_FORMAT=$(git -C "$INDEX" rev-parse --show-object-format)
for copy in "$GITEE_DIR" "$GITCODE_DIR"; do
  git init -q --bare --template= --object-format="$INDEX_FORMAT" -b main "$copy"
done
python3 -I scripts/registry_replicas.py --index "$INDEX" --origin "$INDEX_URL" \
  --root "$TRUSTED_ROOT" --head "$CHECKPOINT" --confirmed-at "$CONFIRMED_AT" --max-age "$MAX_AGE" \
  --replica "$GITEE_URL" "$GITEE_DIR" --replica "$GITCODE_URL" "$GITCODE_DIR" \
  --sync --backup "$BACKUP/index.bundle" > "$BACKUP/report.json"
```

默认只检查。加 `--sync` 时从主索引生成一份仅含 `refs/heads/main` 的完整 bundle，逐站导入对象，再用检查过的旧提交号更新分支。空库可初始化，已有分支只允许快进，分叉保留原状。单站失败时另一站仍可完成。加 `--backup` 时只写新文件。后续巡检可省略这两个选项并加 `--previous 上次报告路径`，将输出保存到新文件。上次报告只提供历史显示值。

### 读报告和切换

退出码 0 表示所有本地副本都与有效确认点相同。退出码 1 且有 JSON 时，逐项查看 `replicas`。没有报告时先处理主索引、确认记录或文件错误，重新检查全部副本。故障期间可能已有某个副本完成快进。

| 状态 | 判断和动作 |
| --- | --- |
| `current` | `head` 与主站确认点相同，`missingWithdrawals` 为空。只把这些地址列入 `mirrorCommand`。 |
| `behind` | 提交属于主链。查看 `commitsBehind` 和缺少的撤回，例如 `dep@1.4.0`。先同步，再复查。 |
| `missing` | 空裸库缺少快照。核实目标后初始化。 |
| `diverged` | 提交不在确认的主链上。隔离原库，在新目录从主站重建。 |
| `unavailable` | 无法读取、对象不完整、分支或格式错误。查看该站的 `error`。 |

`lagSeconds` 按最早缺失变更的提交时间估算，时钟偏差会影响数值。判断是否同步用提交号和撤回记录。无法判断时返回 `null`。每站 `lastConfirmedAt` 和 `lastConfirmedHead` 记录最近一次本地比对相符的时间和提交。主站确认时间另见 `confirmedAt`。这些时间均不授权客户端选版。

1. 单站故障时，核对另一站的实际只读端点、URL 和提交。用户可在检查 `bit registry mirror list` 后按 `mirrorCommand` 中的参数执行完整 `set` 命令。工具不改路由或导入公钥。HTTP 503 会中止当前请求，修改路由后再试。
2. 两站均失效时，命令为 `null`。原站可用且允许直连时，执行 `bit registry mirror remove --kind index --from "$INDEX_URL"`，再核对 `bit info`。原站无法确认时停止新选版，继续使用已锁定的源码、缓存或 vendor 交付。
3. 验证恢复后的各端点，确认最新撤回均可见，再恢复原路由。报告的 `sources` 固定为 `not-checked`。用一个已知工程和独立空缓存运行 `bit fetch --locked`，单独记录作者仓库或用户配置的源码镜像能否提供该提交。获取失败时保留原锁，不由官方回填源码。

### 仅恢复索引

从独立记录核对备份摘要和对象格式，导入一个全新的裸库，然后核对最后确认点。当前还原过程重放每次签名变更，适合小型演练。

```sh
set -eu
RESTORE=$(mktemp -d)
index="$RESTORE/index.git"
git init -q --bare --template= --object-format="$INDEX_FORMAT" -b main "$index"
git -C "$index" bundle verify "$BACKUP/index.bundle"
git -C "$index" fetch --no-tags "$BACKUP/index.bundle" refs/heads/main:refs/heads/main
python3 -I scripts/verify_registry_restore.py --index-only --index "$index" \
  --root "$TRUSTED_ROOT" --head "$CHECKPOINT" --confirmed-at "$CONFIRMED_AT" --max-age "$MAX_AGE"
```

成功时输出 `index only, sources NOT verified`。旧备份、分叉、错误起点、未来或过期的确认记录都会失败。恢复后按上面的步骤重新核对两个只读端点。组织若自愿保存全部源码，按下文使用默认模式和 `--source`，缺少任何所需提交都会失败。两种模式不能混用。

### 副本对象范围与复审核对

2026-12-14 复审发现，Git 完整性检查可以接受一个包含无关源码对象的健康裸库。现在对专用副本和 `--index-only` 还原库额外核对引用和对象。只允许直接的 `main`，比较 [Git 2.52.0 rev-list](https://github.com/git/git/blob/v2.52.0/Documentation/git-rev-list.adoc) 的可达集合和 [cat-file](https://github.com/git/git/blob/v2.52.0/Documentation/git-cat-file.adoc) 的全库对象清单。出现额外引用或游离对象时隔离该副本，从空目录恢复。导入中断也可能留下游离对象。工具不会自动删除对象。主站可以有其他私有引用，导出仍仅选 `main`。这项检查不能判断已经写入合法元数据的任意内容，仍需审查起点、策略和提交。

验证快照时，按对象号用单个 `cat-file --batch` 往返读取 JSON，按返回的字节数分帧。恢复过程逐提交复用前一份已验证的快照，仍检查每次签名、授权与不可变记录。在 macOS arm64、Git 2.52.0 的 100 条发布记录夹具上，单次 `check_registry.py` 的 Git 启动数由 104 降为 4。用 `test/project_registry.py` 比较增加发布与撤回前后的进程数，`test/registry_replicas.py` 验证额外源码对象和引用会阻止切换。

### 复验依据和结果

- [Gitee 镜像说明](https://help.gitee.com/repository/settings/sync-between-gitee-github)和 [GitCode 镜像说明](https://docs.gitcode.com/docs/help/home/org_project/project_manage/project_settings/repository_mirroring/)均于 2026-12-14 查阅。参考 [Gitea 1.24.6 的拉取与失败处理](https://github.com/go-gitea/gitea/blob/v1.24.6/services/mirror/mirror_pull.go)逐站记录结果。只用 Python 标准库、Git 和现有 SSH 验签工具。[Git 2.52 的 update-ref](https://github.com/git/git/blob/v2.52.0/Documentation/git-update-ref.adoc)允许更新时比较旧值。[Go 团队的模块镜像](https://go.dev/blog/module-mirror-launch)兼顾源码供应，Sunbit 按存储与流量预算把这部分留给作者和使用者。
- 运行 `python3 -I test/registry_replicas.py --exe build/bit`。macOS arm64、Git 2.52.0 实测 SHA-1 和 SHA-256 索引各一轮。两个副本落后一次提交时均缺少 `dep@1.4.0` 撤回，恢复后均为零。额外标签指向测试源码，两个副本和还原库的全部 Git 对象分别与主索引 `main` 可达集合完全相同。同步、备份、核验期间回环 HTTPS 请求为零。空缓存从作者或显式配置的使用方镜像取回成功，作者离线且无副本时失败，原锁保持不变。热缓存和 vendor 在禁止传输时通过。

## 组织自管源码的全量恢复

以下演练只适用于自愿保存源码副本的组织。公共索引运营方无需搭建这些源码镜像。

### 在隔离环境复验

从源码根目录运行，使用普通 Python 3、带 SSH 签名支持的 Git、OpenSSH 和可用的原生工具链。

```sh
python3 -I test/public_registry.py --exe build/bit --recovery
```

[演练程序](../../test/public_registry.py)在临时目录内生成一次性测试身份、发布仓库、消费工程和备份。Git 只允许本地文件传输，两个示例 HTTPS 地址映射到本地仓库，离线构建禁用全部 Git 传输。备份只写 Git bundle，临时身份不在 Git 树中。每轮输出两条 `Recovery` JSON 记录和最终通过提示。旧候选包按原命令省略 `--recovery` 即可复验。

| 演练情形 | 必须观察到的结果 |
| --- | --- |
| 交接管理员，随后更换发布者 | 原管理员不能再授权，原发布者不能再撤回。新管理员可签署授权，新发布者可签署撤回。 |
| 在恢复副本重新安装接收钩子 | 未授权改动和同版本改指均被拒绝。恢复副本和原仓库的 `main` 都不动。 |
| 截断索引备份的副本、改用撤回前的完整备份、给错初始提交 | 截断件无法恢复分支。旧副本不匹配已确认的末次提交，错误信任起点也不能通过。 |
| 只恢复 1.1.0 的源码 | 校验器指出缺少 `example@1.2.0` 的提交。空缓存的 `bit fetch --locked` 失败，报告包名和提交，原锁保持不变。 |
| 完整恢复后用旧锁 | 空缓存先取回源码再离线运行，输出 `17`。原缓存禁止传输，JIT 和原生重建同样输出 `17`。 |
| 空缓存且无锁 | `^1.0.0` 跳过已撤回的 1.2.0，选中 1.1.0，输出 `11`。锁中的索引提交等于恢复点。 |

### 交接与备份

运营方负责冻结写入、保存端点配置、制作和恢复副本、记录耗时。注册表管理员独立保管最初可信的索引提交、公钥策略摘要、最后确认的完整提交号和工具摘要。发布者负责持久保留每个已发布的源码提交，包含撤回版本。消费方保留一份可复验的旧锁、工程和预期输出。私钥由各自持有人按组织的独立备份流程保管。备份介质、报告和接收服务器都无需发布者私钥。

1. 按[签名授权规则](sunbit-host-bundles-and-package-scopes.md#公共注册表如何识别发布者)核对初始 `registry.json` 和 `publishers/_registry.allowed`。管理员更替时由当前管理员签署独立的策略变更，再由继任者签署下一次授权，确认新身份可用后才结束交接。若当前身份已不可用，暂停写入，按独立保管流程恢复并核实授权。
2. 在同一备份窗口内冻结索引写入和相关源码引用的变更。记录索引 `main`、源码地址到镜像的对应关系、对象格式、分支和标签，以及接收钩子、检查器、恢复脚本和每个备份的 SHA-256。记录与备份分开保管。最后可恢复点以整组副本验证通过的提交为准。
3. 用完整引用创建自包含备份。下例假设一个源码镜像，变量均为绝对路径，`BACKUP` 是新建的空目录。每个源码镜像都要单独备份，只有分支或标签可达的提交才有持久保留保证。对象库之外的 Git LFS 内容、子模块仓库和服务配置须另行备份和验证。

```sh
set -eu
git -C "$INDEX" bundle create "$BACKUP/index.bundle" refs/heads/main
git -C "$SOURCE" bundle create "$BACKUP/source.bundle" --branches --tags
git -C "$INDEX" rev-parse refs/heads/main
git -C "$SOURCE" show-ref --heads --tags
```

### 恢复到新目录

先对照独立记录核对备份和工具的摘要。用相同版本的可信工具，从仓库或解包目录运行。下例的 `INDEX_FORMAT` 和 `SOURCE_FORMAT` 分别取备份时记录的 `sha1` 或 `sha256`。`TRUSTED_ROOT` 和 `CHECKPOINT` 来自外部保管的完整提交号，不能从待验副本推算。`SOURCE_URL` 与索引记录逐字一致。

```sh
set -eu
RESTORE="$(mktemp -d)"
index="$RESTORE/index.git"
source="$RESTORE/source.git"
git init -q --bare --template= --object-format="$INDEX_FORMAT" -b main "$index"
git init -q --bare --template= --object-format="$SOURCE_FORMAT" -b main "$source"
git -C "$index" bundle verify "$BACKUP/index.bundle"
git -C "$source" bundle verify "$BACKUP/source.bundle"
git -C "$index" fetch --no-tags "$BACKUP/index.bundle" refs/heads/main:refs/heads/main
git -C "$source" fetch --no-tags "$BACKUP/source.bundle" 'refs/heads/*:refs/heads/*' 'refs/tags/*:refs/tags/*'
python3 -I scripts/verify_registry_restore.py --index "$index" \
  --root "$TRUSTED_ROOT" --head "$CHECKPOINT" --source "$SOURCE_URL" "$source"
```

有多个源码镜像时重复 `--source URL 本地裸仓库`。[只读校验器](../../scripts/verify_registry_restore.py)禁止 Git 传输，检查独立对象库、完整性、默认分支、初始和末次提交。它按父提交中的授权重放每次签名检查，核对所有版本的源码格式、提交类型和分支或标签可达性。退出码 0 表示本地验证成功。它不检验真实端点、子模块或部署环境。逐提交复核仍需遍历每个历史索引，当前计时只适用于小型演练仓库。

### 自管全量副本的部署和回退

实际部署还需要跨组织消费者、指定运营方、服务地址、密钥备份与部署授权。具备条件后，运营方先在候选环境恢复源码与索引，核对引用清单，保持外部写入关闭。按[钩子安装说明](sunbit-host-bundles-and-package-scopes.md#公共注册表如何识别发布者)从已核对摘要的工具包重新安装接收钩子和检查器。Git bundle 不含钩子。用独立副本复验授权和拒绝路径，再由消费方经过实际只读端点核对新锁、旧锁取回和断网重建。经运营方确认后切换读流量，确认读写指向相同提交再开放写入。

恢复失败时保留失败副本及日志，停止切换。已切换时先关闭写入，核对新旧端点的最后确认提交和全部源码引用。原端点仍完整且达到相同恢复点时才切回。若已有新发布、授权或撤回，先补齐这些变更并重验，期间保持只读或停用受影响的入口。不能回退到撤回前的索引来恢复服务，也不能把旧版本指向另一个源码提交。

### 设计依据

[Git 2.52 的 bundle](https://github.com/git/git/blob/v2.52.0/Documentation/git-bundle.adoc)区分自包含与依赖已有对象的备份，因此在空仓库验证并实际导入，再做 [fsck](https://github.com/git/git/blob/v2.52.0/Documentation/git-fsck.adoc)。[Cargo 0.91 的撤回记录](https://github.com/rust-lang/cargo/blob/0.91.0/src/doc/src/reference/registry-index.md)和现有 Sunbit 锁语义要求区分新选版与旧锁复现。[TUF 1.0.31](https://github.com/theupdateframework/specification/blob/v1.0.31/tuf-spec.md)提供独立信任起点和连续验证的参考。Sunbit 仍用[现有接收钩子](../../scripts/public_registry_pre_receive.py)和 OpenSSH，没有采用 TUF 的双重签署或阈值协议。

[GitLab 的恢复复盘](https://about.gitlab.com/blog/postmortem-of-database-outage-of-january-31/)说明实际可恢复点需要独立验证。[Jiao 等，FAST 2025 §4.3.2](https://www.usenix.org/system/files/fast25-jiao.pdf#page=10)在恢复后比对预期状态。这里借鉴其验证方式，在独立副本模拟缺失或损坏，并检查最终消费者输出。

### 演练记录

2026-12-13，本机 arm64 使用本地构建，另三组使用已有的 `snapshot-039c79b` 工具链，均执行本轮脚本。每轮有 5 次签名变更、3 个发布版本、1 个撤回和 2 个源码提交。下表记录从空目录导入两份备份、复核历史与源码、装回钩子的单次耗时，不含故障模拟、客户端测试和服务切换。提交前缀仅用于区分演练，每轮重新生成，不能用于实际恢复。

| 环境 | Git | 索引 | 最后恢复的 main | 源码头 | 秒 |
| --- | --- | --- | --- | --- | ---: |
| macOS arm64 | 2.52.0 | sha1 | `82bee6e4b84a` | `d15f53fd551f` | 1.843 |
| macOS arm64 | 2.52.0 | sha256 | `5355e8536ba6` | `cf1cd33c2136` | 2.049 |
| macOS x64（Rosetta） | 2.52.0 | sha1 | `9792c6f8bab2` | `2a976c875ca7` | 1.760 |
| macOS x64（Rosetta） | 2.52.0 | sha256 | `1d502ad39dd2` | `5d51ca694979` | 1.773 |
| Windows x64 | 2.49.0.windows.1 | sha1 | `f180966f983d` | `06f06ece5440` | 5.158 |
| Windows x64 | 2.49.0.windows.1 | sha256 | `dc148648be52` | `031421ff385e` | 5.304 |
| Ubuntu 22.04 x64（WSL） | 2.34.1 | sha1 | `749ca65df928` | `7575c4a64d41` | 0.872 |
| Ubuntu 22.04 x64（WSL） | 2.34.1 | sha256 | `58a73bf55da1` | `bac6ee04324b` | 0.489 |

以下是 macOS arm64 的 SHA-256 索引样本。每轮完整记录可从命令输出中的 `Recovery` 行取得。

```json
{
  "indexFormat": "sha256",
  "root": "edc0501f8863d7a31ffc6fef237353a9649c7d0d6160344e9055a4a642fb49d6",
  "main": "5355e8536ba6f1daf5d9d9af7b0716cc87280642646c5ee58e40ff9ac00b7a34",
  "adminPolicySha256": "558d1dfc8b6460468cc9bed212880e15a43c21990d8fcb3375bc4c512327f04d",
  "toolsSha256": {
    "public_registry_pre_receive.py": "dde7efefb555375d5b47b493ec2302723205efdc7dc6143a18945d4e0b08a09d",
    "check_registry.py": "021a665ee2dde3dd674a7127d387f9c8f51522748e891cf79086f5d52236d713",
    "verify_registry_restore.py": "a5e0ce3281b280ffe7d8c226c38732da1226117da651c9e81682aef986c2cf73"
  },
  "sourceHead": "cf1cd33c213628448bd898264d74372d03d164de",
  "previousSource": "f54f53463776cfb4072792fdb52b66a9fd5562a6",
  "restoreSeconds": 2.049,
  "coldLocked": 17,
  "warmLocked": 17,
  "fresh": 11
}
```

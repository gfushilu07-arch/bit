# 维护签名包索引

2026-12-14 · [SUNB-77](https://multica.ai/sunbit/issues/01a26eb6-45bc-76ea-ba44-6d55b50ae072) · [作者操作](../packages.md#proposing-a-public-git-release-or-withdrawal)

## 写入前的准备

本工具供指定维护者在可信工作机或一次性任务中运行。需要 Python 3.8 以上、支持 SSH 签名验证的 Git 和 OpenSSH。使用同一可信工具链中的 `scripts/accept_registry.py`、`scripts/check_registry.py` 和 `scripts/registry_proposal.py`。固定工具链版本、文件摘要、索引地址、管理员信任起点和上次确认提交，独立于投稿保存。只接收作者的 `proposal.bundle`。不要从投稿仓库、PR 分支或待验索引加载工具或工作流。

| 身份 | 权限 |
| --- | --- |
| 包作者 | 在自己的 Git 仓库保留版本提交，签署所授权包的发布和撤回。无需索引写权限。 |
| 注册表管理员 | 用父提交的 `publishers/_registry.allowed` 授权的密钥，单独签署授予、轮换或移除一个包的发布权限。 |
| 索引写入身份 | 仅对指定索引有更新 `main` 的权限。通过受控 Git 凭据助手获取写权限。无需作者私钥或源码仓库写权限。 |
| 读者和镜像 | 匿名读取索引，按锁直接从作者仓库或用户配置的来源取回源码。 |

[GitHub 规则集文档](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)（2026-12-14 查阅）列出了更新限制、删除保护和强制推送限制。上线时应对 `main` 独立设置禁止删除、禁止强推与线性历史规则，再用单独的更新限制仅允许指定写入身份推进。避免给写入身份豁免整套保护。禁用直接合并、自动合并和会改写原始签名的合并方式。核实实际仓库方案与身份可用权限后再开放写入。GitHub 真实部署仍由 [SUNB-14](https://multica.ai/sunbit/issues/01a25588-e910-7871-ab01-940c11909ecf) 跟踪。自管 Git 服务仍可使用[接收钩子](sunbit-host-bundles-and-package-scopes.md#公共注册表如何识别发布者)。

## 审阅与推进

在独立目录运行。将地址和路径换成已确认的值。先与上次记录对照，确认主分支连续，遇到未解释的变化先复核。将本次基线保存在审阅记录中供重试使用。

```sh
index=https://git.example.org/sunbit/index.git
bundle=/path/to/proposal.bundle
writer=/trusted/sunbit/scripts/accept_registry.py
git ls-remote --refs -- "$index" refs/heads/main
base='经独立核对的完整主分支提交号'
python3 -I "$writer" --index "$index" --base "$base" --bundle "$bundle"
```

默认操作只从可信索引取父提交，在临时裸仓库中检查增量归档、签名、父授权和整棵树的差异。输出 `reviewed` 后，检查 `action`、`path`、版本、作者仓库和源码提交号，审核作者附上的测试结果。此步不访问包仓库。请从工具输出取 `proposal`，不要从 `review.json` 取值。下例仅供获授权的写入者执行。

```sh
proposal='本次审核确认的完整提案提交号'
python3 -I "$writer" --index "$index" --base "$base" --bundle "$bundle" --apply "$proposal"
```

写入时重新验签和比对提交。新发布只浅取该版本的完整提交到独立临时对象库，检查对象类型、根目录同名普通入口、LFS 指针和子模块。维护工具不检出工作树、不运行包代码，也不替代作者的语法检查、构建和平台测试。部署时为匿名读操作准备无私有来源凭据的环境。源码对象在写入索引前清理，不进入索引、官方镜像或备份。撤回与授权操作无需访问源码。

所有选项必须完整拼写，且各自只能给一次。[Python 3.12 的 argparse](https://docs.python.org/3.12/library/argparse.html#allow-abbrev) 默认接受无歧义的长选项缩写。本工具在访问网络前拒绝 `--a`、重复的 `--apply` 和重复指定的索引等参数，避免误写。

收到 `applied` 表示已从远端读回同一提交。将索引地址、基线、提案提交、时间、操作人和结果留作下一次核对。发布和撤回都只允许新增一个普通文件。一次授权变更只允许修改一个发布者策略文件。已有版本不可删除、改指或重新发布。工具不合并、不变基、不创建标签，只允许快进。

推送前先验证签名提交的唯一父提交等于 `base`。推送时使用 [Git 2.52.0 的显式期望值](https://git-scm.com/docs/git-push/2.52.0) `--force-with-lease=refs/heads/main:<base>`。这两项检查必须同时保留。前者禁止改写历史，后者要求写入时旧值仍匹配，主分支消失时也不会重建。这样省去推送前单独查询一次主分支，并消除查询与写入之间的竞态。服务端仍须禁止删除和非快进更新。

## 管理员交接

在可信的索引副本中从已确认的 `main` 创建本地 `proposal` 分支。管理员核对新公钥指纹后编辑一个 `publishers/<name>.allowed` 文件。移除授权时删除该文件。轮换管理员时编辑 `publishers/_registry.allowed`，先加入继任者，验证其签名后再由继任者单独移除旧身份。每一步均由前一提交仍授权的管理员签名。使用已配置的管理员 SSH 签名键，以下命令只写本地副本。

```sh
git switch -c proposal "$base"
# 在这里编辑并检查本次唯一的授权文件
git add -- publishers/dep.allowed
git -c gpg.format=ssh commit -S -m "Rotate dep publisher"
git bundle create ../policy.bundle refs/heads/proposal "^$base"
```

在新的独立目录审阅生成的 bundle。在上述审阅和推进命令中均增加 `--policy`，分别核实原策略、新公钥和适用范围。操作成功后再准备下一份变更。交接时单独转移写入身份、撤销旧权限并核对索引恢复记录，私钥不随索引交接。

## 中断和暂停

- 验证后中断时主分支尚未推进。沿用原始基线、同一 bundle 和提案号重试。正常退出和可处理的中断会清理临时目录。强制结束进程或掉电后，先确认原任务已停止，再清理该次专用临时目录。建议在一次性执行环境运行。
- 写入失败或回读中断时先查主分支。用原参数重试，已应用的原提交返回 `already-applied`，无需访问源码或再次写入。如果主分支已有更新，工具会读取索引历史确认该提交确实在主分支上。未包含该提案时，要求作者从新基线重新签署。
- 暂停写入时，停用写入身份并保留分支保护和只读入口。检查最后确认点、授权与撤回记录，按[恢复手册](sunbit-registry-recovery.md)核对索引。未经核验不得切回旧头。源站丢失时单独报告缺失的包和提交，已授权撤回仍可受理。恢复写权限前重做只读审阅。

## 设计依据与复验

[Git 2.52.0 的 bundle 格式](https://github.com/git/git/blob/v2.52.0/Documentation/gitformat-bundle.adoc)允许多引用和多个前提，Sunbit 只接受对应父提交和单一提案引用。[Git 的快进规则](https://github.com/git/git/blob/v2.52.0/Documentation/git-push.adoc)让两个同父不同提交在竞争时至多推进一个。参考 [Swift Package Index](https://github.com/SwiftPackageIndex/PackageList) 与 [Go 模块镜像实践](https://go.dev/blog/module-mirror-launch)，按[存储和流量取舍](sunbit-project-packages.md#源码由谁保存和分发)采用作者直供。[Gamage 等的锁文件研究](https://arxiv.org/abs/2505.04834v3)讨论了版本固定。锁本身不能恢复已丢失的 Git 对象。

在源码根目录执行 `python3 -I test/registry_accept.py --exe build/bit`。测试在本机回环 HTTPS 服务中使用一次性 Git 仓库与身份，向临时主分支写入真实签名提交。对比接收钩子的授权结论，从备份恢复独立索引，再以热缓存、空缓存、vendor 和用户镜像复验同一份锁。测试不连接真实托管平台。

### 2026-12-14 初版验收（c13634e7）

每组使用一个只含 `dep.goose` 的 SHA-1 源码仓库、一个已有授权的索引及一份新增版本提案。下表记录执行一次 `--apply` 时接收的 HTTP 响应正文和写入工具专用临时目录中的文件逻辑字节数。每 10 毫秒采样一次，可能遗漏更短的峰值。数值不包含请求、HTTP 头、TLS、文件系统分配开销或作者生成提案的流量。大包会产生更多流量，不能用本表预测真实运营费用。

| 环境 | 索引格式 | 索引响应字节 | 源码响应字节 | 临时文件采样峰值字节 |
| --- | --- | ---: | ---: | ---: |
| macOS arm64，Git 2.52.0 | SHA-1 | 2,085 | 497 | 7,520 |
| macOS arm64，Git 2.52.0 | SHA-256 | 2,390 | 496 | 8,348 |
| Windows x64，Git 2.49.0.windows.1 | SHA-1 | 2,160 | 509 | 7,526 |
| Windows x64，Git 2.49.0.windows.1 | SHA-256 | 2,463 | 509 | 8,351 |
| WSL Linux x64，Git 2.34.1 | SHA-1 | 2,116 | 505 | 7,095 |
| WSL Linux x64，Git 2.34.1 | SHA-256 | 2,423 | 505 | 8,002 |

六组均确认索引、提案及恢复的索引备份不含样例源码对象。关闭源码站后，撤回和已发布提交的重试均只访问索引。原锁在完整缓存和 vendor 目录中可复验。空缓存缺少来源时命令报错且原锁不变，单独配置用户镜像后取回同一提交。三个环境另用 SHA-1 索引验证管理员轮换和撤销、越权、混合变更、不可用源码、子模块、LFS、并发竞争与写入前中断。两个同父提案只有一个进入主分支。

### 2026-12-14 写入复审

macOS arm64、Git 2.52.0 的回环测试保留指向基线的备用分支，在没有接收钩子的临时裸库中模拟审核后主分支丢失。初版错误地重建了主分支并返回 `applied`。修复后拒绝写入，主分支保持缺失。缩写和重复选项均在联网前退出，退出码为 2。两份同父提案仍只有一份成功。按上表口径复测一次写入，SHA-1 和 SHA-256 的索引响应正文分别为 1,803 和 2,058 字节，源码响应均为 496 字节。

# JustDid 主题登记、签发与发布运维手册

**适用对象：中央 Registry 维护者及密钥管理员。** 作者制作主题见 [主题开发手册](https://github.com/just-did/just-did-theme-template/blob/main/docs/主题开发手册.md)，作者提交登记与版本申请见 [主题注册与发布手册](docs/主题注册与发布手册.md)。

实际基线：Android v1.3.1（code9，固定 commit cbbb65646180ea2aefb51c7bf48889594223fac9）、Home Contract 1、Renderer 2、DTCG-2025.10。八套官方主题和一套社区主题 v1.0.0 已经真实 Android 校验、官方签名、不可变 Release、公开下载验签并收录；旧内部 v1/v6 候选另行归档，不是公开版本。个人仓绿聊试点已通过用户实机验收，真正不同账号的独立审核和自动触发尚待首例。无获准任务时 productionEnabled=false 为正常待机；[门户主题市场](https://just-did.zhouyp.top/themes.html) 已上线。

## 1. 职责与信任边界

| 角色与位置 | 职责 |
|---|---|
| 作者仓 | 独立主题源码、许可、实际固定 tag、版本申请、App 选仓授权 |
| Registry main | 维护者审核登记/版本、可信策略、协议工具和发布工作流 |
| GitHub App | Metadata read、Contents read/write；仅实际目标仓的短期授权及传输，不是 ECDSA 签名器 |
| theme-signing 环境 | 受保护 main-only，独立官方 ECDSA 私钥及实际批准 |
| theme-publishing 环境 | 受保护 main-only，独立 App RSA PEM、实际单仓授权及发布批准 |
| release-state | 可信状态作业 CAS、唯一版本预约、冻结签名制品及生成目录 |
| Android | 内置官方公开 DER 加严格安全、兼容及真实渲染健康校验 |

两种私钥不交叉、不分发。中央生产 Job 只执行受保护 main 的可信固定工具，从外部仓仅获取允许的元数据和声明式数据 blob；不执行外部仓代码、脚本、workflow 或作者生成的任意制品。依据 [控制面契约](spec/registry-control-plane-v1.md)、[首页契约](spec/home-ui-contract-v1.md)、[安全规范](spec/theme-package-safety.md)。

## 2. 正式配置管理

正式 App、两环境和 official-1 已用于八套官方主题和个人仓绿聊首发。以下为维护、重新配置及恢复时的操作，不要求每次发布重建 App 或密钥。

### 2.1 GitHub 权限和保护

1. 保持 Registry main 和 release-state 的实际保护：禁止强推和删除，管理员也受规则约束；main 仅通过 PR 和实际 core/validate 必需检查修改。单维护者无法自我批准时不伪造第二人审核；外部作者版本仍需独立真实维护者 APPROVED，维护者自身请求才有明确可信 manual dispatch 例外。
2. policy.json 的 maintainerIds 必须为真实可信维护者数字 ID；不擅改 allowlist、stateBranch=release-state、requireImmutableReleases=true 或 pinned Android commit。生产开关默认 false，针对明确获准版本经独立保护 PR 启用。
3. 正式组织 App 是公开的 justdid-theme-publisher，只需要 Metadata read / Contents read-write，不启用无关 webhook、不增加 Administration 或 Workflows，不使用作者 PAT。目标作者在自己的账号选 only selected repository；正式组织安装已选八套官方主题仓，绿聊试点另由个人账户安装并授权其唯一主题仓；不给 Registry、门户、手机端无关写权限。
4. 每个目标仓须启用不可变 Release，建议 v* tag 禁止更新/删除和 main 保护。设置由真实作者/管理员完成，App 不扩大 Administration。若不满足不可变政策，不假称可以正式收录。

### 2.2 Secret 配置、审批及公开信任锚

在 Registry Settings → Environments 核实两独立受保护环境、仅 main 部署、真实管理员审批及既有不可绕过保护语义。管理员直接在相应环境设置下列配置，不在聊天或文件中传递密钥：

| Environment | 配置名称 | 内容 |
|---|---|---|
| theme-publishing | Variable THEME_PUBLISHER_APP_CLIENT_ID | 真实 App Client ID（非秘密，与 App 数字 ID 不同） |
| theme-publishing | Secret THEME_PUBLISHER_APP_PRIVATE_KEY | App RSA PEM，用于 RS256 JWT / 短期限定仓 token |
| theme-signing | Secret THEME_OFFICIAL_PRIVATE_KEY | 与现有 official-1 公钥匹配的正式 ECDSA P-256 PEM |

公开信任锚 tools/official-1.der SHA-256：

```text
0ee1ba091628fe571870d228dc3da076855167bb2598e6ad3c967ca0ac43ae3c
```

RSA App 私钥不是主题 ECDSA 私钥；不能生成替代密钥冒充 APK 信任的 official-1。私钥不打印、不复制入源码、PR、artifact、日志、主题包或作者仓，不给第三方。test-1 是独立测试身份，正式 APK 不将其当 official-1；一次性私有测试仓/App/凭据已退役，不用于正式签发或普通开发。

### 2.3 无签发就绪验证

保持 productionEnabled=false。在 Registry Actions 选择 [Production configuration readiness](.github/workflows/production-readiness.yml)，限定 main，输入 checks=all、app 或 signing：

- app 作业经 theme-publishing 实际审批，只验证真实 App 身份和最小权限，不签包、不写目标仓，也不证明具体仓已安装授权。
- signing 经 theme-signing 实际审批，仅派生公开 DER 与固定公钥匹配，不进行主题签名。

只有实际报告 status=passed 才称配置就绪；若 App API 未返回公开性字段，报告可能是 requires-administrator-confirmation（作业可显示绿色），须本人另核实真实公开可安装性，不能把绿色 run 直接当成通过。正式版本的实时目标仓权限仍需 release authorize 验证，不能只用就绪报告或作者声明代替。若密钥/环境有问题，由管理员在安全入口修复，再用就绪工作流复核；不要先尝试公开发布。

## 3. 审核登记

作者入口为单文件 PR：`requests/registrations/<githubUserId>/<themeId>.json`。该路径不触发正式签发。

1. 先审核实际 PR 差异：只新增一个登记 JSON，真实作者 ID/login 与申请相同；实际 GitHub repo 数字 ID、owner 数字 ID、canonical full name、当前 write/maintain/admin 权限、公开状态、主题 ID 唯一、App 选仓情况、许可及内容均核对。个人所有者可从真实 API 证明；协作仓须有真实授权证据。不能仅凭名称、截图或自报。
2. 正常批准外部 fork 的必要无 Secret CI 运行；可信 base checkout 的 validate 是建议性预检，不是批准。必要时在受保护 main 手动运行 [Registry PR preflight](.github/workflows/pr-preflight.yml)，输入实际 PR 号独立读取 exact PR head；不代替该 PR 必需 checks、真实审核或合并。确认真实审核和保护检查通过后，正常合并登记请求 PR 供追踪，登记请求不触发签发。
3. 初次开发者：维护者独立维护 PR 增加 `developers/<实际用户数字ID>.json`，真实 githubUserId/githubLogin、获审 displayName、status=active、实际 verifiedAt；按业务规则和 core/validate 通过后正常合并。
4. 已有 active developer 后使用 registry_core.py 的 authorize_registration 纯校验核对实际 API 参数，获得候选主题记录；此函数**不自动写入或批准**。维护者独立维护 PR 写 `themes/<themeId>.json`，kind=community、真实 repositoryId/repositoryOwnerId/repositoryFullName、authorizedDeveloperIds、status=active 及真实 description；正规合并后回读两个记录。
5. 官方主题使用 kind=official 的维护者正规登记，不允许外部作者注册 justdid.*；任何仓库转移/改名/作者权限变化要复核实际身份、合规更新或暂停，不能直接更改申请绕过。

授权 CLI 身份合适时的只读查询例：

```sh
gh api users/LOGIN --jq '{id:(.id|tostring),login}'
gh api repos/OWNER/REPO --jq '{id:(.id|tostring),full_name,ownerId:(.owner.id|tostring),private}'
gh api repos/OWNER/REPO/collaborators/LOGIN/permission --jq '{permission,userId:(.user.id|tostring)}'
```

以上 LOGIN、OWNER/REPO 为实际目标。协作者权限接口若当前身份没有访问权限，不用 403/404 推断已授权，不请求更广凭据；无法证明真实权限不批准相应登记。正式 release authorize 还会在受保护环境以真正目标仓的单仓只读 App token 核查当前权限。维护者不得把登记 PR 预检通过冒充已审批或已签名。

## 4. 版本审查、生产开关与正常触发

1. 检查实际版本申请路径 `requests/<themeId>/<version>.json`，是单文件新增 PR，来自真实授权且 active 作者。项目 metadata 中 ID、作者、版本、能力与登记/申请/实际源对应；仓库真实 owner/ID、合法素材、真实测试、固定标签和完整提交 SHA 均符合。确认作者仓不可变 Release 和指定 App 安装、没有冲突资产或同版历史。
2. 外部作者 PR 由当前 allowlist 中的独立维护者真正执行 APPROVED，绑定 **精确 PR head SHA**；真实 core/validate 检查通过且不存在有效 changes requested，再用正常 merge commit 合并 main。批准后如果 head 移动，必须重新审核。静态预检不等于真正 reviewer 批准。
3. 正常自动签发：明确具体批准版本、等待所有既有正式 run 结束；通过单独受保护 PR 开启 productionEnabled=true，然后将该真实获审版本 PR 合并 main，实际 theme-release.yml 的 main push 触发。无获准版本不得随意打开生产；不在生产窗口内同时合并无关版本请求。
4. 若已有版本 PR 在生产关闭时合并，自动 push prepare 拒绝属于预期安全停签。核对原批准请求、精确主线和当前发布状态，经正规保护 PR 启用、由受信维护者在主线手动 dispatch **原已批准 requestId**。同样核验批准、实时权限、Android、签名和发布，不能用手动入口免审外部 PR。仅维护者本人请求有显式 manual 特例。

[Approved theme release](.github/workflows/theme-release.yml) 使用全局 production concurrency group，cancel-in-progress=false。不要一次排入多个 pending release run，待执行 run 可能被后来的队列替换。严格一个版本完成后再处理下一个。已经存在活跃 run 或已成功的版本不重复 dispatch。

合法手动入口示例（仅替换为实际批准的 requestId）：

```sh
gh workflow run theme-release.yml --repo just-did/just-did-theme-registry --ref main -f request=example.community@1
```

确认实际 run ID、main SHA、请求、状态；CLI 网络异常时先查远端现存 run，不能盲重发。生产停止/禁用后不得跳过策略。

## 5. 中央发布作业与实际审批

| Job | 完成条件及职责 |
|---|---|
| prepare | 可信 main 精确复核批准 PR、固定源、元数据及静态校验；读取白名单数据 blob，生成 prepared.zip、独立冻结 receipt、candidate.jdtheme |
| android | AVD API35 隔离实测固定 Android v1.3.1 commit；candidate SHA 与批准摘要一致，实际 3/3、报告 SHA 固定 |
| authorize | theme-publishing 正常审批后，使用 App 目标仓短期只读 token 复核实时 repo/owner/作者真实权限及 tag/commit；结束撤销 token |
| reserve | 读取实测报告、实时授权和精确批准，CAS 在 release-state 中保留唯一 requestId/version，不允许不确定重签 |
| sign | 仅 reserve=new 进入 theme-signing 实际审批；独立核对批准摘要与官方公开锚，official-1 对 manifest 原始 UTF-8 字节签一次 |
| freeze | 独立校验 signed receipt 和包身份、实际 SHA、唯一签名 artifact ID，在 durable state 固定唯一 artifact ID、签名收据及 SHA；实际包字节保存在该 artifact 和最终不可变 Release，不在账本内。signed artifact 当前保留90天，不代表永久下载 |
| publish | theme-publishing 正常审批，复核冻结签名包及当前目标授权，只用该仓短期 Contents write：draft → 上传精确包及 SHA sidecar → 重读验真 → 公开 → 匿名下载 |
| record | 独立确认真实公开仓/tag/Release/asset、公众下载、原包 SHA 与官方公钥验签，CAS 变更为 published 并重新生成符合 active/immutable 政策的目录 |

实际 Android 用例为 unsignedCandidateUsesRealAndroidVerifierAndBothAppearances、light320NativeHomeAndDynamicDiary、dark320NativeHomeAndDynamicDiary。检查 report status=passed、testsExpected=testsPassed=3、固定 Android commit、candidate SHA、实际合成截图及语义证据。不得把静态源码预检、模型解析、旧预览或模拟器启动成功当成完整通过；托管模拟器并不证明所有物理机效果。失败必须阻止正式签发。

正规环境审批顺序：

- 第一次 publishing（authorize）前核对真实 Android gate 与精确批准，批准特定目标仓的实时单仓授权。
- signing 前确认 authorize 实际成功及唯一 durable reservation；批准该确切新版本，绝不凭主题作者生成的 receipt 自行签发。
- 第二次 publishing 前核对冻结签名 artifact 的包 bytes/SHA/签名、原批准 repo/tag/commit、无冲突、实际 public release 策略；批准精确原字节。不能让发布者取得签名私钥、让作者持有中央 App RSA 私钥。

需要本人审批时等待真实有权限的管理员操作，不解除保护。已签版本 resume 必须仅复用冻结 artifact，不能再次 sign/freeze。

## 6. 公开验真及收尾

1. 查看目标仓真实 `Release`（不可变、非 draft、非 prerelease）、准确 tag、两个真实资产 (`.jdtheme` 和 `.sha256`) ID、大小与 SHA。匿名 HTTP200 下载两文件，校验 SHA、official-1 公钥及源 payload 与冻结制品一致。
2. 核对 release-state 的 `state/<themeId>/<version>.json` 为 published，唯一 signedArtifactId 和 receipt 一致；[catalog.json](https://github.com/just-did/just-did-theme-registry/blob/release-state/catalog.json) 对应实际主题、版本、Release ID 与 SHA。已公开未登记需恢复，不能虚称收录。
3. 保存真实 PR/CI run、Android 报告、审核、签名收据、唯一 artifact、公开资产 ID、hash 和目录证据至独立验收工作区；不携带私钥、token 或真实用户数据。
4. 完成获准任务后正常保护 PR 恢复 productionEnabled=false，回读 main 与 release-state，确认 CI、目录和主题仓清洁。只清理已合并且核对真实 head/合并历史的临时分支，保留 PR、签发状态、不可变标签及 Release。

## 7. 失败、安全恢复及撤销

实际检查失败步骤、当前 run/attempt、持久 state、冻结制品与目标 Release，再决定恢复，不能因 HTTP403、超时、断线或重复点击全量盲重跑。

| 失败/状态 | 恢复原则 |
|---|---|
| PR/preflight 失败 | 核对实际请求、身份和权限；仅确认可恢复的只读 API 错误才有依据重试；保护检查必须实际通过 |
| prepare API HTTP403 等 | 确认固定 repo/tag/source/权限未变，无 reservation/签名/公开包，且仅 prepare 失败、下游跳过；可只重试同一 run 的失败前置作业，后续所有门禁照常 |
| Android gate 失败 | 不允许进入 signer；保留失败日志及合成截图，区分主题/宿主/测试时序，修复后再审实际来源；不删断言，不以其他成功测试冒充 |
| authorize 失败 | 不 reserve/sign；让作者核对该仓 App 安装/真实授权，不扩大凭据到所有仓 |
| state=signing（未冻结） | 可能已经签过，先由维护者核查原 run/artifact；无法恢复准确原制品时用新版本重新申请，绝不能自动重签同版本 |
| state=signed（未公开或 draft） | 仅复用唯一冻结原 bytes、artifact ID、SHA；按现有 resume 规则续接。遇冲突 tag、同名资产不同字节、旧制品丢失不可恢复时停止 |
| 已公开但 record 失败 | 独立验签和匿名下载明确与冻结一致后，仅重跑最后失败的 record Job，保持上游签名与发布真实执行不变 |
| 不可变策略不满足 | 不收录成正式有效主题，由具有权限的目标仓管理员处理；不给 App 追加 Administration |
| 连接/Runner 中断 | 核对远端 run/attempt、state、artifact、Release 实际状态，按原 ID 续接；多次失败先查证，不无限重试 |

按照 [GitHub 指定 Job 重跑规则](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/re-run-workflows-and-jobs)，重新运行指定 Job 和依赖其的下游 Job。record 为最后作业时可执行（须换成此次真实 run 及唯一失败 record 的 databaseId）：

```sh
gh run view RUN_ID --repo just-did/just-did-theme-registry --json jobs
gh run rerun RUN_ID --repo just-did/just-did-theme-registry --job FAILED_RECORD_JOB_DATABASE_ID
```

禁止整 run 重跑已签且公开的同版本来补登记。GitHub 若在重跑 attempt 中展示复制的上游 job IDs，核对上游实际 started_at/completed_at 与唯一 signed artifact 证明没有重新执行签名或发布。八套官方首发实际遇到过 prepare 及公开后 record 的 HTTP403，已按精确失败 Job 安全恢复，未重复签章。

暂停/撤销：正常维护 PR 将 theme/developer 状态改为 suspended 或 revoked，不删除历史身份。关闭生产或撤回对应 App 安装授权；使用 [Refresh registry catalogue](.github/workflows/catalog-refresh.yml) 正规可信 main 机制重新生成目录。不自动撤销已离线安装的有效签名、不删除历史 Release、标签或真实用户数据。

## 8. 常规验证与操作边界

独立 Python venv 安装固定 requirements，执行维护者核心回归（普通测试不使用正式密钥）：

```sh
python -B -m unittest discover -s tests -p 'test_*.py' -v
```

实际 tools/registry_cli.py 提供 validate-pr、resolve-approved、authorize-live、state-reserve、state-freeze、publish、state-published、refresh-catalog；正式生产写入只能由可信 main GitHub Actions 及受保护审批执行，不能在本地伪造 GITHUB_* 环境来绕开。公开作者自测用 [可信主题工具](tools/README.md)。

实际个人仓案例见 [绿聊风格 v1.0.0](https://github.com/zhouyp001/jdat-green-chat-style/releases/tag/v1.0.0)，对应 [登记 #27](https://github.com/just-did/just-did-theme-registry/pull/27)、[登记授权 #28](https://github.com/just-did/just-did-theme-registry/pull/28)、[版本申请 #29](https://github.com/just-did/just-did-theme-registry/pull/29) 和 [签发运行 52887024550](https://github.com/just-did/just-did-theme-registry/actions/runs/52887024550)。该运行按已存在的维护者自身请求规则手动触发，Android gate 3/3、八个 job 全部成功，官方单次签名、公开验签与目录收录均已核实。作者与维护者为同一 GitHub 账号，不得将此试点当作不同账号独立审核或自动触发已验收的证明。生产恢复关闭；正常外部作者准入规则不变。

本机核心和九套正式主题验收不等于独立第三方跨账号完整首次验收；仅在实际运行通过后更新记录。本次文档整理不改变任何既有工作流、密钥、包协议或 Android 代码。

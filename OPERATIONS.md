# 维护者部署及应急操作（核心候选）

以下配置必须检查真实 GitHub 组织权限和规则。当前 productionEnabled=false，先通过独立测试流程，禁止配置或使用真实官方签名私钥完成普通开发测试。

## 维护者和作者

- GitHub 账号数字 ID 和仓库数字 ID 从 API 获取。社区作者从模板建立自己的公开仓、按说明补真实 LICENSE、改唯一主题 ID，在自己的仓安装组织发布 App 时选择仅该仓。
- 作者提交登记请求 `requests/registrations/<userId>/<themeId>.json`，维护者核对实际申请者、repo ID/owner、当前写权限及 App 安装（需要时用单仓受控只读安装令牌），审核后通过独立维护者 PR 写 `developers/<userId>.json` 与 `themes/<themeId>.json`。登记记录中的 repositoryOwnerId 来源 API；转移/失权、改名须复核。
- 作者将真实版本源码推送到自己的仓，由作者建已存在 tag v<displayVersion> 指向精确 commit。提交 `requests/<themeId>/<version>.json` 的单文件新增 PR；外部 repo push/tag 不会触发签名。
- 普通 PR 检查是预检；审核并合并后，可信 main 的执行任务独立核对 GitHub 实际 PR 的合并人、精确 head 的批准、当前登记和源数据。单维护者自己的 PR 不伪造自我批准：必须通过明确的待审批 manual dispatch；签名环境仍需保护确认。

## 管理员一次性设置

1. 验证核心 repo main 保护：禁止强推/删除，必须 PR 和必要检查，真实维护者审外部 PR；配置 CODEOWNERS。单维护者无法自我批准的限制必须按实际保护能力处理，不能虚报双人审批。
2. 创建专门的 `release-state` 生成状态分支；状态工具仅允许写此分支，main 保持受保护。仅可信状态作业取得 contents:write，验证真实权限及 CAS；若无法可靠保护，停用流水线，不通过解除保护来发布。
3. 建立 `theme-signing` 与 `theme-publishing` 两个独立 GitHub Environments，只允许 main，要求实际管理员审核；公开仓 Free 支持相关保护能力，但需核验实际规则。生产开关仍关闭。
4. 组织管理员注册公开（允许外部账号安装）GitHub App，Metadata read / Contents read-write，不启用 webhook、用户 OAuth、Administration 或 Workflows。作者选择指定仓；管理员在发布环境变量配置非秘密 `THEME_PUBLISHER_APP_CLIENT_ID`，直接在该环境 Secret 设置 RSA PEM `THEME_PUBLISHER_APP_PRIVATE_KEY`，无需在仓库或聊天提供。发布器用 RS256 JWT 查询安装后创建限定 repo 的短时 token；结束撤销。
5. **仅在测试和验收后**，密钥管理员确认先前的 official-1 ECDSA P-256 私钥由本人安全保管，派生 DER 与 `tools/official-1.der` 公开 fingerprint 完全相符；本人直接设置签名环境 Secret `THEME_OFFICIAL_PRIVATE_KEY`。禁止新造 key 冒充 official-1，禁止将 RSA 私钥配置为主题 key；测试密钥必须独立。
6. 核验实际非生产验收记录：隔离私有仓已完成专用 P-256 测试签章、App 单仓 token、CI 实际 Android 校验、草稿/资产回读、同包幂等与旧版本拒绝覆盖。一次性烟测工作流与测试凭据已退役，通用测试及 `android-smoke.yml` 保留。测试包不得正式收录或冒充 official-1。正式 App 和官方签名配置实际核验后，管理员通过受保护 main 单独批准修改生产开关；只有获审版本进入真实签发。
7. 已有 v6 候选原始包后续另行审核，原签名和字节直接上架，不调用新签名器。门户及正式八仓的发布不属于本轮核心候选。

## 恢复/停签

- 先将 productionEnabled=false（受保护 main 审核）或撤销相关主题/开发者状态、App 安装授权；后续授权、签发及发布复查应拒绝。对已经公开签名版本，只记录真实状态，不自动回写/删除/移动历史。
- 唯一版本 state 文件含首次批准、manifest/包哈希和签名 artifact ID；`signing` 未冻结状态不自动重签；管理员核查日志及原 artifact，不能恢复时以新版本重新审核。
- `signed`/published 只复用冻结 artifact 原 bytes 及 hash；过期 artifact 不能自动生成新的随机 ECDSA 签名。已公开但记录失败，独立复核同一 Release 和资产后补登记。
- 草稿与同包可继续，存在不同标签/资产则停止，绝不能 --clobber 或强推 tag。
- 若 API 成功而 Release 不具备 immutability，记录实际状态，默认不进入 catalog，维护者先处理；由于该设置接口要求 Administration，发布 App 不为它扩权限。
- 清理本轮专用测试工程只在确认归属后进行，不访问正式用户日报和 APK 签名材料。所有敏感凭据不输出日志。

### Preflight trust boundary

The automatic PR check is advisory and runs the base checkout with read-only permissions and no secrets. The protected main workflow can independently run `Registry PR preflight` via `workflow_dispatch` for a specific open PR number; it fetches the exact PR head and request blob through GitHub API, never executes the PR code. An advisory check or manually dispatched preflight is not signing authorization. The production flow independently requires the actual merged maintainer-approved PR, exact immutable request/commit and live authorization before any secret or target write.

## 正式配置就绪检查（不签包、不发布）

在正式 App 注册与两个环境凭据由管理员直接配置后，保持 `productionEnabled=false`，手动运行 `Production configuration readiness`（`production-readiness.yml`，main-only）。两项需分别通过 `theme-publishing` / `theme-signing` 环境审批；RSA 仅 GET `/app` 验证实际 App 身份及最小权限，不要求先有目标仓或安装；ECDSA 仅派生公钥与已固定 official-1 DER 比较，不产生主题签名。可选择 `all`、`app`、`signing` 单独核验，默认两项全部；两个报告仅保留公开元数据/指纹，零仓写入，不能以就绪结果冒充具体主题授权或正式发布批准。此步骤以后可在更换配置时复用。

确认正式 App 的可安装范围、每次真实目标仓的授权均遵循单仓原则。没有具体获审发布请求时，维持生产开关关闭；不要为了配置就绪临时创建测试仓、重新开放旧测试凭据、签任何真实主题。

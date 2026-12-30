# JustDid 主题控制面注册协议 v1

本目录区分**主题作者项目元数据**、**平台审核登记**、**不可变版本请求**，以及既有 Android 主题包的实际签名/安全/渲染契约。所有 JSON 均以 UTF-8 保存，拒绝重复键、浮点、控制/格式字符及额外字段。GitHub 数字 ID 一律存为无前导零的十进制字符串；不能凭登录名、仓库名、作者文字或自报 ID 认定权限。

| 文件位置 | Schema | 必填字段 |
|---|---|---|
| 作者独立仓库根 `theme.json` | `theme-project-v1.schema.json` | metadataVersion=1, id, name, author, description, version, displayVersion, minAppVersionCode（≥8）, requiredCapabilities |
| 注册库 `developers/<githubUserId>.json` | `developer-v1.schema.json` | recordVersion=1, githubUserId, githubLogin, displayName, status, verifiedAt (RFC3339) |
| 注册库 `themes/<themeId>.json` | `theme-registry-v1.schema.json` | recordVersion=1, themeId, kind, repositoryId, repositoryOwnerId, repositoryFullName, authorizedDeveloperIds, status, description |
| 注册库 `requests/<themeId>/<version>.json` | `version-request-v1.schema.json` | requestVersion=1, themeId, version, displayVersion, repositoryId, repositoryFullName, sourceTag, sourceCommit (40位完整小写 SHA-1) |
| 注册库 `requests/registrations/<githubUserId>/<themeId>.json` | `registration-request-v1.schema.json` | requestVersion=1, githubUserId, githubLogin, themeId, repositoryId, repositoryFullName, description |

## 授权与身份

- developer/theme 登记状态为 `active`、`suspended`、`revoked`；仅 active 可提交有效申请。theme.kind 为 `official` 或 `community`。禁止 `builtin.*`；社区登记不得使用 `justdid.*`。主题 ID、仓库 ID 和登记仓名均唯一，登记授权开发者 ID 必须存在。
- 平台必须独立查询真实 GitHub API：当前操作人数字 ID/current write 权限、仓库 immutable ID、仓库所有者 immutable ID 与当下 canonical fullName、实际标签及其最终 commit。不得从申请 JSON 自报字段取代 API 结果。组织成员/有写权限的管理员无需与 owner ID 相同，但必须在授权开发者列表中。
- 首次社区登记由平台审批，保存 API 确认的 repositoryOwnerId；真实转移到另一 owner 或改名必须重新审核更新正式登记，不能仅改申请绕过。登记请求本身不等于已登记。
- 版本请求须与登记和实际 GitHub API 三方完全一致。指定的 tag 必须仍解析至相同的完整 commit；实际构建从该 commit 固定读取仓库内容，不追踪浮动 branch/tag。版本号为正整数、单调递增；平台另查真实 Release 状态，防止并发/已发布版本覆盖。
- 作者 `theme.json` 与版本请求 id、version、displayVersion 一致；社区 author 必须与已验证 developer.displayName 一致，官方可用 JustDid 或登记展示名。署名不是权限凭据。包内各字段、文件、安全及能力仍要由实际打包/校验器检查；个人未签名主题不是官方市场签发。

## 本地纯校验 API

`tools/registry_core.py` 提供：

- `load_json(path)`、`validate(kind,data)`，错误抛 `RegistryError`。
- `load_registry(root)` 返回 `RegistryCatalog.developers`（canonical ID string→record）和 `themes`（theme ID→record）。
- `authorize_registration(root,request,actor_id,actual_repo_id,actual_owner,current_user_has_write,*,actual_repo_full_name)` 核验并返回待人工审批的登记 proposal；不写入记录。
- `authorize_version(root,request,actor_id,actual_repo_id,actual_owner,actual_commit,current_user_has_write,installed=None,*,actual_repo_full_name,actual_source_tag)` 核验并返回登记对象。actual_owner 是 GitHub API 的 `{"id": 数字ID, "login": 当前所有者}`；installed 可传已发布整数版本 iterable 或 themeId→版本 iterable 映射。仍需调用方实时查 Release、原标签/提交及请求路径、执行审核签发。
- `validate_project_for_request(project,request,developer,theme)` 核查 pinned commit 项目元数据映射、作者、能力和登记状态。

控制面函数不请求外部网络、不修改 GitHub 和本地登记、不接触签名私钥、不会因调用而批准或发布。必须在独立可信平台流程中结合真实 GitHub API、固定 commit、安全校验、人工审核、签名与 Release 发布。

## Android 公开规范的版本来源

正式 Android `v1.3.1`（versionCode 9）当前 `docs/theme/home-ui-contract-v1.md` 与对应 schema 复制到此；外部主题工程同名 schema 完全逐字节一致。正式 Markdown 已补齐 v13 的320dp正文宽度预算、跨年真实年标等，故采用正式 App 版本，而不是外部工程较早的文档。包规范、manifest schema 复制自独立主题工程的当前公开规范；另附正式 App 的 `theme-package-safety.md` 作为 v1.3.1 真实安全、未验证来源与全量硬校验边界依据。主题市场正式签发不接受无签/未验证包，App 允许个人包也不代表平台官方审核。规范中 homeContractVersion=1 与 minRendererVersion=2 是两个不同版本维度。任何 schema 通过都不是 Android 实际渲染和所有设备兼容的保证。

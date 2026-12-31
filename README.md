# JustDid Theme Registry

公开的 JustDid Android 主题规范、开发者和主题登记、可信校验打包、受控签发发布及目录维护。主题源码和正式 Release 独立存于各主题仓；中央 Registry 不托管正式主题资产、不执行外部仓代码、不公开私钥。

**当前状态：** 八个官方主题与一个社区主题均已正式发行 v1.0.0，并收录 [正式目录](https://github.com/just-did/just-did-theme-registry/blob/release-state/catalog.json)。[JustDid 门户主题市场](https://just-did.zhouyp.top/themes.html) 已上线，支持交互预览并指向各主题仓。正式 App 与官方签名配置经过真实发布链路验证；无获准任务时保持 `productionEnabled=false`。

兼容基线：Android v1.3.1 / code9、Home Contract 1、Renderer 2、DTCG-2025.10。

## 操作手册

| 读者 | 手册 |
|---|---|
| 制作独立主题 | [主题开发手册](https://github.com/just-did/just-did-theme-template/blob/main/docs/主题开发手册.md)（[正式模板仓](https://github.com/just-did/just-did-theme-template)） |
| 申请正式认证的作者 | [主题注册与发布手册](docs/主题注册与发布手册.md) |
| Registry 维护者与密钥管理员 | [登记、签发与发布运维手册](OPERATIONS.md) |

个人无签主题须经手机硬安全校验及用户显式许可，无须作者登记或官方密钥。正式签发必须经过真实授权、审批、Android 验证、正式签名及公开验签。

## 真实发布案例

实际案例：[绿聊风格 v1.0.0](https://github.com/zhouyp001/jdat-green-chat-style/releases/tag/v1.0.0)（[源码](https://github.com/zhouyp001/jdat-green-chat-style)）；[登记 #27](https://github.com/just-did/just-did-theme-registry/pull/27) → [登记授权 #28](https://github.com/just-did/just-did-theme-registry/pull/28) → [版本申请 #29](https://github.com/just-did/just-did-theme-registry/pull/29) → [正式签发运行](https://github.com/just-did/just-did-theme-registry/actions/runs/52887024550)。已通过 Android 真实校验和用户实机安装验收。该试点由同一 GitHub 账号分别承担个人作者与维护者角色，验证跨仓签发、公开下载和目录收录；实际不同账号的独立审核与自动触发尚待首例，不是允许作者自审的流程。 更多步骤见 [主题注册与发布手册](docs/主题注册与发布手册.md)。

## 公共技术规范与工具

- [主题控制面契约](spec/registry-control-plane-v1.md)：项目元数据、登记、版本请求及 Schema。
- [首页与日报组件契约](spec/home-ui-contract-v1.md) · [机器 Schema](spec/home-ui-contract-v1.schema.json)。
- [主题包协议](spec/theme-package-v1.md) · [Manifest Schema](spec/theme-manifest-v1.schema.json)。
- [主题包安全规范](spec/theme-package-safety.md)。
- [可信主题工具](tools/README.md) · [固定已验证作者工具版本](https://github.com/just-did/just-did-theme-registry/blob/145ce7ba8dbba78a3e68ce707c439a85af608e21/tools/README.md)。

中央规范与工具为权威来源，独立主题不重复维护协议。公开 `tools/official-1.der` 仅为 APK 内置 ECDSA 公钥（SHA256：`0ee1ba091628fe571870d228dc3da076855167bb2598e6ad3c967ca0ac43ae3c`）；正式私钥及 App RSA 凭据在两个独立的受保护环境隔离，不进入源码、日志、主题包或作者手中。

本仓使用 [Apache-2.0](LICENSE)，保留 [NOTICE](NOTICE)。

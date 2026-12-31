# JustDid Theme Registry

公开的 JustDid Android 主题规范、开发者和主题登记、可信校验打包、受控签发发布及目录维护。主题源码和正式 Release 独立存于各主题仓；中央 Registry 不托管正式主题资产、不执行外部仓代码、不公开私钥。

**当前状态：** 八个官方主题 v1.0.0 已实际正式发行并收录 [官方目录](https://github.com/just-did/just-did-theme-registry/blob/release-state/catalog.json)；正式 App 与官方签名配置经过真实发布链路验证。生产在无获准任务时保持 `productionEnabled=false`。独立第三方账号完整申请及跨仓发行仍待首次实际验收；门户市场接入不在当前范围。

兼容基线：Android v1.3.1 / code9、Home Contract 1、Renderer 2、DTCG-2025.10。

## 操作手册

| 读者 | 手册 |
|---|---|
| 制作独立主题 | [主题开发手册](https://github.com/just-did/just-did-theme-template/blob/main/docs/主题开发手册.md)（[正式模板仓](https://github.com/just-did/just-did-theme-template)） |
| 申请正式认证的作者 | [主题注册与发布手册](docs/主题注册与发布手册.md) |
| Registry 维护者与密钥管理员 | [登记、签发与发布运维手册](OPERATIONS.md) |

个人无签主题须经手机硬安全校验及用户显式许可，无须作者登记或官方密钥。正式签发必须经过真实授权、审批、Android 验证、正式签名及公开验签。

## 公共技术规范与工具

- [主题控制面契约](spec/registry-control-plane-v1.md)：项目元数据、登记、版本请求及 Schema。
- [首页与日报组件契约](spec/home-ui-contract-v1.md) · [机器 Schema](spec/home-ui-contract-v1.schema.json)。
- [主题包协议](spec/theme-package-v1.md) · [Manifest Schema](spec/theme-manifest-v1.schema.json)。
- [主题包安全规范](spec/theme-package-safety.md)。
- [可信主题工具](tools/README.md) · [固定已验证作者工具版本](https://github.com/just-did/just-did-theme-registry/blob/145ce7ba8dbba78a3e68ce707c439a85af608e21/tools/README.md)。

中央规范与工具为权威来源，独立主题不重复维护协议。公开 `tools/official-1.der` 仅为 APK 内置 ECDSA 公钥（SHA256：`0ee1ba091628fe571870d228dc3da076855167bb2598e6ad3c967ca0ac43ae3c`）；正式私钥及 App RSA 凭据在两个独立的受保护环境隔离，不进入源码、日志、主题包或作者手中。

本仓使用 [Apache-2.0](LICENSE)，保留 [NOTICE](NOTICE)。

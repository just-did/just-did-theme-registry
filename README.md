# JustDid Theme Registry

公开的 JustDid Android 主题规范、开发者/主题登记、可信校验打包及签发发布工作流。主题数据独立维护于各自仓库；本仓不携带主题签名私钥、不执行外部仓代码、不托管正式主题包。Android v1.3.1 / code9、Home Contract 1、Renderer2、DTCG-2025.10 是当前兼容基线。

**当前状态：核心主链路已通过独立私有验收；生产自动签发仍关闭 `policy.json:productionEnabled=false`。** 一次性私有测试工作流和凭据已退役，保留通用回归测试与真实 Android 门禁。正式受保护环境的专用 GitHub App、official-1 私钥与公开 DER 匹配仍须由管理员配置和验证，之后才能经受保护 main 专门审批开启生产能力。任何测试密钥、测试仓或预检结果都不是官方认证。

## 仓库规范

本仓使用 [Apache License 2.0](LICENSE)，保留 [NOTICE](NOTICE)。

- [主题控制面契约](spec/registry-control-plane-v1.md)
- [主页与日报组件契约](spec/home-ui-contract-v1.md)
- [主题包协议](spec/theme-package-v1.md)
- [主题包安全规范](spec/theme-package-safety.md)
- [官方主题签发与管理指南](OPERATIONS.md)

作者可使用 [JustDid 主题模板](https://github.com/just-did/just-did-theme-template)；先使用可信工具无密钥预检、打包并在 APP 中选择未验证来源本地测试。正式认证流程需通过中央请求 PR，开发者不获取官方私钥，不共享 PAT。根 `theme.json`、LICENSE、README 不进入安装包，实际 payload 保持独立 `src/`。

## 本地安全验证

推荐独立 Python 3.11/3.12 环境，安装锁定 requirements；不要将用户本机生产 Python 或签名配置作为隐含依赖。

```sh
python -B -m unittest discover -s tests -p 'test_*.py' -v
python -B tools/theme_pack.py check --src <theme-src>
python -B tools/theme_pack.py pack-unsigned --src <theme-src> --id example.simple --name "示例" --author Personal --min-app 8 --version 1 --display-version 1.0.0 --out <outside-source.jdtheme>
python -B tools/theme_pack.py check-unsigned --package <outside-source.jdtheme>
```

`check` 是静态预检，不等于 Android 真实语义与渲染通过。`tools/android_validate.py` 在固定 Android commit 的临时隔离 checkout 和专用模拟器内验证三个实际用例，失败不会生成可用于签发的通过结果。

## 受控流程

1. 作者注册/版本申请 PR 仅可新增一份对应请求；预检只读取 public API 的精确数据 blob，无 Secret、不执行 PR 头。
2. 维护者实际审核并合并固定版本 PR；受保护 main 可信任务再次验证审批、源码与实际 Android。
3. 独立授权 Job 使用 GitHub App RSA PEM 产生短期单仓只读凭据核实真实 repo/owner、当前权限、tag/commit；与 ECDSA 私钥隔离。
4. 在生成状态分支 reserve 原子保留唯一版本，受保护签名 job 执行 exact manifest ECDSA 签章，固定首次 package SHA；独立 freeze 记账后才发布。
5. 独立发布 Job 仅以 GitHub App 单仓短期 Contents write 上传已签原包，草稿重读验签和 SHA，公开前再次核实授权，最终无凭证公网下载。
6. 记录作业再次独立验证公开资产并写入 `release-state` 生成分支及 catalog。仅展示已真正公开、仍 active 且符合不可变 Release 政策的主题。门户接入另行安排。

同版本冲突不覆盖、不移动 tag、不再签一次；签名中断或丢失冻结原包必须由维护者核查后恢复，绝不把同版本新随机签名当原包。受控手工重试仅已批准的 requestId。撤销名单不使当前 Android 已离线信任签章自动失效。现有 8 套官方 v6 原签包迁移、正式 key 配置、本轮不执行。

## 公钥与私钥

公开文件 `tools/official-1.der` 仅由已发布 Android 内置公开键复制核对，其 SHA256 为：

`0ee1ba091628fe571870d228dc3da076855167bb2598e6ad3c967ca0ac43ae3c`

它只用于复验，不包含私钥。GitHub App 的 RSA PEM 与主题 P-256 ECDSA 私钥不是同一个东西；由管理员在独立受保护环境配置，禁止进入源码、PR、artifact、日志或主题仓。

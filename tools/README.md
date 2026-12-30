# 可信主题工具

本目录为 JustDid Theme Registry 统一工具。作者只使用公开的检查及免签打包命令，不持官方私钥。正式可信执行入口为中央 workflow。

## 作者本地

```sh
python -B tools/theme_pack.py check --src path/to/theme/src
python -B tools/theme_pack.py pack-unsigned --src path/to/theme/src --id example.simple --name "个人示例" --author "Personal" --version 1 --display-version 1.0.0 --min-app 8 --out /path/outside/src/example.simple-1.jdtheme
python -B tools/theme_pack.py check-unsigned --package /path/outside/src/example.simple-1.jdtheme
```

按实际主题声明重复提供 `--capability`，例中只有 diary.dynamic.v1。检查不等于 Android 兼容通过。已官方签发包可以公开 DER 独立验签：

```sh
python -B tools/theme_pack.py verify --package path/to/package.jdtheme --public-key tools/official-1.der --key-id official-1
```

## 受控中央流程

`registry_cli.py` 核验 GitHub 实际维护者审批和固定源提交，仅提取白名单数据。无签准备 `package_pipeline.py prepare-official` 产生固定 manifest、候选 unsigned Android 校验包与 receipt；独立 Android 验证、真实权限检查后保留版本状态。签名 job 的 `sign-approved` 必须取得受保护环境和可信独立审批通道的 exact receipt；工具会同时复核 public DER、hash 及实际 payload。不能直接用开发者提交的 receipt 授权官方签名。正式官方私钥仅由管理员配置，不在作者或外部仓工作流中。

`registry_state.py` 用 release-state 分支 CAS 保留唯一版本与原签包 artifact；`publisher.py` 仅使用 GitHub App 指定仓短期 token，以固定 tag/commit、签名包触发受控发布。测试型 test-1 仅用于私有隔离验证，不代表正式签章。详见 [管理员说明](../OPERATIONS.md) 与 [正式协议](../spec/theme-package-v1.md)。

所有正式生产签发入口默认关闭，直到实际配置保护、审批、独立 Android 与发布测试，以及管理员密钥匹配验证完成。

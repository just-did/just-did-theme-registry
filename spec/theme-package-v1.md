# JustDid 主题包 v1（T05）

适用于独立主题工程；Home 数据/组件/事件详见 [Home UI Contract v1](home-ui-contract-v1.md)，机器可读清单见 [JSON Schema](theme-manifest-v1.schema.json)，打包/验签工具及命令见 [工具说明](../tools/README.md)。

**本 Schema 是作者标准清单，不是完整的受信验证器。** 它采用当前打包 CLI 与移动端实际支持的共同安全子集（例如主题 ID 带命名空间、资源文件直接位于 assets 下、SHA 小写）。JSON Schema 不能验证原始字节签名、重复 JSON 键、ZIP、真实文件大小/摘要、布局语义、接口能力、设备兼容及渲染健康。通过本 Schema 或 CLI 预检不保证可安装。

## 1. ZIP 文件结构

```text
example.jdtheme
├── manifest.json
├── manifest.sig              签名包必需，个人免签包省略
├── global.json
├── home.json
├── diary/day-header.json    可选
├── diary/entry.json         可选
└── assets/example.png       可选，可多个 PNG/WebP
```

- 独立工程源码由 `src/` 管理；manifest.json 由工具重新生成；签名包另生成 manifest.sig，个人免签包无此文件。
- ZIP 内只含上述普通文件条目（无需显式目录项）；允许 STORED/DEFLATED，不允许加密、分卷、ZIP64、符号链接或非普通文件。
- 路径使用 ASCII相对路径，正斜杠分隔。每段 1–80 字符，以字母、数字、下划线或连字符开始，其余允许点；不得为空、以点结尾、绝对路径、盘符或反斜杠。拒绝重复项、大小写碰撞、文件/目录冲突。首版素材仅支持 assets 的直接子文件，扩展名为小写 `.png`/`.webp`，不可使用外部 URI 或多级素材目录。
- 两个日报模板可按需各自省略，宿主采用 APK 内置 V1 对应的 **DivKit 动态默认模板**，不是固定预写原生模板。global.json 和 home.json 必需。
- 大小限制：包文件 ≤10MiB、全部实际展开内容 ≤30MiB（含清单及签名）、总条目 ≤100（故清单 files ≤98）、单个 JSON ≤256KiB。实际 Android 校验器还限制 JSON 递归/元素数量、布局树深/节点/动作、图片真实像素及渲染缓存，详见运行时契约。限制按实际字节计数而非只信 ZIP header。

## 2. 清单字段

除标注可选以外均必需，拒绝未知字段和重复 JSON 字段。

| 字段 | 类型/规则 |
|---|---|
| schemaVersion | 整数 1 |
| homeContractVersion | 整数 1；绑定已实现的 Home UI Contract |
| globalFormat | 字符串 DTCG-2025.10；受限全局令牌子集 |
| id | 稳定 ASCII 主题 ID，推荐 `justdid.paper`；作者包采用小写带命名空间的 ID，≤80字符；禁止 builtin.v1 / builtin.* |
| name、author | 非空字符串，≤100字符，无控制字符 |
| version | 正整数（32 位上限），同一主题 ID 发布新内容时递增 |
| displayVersion | 显示版本，非空字符串，≤64字符 |
| minAppVersionCode | 正整数，安装端真实 APP versionCode 必须达到此值；不代表 APP 的显示版本 |
| minRendererVersion | 整数 1 或 2；layout.visual.v2 必须使用 2，旧能力仍为 1；渲染能力版本独立于 APP、主题版本及签名 |
| requiredCapabilities | 无重复枚举数组：diary.dynamic.v1、home.week.v1、assets.local.v1、layout.visual.v2、assets.variant.v1；CLI 默认声明动态日报能力，使用周视图/本地素材时声明相应能力 |
| global、home | 必须分别为 global.json、home.json |
| diaryTemplates（可选） | object，dayHeader、entry（可各自省略），值仅允许 diary/day-header.json、diary/entry.json |
| preview（可选） | 实际存在的包内素材路径 assets/<basename>.png 或 .webp |
| keyId | 签名公钥标识；已知 official-1、debug 测试 test-1；免签个人包固定 unsigned-personal。标识不是身份认证 |
| files | 除 manifest.json、manifest.sig 外全部实际文件清单；每项 path（相对路径）、bytes（实际字节整数）、sha256（实际字节的 64 位小写十六进制 SHA-256） |

`files` 不是资源目录索引的提示：应和 ZIP 实际普通文件严格一一对应，必需 global/home、可选模板及预览引用全部必须存在；不允许额外文件、重复/大小写碰撞。实际 SHA 与 bytes 由工具计算，不能手填占位值。

## 3. 签名及信任

`manifest.sig` 是对 ZIP 中 **manifest.json 原始 UTF-8 字节** 的 P-256（secp256r1）ECDSA/SHA256 DER 签名。签名不对重新排列或序列化后的 JSON 计算。清单的每个 path/bytes/sha256 覆盖实际包内容，所有主题均须检查文件闭包；签名另用于认证来源。

Android 信任独立于 APK 发布签名：official-1 公钥 DER X.509 SubjectPublicKeyInfo 在正式 APK 内；test-1 只在 debug APK 测试策略内属于可信测试来源。正式 APP 不将 test-1 视为官方可信，不从主题包读取公钥或信任配置。私钥不上 APP，不进入源码树。签名包的认证结果与文件闭包检查分离。

个人包采用 keyId=unsigned-personal 且不包含 manifest.sig；未知公钥、签名无效或缺失时也不得显示官方已验证，仅在其余安全检查全部通过后允许用户明确授权安装未验证包。签名字段存在时仍受长度上限限制（144字节）；路径、文件闭包、SHA、资源、版本、能力与布局校验均不可绕过。授权与原始 manifest SHA-256、签名存在/缺失及其原始 SHA-256 绑定，而不是永久信任作者或 ID。重新打包导致清单或签名变化须独立确认；ZIP 压缩方式/顺序本身不构成不同授权。已装可信内容不能被不同内容同ID同版替换。修改官方源建议复制至个人独立目录并使用不同主题 ID；也需遵守资源授权。详细机制见独立设计文档《Android主题信任与签名机制》。本地工具完整性预检不是 APP 安装授权或渲染验证。

## 4. 校验顺序及兼容

包级工具预检 → 信任分类与文件 digest 验证 → 手机上当前 APP 独立执行同等及更严包校验 → 版本/capability/全局样式/首页/日报模板/素材及主操作槽检查 → 显示主题身份、版本及信任状态，未验证内容需显式逐包授权 → 原子安装（不自动应用）→ 用户显式切换 → 实际运行健康通过后提交 active。

不升级/修改日报数据。新版本与老版本并存；相同 ID/version/相同内容幂等，版本号相同但内容不同拒绝。旧主题在新 APP 重新校验，未知必需 capability 或不支持的 schema/contract/renderer/app 版本不得激活；新可选能力应由宿主提供兼容默认。内置 V1 不通过外部包安装、不得覆盖和卸载；异常时回退保留原包。

## 5. 实际工具命令

在主题父目录运行，路径按实际开发环境替换：

```text
python tools/theme_pack.py check --src jdat-paper-style/src
python tools/theme_pack.py verify --package <真实主题包> --public-key <对应可信公钥DER文件> --key-id <official-1或test-1>
```

个人主题可用 pack-unsigned / check-unsigned，无需密钥。生成签名包需使用受保护的对应私钥，完整参数见工具 README。作者不需要、也不应取得正式私钥。签名包经 SAF 选择本地文件安装，安装完成再从切换主题选择，不需要主题市场或网络。

### 渲染能力 2（视觉扩展）

主题包结构和签名仍为协议 1，首页业务契约仍为 1。使用下列视觉扩展时，制作命令必须新增 `--capability layout.visual.v2`；CLI 自动将 minRendererVersion 置为 2，旧版 renderer 1 不接受该包。未使用扩展的原协议主题仍按 renderer 1 校验。APP 同时检查声明、布局和本地素材，不凭 CLI 通过直接认为可渲染。

- home.json 顶层可附加 `jd_style`，包含 colors / topbar / feed / composer / week；colors 最多 32 个 `jd_local_*` 标识各声明 light/dark 不透明颜色，只能直接引用，不能执行表达式。其他 slot 字段须遵守宿主 HomeVisualStyle 白名单。元数据不交给 DivKit 解释。
- DivKit background：至多两个图层，solid、gradient、私有静态 PNG/WebP image；gradient angle 0–360，colors 或 color_map（二选一），2–6 色，color_map position 0–1 严格递增；图片只允许 `jdtheme://local/assets/<basename>.png|webp`，scale 及内容对齐为白名单，alpha 0–1；不接受 filters、预加载、外网或任意文件路径。图片上必需文字需有不透明且对比度合格的承载表面。
- 分角 corners_radius 使用 top-left、top-right、bottom-left、bottom-right；值 0–32。shadow 需要 has_shadow=true，color 不透明、alpha 0–0.5、blur 0–16、offset x/y −8–8。容器 content_alignment_horizontal / vertical 和 item_spacing（0–24）为有限枚举及整数；布局其余尺寸按既有边界，非核心槽的子元素宽度可选 match_parent weight 1–8 或 wrap_content constrained 布尔值。核心槽仍为宿主、不可隐藏，首页根不可压缩其空间。
- 日期字段支持独立日/月、MM.dd、相对日期与星期；必显 jd_day_title、jd_day_short、jd_day_short_slash 或 jd_day_number+jd_day_month / jd_day_month_zh，根日期容器或主日期文字可声明宿主唯一动作 open_day。日报仍须有一次正文、时间和一次状态（jd_entry_status 或 jd_entry_sync_label），不得隐藏/裁切正文。visibility 仅允许绑定宿主提供的可见性字符串，并限制与目标字段、scope 的组合。
- 核心安全语义不变：禁止任意变量、函数、执行脚本、网络、动态 URL、自由 action、任意透明或遮盖正文；必须明暗色及语义前景/背景色对、节点数、深度、宽高和图片解码限制。Android Validator 对两态及今日/历史、待同步/已同步/续段样例做真实 DivKit 模型解析与文本对比度检查，仍需真机渲染验收。

Renderer 2 的 native slot style 与合法可见性、日/条目派生色、明暗素材细则以 [Home UI Contract](home-ui-contract-v1.md) 及其机器 Schema 为准。静态图只允许在 Home 根的装饰 image 上使用 jd_light_art_visibility/jd_dark_art_visibility，两个素材均须纳入 manifest 文件闭包，不能因当前模式隐藏而豁免验证；最多2项、各≤144dp、总≤192dp。正文字号、主日期/时间/状态及业务操作必须继续真实可用。新 renderer 不代表所有 DivKit 节点或 CSS/HTML 能力均开放。

已存在的旧 renderer 1 包/签名保持有效；缺少日报模板时使用原 legacy-v1 兼容模板。当前 Renderer 2 是本地开发候选，模型解析和安全校验通过只是必要条件，不代表完整实际视觉、物理手机验收或正式发布。

已加入新的真实日期短格式 MM/dd、相对日期+星期、真实已加载日记录数及今日空态字段；不支持任意统计或伪造状态。空态可见性仅准对应文本。ENTRY 分角直接整数绑定仅两个宿主日组首末半径（上角 jd_entry_day_top_radius，下角 jd_entry_day_bottom_radius），来自 feed.day_group_radius（0–32dp）和真实组位置，不能用通用变量。回到今天仍为宿主原生动作，仅可由受限按钮样式调整外观。

同组条目也可选择独立呈现：jd_style.feed.group_content 为 combine（默认）或 separate，Renderer 2 ENTRY 可用真实 jd_entry_group_time 和 jd_entry_group_sync_label 各一次替代普通时间/状态，且两者必须直接绑定 jd_entry_group_footer_visibility，禁止混用。组末 pending/synced 可见性仅装饰文字/图片；除宿主实际组边界外不允许虚构记录状态。

周视图原生月背景素材 month_background_asset 使用同包安全平面 PNG/WebP 文件名，仍纳入 manifest 文件闭包与 assets.local.v1；提示、尺寸、轨道结束、固定占位文案均是 HomeVisualStyle 白名单字段，不开放周日期计算、任意内容或业务动作。

Renderer 2 的原生外框切角/菱形时间标记为受限静态轮廓，安装时额外检查日期和日报根、真实主日期、保护 padding、独立 marker gutter 及垂直范围；不是支持任意 CSS clip-path。完整跨文件规则见 Home UI Contract。

Renderer 2 的 native 静态素材字段 leading_asset、title_end_asset、month_background_asset 保留原单 basename 字符串；需要不同明暗素材时可使用严格 `{"light":"a.png","dark":"b.png"}`，必须同时声明额外能力 `assets.variant.v1` 与 `layout.visual.v2`、`assets.local.v1`。两个文件都必须是包内 assets/ 下普通平面 PNG/WebP 并通过尺寸、解码与路径安全校验，即使当前仅显示其一。不能留空 dark、添加额外键、使用 URL、路径跳转或条件表达式。宿主按实际明暗选取，旧单字符串主题不变；仍处开发中的 renderer 2 旧候选遇到未知新 capability 会拒绝，新包因此不会被误装到不支持此扩展的旧版本。

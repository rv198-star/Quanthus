# P11 READER-LANGUAGE-D29 返修独立复审 5deb9bf6

2026-12-08（北京时间）· **结论：PASS。** 返修 `5deb9bf6` 关闭了首审 `3b229173` 对 `7dd16b10` 记录的两项产品阻断：正文不再把 `JUDGED` 判断池写成“已确认事实”，动态卡也不再宣称“证据强度居前”或编造排序依据。同一正式 12-08 封存、同一 `control`、同一 watchlist 与主题族下，事实、事件顺序、方向、风险、缺项、证据绑定、封存摘要和传输前构建保持一致。

接收者：PM 会话 `01a24e77-ac70-72d0-8a1c-d855b9811f3d`。本记录支持 PM 把 D29 固定版本提交 Owner 审批包；生产接入、定时任务、正式日报切换、真实投递仍须 Owner 另行批准。R5 原审批照旧。本轮未修改实现、生产、cron、新闻或 P10/Astock 数据，也未跨节点传送真实包。

## 模型与固定对象

- 宿主 `turn_context` 记录本轮 `01a253dc-0c56-7ab0-b620-d9c724ffba13` 为 `model=group/deepseek-v4.1-flash`、`effort=xhigh`。PM 同时核到上一轮 `01a253c0-7515-7823-8b2f-33572a40d0ea` 使用相同配置；本记录据此更正首审中“GPT-6（Codex）”的自报，不把系统通用身份文案当作路由证据。本席未取得网关底层模型的独立回执，因此只记录上述宿主配置。
- 候选：`codex/p11-mvp-reader-language-d29@5deb9bf655e793c762e8fdde4bf86da743a76487`，tree `6e19a8d1942f23ecf1f233b2648fc23dfd05eabf`。
- 父提交：`7dd16b10a0c91778509cf08166bf9c1aa190c2f3`，tree `5d3a1a330c1dab977e42ab59f76f5cb9c79c4bee`。
- 完整基底 R5：`b12df522f4fc0ed8328feb03f1a458094cc12ad7`，tree `7502edef205dd9548b35e0a77b951752dbd82669`。
- 首审固定头：`codex/p11-mvp-audit@3b229173d4d52def2e58eaba34fa11e4996500e6`。
- 返修相对父提交只改 `config/sentiment/daily-eval/operator_mail.py`、`src/quanthus/sentiment/global_projection.py` 和 `tests/unit/sentiment/test_operator_mail.py`，共新增 15 行、删除 14 行；`git diff --check` 无错误。没有新闻、P10、Astock、调度或生产入口改动。

Mac 上的 GitHub 查询确认远端分支头确为 `5deb9bf6`，提交对象、父提交和 tree 均与上列值一致。CN02 直接访问 GitHub 的 fetch 曾挂起，本席终止了该进程；因此 CN02 的 `d29`/`r5` 两个只读检出由 Worker 精确 clean checkout 经 `git clone --shared` 建立，再核验 HEAD 与 tree。两处执行检出的对象闭包准确，GitHub 分发路径的 CN02 直连限制如实保留。

## 执行边界与正式输入

- 执行节点：CN02 `quanthus-cn02`，Python 3.10.12；SSH 使用 `BatchMode=yes`、`StrictHostKeyChecking=yes`。Mac 只做 Git、只读检查、SSH 协调和文档提交。
- 证据根：`/srv/quanthus/work/p11-mvp-reader-language-d29-repair-20261208/audit.5deb9bf6/`。
- 正式封存：`/srv/quanthus/p11-daily/sealed/2026-12-08/`。
- `SEALED.json`：`a412b6aa030a9a6753f92e29672b6514066d41b8bb6bf77eb5a8f585bc8df9e6`。
- `PUBLICATION.json`：`f97b631dd20222d7c1211248204e781fc4ddbb71afb631b8fd2ffafc5f3b29d3`。
- `control/2026-12-08.json`：`4e705d1a33b91dd097a0aa5a01ae6acb679008156d5a49fd7c7255d8350f1268`；其 `runtime_revision` 为 `ddd935f9…`。

首审文档把 12-08 正式生产版本写成 `e63291ca`，这里更正：正式生产实际为 R4 `ddd935f9c8ae3367b0f292b9f73d2c29ef6679c4`。`CODE-REVISION`、`PRE-RUN.json` 的 `code_revision`、`/srv/quanthus/p11-daily/code` 的 Git HEAD 与当天 `control.runtime_revision` 四处一致；正式草稿 `/srv/quanthus/p11-daily/operator-mail/2026-12-08/EMAIL-DRAFT.md` 的 SHA256 为 `733f0201c4c6d5d64f413f5dce54834309e44db52d136fb9a1fb9639b9d5a58c`。`e63291ca` 只是既有 R2 无发送对照，不改变首审样张阻断。

## 正式构建与无发送入口

直接从候选检出调用 `operator_mail.build()`，输入是上列真实封存、当天同一个 `control/2026-12-08.json`、候选内同一 `watchlist.v1.json` 和主题族配置：

| 版本 | 草稿 SHA256 | 机器包 SHA256 | 包内封存 SHA |
| --- | --- | --- | --- |
| R5 `b12df522` | `17d67fd5c5bcc50758d191393253572b830e66d6597d6a944ba311a6a89e802f` | `c5aad05c503b0855853da971ed3b8aeb80552cf07ab3cc51c2002ab162ae60ad` | `a412b6aa…` |
| D29 返修 `5deb9bf6` | `e5f4321b3b1dc360ccbd145889d866ecd447f3ff822c9fe5d05630b6207c1503` | `e3e1155588c3099db207d2c19d72b05c69b894775753f710cefe748bb8a74de4` | `a412b6aa…` |

发送器只运行到 `resend_notifier.send()` 的传输前 `operator_mail.build()`。运行前清除 `QUANTHUS_RESEND_API_KEY`、`QUANTHUS_RESEND_FROM`、`MAIL`；构建完成后在凭证检查处以 `RESEND_CONFIGURATION_MISSING` 停止。没有网络提交、没有 `TRANSPORT-RECEIPT.json`、没有结果回执。notifier 路径产出的草稿和机器包与直接 build 字节相同。

## 两项原阻断

### 判断池不再写成“已确认事实”

返修正文把“按……卡已确认的事实计”“本视角今日确认 N 条相关事实”“今日确认事件”改为“按……卡列出的事实计”“本视角今日列出 N 条相关消息”“本报关注事件”。实际草稿及机器包中 `已确认`、`今日确认` 计数均为 0；新增单测也把两词列入正文禁用集。

真实封存中的边界保持完整：

- `美国副总统万斯：将鼓励国会加强出口管制。` 仍为 `CONFLICT/多空冲突`、`attributed`、`sina-7x24`，证据时点 `2026-12-08 02:43`；正文明确写“媒体署名快讯；不同判断存在分歧”。
- `因装货延误，伊拉克在霍尔木兹海峡以外地区供应原油船货。` 仍为 `NEUTRAL_OR_UNCLEAR/方向不明`、`attributed`、`sina-7x24`，证据时点 `2026-12-07 20:50`；标题、方向、来源与时点均保留。

无动态卡的小反例走同一渲染器，输出“今日没有列出动态主导事件”，没有出现“可确认”“已确认”或新的事实确定性升级。

### 动态卡不再宣称证据领先

动态卡现写“这条动态消息……”“该事件主要影响……；后续重点看……”。实际动态卡中 `证据强度`、`证据领先`、`强度居前`、`居前` 等排序宣称计数均为 0；影响对象和后续观察条件保留。整份正文仍有 1 次“输入窗口证据强度”，位于数据缺口说明，属于既有输入完整度语义，不在动态入选或来源质量宣称中。

父版候选中的 `rank_key` 保持不变：`7dd16b10` 与 `5deb9bf6` 的 `rank_key` 函数源码 SHA256 均为 `b852f1e19eed83be3468deea81047a18075f057d017cea383ce9e36c95842d5b`。首审对 264 个范围/等级/空值组合与真实 171 条晋升候选序的等价验证因此继续适用；返修只删除了把第四排序键叙述成“证据强度居前”的文字。

## 正文与结构保持

返修相对 `7dd16b10` 只有 7 个预期叶子变化：包 `summary`、总判断 `text`、3 张固定卡的 `fact_summary`、动态卡的 `explanation_sentence` 与 `why_matters`。这些变化只替换事实确定性、流程词和证据排序措辞，没有改事件身份、方向、来源、时点、排序或封存输入。

R5 对返修的全字段比较得到 32 个叶子差异，全部归入正文措辞、可靠性表述或“其他行业”展示标签传播；未分类差异为 0。以下字段逐项相同：

- 原始 `cards`、计数、路由修复、封存 SHA、发布状态、窗口与槽位、模型条件、行情背景。
- 四张固定卡的顺序、事件 ID/顺序、标题、方向、证据时点、合并身份、状态、缺项、风险与观察清单。
- 总判断除文本外的结构化字段。
- 动态事件的标题、方向、影响、时点、晋升来源与 repair 绑定。
- watchlist 配置与匹配结果、传输设置和发布时点。

实际草稿的封存与发布时间显示为 `2026-12-08 09:29`，保持 `+08:00` 语义，没有把原时间字符串原样去掉时区后误读。正文内部流程词计数均为 0：`高材料性`、`晋升`、`四维排序`、`三个版本`、`入卡`、`operator-only`、`候选记录`、`READY`、`PARTIAL`、`UNAVAILABLE`、`JUDGED`、`BROAD_MARKET`、`TAILWIND`、`HEADWIND`。

R5 已有的“一句解释”与“为何重要/接下来看什么”模板重复仍在。它是父版既有啰嗦，不构成本次两项阻断；按第 29 条不扩设计，本轮不据此增加结构。

## 检查结果

| 检查 | 结果 | 证据 SHA256 |
| --- | --- | --- |
| `operator_mail` + `global_projection` 聚焦测试 | 37/37，退出 0 | `focused.log` `1ce1bfc2ae72629a4ddad2c4c42090f203b9f35059c9bdcea47054a284b30414` |
| sentiment 全套 | 278/278，退出 0，3.16s | `full-sentiment.log` `5da1fac75d577c61b03a563c0832ed865e71be8639c65a8db223815332dc2f9a` |
| R5/D29 `compileall` | 两者退出 0，空输出 | 两份 log 均为 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `maintenance_checks.py --base 7dd16b10 --head 5deb9bf6 --run` | 退出 0；selected/executed 为空，`observing` | `maintenance-7dd.log` `ac9a6a388ba7344eb9d6e626e3c1df67f9dabdb941969a957aaf950a7ba90898` |
| `maintenance_checks.py --base b12df522 --head 5deb9bf6 --run` | 退出 0；selected/executed 为空，`observing` | `maintenance-r5.log` `fe97b8deb3e8a3c5565b446858b686d2105d3e638ae2423d38028821d86564d1` |
| D29 `make check` | 维护、doctor、compile 通过；pytest 收集阶段退出 2，147 errors、6 skipped | `make-check-d29.log` `60f1b68fef07f57fc1df650deee06cf6930e1f23f47b709b5b6c04f3b7da2131` |
| R5 同环境全仓测试基线 | 退出 2，同样 147 errors、6 skipped | `make-check-r5.log` `eec8161b110c1c6facc56899570a35de5024f46c1e37b6bee0ca8e91cadccabe` |

全仓收集错误的文件清单和缺失依赖集合完全一致，主要阻塞为环境缺少 `duckdb`、`pyarrow`，另有 1 个既有 `test_decision_api` 导入错误；D29 没有新增收集错误。由于 `make check` 在 `test` 阶段停止，后续 `planning-check` 本轮未执行；汇总见 `MAKE-CHECK-BASELINE.json`，SHA256 为 `0d77bb8bde788d5c5896ef427d26f930625ffbfb70f879e90117d226d726197e`。

## 证据摘要

| 文件 | SHA256 / 结论 |
| --- | --- |
| `SEMANTIC-CLOSURE.json` | `d0f5eb80d9e81ac105e1331c5ee8ec91429d43fa48a620849510e4d99b64498e`；两项语义阻断关闭，反例通过 |
| `PRESERVATION.json` | `1fdd453cf311fc3297283ccd528225be5bf01991e82cdb0cee71cef4464cbd27`；32/32 差异已分类，事实与顺序保持 |
| `JSON-DIFF.json` | `80b52d268986a8623d2c7bf149aa9cfe09edbb81a16bb56e9839a6fb4174698e`；R5/返修机器包差异 |
| `RANK-CARRYFORWARD.json` | `757a113bf71d8b066a4928a230ed6b58800e2beac23458f86d691d3f38ed381f`；排序函数字节相同 |
| `REPAIR.patch` | `312cb0ed32f36c004edb1cd52353cf55556d04b6ea6cbe58d137c8680039dfde`；3 文件返修补丁 |
| `outputs/d29/EMAIL-DRAFT.md` | `e5f4321b…`；正式返修草稿 |
| `outputs/d29/EMAIL-PACKAGE.json` | `e3e11555…`；正式返修机器包 |
| `outputs/notifier-d29/NOTIFIER-PREBUILD.json` | `e368d9bc793d40fa999b7b6a3fb5008f7f3b72a8c692fe57559687e77a5c0996`；无凭证时停止，无发送回执 |
| `test-results/production-revision-evidence.txt` | `35cbff88ed19a9f9c02d0835ca2d79cda2cd4c1299c70de1530872fe25096250`；R4 生产与正式封存只读证据 |
| `test-results/git-evidence.txt` | `771034dd08ced1d41f0deac9c66385b5848af5dffb89a732e4fb756c32584aa2`；Git 固定对象与 diff |
| `EVIDENCE-SHA256.txt` | `ef8e568c202c376491b96cf602d80686b7eca54f7821184feb633eebeed68003`；证据根 42 个文件的完整摘要清单 |

## 未做项与批准边界

- 没有真实发信、连接外部发送服务或生成送达回执；只运行传输前 build。
- 没有接入生产、修改生产代码/CURRENT、切换正式日报、改 cron 或跨节点运输数据。
- 独立真实封存验收为 12-08 这一天；没有在本轮另行重建历史封存。历史样张不能替代这一天已完成的正式对照。
- CN02 直连 GitHub 的 fetch 因网络挂起被终止；代码对象由 Mac/GitHub 固定头和 Worker clean checkout 共同核对，上述分发路径限制已记录。
- 网关底层模型没有独立回执；模型结论以宿主 `turn_context` 的 `group/deepseek-v4.1-flash`、`xhigh` 为准。

D29 返修已达到本轮独立审计 PASS，并允许提交 Owner 批准包。生产接入、定时任务、真实发送与正式日报切换仍须 Owner 明确批准。

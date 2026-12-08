# P11 READER-LANGUAGE-D29 独立审计 7dd16b10

2026-12-08（北京时间）· **结论：FAIL，暂不提交 Owner 生产接入批准包。** D29 已清除正文中的高材料性、四维排序、晋升、三个版本、入卡和内部状态词，并在真实 12-08 封存上保持事实集合、事件顺序、方向、时点、缺口、路由、风险和观察清单不变。失败点在语义：正文把进入 `JUDGED` 判断池写成“已确认事实”“今日确认事件”，动态卡又把第四排序键的来源质量写成“证据强度居前”。真实样张中的媒体署名快讯、多空冲突和方向不明条目因此被写成更确定的结论。

接收者：PM 会话 `01a24e77-ac70-72d0-8a1c-d855b9811f3d`。本轮只审固定候选，不改实现、不接生产、不发信、不跨节点传送、不派发下级会话。R5 的原审批不受影响；D29 未获独立 PASS 与 Owner 另批，不得上线。

## 模型与固定对象

- 审计席开始：实际运行 **GPT-6（Codex）**；封存本记录时仍为 **GPT-6（Codex）**，未中途切换模型。
- 候选：`codex/p11-mvp-reader-language-d29@7dd16b10a0c91778509cf08166bf9c1aa190c2f3`，tree `5d3a1a330c1dab977e42ab59f76f5cb9c79c4bee`。
- 父提交：`b12df522f4fc0ed8328feb03f1a458094cc12ad7`，tree `7502edef205dd9548b35e0a77b951752dbd82669`。
- 治理：`origin/codex/p11-mvp@f9a1793f`，本轮依据第 3、17、26、28、29 条。Worker 为 SWE-2.1。
- 候选只改 `operator_mail.py`、`global_projection.py` 及两份对应单测，共新增 47 行、删除 42 行；`git diff --check` 无错误，没有数据、新闻、P10、Astock、调度或生产入口改动。
- 正式 12-08 生产仍由旧 runtime `e63291ca3949c974584cecba50946b7891cc81c0` 生成，生产草稿 SHA256 为 `733f0201c4c6d5d64f413f5dce54834309e44db52d136fb9a1fb9639b9d5a58c`；本审计没有把 D29 样张冒充生产草稿。

## 执行边界

- CN02 `quanthus-cn02`，Python 3.10.12；SSH 均使用 `BatchMode=yes`、`StrictHostKeyChecking=yes`。
- 从 GitHub 在独立证据根精确检出了 R5 与 D29 两个 worktree，HEAD/tree 精确一致且工作区干净。
- Mac 只做 Git、只读查阅、SSH 协调和文档提交；项目代码、构建、测试、编译和维护检查只在 CN02 隔离目录执行。
- 证据根：`/srv/quanthus/work/p11-mvp-reader-language-d29-audit-20261208/`。

## 正式封存与真实构建

正式输入为 `/srv/quanthus/p11-daily/sealed/2026-12-08/`：

- `SEALED.json`：`a412b6aa030a9a6753f92e29672b6514066d41b8bb6bf77eb5a8f585bc8df9e6`。
- `PUBLICATION.json`：`f97b631dd20222d7c1211248204e781fc4ddbb71afb631b8fd2ffafc5f3b29d3`。
- Worker 输入副本的 `SEALED.json` 与生产字节 SHA 完全相同。

同一正式参数 `control=/srv/quanthus/p11-daily/control/2026-12-08.json`、`watchlist=<candidate>/config/sentiment/watchlist.v1.json`，直接调用 `operator_mail.build()`：

| 版本 | 草稿 SHA256 | 机器包 SHA256 | 包内封存 SHA |
| --- | --- | --- | --- |
| R5 `b12df522` | `17d67fd5c5bcc50758d191393253572b830e66d6597d6a944ba311a6a89e802f` | `c5aad05c503b0855853da971ed3b8aeb80552cf07ab3cc51c2002ab162ae60ad` | `a412b6aa…` |
| D29 `7dd16b10` | `92f0dd8f2420e4388df7bdcac40b6f20988c3212f964a54a485c50e8f9178f75` | `156d62b6f6ec96c5f32ba1b872c795e5a752419d1b5994a931ba2c7149b02c6e` | `a412b6aa…` |

另用发送器 `resend_notifier.send()` 的正式传输前路径复核。运行前清除 `QUANTHUS_RESEND_API_KEY`、`QUANTHUS_RESEND_FROM`、`MAIL`，因此先完成同一 `operator_mail.build()`，随后在 `_settings()` 以 `RESEND_CONFIGURATION_MISSING` 停止，没有网络提交、没有 `TRANSPORT-RECEIPT.json`。R5/D29 此路径的草稿和机器包均与上面的直接 build 字节一致。

## D29 已关闭的部分

真实 12-08 D29 草稿中，下列流程词计数均为 0：`高材料性`、`晋升`、`四维排序`、`三个版本`、`入卡`、`operator-only`、`READY`、`PARTIAL`、`UNAVAILABLE`、`JUDGED`、`BROAD_MARKET`、`TAILWIND`、`HEADWIND`。R5 对照分别还能看到 9、1、2、9、5、1 次部分关键词及 1 次 `UNAVAILABLE`。固定卡状态使用“就绪/不可用”，封存与发布时间也按现有 `_clock()` 呈现为北京时间。

Worker 五天历史样张的 D29 正文作只读补充检查，均未出现上述内部短语；它们不是本席的独立多日真实重建，本席独立执行的真实封存验收是 12-08 这一天。

全字段机器包比较得到 32 个叶子差异，全部归入既定正文措辞、可靠性表述或“其他行业”展示标签传播，未分类差异为 0：

- 原始 `cards`、计数、路由修复、封存 SHA、发布状态、窗口与槽位、模型条件、行情背景输入逐字段相同。
- 四张固定卡的 ID/顺序、事件 ID/顺序、标题、方向、证据时点、合并身份、`watch_condition` 均相同；风险列表和观察清单相同。
- 总判断除文本外字段相同；动态主导事件的标题、方向、影响范围、时点、晋升来源相同。
- “证据多可靠”由“三个版本方向一致/不一致”改为“来源、时点和是否存在分歧”，符合第 29 条要求；事实判断仍保留 `CONFLICT`/`方向不明` 标签。

`_impact_labels -> rank_key` 变更也已独立核验。父版用 `impact_labels == ["未映射对象"]` 判无范围，候选版直接过滤 `UNAVAILABLE`、`None`、空字符串后判断是否存在有效范围；两者对空范围、混合空值、有效非宽基范围、`000300.SH`/`BROAD_MARKET`、`OTHER_SECTOR` 以及 `official`/`attributed`/`UNGRADED` 的 264 个组合排序键全部相同。真实 171 条晋升候选的排序数组也完全相同，`direction` 仍不进入排序键，冲突和无明确方向不会改变顺序。

## 阻断一：把判断池写成“已确认事实”

**触发条件。** 任一 `state=JUDGED` 的候选进入固定卡或总判断；该状态只表示三个模型版本完成判断，不表示媒体转述已经独立核实。真实 12-08 正式 build 已触发。

D29 正文写出“按……卡已确认的事实计”“今日已确认事实”“本视角今日确认 3 条相关事实”“今日确认事件 5 条”。同一正式数据中：

- `美国副总统万斯：将鼓励国会加强出口管制。` 来源为 `sina-7x24`、标题等级 `attributed`；v2.6.14 为 `NEUTRAL_OR_UNCLEAR`、v2.6.15 为 `HEADWIND`，合并后明确标为“多空冲突”。页面自身还写“媒体署名快讯；不同判断存在分歧”。
- `因装货延误，伊拉克在霍尔木兹海峡以外地区供应原油船货。` 三版 state 都是 `JUDGED`，direction 都是 `NEUTRAL_OR_UNCLEAR`，来源等级仍是 `attributed`，但被归入“本视角今日确认”的事实集合。

**影响。** “JUDGED”是模型处理状态；“已确认/今日确认”是读者面对事实确定性时更强的主张。第 29 条第 1、2 项要求正文只写来源、时点和分歧，只改措辞、不动事实与结论。当前写法把媒体署名、争议未决或无方向条目改成已完成确认的事实，改变确定性并抹平了下一行仍在提示的证据边界，故是产品阻断。

## 阻断二：“证据强度居前”写成选择依据

**触发条件。** 动态主导事件来自晋升候选，`why_matters` 固定写“影响范围和证据强度居前”。12-08 已触发。

实际排序键依次为影响范围、预期外程度（`ordinal_max`）、持续性（`document_count`）、来源质量、事件 ID。来源质量在第四位；真实 171 条晋升候选全部为 `attributed`，动态头卡来源质量键为 1，并非因“证据强度”高于其他候选而入选。选中事件的“证据多可靠”也只写“媒体署名快讯；证据时点……”。

**影响。** 该句把“影响范围居首、后续键完成平局排序”叙述成来源证据已经居前，夸大了实际证据质量。第 29 条要求读者能区分事实来源和强弱边界；该表述改变解释语义，和第 29 条“只改措辞、不动事实与结论”不符，也是产品阻断。

## 与原模板啰嗦的边界

R5 和 D29 都仍有多处“这条事实的方向判断为……”以及 `why_matters`/`watch` 的重复句。这些句式在父版本已存在，不是 D29 引入；本轮第 29 条只清理内部流程词，未把更广的模板啰嗦列为 D29 阻断，也不据此扩展设计。上述两项阻断只针对 D29 新增的确定性升级和证据强度误述。

## 检查结果

| 检查 | 结果 | 证据 SHA256 / 说明 |
| --- | --- | --- |
| 聚焦测试 | 37/37，退出 0 | `test-results/focused.log` `1ce1bfc2…` |
| sentiment 套件 | 278/278，退出 0 | `test-results/sentiment.log` `9d2c2a52…` |
| R5/D29 `compileall` | 两者退出 0，空输出 | 两份 log 均为 `e3b0c442…` |
| `maintenance_checks.py --base b12df522 --head 7dd16b10 --run` | 退出 0；selected/executed 为空，`observing` | `test-results/maintenance.json` `42287b66…` |
| D29 `make check` | 退出 2；pytest 收集阶段 147 errors、6 skipped | `test-results/make-check-d29.log` `89aabf39…` |
| R5 同命令基线 | 退出 2；同样 147 errors、6 skipped，错误文件清单逐项相同 | `test-results/make-check-r5.log` `4ade3f58…` |

全仓 `make check` 未到应用断言阶段，失败来自隔离环境缺少 `duckdb`、`pyarrow` 等可选依赖；D29 与父版本错误集合完全相同，本记录没有把它写成通过。

关键复现材料：

| 文件 | SHA256 / 结论 |
| --- | --- |
| `JSON-DIFF.json` | `414d84c152afb8b9bd961ac5918fa7e7404f396de063e3dfdf1e398556488fb0`；32/32 差异归类 |
| `PRESERVATION.json` | `1fdd453cf311fc3297283ccd528225be5bf01991e82cdb0cee71cef4464cbd27`；事实与顺序保持 |
| `RANK-POOL.json` | `a954f87035a34a6a9442ef5263c97bd49454a091dfed14103d2f3041f4a1aa2d`；171 条均为 attributed |
| `RANK-EQUIVALENCE.json` | `5473a638da966175851a886ee3adcd59fd6ee5b129c07e64e77d34c517c3b545`；264 个组合 0 差异 |
| `FACT-CERTAINTY.json` | `a12d6de8fbd6dee77a2a0eb986252d409260dce72147858cd1da24413bce0274` |
| `outputs/notifier-r5/NOTIFIER-PREBUILD.json` | `0fc35bc92613edf7a33d6f1abaaf62afb3766fb8baac7f5e153ba66f6659b4e0` |
| `outputs/notifier-d29/NOTIFIER-PREBUILD.json` | `c98b13ac70eec7f1de4e87df6b891f665563d5dbe3b191e85494bfffa132343d` |

## 未跑项与放行条件

- 本轮按要求没有调用外部发送服务，没有真实投递或送达验收；发送器只运行至传输前 build，缺凭证时停止。
- 没有在 D29 上独立重建历史四天真实封存；历史样张只作 Worker 证据的只读补充。12-08 已独立完成真实封存 R5/D29 对照。
- 没有修改或切换生产、cron、P10、Astock、CURRENT，没有跨节点传送真实输入。
- D29 的退场条件：正文不得把 `JUDGED`、媒体署名或冲突/方向不明事实称为“已确认/今日确认”；动态卡应准确描述实际排序，不得把第四排序键的来源质量写成主要入选证据。
- 修复后需在新的固定 SH 上重跑同一正式无发送入口、12-08 真实封存事实/顺序保持和冲突/方向不明反例，独立 PASS 后才可提交 Owner 考虑。生产接入、定时任务、正式发信和正式日报切换仍需 Owner 单独批准。

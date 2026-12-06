# P11 舆情专家 MVP 审计席：待命记录与审计检查清单

状态：`STANDBY_2026-12-07_R3.1`（预读完成，等待 PM 发送 R3.1 固定版本；本文件不含审计结论）

基线：`codex/p11-mvp-audit@74b871a8`（PM 已推送的 `codex/p11-mvp@74b871a8`，其中 P11 代码与
`1a0aa86b` 逐字节相同：`1a0aa86b..74b871a8` 只有三份文档变更）。

## 边界

- 只审 PM 发来的固定版本、隔离样张、生成命令、SHA256、验收条件和部署边界；不看 W1 会话或中间提交。
- 不修改实现或生产文件；本席只写 `docs/work-items/p11-*`。不部署、不改 cron、不改生产邮件、不请求 Owner 批准。
- Mac 不运行代码、测试、脚本、回放或数据处理。正式审计的运行只在节点 `/srv/quanthus/work/<job-id>/`。
- 结论只向 PM 发送一次（`send_message_to_thread`，PM 会话 `01a24ba7-1e92-7570-bc7d-b26318d44ae9`）；
  真实阻塞也只发一次。不联系负责人会话，不派发下级会话，不主动轮询。

## 预读范围（已完成）

- `docs/design/p11-governance-charter.md`：MVP 定义、验收口径（连续 5 个交易日、3/5 可用且无
  “输入里有但未入卡”）、冒烟条件（12-02 后量子密码公告与 MiniMax M4 入卡）、证伪条件、
  第 4 条执行位置与目录规范、第 5 条审计席待命规则。
- `docs/work-items/p11-mvp.md`：板块进度表（四个固定视角、动态主导事件、硬风险、持仓/观察清单）、
  W1 首个交付为整份日报样张、生产边界。
- `docs/design/node-deployment-layout.md`（`origin/main`）：`/srv/quanthus/{work,run,logs,receipts,config}`
  规范与 `config/node/<node-id>/chang.log`。
- `docs/maintenance/lessons.md`：按任务场景选择原权威、精确绑定 base、保留恢复记录。
- `1a0aa86b` 关联代码与测试：`config/sentiment/daily-eval/operator_mail.py`、
  `src/quanthus/sentiment/global_projection.py`、`tests/unit/sentiment/test_global_projection.py`、
  `test_operator_mail.py`、`test_resend_notifier.py`；相邻入口 `launch.py`、`cn02-cron.sh`、
  `resend_notifier.py`、`mirror.py`、`daily_contract.py` 的封存与发信边界。

预读观察（供与固定版本对照，不是结论）：

- `1a0aa86b` 的四张固定卡是占位：三张 `UNAVAILABLE`、市场温度 `PARTIAL`，`missing_items` 是英文内部
  标识（如 `qualified_macro_policy_facts`）并直接打印到邮件；动态卡按各版本 `model_confidence` 最大值
  排序，不是按重要性排序。
- 读者可见正文仍带“事件明细附录”：英文方向枚举、JSON 置信度、状态枚举、`sealed package SHA256`，
  `card['event']` 直接打印事件编号。`test_operator_mail.py` 仍断言草稿含 `sealed package SHA256`。
- `operator_mail.build` 校验 `PUBLICATION.receipt_sha256 == sha256(SEALED.json)` 与
  `SEALED.members[BRIEF-CARDS.json] == sha256(BRIEF-CARDS.json)`；`resend_notifier.send` 只接受
  `ON_TIME` 的封存。隔离样张不应调用 `resend_notifier.send`。

## 审计检查清单（收到固定版本后逐项执行并记录）

### A. 版本与样张绑定

| # | 检查 | 方法 | 通过条件 |
|---|---|---|---|
| A1 | 固定 commit/tree | `git cat-file -t <commit>`、`git rev-parse <commit>^{tree}`、与 `1a0aa86b` 的 diff 范围 | 与 PM 给定值一致；commit 可达、tree 哈希一致；记录两值 |
| A2 | 样张哈希 | 节点上 `sha256sum` 样张（EMAIL-PACKAGE.json / EMAIL-DRAFT.md 等） | 与 PM 提供的 SHA256 逐一相等 |
| A3 | 封存包自洽 | 节点上读取 `SEALED.json`/`PUBLICATION.json`/`BRIEF-CARDS.json` | `PUBLICATION.receipt_sha256 == sha256(SEALED.json)`；`members[BRIEF-CARDS.json] == sha256(BRIEF-CARDS.json)`；`package.sealed_package_sha256 == sha256(SEALED.json)`；`result_date` 在各处一致并与目录名一致 |
| A4 | 生成命令 | 对照 PM 给定命令 | 在节点 `/srv/quanthus/work/<job-id>/` 下执行；`PYTHONPATH` 指向该 commit 的干净检出（`git rev-parse HEAD` 等于固定 commit，工作树干净）；不引用 `/srv/agentdock/` 生产路径；不调用 `resend_notifier.send` |
| A5 | 节点与路径 | 记录 | 节点（预期 CN02）、job-id、样张路径、封存输入路径、日志与回执路径齐全 |

### B. 完整日报与 5+1 可读中文结构

| # | 检查 | 通过条件 |
|---|---|---|
| B1 | 全部板块存在 | 宏观与政策、市场温度与宽基、行业与产业链、外部市场与跨资产四张固定卡按序出现；动态主导事件一节；硬风险单列；持仓/观察清单个股卡单列。任一缺失即不通过 |
| B2 | 每张卡五问 | 发生了什么、影响哪里、为何重要、证据多可靠、接下来看什么，均为可读中文句子；缺项明确标 `UNAVAILABLE`/`PARTIAL` 并说明缺什么 |
| B3 | 动态卡留空规则 | 无合格候选时明确写“暂无合格主导事件”；有候选时说明为何是主导事件与下一观察点 |
| B4 | 缺失板块标注 | 未实现或缺数据的板块保留标题并标 `UNAVAILABLE`/`PARTIAL`，说明原因，不用低价值内容填充 |
| B5 | 读者可读性 | 中文正文为主，无原始 JSON 片段、无 schema 键名、无英文内部标识 |

### C. 内部字段隐藏与禁用内容

| # | 检查 | 通过条件 |
|---|---|---|
| C1 | 事件哈希 | 读者可见正文（主题与正文）无 64 位十六进制串、无 `sha256`/`content_sha256`/`sealed_package_sha256` |
| C2 | 英文枚举 | 除允许的 `UNAVAILABLE`/`PARTIAL` 标记外，无 `HEADWIND`/`TAILWIND`/`JUDGED`/`NEUTRAL_OR_UNCLEAR`/`TELECOM_COMPUTE`/`BROAD_MARKET`/`v2.6.x` 等英文枚举或版本号 |
| C3 | 模型概率 | 无小数概率、无 `confidence`/`probability`/置信度百分比 |
| C4 | 无交易建议 | 无买入/卖出/加仓/减仓/目标价/止损/止盈/建仓/调仓/推荐等表述；“接下来看什么”只写观察点 |

### D. 内容与封存输入一致

| # | 检查 | 通过条件 |
|---|---|---|
| D1 | 事实可追溯 | 每张卡的事实能在 `BRIEF-CARDS.json` 中找到对应行；证据时点不晚于 `frozen_at` |
| D2 | 缺失标注真实 | 每处 `UNAVAILABLE`/`PARTIAL` 对应封存包中确实缺失或不足的输入（抽查 `counts`/`missing_windows`） |
| D3 | 冒烟条件 | 12-02 后量子密码公告与 MiniMax M4 在隔离回放中进入对应卡片，证据位置可查；后量子表述不写成“现有密码已全面失效” |

### E. 边界与部署包

| # | 检查 | 通过条件 |
|---|---|---|
| E1 | 改动范围 | diff 限于 `src/quanthus/sentiment/`、`config/sentiment/`、`scripts/p11_*`、`tests/unit/sentiment/`、`docs/design/p11-*`、`docs/work-items/p11-*`；无 AGENTS.md 等共享文件、无 cron 改动 |
| E2 | 测试 | 新增/更新的测试在节点上以固定 commit 运行并记录命令、结果、日志路径；Mac 未运行 |
| E3 | 部署包与回退 | 部署目标在 `/srv/quanthus/` 规范目录；cron 变更清单与回退方式写明；旧目录只读保留；包未被应用 |

### F. 结论绑定模板

被审 commit 与 tree；样张路径与 SHA256；`SEALED.json` SHA256；运行节点与路径；生成命令；A–E 逐项结果；
未决风险；通过/不通过及理由。只向 PM 发送一次。

### G. R3 内容语义核对（治理约定 2026-12-07 第 6 条）

R2 的技术审计通过时，硬风险语义错误未被技术检查发现；第 6 条要求审计加内容语义核对。

| # | 检查 | 通过条件 |
|---|---|---|
| G1 | 硬风险语义 | 只收退市、停牌、重整、重大监管、重大诉讼、违约一类事项；偏利空的宏观条目（如央行回笼、加息预期、目标价下调）不进硬风险；无触发时显式写“无” |
| G2 | 动态主导事件排序 | 按影响范围、预期外程度、持续性、证据质量排序（原始设计 1.7）；不按方向和时间排；不读取模型概率；无合格候选时留空 |
| G3 | 解释层 | “为何重要”“接下来看什么”逐卡有实质内容，指向具体对象、传导路径与可观察的下一事实；不是按方向套用的模板句 |
| G4 | 规则来源 | 规则按视角和主题族写；代码与配置中没有由已知案例反推的关键词（如“后量子密码”）；已知案例只出现在冒烟测试，不出现在生产路由/晋升规则里 |
| G5 | 新交易日影子对照 | 只用生产封存输入（`/srv/agentdock/quanthus-ops/p11-759-daily-eval/sealed/<日期>` 的当日封存包），不用旧 Pulse 作业目录文件；对照结果与固定版本、封存包哈希绑定 |
| G6 | 规范目录映射 | 生产落 `/srv/quanthus/` 规范结构：代码 `code/`、状态 `run/<service>/`、日志 `logs/`、回执 `receipts/`、产出 `data/` 下对应位置；不自行新开顶层目录（`/srv/quanthus/p11-daily/` 不在规范内，R3 部署申请须给出映射方案，规范无对应位置的交 Owner 定）；邮件凭证读 `/srv/agentdock/.config` 登记为已知例外 |

### H. R3 复审不通过后的新增重点（R3.1）

R3（`016581f0`）不通过，记录见 `p11-mvp-audit-w1-r3-016581f0.md`。R3.1 在 A–G 之上逐项复核：

| # | 检查 | 通过条件 |
|---|---|---|
| H1 | 动态卡旧排序文案 | 动态卡“为何重要”与代码实际排序规则一致；不再出现“方向已判定优先”“证据首见时间晚者优先”等 R2 文案；四天样张逐字核对 |
| H2 | 解释层模板句 | 去掉事件标题后，“为何重要”“接下来看什么”同日不同事件仍有针对该事件对象、传导机制与可观察下一事实的实质内容；不再是按方向套用的固定句尾；同时核对规则是否为去模板而写入了案例反推词 |
| H3 | 市场温度正文内部字段泄漏 | 读者邮件正文不含节点路径、`manifest.json`、`CURRENT`、`README`、产品英文标识、截断哈希；完整探测证据只留在回执/证据文件 |
| H4 | `market_evidence` 样张与生产入口一致性 | `resend_notifier.send` 与 `cn02-cron.sh` 的生产调用与样张生成使用同一组参数；正式邮件与同输入样张逐字节一致；证据文件的生成路径在生产上明确且 seal 时刻可读 |
| H5 | W2 路由/晋升是否进入生产链路 | 从封存包到 `operator_mail.build` 的生产路径上，W2 修复有实际调用点并有封存绑定；只对冻结账本做离线变换、未被生产代码引用的脚本不计为“已集成”；用冒烟事件（量子/MiniMax）在同输入上验证是否入卡 |
| H6 | fallback 案例反推词 | `global_projection.py` 内嵌回落表及其他任何回落路径不含 `MiniMax`、`量子`、`后量子`、`加密`、`密码`、`rsa`、`post-quantum` 等由已知案例反推的词；配置缺失时的行为明确（fail closed 或只用版本化配置），并用无配置路径实测 |

同时继续核对 R3 已通过项是否回退：硬风险语义、四维排序实现、市场温度合同事实、持仓/观察清单、版本/样张/回执/封存绑定、部署映射。

12-07 生产封存后的新日影子对照（只用生产封存输入）与部署申请映射复核，待 PM 在固定版本消息中一并请求时执行。

## 待命记录

- 2026-12-06：预读完成，清单已备；未运行任何代码、测试或脚本，未访问节点，未修改实现与生产文件。
- 2026-12-06：R1（`9bb4c8c3`）不通过，R2（`e63291ca`）通过部署前审计，结论各已只向 PM 发送一次；记录见
  `p11-mvp-audit-w1-9bb4c8c3.md`、`p11-mvp-audit-w1-r2-e63291ca.md`。
- 2026-12-07：读取治理约定第 6 条原文，新增 G 组内容语义核对；未查看 W1/W2 会话或中间提交，未发送消息。
- 2026-12-07：R3（`016581f0`）不通过，结论已只向 PM 发送一次；记录见 `p11-mvp-audit-w1-r3-016581f0.md`。
- 2026-12-07：按 PM 消息新增 H 组 R3.1 审计重点；未查看中间提交，未发送消息。
- 下一动作：等待 PM 的 R3.1 固定版本消息；收到后按 A–H 执行，并通过 `send_message_to_thread` 只向 PM 交付一次复审结论或真实阻塞。

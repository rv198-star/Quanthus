# P11 舆情专家 MVP 审计席：待命记录与审计检查清单

状态：`STANDBY_2026-12-06`（预读完成，等待 PM 发送固定版本；本文件不含审计结论）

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

## 待命记录

- 2026-12-06：预读完成，清单已备；未运行任何代码、测试或脚本，未访问节点，未修改实现与生产文件。
- 下一动作：等待 PM 的固定版本消息；收到后按 A–F 执行，并通过 `send_message_to_thread` 只向 PM 交付一次。

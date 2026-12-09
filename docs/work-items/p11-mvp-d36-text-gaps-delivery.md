# P11 第 36 条正文缺口定向修复交付

## 固定对象

- 分支：codex/p11-d36-text-gaps（已推送 GitHub）
- 交付头 commit/tree：见交付时 rev-parse（实现与验证闭包 50fd7b0887f6530a565cc4559502d039e883b3e6；文档提交仅追加本文件）
- 基底：已审 D29 固定头 5deb9bf655e793c762e8fdde4bf86da743a76487（R5 回退边界 b12df522 保留；D29 仍按既有安排独立报批，本候选在其上叠加，不并入 D29 批准范围）
- 差异范围：config/sentiment/daily-eval/operator_mail.py、src/quanthus/sentiment/global_projection.py、tests/unit/sentiment/test_global_projection.py、test_operator_mail.py；未触生产、cron、行情、采集、Astock、P10、CURRENT、main；未发送

## 两处缺口与修复

1. 同一新闻重复占位、被总判断重复计为利空。12-09 正式日报（R5 生产）行业卡同时列出"芯片管制收紧 台积电、三星近期暂停了部分中国客户的先进制程车规芯片项目"与"芯片管制收紧，台积电、三星近期暂停部分中国客户的先进制程车规芯片项目"——同一主体+动作+对象，仅差标点与一个"了"字，偏利空被计 3 条。根因：合并键只归一空白/标点/据悉，语法助词差异使两条快讯不合并。修复（最小通用）：合并键在去标点后再去通用助词"的/了"，只有归一后逐字相同（同一主体+动作+对象、无其他措辞差异）才合并；美众议院国防法案内容不同不合并，保留 merged_event_ids/证据时点并集。
2. 影响对象只用"其他行业"。根因：_project_card 的 impact_scope 用 instrument 优先回退链，instrument 为 null 时丢弃封存证据中的 target（如新能源车的 515030、微软的 TELECOM_COMPUTE、伊美事件 GOLD 等），统一落成无对象。修复：impact_scope 直接读 target 与 instrument 两个封存字段并合并跨版本集合，阅读标签去重。OTHER_SECTOR 如实显示"其他行业"（模型判定为清单外，不扩映射）；target/instrument 均无证据时显示"无明确对象"。

## CN02 验证（/srv/quanthus/work/p11-mvp-d36-text-gaps-20261209/，Python 3.10.12，NexusDock 通道）

- 聚焦 tests/unit/sentiment/test_global_projection.py + test_operator_mail.py 43/43（focused.log），含独立反例：同主题不同事实不合并（产量目标 vs 产量指引）、通用助词差异合并（半导体乙项目扩建）、美众议院法案与项目暂停不合并、OTHER_SECTOR/无对象如实渲染、target 证据读取与跨版本并集
- sentiment 全套 284/284（sentiment-suite.log）；compileall rc=0；maintenance_checks --base 5deb9bf6 --run rc=0、selected/executed 空
- 全仓 pytest 收集对照：候选与 D29 基线均 147 个收集错误且 diff 为空（既有依赖基线）；克隆无 origin/main，make check 未复跑，如实列示

## 同一 12-09 正式封存输入的对照（comparison-report.json、candidate-draft.md、baseline-draft.md）

- D29 基线重建草稿 sha256 a08c7324…（生产 R5 草稿为 2138f596…，措辞基线不同属预期，对照用同一 D29 基底）；候选草稿 sha256 11af30c1…
- 行业卡：基线 3 条芯片/半导体事件（含重复快讯）→ 候选 2 条半导体 + 1 条新补位"工信部公开征求《电动汽车碰撞后安全要求》…"，影响对象"新能源车"（此前被 instrument 优先链丢弃的 target 证据）；重复快讯合并为 merged_event_count=2，保留两个事件 id
- 总判断计数：偏利空 3 减为 2（同一事项只计一次），多空冲突 4 增为 5（补位的工信部事件为多空冲突）；环境判断仍为偏冷（偏利空 2 大于偏利好 1），如实记录计数变化
- 影响哪里分布：基线为 半导体 3 处、其他行业 6 处、全市场 1 处；候选为 半导体 2 处、其他行业 6 处、新能源车 1 处、全市场 1 处。"其他行业"留存处均为 OTHER_SECTOR 判定本身（苹果、日本防卫预算、美财长等），无更明确封存对象可用，未扩映射
- 动态主导事件、持仓折叠、数据缺口、硬风险、读者措辞约束（无流程词）在两版间不变

## 未决项与边界

- 12-09 这封已发日报不回写、不补发；下一未参与调整的交易日由 PM 组织复核
- 不同措辞的同一事项合并仍保守：只覆盖逐字相同（去助词后），语义改写不合并，属已知保守限制
- 人名脱敏占位不在本任务范围；行情/解释层/市场温度均未触碰
- 固定后请 PM 另派独立审计；若复审 FAIL 按治理处置

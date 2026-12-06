# P11 舆情专家专案：原始需求与当前现状梳理

状态：`SNAPSHOT_2026-12-06`（仅做现状梳理，不含评判或建议）

本文梳理两部分内容：（一）舆情专家专案在设计文档中记录的原始需求与目标；（二）截至 2026-12-06 的实际落地现状，包括模块拆分、数据源、事件分类、验收结果和尚在进行中的工程。所有信息均来自仓库内设计文档、工作项文档和跨会话交接记录，不包含额外判断。

---

## 一、原始需求（设计文档记录的目标）

### 1.1 产品目标

舆情专家每天向用户提供两组结果：

1. 最多 5 张全局环境卡，回答当天市场环境中最值得关注的变化（四个固定视角 + 一个动态主导事件槔位，俗称"5+1"）。
2. `N` 张持仓和观察清单个股卡，回答相关个股发生了什么变化。

日报应稳定回答五个问题：发生了什么、影响到哪里、为什么值得关注、证据和数据有多可靠、接下来观察什么。推荐操作、持仓执行和交易门禁不在本专案范围内。

### 1.2 最初目标对齐检查表（设计文档 1.1 节）

| 最初目标 | 对应工程约束 |
| --- | --- |
| 先看世界性、产业性和市场性重大影响，再看个股 | 固定视角必须先形成事实输入，个股只有在共振、持仓或观察清单命中时才能进入全局聚合 |
| 个股信息降权，保留真正相关的持仓和观察清单事项 | 入池前增加确定性低价值过滤，避免为明显无影响事项调用模型 |
| 输出能帮助判断市场环境，而不是新闻标题汇总 | 每张卡必须同时给出事实、影响范围、为何重要、证据质量和下一观察点 |
| 数据质量、溯源和时效允许分级 | 固化数据置信度等级、来源时钟、收件时钟和缺项，和模型置信度分开 |
| 事实信息保留，释义放在更高一层 | 增加结构化事实层和解释层，解释不能替换事实或补造缺项 |
| 单条判断之上需要全局聚合 | 明确单事件、事件簇、全局卡三个层次及晋升条件 |
| 模型失败不能让整批信息静默丢失 | 接入公共调度合同的任务、请求、追回三类状态 |
| 需要用后来市场结果校正，但避免过拟合 | 增加事实卡与预判卡的盲后对照，用新事件和保留样本做校准检查 |
| 主力资金去向卡作为下一阶段能力 | 保持独立阶段（V3-E），不把资金代理字段当成主体意图证据 |

### 1.3 全局链路设计

```
P10 新闻输入 → 去重与对象归一 → 确定性路由
  路由→硬风险/宏观/行业/市场 → 高优先级事件 DAG
  路由→持仓/观察清单 → 个股事件 DAG → 个股卡片
  路由→普通个股 → 7 天滚动池 → Decision API 批量初筛 → 行业×主题×方向共振
    → 达到升级条件 → 事件簇 DAG
  高优事件 + 事件簇 → 全局聚合 DAG → 4 个固定视角 + 动态主导事件槔
→ 日报封存
```

三层 DAG：单事件 DAG（材料→结构化事件）、事件簔 DAG（识别行业/主题/方向共振）、全局 DAG（高优事件投影到固定视角和动态主导事件槔）。下层结果是上层输入，不能跳过事件事实直接生成全局结论。

### 1.4 确定性路由规则（路由先于模型调用）

| 路由 | 典型事项 | 处理方式 |
| --- | --- | --- |
| `HARD_RISK` | 退市、停牌、重整、重大监管、重大诉讼、违约 | 立即进入高优先级事件 DAG 并触发告警检查 |
| `MACRO_POLICY` | 宏观政策、监管制度、重要经济数据 | 当前窗口优先处理 |
| `INDUSTRY_MARKET` | 行业政策、产业链冲击、宽基或跨市场事件 | 当前窗口优先处理 |
| `HOLDING` | 已持仓个股新增重大事项 | 直接进入个股事件 DAG |
| `WATCHLIST` | 观察清单个股新增催化、风险或状态变化 | 直接进入个股事件 DAG |
| `ORDINARY_STOCK` | 其他普通个股新闻 | 进入 7 天滚动池 |

### 1.5 7 天个股滚动池与共振升级

- 普通新闻正文保留 7 天；市场结果观察窗口单独记为最近 5 个交易日，两个窗口不混用。
- 晋升为长期只读证据的条件：进入正式日报卡片 / 命中硬风险 / 命中持仓或观察清单 / 形成行业或主题共振 / 后续市场表现使其成为已验证的重要事件。
- 共振升级条件（24–72 小时窗口内，同一行业和风险主题）：至少 3 家不同主体同方向同主题；或行业龙头加至少 2 家其他主体；或同一主题同时影响行业指数、ETF 或主要商品。

### 1.6 Decision API 批量初筛设计

- 普通个股按批次（10–20 条）送入 Decision API，模型只返回严格 JSON 数组：`{id, route: drop|cluster|hard_risk, industry, topic, polarity, materiality, screen_confidence, reason_code}`。
- 单批失败只影�M该批，最多一次有界退避重试；仍失败则整批写入缺答清单，不能静默当作 `drop`。
- 建议批处理时点：22:30 和 08:00。09:25 前的缺答进入正式缺答清单，封存后走 `RECOVERY_CATCHUP`。

### 1.7 全局聚合 DAG 的四个固定视角

1. 宏观与政策（政策、监管、经济数据、制度变化）
2. 市场温度与宽基表现（大盘、成交、波动、涨跌广度、ETF 折溢价）
3. 行业与产业链（产业政策、供需、行业共振、商品关联）
4. 外部市场与跨资产（汇率、美元指数、利率、金银铜油、海外指数、跨市场冲击）

动态主导事件槔（第五张卡）承接当天最具影响力的事件，可来自任何视角；候选排序维度：影响范围、涉及资产和行业数量、市场敏感度、预期外程度、持续性、证据质量、与当前市场状态的关联度。没有足够重要候选时保留空槔，不用低价值新闻填充。

### 1.8 数据置信度分级

四级：`HIGH`（来源、用途、PIT、时钟完整）、`MEDIUM`（来源合格但时钟或交叉核验有一项受限）、`LOW`（可作背景参考但有限制）、`UNAVAILABLE`（不能用于该判断）。`data_confidence` 与 `model_confidence` 分开保存，恐慌/市场温度/跨资产指标是背景证据，不能单独构成事件事实。

### 1.9 事后校准设计（V3-F）

对每个正式运行生成独立的事后事实卡，用 T+1、T+3、T+5 市场结果与当时冻结的预判卡盲后比较，报告命中率、误报率、漏报率、置信度分箱、缺答率、日报卡片占用率，并与"只看固定市场背景"的基线对照。九案（历史诊断样本）只用于发现结构问题，后续调优须用未参与调规则的新事件复核，不能逐案改阈值。

### 1.10 数据源原始设想

早期讨论中，数据源范围被要求覆盖美股、期货、金融、油价、汇率等更大外围范围的新闻源，作为行业和大环境评估的输入，不仅限于 A 股相关数据。该设想随后推动了舆情模块（Pulse）与金融模块（Astock）的拆分：舆情和金融信息分属两个独立模块包，两者都要求封装为 Docker API + CLI 的部署形态；舆情模块自身发起外围数据补采（GDELT、Finnhub、Alpha Vantage 等），不并入 Astock。

### 1.11 验收标准补充（2026-12-02 事件）

用户以 12 月 2 日的真实事件作为验收标准之一：NSA、CISA、美国国家网络总监办公室（ONCD）联合发布公告，确认前沿 AI 出现影响部分在用密码的新发现，但当前评估不存在即时、大范围威胁，同时要求国家安全类系统立即加速迁移到后量子密码标准；随后 OpenAI、Anthropic、谷歌、微软等科技公司联合表态支持推进后量子密码落地升级。另一项对照事件为 Minimax M4 发布。这两类事件被用于检验舆情模块能否捕捉到具有爆炸性但表面上可能被误判为"普通技术新闻"的重大信息。

---

## 二、当前现状（截至 2026-12-06）

### 2.1 模块拆分与命名

- 舆情采集模块独立命名为 **Pulse**（CLI 命令 `pulse-cli`），与金融模块 **Astock** 保持独立的代码与部署单元边界，不合并。
- Pulse 工作项文档当前状态标记为 `PULSE_PHASE_2_IMPLEMENTED / SHADOW_ONLY`：第一阶段（独立采集程序、CLI、记录契约）标记已完成；第二阶段（Docker 镜像、HTTP API、健康检查）标记已完成，但保持 `SHADOW_ONLY`，未进入生产。
- Pulse 正式包已推送至分支 `codex/pulse-formal-package`（commit `62a7dba43f35927f6a1f3b02520e9e45dd83c67a`），截至目前未合并主线。

### 2.2 Pulse 数据源现状（渠道能力清单记录）

| Provider | 状态 |
| --- | --- |
| Finnhub（`news?category=general`/`crypto`、`quote`） | 已接入，CN02 验收通过（r5：news 100 条、quote 1 条） |
| Alpha Vantage（`CURRENCY_EXCHANGE_RATE`、`FX_DAILY`、`WTI`） | 已接入，CN02 验收通过（r5：三接口均 200） |
| FRED（`DGS10`、`VIXCLS`、`DCOILWTICO`） | 已接入，日频宏观背景 |
| EIA v2（`RWTC` WTI Cushing 现货） | CN02 shadow 用 `DEMO_KEY` 测试返回 200，标记为 `instrument_type=spot`，不计作 `CL.FUT` 期货覆盖 |
| Massive Futures（期货合约元数据/日线） | 文档可读，CN02 无 key 请求返回 401，保持 `documented_only`，未申请付费 key |
| Official web/PDF（White House/Anthropic/MiniMax 官方页面） | 已接入，CN02 验收返回 200；NSA/CISA 独立页面返回 403，联合声明以 White House 官方 PDF 作为可读主件 |
| TickFlow（A 股/美股科技股日线） | 已接入，作为市场背景或 proxy；VIX/汇率/原油期货空结果标记 `UNAVAILABLE` |
| yfinance | 保留为可选来源，CN02 隔离 venv 安装因 PyPI 包哈希不一致失败 |
| CNBC RSS | shadow 发现候选，尚未纳入正式 Pulse 配置 |
| GDELT 2.0 | 已弃用，2026-12-05 起从配置和验收矩阵移除；CN02 直连和代理测试均持续返回 HTTP 429 |
| MarketWatch RSS | 已淘汰，不进入 Pulse 配置 |

已记录的具名缺口：`CL.FUT`（WTI 原油期货）当前无可用期货合约数据源，EIA/FRED 提供的是现货参考，不替代期货 identity；Massive Futures 需要付费 key 且尚未申请。

### 2.3 密钥与路径规范现状

- 密钥统一存放路径：`/srv/quanthus/config/secrets/vendor-keys.json`（权限 0600，目录 0700，schema `quanthus-secrets/v1`），Pulse 的 CLI 与 HTTP API 均从该受管路径读取 provider key，不在模块自身配置中保存 token。
- CN01 上原独立路径 `/srv/agentdock/quanthus-secrets/vendor-keys.json` 已作废删除；新路径已提交推送至 Gitea（`rv192/quanthus-secrets/main`）。
- Pulse 运行产出路径遵循 `/srv/quanthus/` 统一节点规范：配置 `config/pipelines/pulse.v1.json`，作业输出 `work/<job-id>/`，服务状态 `run/pulse/`，日志 `logs/pulse/`，回执 `receipts/pulse/`。

### 2.4 事件分类体系现状（Pulse event taxonomy）

- Pulse 固定扇区 id `digital_assets`（数字资产），作为 5+1 卡片中的一个竞争方向，仅在事件重要性使其成为领先候选时进入。
- 事件类型包括：`price_shock`、`liquidation`、`regulatory`、`exchange_risk`、`custody_infrastructure_incident`、`stablecoin_risk`、`quantum_cryptography`、`ai_security`。
- 事件簔最小链路：`official_announcement → industry_reporting → market_reaction`。
- 验收样本记录：12 月 2 日 NSA/CISA/ONCD 公告与科技公司响应对应分类为 `quantum_cryptography` + `ai_security`，当前官方 HTML/PDF 及 Anthropic 官方�M应已可读（Anthropic 页面列出九个主体：Amazon、Anthropic、Apple、Cloudflare、Google、Meta、Microsoft、OpenAI、Oracle，与最初验收标准所写的"八家"不同，记录为观察到的实际主体集合）；MiniMax M4 发布对应 MiniMax Investor Relations 和官方 Blog 页面已可读。

### 2.5 P11 决策链路（DAG）现状

- 全局 DAG 设计文档状态标记为 `DRAFT_ALIGNMENT_REVIEW`。
- 仓库中可运行的 `scripts/p11_sentiment_v3_dryrun.py` 的 `screen()` 批量初筛函数当前 `provider_mode` 为 `deterministic_local_stub`（本地确定性替身），不是接入真实模型的 Decision API 初筛。

### 2.6 覆盖率验收结果（截至 2026-12-05/06 的实测）

- 2026-12-05 CN02 真实 dry-run（固定 checkout `62a7dba4`）：产出 131 条记录（Finnhub 101、Alpha Vantage 3、FRED 4、TickFlow 23），GDELT 两查询均 429，yfinance 未安装。对标题/正文/来源做检索，验收标准中列出的 NSA/CISA/ONCD 后量子密码联合公告、八家科技公司联合表态、Minimax/M4 均为 0 命中，仅检出一般性 cryptography/encryption 新闻。
- 该次结果判定未直接合并主线，保留分支，补事件覆盖验收。
- 2026-12-06 coverage-first 交付记录：
  - Finnhub 窗口匹配引入了本地 `(window_start, window_end]` 时间窗口过滤和滚动快照去重机制。
  - 一个 12-05 00:00–12-06 00:00（北京时间）窗口的 coverage 包绑定 25 个 P10 owner return、835 条去重新浪输入、89 条 Pulse 输入；因 Pulse 取件晚于所选 P10 窗口结束时钟，该包标记为 `late_replay`。
  - 市场渠道 shadow 包记录：EIA RWTC 返回 2026-12-01 一行 WTI Cushing 现货数据；FRED DCOILWTICO 返回同一现货日期；EIA RCLC1 在 2026-12-01–05 窗口返回零行；Massive 文档化合约/聚合接口在无 key 情况下返回 401。`CL.FUT` 仍标记为 `UNAVAILABLE`。
  - 2026-12-06 03:00–04:00（北京时间）窗口通过运行时序和隔离检查，但当窗 Finnhub 新闻 admit 数为零；White House/Anthropic/MiniMax 固定官方页面被标记为 `BACKGROUND`，不计入事件覆盖。一个更宽的同截点诊断窗口（20:00–04:00 北京时�W�）发现 19 条 `CURRENT_WINDOW` Finnhub 新闻行、4 条背景官方页面、27 条市场背景行，但该次取件到达时间晚于截点，标记为 `LATE_REPLAY_CURRENT_NEWS_FOUND`。
  - CNBC Top/Technology RSS 被记录为独立 shadow 发现候选，不替代新浪 7x24、Finnhub、页面补取、官方源、FRED、Alpha Vantage、TickFlow 或 yfinance；RSS 条目数不计入 Pulse 总覆盖数字。

### 2.7 DAG 与 DeepSeek 4.1 Flash 对照工程现状

- 文档状态标记为 `SHADOW_ONLY / HARNESS_STARTED`。
- 比较器脚本 `scripts/p11_dag_flash_compare.py`（`freeze`/`compare` 子命令）与 Flash 筛选脚本 `scripts/p11_flash_screen.py` 已落地；Flash 侧固定使用 `deepseek-v4.1-flash`，通过 Chat Completions 接口，关闭工具和外部搜索；该接口在 CN02 的 canary 测试已返回 200。
- 四类分歧标签已定义：`MATCHED_AND_CARDED`、`MATCHED_BUT_NOT_CARDED`、`ROUTED_LOW_VALUE`、`NOT_IN_INPUT`，另加 `LINK_EVIDENCE_MISSING`（冻结输入中存在事件但无可核对的 DAG route/cluster/card 链路）；反向的"DAG 已入卡、Flash 未标记"的事件单独记录在 `REVERSE-DAG-ONLY.json`。
- 当前进度：离线端到端回归已覆盖两批成功、同名簔号分批处理、第三批失败不计漏选等场景。真实窗口对照尚未执行，需要 P11 提供固定 `FROZEN-INPUT.jsonl`、DAG route ledger 和最终 SEALED 绑定后才能运行。

### 2.8 外部请求记录

- Astock 审计线（`01a23e16-3e61-71e0-b2f2-80867dbdb100`）曾询问 P11 舆情专家线是否持有可用于 EIA RWTC 的 `EIA_API_KEY`；记录显示当前仅登记过 Finnhub 和 Alpha Vantage 两个外部数据源 Key，EIA Key 未被注册或登记到权威 `vendor-keys.json`。

---

## 三、待决事项清单（现状中标记为未决，不含判断）

1. Pulse 正式包分支 `codex/pulse-formal-package` 是否合并主线，尚未确定。
2. P11 全局 DAG 的 Decision API 批量初筛，当前仓库可运行版本仍是本地确定性替身（`deterministic_local_stub`），真实模型初筛接入状态未在现有文档中确认。
3. GDELT 2.0 重新启用的前置条件（社区或官方对 429 限流性质的结论）尚未取得。
4. `CL.FUT`（WTI 原油期货）数据源缺口尚未补齐；Massive Futures 需付费 key，当前未申请。
5. DAG vs DeepSeek 4.1 Flash 对照工程的真实窗口运行尚未执行，等待 P11 提供冻结输入绑定。
6. EIA_API_KEY 尚未注册，当前仅用 `DEMO_KEY` 做过 CN02 shadow 测试。
7. Pulse 最新一轮 coverage-first 交付中多个窗口的取件时钟晚于窗口截点（`late_replay`/`LATE_REPLAY_CURRENT_NEWS_FOUND`），该时序问题当前记录为已知状态，处理方式未在文档中体现最终结论。

---

*本文件基于 2026-12-06 当前时间点对仓库内以下文档的读取整理：`docs/work-items/p11-sentiment-supply-001.md`、`docs/design/pulse-channel-capability-registry.md`、`docs/design/pulse-event-taxonomy.md`、`docs/design/p11-sentiment-expert-v3-global-dag.md`、`docs/design/pulse-api-contract.md`、`docs/design/p11-dag-flash-comparison.md`，以及本会话此前的跨线交接记录。*

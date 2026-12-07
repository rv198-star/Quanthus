# P11 MVP R6 独立审计记录：51c81e2f

状态：`AUDITED_2026-12-08-R6`，结论：**FAIL**。
接收者：PM 会话 `01a24e77-ac70-72d0-8a1c-d855b9811f3d`。
本席只读审计，未部署、未改 cron、未发信、未切换生产、未改 Astock/P10/CURRENT，也未联系负责人会话。

## 被审对象与固定绑定

- 固定交付记录：`codex/p11-mvp-r6-structure@51c81e2f8fa3b6b9c4d112e35d6cd2301d524c60`，记录提交 tree `620d0c86f3571d8499672f88543b2afb1b7f7075`。
- R6 实现闭包：`e828d4c488d5c4820dbdac4804381eea3a1b01d9`，实现 tree `60f1dc720262b280f06bf654fda1802a5dcf85a4`。
- R5 回退实现：`bcdc1ea61fa1d24c364b961b50b25e1b5ecada38`。R4 回退实现：`40dcff4065914fce7103ea9ece19a3cc27d0b1f0`。
- CN02 固定代码目录：`/srv/quanthus/work/p11-mvp-r3-structure-20261207/final-code`，现场 `HEAD=e828d4c488d5c4820dbdac4804381eea3a1b01d9`，tree `60f1dc720262b280f06bf654fda1802a5dcf85a4`，Python `3.10.12`，工作树干净。
- 审计隔离证据根目录：`/srv/quanthus/work/p11-mvp-r3-structure-20261207/audit-r6-run/`。
- 交付样张及解释缓存：`/srv/quanthus/work/p11-mvp-r3-structure-20261207/r6-exact-run/`；交付 direct 样张：`/srv/quanthus/work/p11-mvp-r3-structure-20261207/r6-exact-direct/`。

## 结论

R6 在渲染阶段用模型文字覆盖每条事件的解释，在排序和路由前合并同一事项。四天隔离复现、固定视角判断、路由调用和聚焦回归有独立证据。R5/R4 回退边界仍在，生产仍为 R2。

上线审计不通过有两个必须修复的实现缺口。

1. 实际生产发信路径 `cn02-cron.sh → resend_notifier.py → resend_notifier.send() → operator_mail.build()` 没有传入 `explanation_cache`，也没有 `explanation_live=True`。同一固定封存包通过该路径构建的解释层四天均为全量“暂缺”，而隔离样张的模型文字来自另外传入缓存的 `operator_mail.build()`。因此 8/8 字节一致只证明隔离 direct 入口，不证明实际生产入口会带上 R6 的模型解释。
2. 宏观统计锚点只使用国家、月份和宽泛统计类别。`美国11月ADP就业减少` 与 `美国11月非农就业增加` 会落入同一 `macrostat:美国:11月:就业`，并合成方向冲突的一项。12-07 就业动态卡的 `merged_event_count=4` 还包含“截至11月的六个月平均就业”报道。两条指定说法确实同处一个位置，但合并范围已经超过同一统计口径，无法把“同一事件不同说法”和“不同就业指标”稳定区分。

因此本席不允许提交 Owner 的 R6 上线请示。修复后需重新审计实际发信入口、解释缓存/实时调用边界和就业统计合并边界。12-08 仍未形成 `SEALED.json`，新日影子对照也保留为待办。

## 第 20 条：逐事实模型解释

### 已通过部分

- `src/quanthus/sentiment/explanations.py` 的 `collect_rows()` 按固定视角事件、动态主导事件和硬风险逐条收集。`apply_explanations()` 对每行分别校验，模型缺项、传输失败、JSON 失败、字段不完整或事实重合不足时逐行写 `暂缺`，没有统一模板回落。
- 事实字段 `title`、`direction_label`、`impact`、`reliability`、`evidence_time` 不由模型覆盖。使用同一封存包分别生成有缓存和无缓存结果，四天逐行事实字段全部相同。
- 入口每批默认 8 行，默认网关 `https://gw.72live.com/v1/chat/completions`、模型 `deepseek-v4.1-flash`；网关基址和模型可用环境变量覆盖，凭证读取已有的 `QUANTHUS_DECISION_KEY_MAGPIE`。
- 单批 `urlopen` 超时参数是 60 秒，样张的 9 或 10 行冷启动需要两批串行请求，本版没有独立的总时限。交付自报 12-07 约 12 秒每批，本席重放缓存并使用离线替身测试，没有重打实时网关。正式窗口需明确总时限，以及到时如何独立交付事实与“暂缺”。
- 缓存键基于解释字段 schema、行类型、视角和卡内事实；命中后重新做文本校验，失败行不持久化。路径未进入 `EMAIL-PACKAGE.json`。缓存读取未验证工件 schema 或模型版本，损坏 JSON 会在进入逐行处理前抛错。若采用缓存作为正式入口，须固定并绑定缓存工件、说明冷命中范围及读失败处置。

### CN02 运行统计

| 结果日 | 解释行数 | 模型生成 | 暂缺 | 缓存复用后校验失败 |
|---|---:|---:|---:|---:|
| 2026-12-02 | 9 | 7 | 2 | 0 |
| 2026-12-03 | 10 | 9 | 1 | 0 |
| 2026-12-04 | 10 | 7 | 3 | 0 |
| 2026-12-07 | 10 | 10 | 0 | 0 |

上述结果来自同一固定代码、`r6-exact-run` 解释缓存和独立无缓存对照。每个已缓存的模型文本重新通过 `validate_explanation()`，没有发现新的校验错误。

### 必须修复的正式入口边界

`resend_notifier.send()` 在第 148 行只调用 `build(sealed, package_dir, control=control, watchlist=watchlist)`。它没有 `explanation_cache` 和 `explanation_live` 参数，CN02 crontab 的 `seal` 入口也没有这两个参数。CN02 直接调用该实际入口构建四天 package，得到 `row_count=9/10/10/10` 且 `missing_count` 同行数，`live_requested=false`、`cache_used=false`。

隔离样张驱动 `scripts/p11_isolated_sample.py:94` 显式传入 `explanation_cache` 和 `explanation_live`。本席用 `resend_notifier` 导入的同一个 `build` 按发信调用参数构建，未执行 `send()` 或读取发送凭证。输出保存在 `audit-r6-run/notifier-build-args/`。

## 同一事件合并与确定性（第 20 条）

### 已通过部分

- `global_projection.py` 在排序和路由前执行 `merge_duplicate_pairs()`。四天各做 8 次 brief 与晋升池的顺序打乱，固定卡、动态卡及总判断保持一致。
- 12-07 可见就业事项只有一个动态卡位置，标题为“11月非农就业数据意外萎缩，美国国债价格飙升。”，`merged_event_count=4`，成员为：
  - `5240aca1fac232f859e157d96d3d0de85a730ae41152f97b4b505eedeb0143ae`，美国11月非农负增长 不及预期
  - `5417f6797bce224ca4a4450e253898ee79e4e82e081e27d1fce2e1026f5dc8dd`，11月非农就业数据意外萎缩，美国国债价格飙升。
  - `7d1939e6a4f5172ff9cd50bc2f472308911b10fc49a31e64ea46bc64c5115e`，美国11月就业意外负增长 扰动下周美联储议息
  - `f236e3cb264eae9c543bbad9e6ad307ec6ee8502f65713cb542a16510b080f50`，“美联储传声筒”Nick Timiraos”评非农数据：截至11月的六个月内，美国私营部门雇主平均新增了6.1万个就业岗位。
- 该就业位置不再进入外部市场固定卡。10 个可见事件的同事项键没有重复。

### 失败边界

`global_projection.py:304` 将标题中第一个月份及国家与含“非农”或“就业”的大类拼键。合成的 `美国11月ADP就业减少` 与 `美国11月非农就业增加` 变成同一条 `多空冲突`。有明确年份时，2025 年 11 月和 2026 年 11 月也得出相同的键；绝对月份数字不同的宏观锚点则保持分离。修复应优先收窄该通用键：只有可识别为同一统计口径及观察期才扩大合并，信息不够时沿用已有保守去重。在实际就业样张和相邻指标反例上验证，不新增案例词或单独阈值。

## R5 总判断与 R4 版式回归

四天 direct package 均保持 `overall_assessment.status=PARTIAL`，市场环境依次为 12-02 偏冷、12-03 偏暖、12-04 偏冷、12-07 偏暖。每一天总判断最多点名三个互不重复的固定视角事实，四天均覆盖宏观、行业和外部市场三个视角。

- 12-07 总判断明确点名三个固定视角事实。首要风险点名外部市场与跨资产中的纽约期金事件及黄金影响对象。
- 四天 `hard_risk_alerts` 均为 0。独立合成重大违约卡，验证硬风险保留在第二节。该分支仍只展示标题、影响、可靠性及“接下来看什么”；本版为硬风险写入 package 的“一句解释”和“为何重要”没有输出到正文。若第 20 条三字段也适用于硬风险区，合成非空卡应随下一版一并验收。
- 市场温度卡四天均为 `UNAVAILABLE`，缺口为沪深主要宽基指数、成交额、涨跌广度、波动代理，正文显示资料不足。
- watchlist 配置存在但为空，正文折叠为“无重大变化”。
- 六个板块顺序保持为总判断、系统性硬风险、四个固定视角、动态主导事件、持仓与观察清单、数据缺口与限制。四天正文没有哈希、内部路径、`FORECASTS`、`SEALED`、`CURRENT`、英文方向枚举或交易建议。

## 封存、路由、渲染与运行证据（第 22、26 条）

### 路由、晋升和封存绑定

`operator_mail.build()` 先读取 `SEALED.json`、`PUBLICATION.json`、`BRIEF-CARDS.json`，校验 publication 到 SEALED 的摘要和 BRIEF 摘要。存在 `FORECASTS.json` 时按 `SEALED.members[FORECASTS.json]` 校验，再筛选 `JUDGED` 且 ordinal 为 2 或 3 的行，调用同一生产模块 `repair_promotion_pool()`。package 写入 `policy_version=p11-route-promotion-repair.v2`、候选数、route counts、`sealed_member=FORECASTS.json` 和成员 SHA256。

四天候选数及路由结果如下。

| 结果日 | 候选数 | IN_POOL_NOT_PROMOTED | PROMOTED_DYNAMIC_EVENT | PROMOTED_FIXED_VIEW |
|---|---:|---:|---:|---:|
| 2026-12-02 | 167 | 110 | 38 | 19 |
| 2026-12-03 | 153 | 98 | 37 | 18 |
| 2026-12-04 | 175 | 108 | 45 | 22 |
| 2026-12-07 | 300 | 201 | 64 | 35 |

四天 `PUBLICATION` 绑定 `SEALED`，`BRIEF-CARDS`、`FORECASTS`、`INPUTS`、`MATTERS` 均与成员实测摘要一致，包中 repair 的 `FORECASTS` 摘要相符。12-02、12-07 的重封包绑定 `TITLES`；12-03、12-04 是历史样张的回放补写，旧封存回执没有 `TITLES`。正式调用约束仍需明确：当前 `operator_mail.py:415` 只在有 `FORECASTS` 绑定时检查其摘要，缺绑定会继续处理；`matter_documents()` 也没有校验其读取的 `INPUTS`、`MATTERS`。本轮四份工件的摘要均已单独核对，历史兼容证据单列。

### 无发送独立复现

CN02 使用固定 `r6-exact-run/sealed`、同一 `EXPLANATIONS.json` 缓存和 `operator_mail.py` 直接入口，输出到 `audit-r6-run/independent-exact-sealed/`。与 `r6-exact-direct` 对比结果为 8/8 字节一致。第一次选择了另一批隔离重封输入，12-02 和 12-07 的 SEALED、PUBLICATION 字节不同，按固定交付输入复跑后消除差异；不混用两次重封的摘要。

| 结果日 | EMAIL-DRAFT.md SHA256 | EMAIL-PACKAGE.json SHA256 |
|---|---|---|
| 2026-12-02 | `090ad230db26deaf2835b00746eacab1f5237d4b3ec893fe719bbf07806c8c4a` | `8946a2f52728001c602f81d43f74d4f73e3116dfc025c276f946de9251fb8972` |
| 2026-12-03 | `bccf58e11002c8e48ce6f119e389c01841b143b576d93924d7a898a38b38ca81` | `ce0808190ba870fd8cebc21d092fbacebda7a3693cc8c6d9e34622ca1b7db856` |
| 2026-12-04 | `b874c60cf348bb5674976dfd00f5e00525ae3b0942209d999da67dbe93b26a5a` | `8be8380fac4967b5414d77d449585ba779041450db205e63d66d36d7ada06be3` |
| 2026-12-07 | `83795acfde51543cb93cc4d59e074435f13594394ae11e96e8919a2ab6d3c54f` | `e3085054c468205be94918dbd54430126717b147e97c4939c807cd87e9d8926c` |

该 8/8 结果只能覆盖 direct render path。`resend_notifier.py` 没有无发送开关，且真实 `send()` 路径不传解释缓存或实时开关。独立复现已证明 R6 direct 构建确定，未证明生产发信入口会复现带模型解释的样张。

### 生产状态和回退边界

CN02 `/srv/quanthus/p11-daily/CODE-REVISION` 当前为 `e63291ca3949c974584cecba50946b7891cc81c0`，代码工作树分支为 `codex/p11-mvp-w1` 且干净。agentdock crontab 的 P11 三行保持原样，分别为 8–23 点 rolling、0–9 点 rolling 和 09:29 seal。没有执行切换、发送或配置写入。

12-08 生产目录只有 `INPUTS.json`、`SENTINELS.json`、`SESSION.json`、`TITLES.json`，没有 `SEALED.json`、`PUBLICATION.json` 或 `BRIEF-CARDS.json`。本轮没有把 12-08 新日影子对照写成已完成。

## 测试与检查

判定采用 CN02 固定实现闭包上的运行证据，经 NexusDock 执行在节点隔离目录，未另启 SSH 通道。

| 检查 | 结果 |
|---|---|
| `python3 -m compileall -q src scripts config/sentiment/daily-eval` | 通过 |
| `python3 scripts/maintenance_checks.py --base bcdc1ea61fa1d24c364b961b50b25e1b5ecada38 --run` | 通过，R6 相对 R5 改动无触发项 |
| 聚焦回归五个文件 | 57/57 通过 |
| `tests/unit/sentiment` | 287/287 通过 |
| 独立逐行比较与反例 | 事实及当日绑定通过；正式入口与宏观口径反例失败 |
| direct 无发送复现 | 8/8 字节一致 |
| 全仓 `make check` | `CHECK_STATUS=2`，147 个既有收集错误，6 skipped |

全仓错误集中在非 P11 测试模块，CN02 日志 `/srv/quanthus/work/p11-mvp-r3-structure-20261207/audit-r6-run/make-check.log`。统计为 147 个 `ERROR collecting`，主要缺少 `duckdb` 和 `pyarrow`。该结果与 P11 聚焦通过分开记录。

Mac 上最初尝试的默认 Python 3.9 被版本检查拒绝；Python 3.12 上执行过维护检查和编译，pytest 因未安装未运行，全仓检查未在 Mac 执行。收到停止本机验证的通知后只在 CN02 运行项目检查。本机尝试不计入判定。

## 未决项与重审条件

- **F-1 正式入口阻断**。在 `resend_notifier.send()` 和 CN02 `seal` 路径明确解释缓存或实时调用的生产合同前，R6 模型解释不能进入上线请示。修复后需在隔离目录用与生产相同的参数跑四天无发送构建，逐行核对缓存命中、失败行和超时后“暂缺”。
- **F-2 合并规则阻断**。宏观锚点至少要区分就业统计指标，且必须保留 12-07 两条指定说法的单位置合并。修复后重跑 ADP/非农相邻反例、不同月份反例和 12-07 成员清单。
- 12-08 正式 SEALED 尚未形成，影子对照待生产封存后按固定提交重新执行。
- 后量子/MiniMax 已知冒烟限制、市场温度治理后 CURRENT 输入不足和全仓基线收集错误均保留原边界，不作为本次代码修复内容。

## 判定表

| 审计项 | 结果 | 依据 |
|---|---|---|
| 每条事实模型解释、逐条暂缺、事实字段不变、缓存与实时边界 | **部分通过** | direct 与缓存验证通过，正式发信入口未接入 |
| 同一事件合并、12-07 就业单位置、动态/固定不重复、成员可追溯、确定性 | **部分通过** | 指定两说法合并且不重复，统计口径过宽导致额外成员和 ADP/非农误合并 |
| R5 总判断、市场温度资料不足、硬风险、观察清单、读者语言和版式 | **通过** | 四天 package 和硬风险合成渲染核对通过 |
| 封存→路由/晋升→渲染调用点和 SEALED 绑定 | **部分通过** | FORECASTS 绑定和路由计数通过，正式解释入口未绑定 |
| 生产入口无发送独立复现、聚焦测试、闭包 | **部分通过** | direct 8/8、57/57、287/287 通过，真实 notifier 路径输出解释全暂缺 |
| 生产、发送、cron、Astock/P10/CURRENT 边界 | **通过** | CN02 只读核对，生产 R2，crontab 未变 |

**总判定：FAIL。当前不允许提交 Owner 的 R6 上线请示。**

审计证据由 CN02 运行目录保留。日志摘要 SHA256 为：

- `make-check.log` `c2686880ce1340ec7e2f1953024bc2e056e844e78c769342384301a4c97580d5`
- `member-and-render-audit.log` `9bb1637801e345f6d2ab5314986d79fa36db1ed28e5fa425aafd2bab4eac7ea0`
- `production-arguments-and-merge-order.log` `ea5ee30fa7989e3337f1ae32ef1be773d254ff693b25571138be17bda8706a9a`
- `maintenance-r6-vs-r5.json` `fd89f0f298130130492e132891c79f25010c6c8d7f6a47cc169384f56e372c14`

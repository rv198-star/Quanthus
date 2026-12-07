# P11 MVP 审计记录：R4 完整日报固定版本 ddd935f9

状态：`AUDITED_2026-12-07-R4`，结论：**PASS**（R3 两项阻断已关闭；附三项非阻断观察与两项提交前未决项）。
接收者：现 PM 会话 `01a24e77-ac70-72d0-8a1c-d855b9811f3d`。本席未部署、未改 cron、未改生产、未发信、未联系 Owner。

## 被审对象与绑定

- 固定对象：`ddd935f9c8ae3367b0f292b9f73d2c29ef6679c4`（origin/codex/p11-mvp-r4-structure），tree `c7ba6673b267ad4fca3cdadfc5a0ec726c0563b0`。
- 实现闭包：`40dcff4065914fce7103ea9ece19a3cc27d0b1f0`，tree `5d2ed65520f94dcdbfb44600b2d7e3a23717abbe`，是固定对象的直接父提交；
  `40dcff40..ddd935f9` 只更新 `docs/work-items/p11-mvp-r4-delivery.md`，src/config/scripts/tests 零差异。
- 起点：R3 `0299fbb2` 为祖先；相对 R3 改动 9 个文件，全部在 P11 自有目录，新增生产模块 `src/quanthus/sentiment/route_promotion.py`。
- 节点：CN02。`/srv/quanthus/work/p11-mvp-r3-structure-20261207/final-code` 的 HEAD 为 `40dcff40`、tree 为 `5d2ed655`，工作树干净。
- 样张：`.../run1/operator-mail/<日期>/EMAIL-DRAFT.md`，日期 2026-12-02 / 03 / 04 / 07；回执 `run1/SAMPLE-RECEIPT.json`（生成于 13:50:44–13:50:59）。
- 审计作业目录：`/srv/quanthus/work/p11-mvp-audit-r4-20261207/`。Mac 未运行任何代码或测试。

样张 SHA256（EMAIL-DRAFT.md，与回执一致）：12-02 `44b43a4b…2049a`；12-03 `b9ac0518…efdc6`；12-04 `242777d7…dd2a`；12-07 `7390242a…3018`。
封存链四天成立；`TITLES.json` 绑定状态与此前相同（补封日绑定、历史日回放补写）。聚焦测试 44/44 通过；
本席用生产入口 CLI 独立再生，与交付 `direct-out/` 及 `run1/` 四天 EMAIL-DRAFT、EMAIL-PACKAGE 逐字节一致。

## R3 两项阻断的复核

### 阻断 1：主题族配置的案例反推关键词（已关闭）

- `config/sentiment/topic-families.v1.json` 的 `tech_compute` 族已删除“量子计算”“量子信息”“抗量子”“后量子”“密码迁移”。
- `test_no_case_derived_keywords_in_topic_config` 的禁用词恢复并扩展为
  `("后量子","MiniMax","量子密码","量子计算","量子信息","抗量子","密码迁移")`。
- 直测：配置中剩余的“加密”只出现在 `commodities_crypto` 族的“加密货币”（R3 之前已有的视角词）。
  “Anthropic与OpenAI…迁移至后量子加密”“美政府呼吁升级加密系统以防AI破解”重新路由不到任何视角；
  repair 策略的通用主题只有 `ENERGY_OIL`、`FX`、`MAJOR_INDEX`，不含任何案例词，上述标题 `topic_hits` 为空、不被晋升。
- 测试夹具标题从后量子案例改为通用半导体标题，`test_case_derived_terms_are_not_repair_topics` 锁定高级密码学路线图类标题不被 repair 命中。

### 阻断 2：W2 路由/晋升的生产接入（已关闭，通过新调用路径）

- `config/sentiment/daily-eval/operator_mail.py` 直接导入并调用 `quanthus.sentiment.route_promotion.repair_promotion_pool`，
  对 SEALED digest 绑定的 `FORECASTS.json` 晋升池执行 `p11-route-promotion-repair.v2`。
- `EMAIL-PACKAGE.json.route_promotion_repair` 写入 `policy_version`、`candidate_count`、`route_counts`、
  `sealed_member: FORECASTS.json` 与 `sealed_member_sha256`；四天该摘要均等于 `SEALED.members[FORECASTS.json]`。
  候选数 167 / 153 / 175 / 300；四天 route_counts 均含 `PROMOTED_DYNAMIC_EVENT` 与 `PROMOTED_FIXED_VIEW`。
- 四天动态卡 `promotion_source` 均为 `repair_promoted_dynamic`，说明 repair 结果进入渲染选择。
- `scripts/p11_route_promotion_repair.py` 改为同一模块的离线包装，`test_offline_script_is_wrapper_for_same_policy` 锁定同一 `POLICY_VERSION`。
- 链接证据缺失时 `repair_event` 返回 `LINK_EVIDENCE_MISSING` 且 `blocking=True`（直测通过）。

## 第 16 条修复核对

### 总判断的环境倾向（通过，附观察）

- `overall_assessment` 只聚合固定视角已入卡事件的偏利好、偏利空、多空冲突计数，输出偏暖/偏冷/分歧；
  固定视角方向事实不足时写“资料不足”。四天 `status=PARTIAL`，正文写“部分输入”，`PARTIAL` 不进正文。
- 动态主导事件标题不进总判断：12-02 动态卡为偏利空的美债收益率事件，总判断只按固定卡 2 偏利好 / 2 偏利空 / 4 冲突判为“分歧”，符合第 16 条。
- “最该盯的风险”按硬风险 → 固定视角偏利空 → 多空分歧 → 输入缺口取值；四天硬风险为 0，取到固定视角内的利空或分歧事实。
- 观察（非阻断）：12-03 与 12-07 固定卡为“偏利好 3、偏利空 0、多空冲突 5”，总判断判为“偏暖”。这是按方向计数规则的确定结果，
  但“0 条利空、5 条分歧 → 偏暖”对读者偏乐观，建议 Owner 评审时留意。

### 市场温度缺行情显示资料不足（通过）

- `topic-families.v1.json` 的 `market_temperature` 族清空，新闻标题不再填入该卡。四天均 `UNAVAILABLE`、事件数 0，
  正文写“资料不足：当日没有合格的沪深主要宽基、成交额、涨跌广度或波动代理数据，本视角不形成市场温度判断”，
  缺项列为四项。R3 样张中把宽基 ETF 放量新闻填进该卡的情况已消除。

### 读者语言（通过）

- “清单外行业”替换为“其他行业（未映射到既有行业清单）”，四天零出现旧词；“主导事件是”零出现。
- 正文无 64 位哈希、无内部路径、无 `manifest/CURRENT/sha256/FORECASTS/SEALED` 等内部标识、无英文方向枚举、无版本号、
  无交易建议；英文枚举只剩允许的 `UNAVAILABLE`。出现的百分数均来自新闻标题。

### 版式与新增内容（通过）

- 板块顺序：一、总判断；二、系统性硬风险；三、四个固定视角；四、动态主导事件；五、持仓与观察清单；六、数据缺口与限制。
- 每卡新增“一句解释”，为统一句式“这条事件属于…的高材料性候选，方向判断为…，主要影响…；其重要性取决于后续披露是否证实该事实。”
  同日不同事件因视角、方向、影响对象不同而可区分（四天 10 条事件分别有 8/9/9/8 种不同句子）。属第 16 条允许的冻结句式，不作阻断。
- 硬风险四天为空并置顶占位；watchlist 空清单显示“无重大变化”；四维排序、硬风险语义、输入窗口证据段保持。

### 正式入口与隔离样张一致（通过）

本席用 `operator_mail.py` CLI（与 `resend_notifier.build` 同一 `build()`）对同一封存输入再生四天，
EMAIL-DRAFT 与 EMAIL-PACKAGE 均与 `run1/`、`direct-out/` 逐字节一致。

### R2 回退边界（通过）

生产现状：`/srv/quanthus/p11-daily/CODE-REVISION` 为 `e63291ca`，cron 三行未变；12-08 目录只有 `INPUTS.json` 等进行态文件，尚无 `SEALED.json`。
R4 交付记录与部署申请沿用 R3 的回退方案（恢复 R2 cron 三行与 `e63291ca` 检出，`TRANSPORT-RECEIPT` 幂等），本席未做任何生产操作。

## 非阻断观察

1. 动态卡“为何重要”四天均写“今日没有高影响晋升候选，该事件按同一四维规则在入卡事件中居前”，而动态卡来源是 `repair_promoted_dynamic`。
   措辞分支按 `promotion_source` 是否以 `high_impact` 开头判断，repair 晋升的候选落入 fallback 文案，读者会看到“没有高影响候选”却列出一张主导卡。
2. 总判断“偏暖”的判定见上。
3. 已知案例冒烟仍未满足：12-02 量子/MiniMax 在入口层被过滤；12-04 MiniMax M4、后量子条目不被版本化主题族与 repair 策略收录。
   按第 6、7 条这是如实结果，修复应在通用规则上做，不靠加案例词；冒烟仍是 MVP 验收的必要条件。

## 提交前未决项

- 12-08 新交易日影子对照尚未执行（需 12-08 09:29 生产正式封存）。部署申请已写定失败条件与可复现命令。
- 全量 `make check` 为交付自报的未完成（3 个与本改动无关的收集错误）；本席只复跑了聚焦测试 44/44。

## 判定

| # | 项 | 结果 |
|---|---|---|
| 1 | 主题族配置无案例反推词、禁用断言恢复 | 通过 |
| 2 | 路由/晋升进入封存→渲染生产调用点并绑定 FORECASTS 摘要 | 通过 |
| 3 | 第 16 条总判断环境倾向 | 通过（附观察） |
| 4 | 市场温度缺行情显示资料不足 | 通过 |
| 5 | 读者语言 | 通过 |
| 6 | 四天样张与正式入口一致 | 通过 |
| 7 | R2 回退边界 | 通过 |

**总判定：PASS。无剩余阻断。**

Owner 批准建议：可以提交 Owner 批准包，批准范围建议写明“R4 固定版本 ddd935f9（实现闭包 40dcff40）在 12-08 生产封存完成新日影子对照且对照通过后切换”。
对照须使用固定提交、同一封存成员、同一主题族与 watchlist 配置，并与生产入口无发送模式的输出字节一致。
若今晚来不及完成批准与切换，按 PM 口径 12-08 用 R2 计第一天。


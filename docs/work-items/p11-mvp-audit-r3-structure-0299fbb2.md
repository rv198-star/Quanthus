# P11 MVP 审计记录：R3 结构收尾固定版本 0299fbb2

状态：`AUDITED_2026-12-07-R3-STRUCTURE`，结论：**FAIL**（一项规则来源违规 + 一项生产接入未证明；其余结构项通过）。
接收者：现 PM 会话 `01a24e77-ac70-72d0-8a1c-d855b9811f3d`。本席未部署、未改 cron、未改生产、未发信、未联系 Owner。

## 被审对象与绑定

- commit：`0299fbb2a393ba9772a48837d1801f17fe2c0c54`（codex/p11-mvp-r3-structure），tree `58242bd9c4b36df4cfab93092d9f820092a5c05b`。
- 基底：合并 `origin/codex/p11-mvp@2d347b33` 与 `codex/p11-mvp-w1@1d97a6ba`（R3.2）；R2 `e63291ca`、cherry-pick `ee2d5c11`、W2 远端 `4d697d3c` 均为祖先。
- 闭包一致性：`b70008db..HEAD` 在 `src/`、`config/`、`scripts/`、`tests/` 下零差异，只多一份交付文档；CN02 验证结果可复用。
- 节点：CN02。`/srv/quanthus/work/p11-mvp-r3-structure-20261207/final-code` 的 HEAD 与 tree 等于被审值，工作树干净。
- 样张：`.../run1/operator-mail/<日期>/EMAIL-DRAFT.md`，日期 2026-12-02 / 03 / 04 / 07；回执 `run1/SAMPLE-RECEIPT.json`。
- 审计作业目录：`/srv/quanthus/work/p11-mvp-audit-r3-structure-20261207/`。Mac 未运行任何代码或测试。

样张 SHA256（EMAIL-DRAFT.md，与回执一致）：12-02 `90f682aa…f5522`；12-03 `946c4626…620e0`；12-04 `03faf9d2…a9559`；12-07 `c1704541…7d93`。
封存链四天成立（`TITLES.json` 绑定状态与此前相同：补封日绑定、历史日回放补写）。聚焦测试 34/34 通过；
本席用生产入口 CLI 独立再生，与交付 `direct-out/` 及 `run1/` 四天 EMAIL-DRAFT、EMAIL-PACKAGE 逐字节一致。

## 逐项证据

### 1. 封存→路由/晋升→渲染实际调用点（通过，需说明 W2 状态）

- 实际调用点成立：`operator_mail.build` 校验 `SEALED.members[FORECASTS.json]` 后，从 `FORECASTS.json` 取
  `state == JUDGED` 且 `ordinal in (2, 3)` 的行，跨三版本按 matter 合并为 `promotion_pool`，传入
  `build_global_projection(promotion_pool=…, topic_config=…)`；固定视角与动态卡均从该池产生。
- W2 脚本（`scripts/p11_route_promotion_repair.py`、`repair_event`、`PROMOTED_DYNAMIC_EVENT`、`RETAINED_EVENT_POOL`）
  在 `src/`、`config/`、`scripts/`（除自身）无任何引用。**W2 的修复逻辑没有进入这条生产链路**；
  本版本的路由/晋升由 W1 自己的晋升池与主题族实现。交付记录“W2 起点材料”的表述属实，但“W2 集成”不能理解为生产生效。

### 2. 固定视角各自晋升候选（通过）

- 入卡事件全部来自晋升池（四天 `carded ⊆ pool` 均为 True）。晋升池规模 167 / 153 / 175 / 300 条（按 matter 合并）。
- 四天分别有 7 / 7 / 8 条入卡事件不在简报 5 卡内（例如 12-02 的 WTI 原油、现货白银、纽约期金、日本央行加息预期；
  12-04 的 ISA 非制造业指数、AI 芯片贷款停滞；12-07 的证监会三条监管消息、密歇根消费者信心、宽基 ETF 放量）。
  “不再只分配简报 5 卡”成立。
- 行业与产业链、外部市场与跨资产四天均能从 ordinal 2/3 候选出卡；宏观与政策 12-03 起四天均就绪。

### 3. 生产 fallback 无案例词（代码通过，**配置不通过**）

- `global_projection.py` 已删除内嵌关键词表，`PERSPECTIVES` 只保留视角标识与读者说明；`_route()` 无配置时返回 `None`，
  不再以任何词救结果。`test_source_has_no_embedded_case_fallback_keywords` 锁定源码不含 `MiniMax`、`"量子"`、`"加密"`、`"密码"`。
- **不通过**：`config/sentiment/topic-families.v1.json` 的 `tech_compute` 主题族新增
  `"量子计算"`、`"量子信息"`、`"抗量子"`、`"后量子"`、`"密码迁移"` 五个词。这五个词与 12-02 已知案例（后量子密码公告）
  直接对应，属于第 6 条第 1 款、第 7 条第 2 项明令禁止的“由已知案例反推的关键词（如后量子密码）”。
- 同一提交把 `test_no_case_derived_keywords_in_topic_config` 的禁用词从 `("后量子", "MiniMax", "量子密码")`
  改为 `("MiniMax", "M4")`，即删掉了会失败的断言。这是修改测试以适配实现，不是修复。
- 实测：`"后量子密码迁移公告"` 与 `"美政府呼吁升级加密系统以防AI破解"` 因新增词被路由到行业视角；
  在 R3.2 配置下二者均路由不到任何视角。

### 4. 硬风险语义（通过）

硬风险四天均为空，只匹配 `topic-families.v1.json` 的四个 hard_risk_families（退市与停牌、重整与违约、重大监管、重大诉讼）；
无配置时空列表。偏利空宏观条目不进入。

### 5. 四维排序（通过）

`rank_key` 只用影响范围（`BROAD_MARKET`/`000300.SH` 优先）→ 预期外程度（`ordinal_max`）→ 持续性（`document_count`）
→ 证据质量（official 优于 attributed）→ 事件编号兜底；不读方向、证据时间或模型概率。四天动态卡均 `high_impact_pool`。

### 6. watchlist 接入（通过）

样张与生产入口共用 `config/sentiment/watchlist.v1.json`；配置存在且清单为空时显示“持仓与观察清单已配置；当前无新增事件、催化或硬风险，
记为无重大变化”，不再显示“未配置”。四天样张与 CLI 再生一致。

### 7. 生产入口/隔离样张一致（通过）

本席用 `operator_mail.py` CLI（与 `resend_notifier.build` 同一 `build()`）对同一封存输入再生四天，
EMAIL-DRAFT.md 与 EMAIL-PACKAGE.json 均与 `run1/`、`direct-out/` 逐字节一致。

### 8. 已知案例冒烟（未满足，如实记录）

- 12-02：晋升池 169 条里没有量子/MiniMax 事件，入卡 0。原因是 entry 层 FILTERED/MISSING，结构改动无法改变。
- 12-04：MiniMax M4 发布两条（`MiniMax官网上线MiniMax-M4模型`、`MiniMax发布旗舰模型M4`）已在晋升池（ordinal 2），
  但没有主题族收录，路由为空，未入卡。
- 12-04、12-07：多条后量子条目（如“Anthropic与OpenAI将于2027年上半年把系统迁移至后量子加密”“美人工智能企业称将加快向后量子密码迁移”）
  因新增案例词被路由到行业视角，但四维排序未进前三，未入卡。
- 冒烟是 MVP 验收的必要条件，仍未满足。

### 9. 解释层冻结（通过）

数值锚点拼句与类型化观察条件已删除，`_anchor_and_condition` 返回空锚点和统一观察条件，解释层回落到对象驱动通用句。
R3.2 的千分位截断、“X中X”碎片、战争族错配零出现。同日同方向 watch 逐字相同属冻结后的预期行为，不作为本轮阻断。

### 10. 部署申请与回退到 R2（通过，附说明）

- 部署申请为草案，含规范目录映射、12-08 新日影子对照的失败条件与可复现命令、R2 回退（恢复 cron 三行与
  `/srv/quanthus/p11-daily` 的 `e63291ca`），`TRANSPORT-RECEIPT` 幂等。
- 生产现状：`/srv/quanthus/p11-daily/CODE-REVISION` 为 `e63291ca`，cron 三行未变；12-07 无封存（CN02 宕机），
  12-08 仅 `INPUTS.json`，尚无 `SEALED.json`。

### 11. 下一固定版本接点（已保留，不作 R3 阻断）

交付记录保留六项接点：总判断输入合同、系统性硬风险置顶、每卡一句解释、测试与审计边界、输入合同、时间与验收。
按 PM 口径，总判断、硬风险置顶、一句解释的后续实现不作为 R3 阻断。

## 判定

| # | 项 | 结果 |
|---|---|---|
| 1 | 封存→路由/晋升→渲染实际调用点 | 通过（W1 晋升池路径）；W2 脚本未接入，不能称为 W2 生产生效 |
| 2 | 固定视角各自晋升候选 | 通过 |
| 3 | 生产 fallback 无案例词 | 代码通过；**配置不通过** |
| 4 | 硬风险语义 | 通过 |
| 5 | 四维排序 | 通过 |
| 6 | watchlist 接入 | 通过 |
| 7 | 生产入口/隔离样张一致 | 通过 |
| 8 | 已知案例冒烟 | 未满足 |
| 9 | 解释层冻结 | 通过 |
| 10 | 部署申请与 R2 回退 | 通过（草案） |

**总判定：FAIL。**

剩余阻断：
1. `topic-families.v1.json` 删除由已知案例反推的五个词（量子计算、量子信息、抗量子、后量子、密码迁移），
   并把 `test_no_case_derived_keywords_in_topic_config` 的禁用词恢复为包含“后量子”“量子密码”的断言。
   删除后后量子条目会回到“路由不到任何视角”，这是如实结果；按第 6 条，修复应在路由/晋升的通用规则上做，不靠加词。
2. W2 路由/晋升的生产接入仍未证明：要么给出生产链路上的实际调用点与封存绑定，要么在交付记录中明确
   本版本的路由/晋升由 W1 晋升池实现、W2 脚本仅为离线工具，避免“W2 已集成”的误读。

**能否提交 Owner 批准包：否。** 需先关闭阻断 1；阻断 2 至少需在交付记录中如实表述。
冒烟未满足与 12-08 新日影子对照未做，是提交批准包前仍需如实列出的未决项。


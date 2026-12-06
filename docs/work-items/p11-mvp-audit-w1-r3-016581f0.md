# P11 MVP 审计记录：W1 R3 固定版本 016581f0

状态：`AUDITED_2026-12-07-R3`，结论：**不通过**（四项内容语义/规则问题 + 一项生产一致性缺口）。
接收者：PM（会话 `01a24ba7-1e92-7570-bc7d-b26318d44ae9`）。本席未部署、未改 cron、未改生产、未联系 Owner。

## 被审对象与绑定

- commit：`016581f0bfff68461c4cb0e997bcf93f8bba47ad`（codex/p11-mvp-w1），tree `0040dea6368af9a327233ca09fad76b8ee1d7bc8`。
- W2 集成来源：GitHub `codex/p11-mvp-w2-r3@4d697d3cada5235275374ad8ddc83cd2d6ad6244`，tree `34ace04e4e9ec26535be88c1a889ef413ca7ad0c`；
  cherry-pick 落为 `ee2d5c11`，是被审提交祖先，两者 patch-id 相同（`cea7bb0ea7a8e5b542b1a59dfa6af4dcd1ee9afd`）。
  本席未使用也未声称本地 `882a6471` 已推送。
- 相对 R2 `e63291ca` 改动 12 个文件，全部在 P11 自有目录。
- 节点：CN02。隔离检出 `/srv/quanthus/work/p11-mvp-w1-r3-20261207/code` 的 HEAD 与 tree 等于被审值，工作树干净。
- 样张：`/srv/quanthus/work/p11-mvp-w1-r3-20261207/run5/operator-mail/<日期>/EMAIL-DRAFT.md`，
  日期 2026-12-02 / 03 / 04 / 07；回执 `run5/SAMPLE-RECEIPT.json`；市场证据 `market-data-evidence.json`。
- 审计作业目录：`/srv/quanthus/work/p11-mvp-audit-r3-20261207/`。Mac 未运行任何代码或测试。

样张 SHA256（EMAIL-DRAFT.md，与回执一致，并由本席用固定提交独立再生后逐字节相同）：

| 日期 | SHA256 | SEALED.json |
|---|---|---|
| 2026-12-02 | `8f3173ed8ef594e8c04ec416f91a55cdc5df01d77790a4453761421b4415c2b8` | `5728b814169b8a3b4e1f05ce850ef3bc132161976ca002d1c4c917e446fb5245` |
| 2026-12-03 | `74e45e86bbd02bdfda5c3eb321760e27846fe94f820585ad0ca319cd10b852e2` | `4319661bfaa3e344477859e0fdc56d3b26c4119a35444a8f7eacbf5dfbe32832` |
| 2026-12-04 | `48e913268c5829db4f63575dc0800ae639338f28745fd06c2205a721fd34dede` | `e14fabdc1e20669dd6cbef4b4f90a07ba93350e136f6f462c699983b347429b7` |
| 2026-12-07 | `0f5d819b3c6b8a709f934dda07a2e1aa72fd1fe3400cc7dd43ae14a11fb8be57` | `b84c4c56ff03da6ce60a8db1edf1a56cce59a6a433df7eb50ae7b6e63769b136` |

封存链：四天 `PUBLICATION.receipt_sha256`、`BRIEF-CARDS`、`FORECASTS` 摘要一致；`TITLES.json` 在补封日（12-02、12-07）
纳入 members 且一致，在历史封存日（12-03、12-04）为回放补写、未绑定（R2 已记录的边界，未变）。
聚焦测试在固定提交上 30/30 通过。

## 逐项复核结果

### 1. 硬风险语义（通过）

四天硬风险板块均为空（12-02、12-03、12-04 显式写“没有触发”，12-07 同）。R2 进入硬风险的“央行净回笼”“加息预期”“黄金目标价下调”
等偏利空宏观条目已不再出现。实现上 `match_hard_risk_family` 只匹配 `topic-families.v1.json` 的四个 hard_risk_families；
无配置时空列表（fail closed）。

### 2. 动态主导事件排序（实现通过，正文说明不通过）

- 实现 `rank_key` 四维：影响范围（`BROAD_MARKET`/`000300.SH` 优先）→ 预期外程度（`ordinal_max` 高者优先）→
  持续性（`document_count` 多者优先）→ 证据质量（official 优于 attributed）→ 事件编号兜底；不读取方向、证据时间或模型概率。
  四天动态卡均 `high_impact_pool`。
- **不通过**：四天动态卡的“为何重要”仍写“按固定晋升规则（方向已判定优先、全市场影响优先、证据首见时间晚者优先）”，
  这是 R2 的旧规则文案，与代码实际使用的四维规则相矛盾，读者会看到错误的方法说明。

### 3. 解释层去模板（不通过）

- “为何重要”：去掉事件标题后，同日只有 3 种骨架（偏利好/偏利空/未判定各一句固定尾巴，如“盈利与估值预期会被向上修正，需要观察的是传导强度
  而非方向本身”“基本面或风险偏好承压，影响大小取决于事件是否扩散到关联环节”）。同一方向的所有事件共用一句，未写出该事件的具体传导对象或机制。
- “接下来看什么”：去掉标题后同日只有 2–4 种骨架；偏利空事件全部是“是否扩散：关联环节是否跟随承压、是否出现证伪数据或对冲政策”
  （12-02 三条利空事件逐字相同），偏利好事件全部是“官方确认、数据落地与…相关板块的资金反应是否同向”。
- 交付记录的“uniq-why 全不同”成立只是因为句中嵌入了事件标题，属于把标题填进模板，未达到第 6 条“不是模板句”的要求。
  交付记录已自认“仍有结构性模板骨架”，但按 PM 本轮口径第 3 点，此项判不通过。

### 4. 规则来源与案例反推关键词（不通过）

- `config/sentiment/topic-families.v1.json` 按视角×主题族组织，不含“后量子”“MiniMax”，通过。
- **不通过**：`src/quanthus/sentiment/global_projection.py` 内嵌的 `PERSPECTIVES` 关键词表仍含 `"MiniMax"`、`"量子"`、`"加密"`、`"密码"`，
  `_route()` 在无 `topic_config` 时回落到这张表；`operator_mail.build` 在配置文件缺失时也走这条回落。
  这张表是 R1 遗留的由已知案例反推的关键词，与“规则来自 topic-families.v1.json”冲突。
- W2 集成脚本 `scripts/p11_route_promotion_repair.py` 的 `REQUIRED_TOPICS` 含 `"后量子"`、`"post-quantum"`、`"加密"`、`"rsa"`，
  其测试用例直接用后量子案例做晋升。该脚本未被生产代码引用（`grep` 在 src/config/scripts 无引用），只做冻结路由账本的离线变换，
  不进入封存→渲染链路，因此不阻断生产；但它是已集成的 W2 规则，且明显由已知案例反推，应作为 W2 的规则来源问题记录。

### 5. 市场温度输入合同（合同通过，呈现不通过）

- 合同事实成立：CN01 `data/daily/current/` 与 `data/dwd/daily/` 仅有 README/chang.log；OCI-US 只有 2026-12-04 历史包、无 CURRENT。
  四天市场温度均显式 `UNAVAILABLE`，历史包未被当作实时输入。
- **不通过（呈现）**：证据段把节点路径、`manifest.json`、`CURRENT`、`README`、`astock_daily_release`、`p10_daily_core_dwd`、
  `oci_us_daily_mirror` 等实现细节和英文标识直接渲染进读者邮件，四天出现；与“中文可读、不暴露内部字段”的验收口径冲突。
  建议读者邮件只写“当日无可用的市场行情与广度数据，本视角暂不可用”，完整探测证据留在回执。

### 6. 持仓/观察清单（通过）

沿用 `config/sentiment/watchlist.v1.json`（空配置），四天板块显式“未配置”，未编造内容。

### 7. 12-07 新日对照（未执行，不计失败）

审计时 CN02 时间为 02:20，12-07 生产封存尚未发生；run5 的 12-07 样张是截至 12-06 22:00 输入的隔离补封样张
（64/64 准入、9 段缺失，证据段标“部分”）。按 PM 第 7 点不计为 R3 代码失败。生产封存后的新日影子对照与部署申请映射复核仍待进行。

### 8. 冒烟状态（仍未满足）

12-02 与 12-07 的 ordinal-3 晋升池（7 条、10 条）中没有量子/MiniMax 事件，入卡 0；带版本化配置时，
“量子科技板块拉升”“MiniMax发布旗舰模型M4”“后量子密码迁移公告”三类标题都路由不到任何视角。
W2 修复脚本未接入封存→渲染链路，集成后冒烟缺口未改变。

### 9. 生产一致性（不通过）

样张的“输入证据”段来自回放脚本显式传入的 `market-data-evidence`；生产入口 `resend_notifier.send` 的 `build(sealed, package_dir,
control=control, watchlist=watchlist)` 与 `cn02-cron.sh` 的调用均无 `market_evidence` 参数（R2→R3 未改）。
上线后的正式邮件不会出现该证据段，与交付样张不一致。

### 10. 部署申请规范映射（方案通过，两项 Owner 待决）

映射到 `code/releases/<…>` + `code/current`、`run/p11-daily/`、`logs/p11-daily/`、`receipts/p11-daily/`、
`data/news/p11-daily/<date>/`、`config/node/cn02/`，符合目录规范；`current` 多服务归属与 sealed work 明细保留策略列为 Owner 待决，
未自行新开顶层目录。邮件凭证读 `/srv/agentdock/.config` 登记为已知例外。

## 不通过理由汇总

| # | 问题 | 性质 |
|---|---|---|
| 1 | 动态卡“为何重要”仍写 R2 旧排序规则（方向/时间），与四维实现矛盾 | 内容错误 |
| 2 | “为何重要”“接下来看什么”去标题后同日仅 2–4 种骨架，仍是模板句 | 第 6 条明确要求 |
| 3 | `global_projection.py` 内嵌回落关键词表含 MiniMax/量子/加密/密码 | 案例反推规则 |
| 4 | 市场温度证据段把节点路径与英文内部标识渲染进读者邮件 | 可读性/内部字段 |
| 5 | 生产入口未传 `market_evidence`，正式邮件与样张不一致 | 生产一致性 |

通过项：版本/样张/回执/封存绑定；硬风险语义；四维排序实现；市场温度合同事实；持仓/观察清单；部署映射方案；聚焦测试 30/30。

## 未决项

- 量子/MiniMax 冒烟未满足（阻断 MVP 验收，归 W2；W2 修复脚本未进入生产链路）。
- 宏观与政策 3/4 天、市场温度 4/4 天 UNAVAILABLE；持仓/观察清单未配置（Owner 决策）。
- W2 修复脚本自身含后量子案例反推关键词，虽未进入生产链路，仍是 W2 规则来源问题。
- 12-07 生产封存后的新日影子对照与部署申请映射复核待 PM 在封存后发起。
- 全量 sentiment 单测 251/252 为 W1 自报，本席未复跑。


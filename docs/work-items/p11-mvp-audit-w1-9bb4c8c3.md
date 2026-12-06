# P11 MVP 审计记录：W1 固定版本 9bb4c8c3

状态：`AUDITED_2026-12-06`，结论：**不通过（当前固定版本与样张不满足部署前审计口径）**。
接收者：PM（会话 `01a24ba7-1e92-7570-bc7d-b26318d44ae9`）。本席未部署、未改 cron、未改生产邮件、未请求 Owner。

## 被审对象与绑定

- commit：`9bb4c8c3729634d2d228dcaab9dc9e23b09e80cf`（codex/p11-mvp-w1，父 `7e3d229b`，`bbb92d25` 为祖先）
- tree：`23f02aab3ed069e2665ee8a2e7c018667d08b1c8`
- 范围：相对 `bbb92d25` 共 11 个文件，全部在 P11 自有目录（`config/sentiment/`、`scripts/p11_*`、
  `src/quanthus/sentiment/`、`tests/unit/sentiment/`、`docs/design/p11-*`、`docs/work-items/p11-*`）。
- 运行节点：CN02（`quanthus-cn02`）。隔离检出 `/srv/quanthus/work/p11-mvp-w1-20261206/code`
  的 HEAD 与 tree 均等于被审值，工作树干净。
- 样张：`/srv/quanthus/work/p11-mvp-w1-20261206/run3/operator-mail/<日期>/EMAIL-DRAFT.md`，
  日期 2026-12-02 / 03 / 04 / 07。
- 回执：`/srv/quanthus/work/p11-mvp-w1-20261206/run3/SAMPLE-RECEIPT.json`。
- 审计作业目录：`/srv/quanthus/work/p11-mvp-audit-20261206/`（`audit_sample_checks.py`、`sample-checks.json`、
  `regenerate-check.json`、`regen/<日期>/`）。Mac 未运行任何代码、测试或数据处理。

样张 SHA256（四天全部与回执一致，并由本席从封存副本独立再生后逐字节相同）：

| 日期 | EMAIL-DRAFT.md | EMAIL-PACKAGE.json | SEALED.json |
|---|---|---|---|
| 2026-12-02 | `b646611fb3462ee722a87cc7efb57c62e20873596300b92733818ae833f1ac5e` | `9112841f5a8e5e55b38d8b950f44759f46d44c605dd939be9857ef8be849a539` | `7bcafd1a2be24f51c8a167c70f7403cfc07f76a7effe58d521561e6ca7f08d17` |
| 2026-12-03 | `1e5e93d304da587bf99e3b80f716927a1c499f9117dac2c5957ddcccb9d5eb5e` | `84ad9862111caa03cfaedd45df93ba239d95ad3fe8b6f3a62690a61314fcc635` | `4319661bfaa3e344477859e0fdc56d3b26c4119a35444a8f7eacbf5dfbe32832` |
| 2026-12-04 | `56ac96f056ba36498624ec298af1901ab38ebb361e54f34e4dc5cc2de55127fb` | `3fb60d8cfd3a8a0cac8c0ac7110c242a937881de9ee88ed2652eb60ab84dd0b6` | `e14fabdc1e20669dd6cbef4b4f90a07ba93350e136f6f462c699983b347429b7` |
| 2026-12-07 | `d409b521aa0f02868ac4f1d851634f0c9cac0373ee83b4d553690c0766aabae2` | `fc3dc42392b49daea5fb8684af51c13081a7d44899936a182a74780c42e9e47c` | `899f6ead9ee42017074deb296d482b93a7ab4212343eee66effd7f37a982a56d` |

生成命令（与交付记录一致，未在审计中重跑重放脚本）：`PYTHONPATH=src python3 scripts/p11_isolated_sample.py --code-root …/code
--production /srv/agentdock/quanthus-ops/p11-759-daily-eval/sealed --control-dir …/control --work …/run3
--days 2026-12-02 2026-12-03 2026-12-04 2026-12-07 --watchlist …/code/config/sentiment/watchlist.v1.json`。

## 检查结果

### A. 版本与样张绑定（通过）

- A1 commit/tree 一致；A2 四天 12 个哈希与回执一致；A3 四天均满足
  `PUBLICATION.receipt_sha256 == sha256(SEALED.json)`、`members[BRIEF-CARDS.json] == sha256(BRIEF-CARDS.json)`、
  `package.sealed_package_sha256 == sha256(SEALED.json)`、日期与目录一致。
- 本席用固定提交的 `operator_mail.build` 从 run3 封存副本独立再生四天草稿与包，全部与交付样张逐字节相同，
  封存副本未被改动（`regenerate-check.json`）。样张可绑定到 `9bb4c8c3`。
- A4 聚焦测试在固定提交上 17/17 通过（审计目录运行，Python 3.10.12）。

### B. 完整日报与 5+1 结构（通过）

四天均含：四个固定视角按序、动态主导事件、硬风险、持仓与观察清单、数据缺口与限制；每条入卡事件均有
五问（发生了什么/影响哪里/为何重要/证据多可靠/接下来看什么）；标题缺失 0；无候选的视角以
`UNAVAILABLE` 占位并写明缺什么；12-07 无硬风险触发时显式写“没有触发硬风险列示的事件”。

### C. 内部字段与禁用内容（通过）

四天正文均无 64 位十六进制串、无 `sha256/hash` 字样、无英文方向枚举、无 `v2.6.x` 版本号、
无模型概率小数、无交易建议词（买入/卖出/加仓/减仓/建仓/调仓/止损/止盈/推荐）。正文出现的百分数
（如 4.50%—4.75%、2%、50%）全部是新闻标题里的数字，不是模型输出。

### D. 内容与封存输入一致（通过，附观察）

入卡事件的证据时点均不晚于封存截止（四天 `frozen_at` 字段为空，以 `cutoff` 与 `sealed_at` 核对）。
标题解析自摘要绑定的 P10 owner return，`load_titles` 校验 owner 摘要。

### E. 范围与部署包（通过，附两项限制）

改动范围合规；`cn02-cron.sh` 的变更只是给 `resend_notifier.py` 追加 `--control` 与 `--watchlist`；
部署方案含切换步骤、回退（`git checkout a9fe30f`）、幂等说明与回退触发条件；方案状态为草案，未执行。

## 不通过理由（按审计口径逐项）

1. **冒烟条件未满足（治理约定第 3 条的必要条件）。** 12-02 样张没有任何量子/密码事件入卡，也没有 MiniMax。
   本席核对四天 owner 输入：量子/密码相关标题 25/10/66/79 条，MiniMax 1/1/6/12 条，全部在输入内，
   入卡 0。12-03 “美国家安全局敦促立刻转向新型加密”（5254595）与 12-04 “美政府呼吁升级加密系统以防AI破解”
   （5256203）已判定（JUDGED）但未进入 5 张简报卡；12-04 MiniMax M4 发布（5257338、5258007）在输入内未入卡。
   这是路由/晋升层漏报，归 W2，但它是部署前的必要条件，当前版本不满足。
2. **12-07 样张是截至 12-06 22:06 的部分输入样张。** 生产在 12-06 晚仍在滚动采集，当天 22:00–次日 08:00
   的 10 个小时窗口尚无输入，`missing_windows` 为 10 段，`SEALED.sealed_at` 为 12-06 22:52。
   交付记录只写了“12-07 生产未封存，隔离补封”，没有说明它是部分输入样张；用它作为 12-07 的“真实日报”证据偏强。
3. **`READY` 状态未翻译，直接出现在正文与摘要行。** 验收允许的英文标记只有 `UNAVAILABLE/PARTIAL`，
   `READY` 是渲染层的未翻译状态，四天都出现（如“宏观与政策就绪”之外，板块行写“状态：READY（就绪）”）。
   实际上摘要行已是中文“就绪”，板块行却是 `READY`，同一份邮件两种写法，属于可读性缺陷。
   建议板块行改为“状态：就绪”，`UNAVAILABLE`/`PARTIAL` 保留为验收要求的显式标记。
4. **“证据多可靠”普遍为“来源等级未知”，五问中的这一问没有回答。** BRIEF 卡片不带 `grade`/
   `data_confidence`（四天 36 个取值全部为 `UNKNOWN`），`_evidence_reliability` 只能输出“来源等级未知”。
   W1 已自报该项；本席认为这使“证据多可靠”形同未答，应在部署前把 grade 透传进简报卡或改用
   来源域名分级。
4'. **动态主导事件的选择依据是模型概率最大值。** 四天动态卡分别是“欧洲汽车协会…”、“中信建投…”、
   “花旗将黄金目标价下调”、“美国商务部长卢特尼克…”，`why_matters` 写的是“影响评分最高”，
   而评分来自 `model_confidence` 最大值。12-02 当日主导事件应是后量子密码公告（输入内有），当前排序把它排除在外。
   这是“模型输出决定入卡”的呈现问题，归 W2 的晋升排序修复，但 MVP 验收要求动态卡与 Owner 认定的主导事件一致。
5. **持仓/观察清单未配置来源，板块以未配置呈现。** W1 已自报；PM 请求中已列为“记录 W1 已报告的未满足项”，
   本席记录为已知未决项，不单独作为不通过理由。

## 未决风险

- 生产目录迁移：部署方案仍把生产检出留在 `/srv/agentdock/…`，而治理约定第 4 条要求首次生产部署直接落到
  `/srv/quanthus/` 规范目录。方案与决议第 4 条不一致，部署申请需改写后再提交 Owner。
- `--control` 指向 `$job_root/control/$result_date.json`，`operator_mail.load_titles` 会按 control 读取
  `/srv/agentdock/quanthus-ops/p10-sentiment-supply-owner/…` 的 owner return；生产切换时需确认该路径在
  seal 时刻可读，否则邮件退化为“标题缺失”。
- `cn02-cron.sh` 仍以 `--control $job_root/control/$result_date.json` 传参，`resend_notifier.send` 在
  control 文件缺失时 `load_titles` 会对缺失文件抛 FileNotFoundError 并中断发信；这是 W1 版本引入的新失败面。
  需在部署前补“control 缺失时按无标题降级”的处理或明确失败策略。
- 12-02 与 12-07 的隔离补封使用运行时 `sealed_at`，12-02 样张的“延迟封存”是重放时间戳的结果，属正常。
- 全量 sentiment 单测 246/247：唯一失败 `test_isolation.py::test_existing_release_rejects_sentiment_semantic_root`
  为 W1 自报的既有基线失败，本席未复跑全量，未独立确认。

## 通过项与不通过项汇总

| 项 | 结果 |
|---|---|
| commit/tree/样张/SHA256 绑定 | 通过 |
| 完整日报、全部板块、五问、缺失占位 | 通过 |
| 隐藏哈希/枚举/概率、无交易建议 | 通过 |
| 12-02 量子/MiniMax 冒烟 | **不通过** |
| 12-07 样张为部分输入样张 | 不通过（证据强度不足） |
| `READY` 未翻译 | 不通过（可读性） |
| 证据多可靠普遍未答 | 不通过（五问未答） |
| 动态卡按模型概率选事件 | 不通过（晋升排序） |
| 部署包与回退 | 通过（附第 4 条迁移要求） |
| 持仓/观察清单未配置 | 记录为已知未决项 |

结论：**不通过**。修复项集中在呈现层（`READY`、证据等级透传、动态卡依据）与晋升层（量子/MiniMax 入卡），
呈现层三项可在 W1 一轮内完成，晋升层归 W2；修复后需重新提交固定版本与样张，本席再审一次。


# P11 舆情专家 MVP 项目状态

状态：`ACTIVE_2026-12-06`。MVP 结论期限：2026-12-18（北京时间）。治理依据：[P11 治理约定](../design/p11-governance-charter.md)，当前执行决议第 7 至 12 条。


## D44 行情 TDX 隔离验证状态回执（2026-12-11 补记）

本段仅记录候选 `codex/p11-market-tdx-d44-dryrun` 上的 D44 行情 Dryrun 事实状态，生产不受其影响；文档本体其余 R2 时期段落以 PM 会话现行治理为准。

- 固定候选：`ea27410585dfe680c24197a832bc804767b4fa15` / tree `560b317cf8de51d398638263ce76932fc3213a23`，基底现役 D29 `5deb9bf6` / tree `6e19a8d1`；独立审计 **PASS**，审计固定对象 `32f34361`。版本化合同 `config/sentiment/market-temperature-minimum.v1.json` SHA `8ff350177dcc781f4ae6e086e927f4a197b1ffa0e306428cd7097c4fd000fc16` 已入库，冻结五只宽基身份、09:25 decision_cutoff 知识规则；生产未配置 receipt 根时行为 inert（市场卡继续资料不足）。
- 证据根：CN02 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/`，最终两份 `dryrun/{final-positive-replay-20261209,final-negative-original-window-20261211}/DRYRUN-MANIFEST.json` 绑定 commit/tree/合同 SHA/输入 SEALED/TDX 回执/输出全套 SHA；可复跑入口 `scripts/p11_market_tdx_dryrun.py`。
- 正例（及时历史重放）：12-08 实包 × 12-09 生产输入副本，正式 seal 自动写绑定成员 SHA `de1d96eaba51fd1ac913d29eb28664137b937fc9edc22f4db7fd075fb82801ff`，SEALED `7ba842cc…`、PUBLICATION `17062527…`、DRAFT `93f92484…`、PACKAGE `2704ef96…`；build READY，涨 4,882/跌 306/平 35、成交约 15,571 亿元、五宽基齐全。历史 replay LATE 口径：重放执行时刻晚于历史封存时钟，但原窗资格由 TDX 包实际到件时刻 2026-12-09 02:59 北京时间建立、早于正式 09:25 decision_cutoff；这不等于当日生产实际收到该卡，重放样张不构成生产送达证据。
- 负例（原窗真实迟到）：12-10 实包（实际到件 2026-12-11 13:06 北京时间，晚于 09:25）× 12-11 生产输入副本，正式 seal 正常完成且无 MARKET-FACTS 成员，市场卡 UNAVAILABLE；草稿与生产 D29 正文规范化后逐字节一致（规范化 SHA 两侧均 `c1f244ba…`）。
- no-send 证据：两侧均无 TRANSPORT-RECEIPT.json、发送器未调用；EMAIL-PACKAGE 的 send_enabled/transport 是包格式 schema 常量，描述下游 notifier 行为而非本次发送。包级 market_data_input 在成员存在时写实时 READY 绑定，旧静态探测降为 history_probe。
- 生产未变：crontab SHA `dee2023d…`、12-11 生产 SEALED `efe97888…`、CODE-REVISION `5deb9bf6` 均未变；无 cron/timer/端口/CURRENT/P10/Astock/跨节点改动；未申请上线。
- 验证：sentiment 全套 314/314、compileall 退出 0、maintenance observing；全仓 147 项收集错误为两侧一致的既有环境缺装，make check 因隔离副本无 origin/main 两侧同因未执行。
- 路径更正回执（窄复核 PASS，2026-12-11）：两份最终 DRYRUN-MANIFEST 的 candidate.repo 核验为实际存在路径 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/fixed-tree/repo`（含 -mvp- 段）；重写确认后正例 manifest SHA256 `e37cfcdb7231ca033666e153f8093d1d2f269c6f74cd6977f16b319a8f31edf2`、负例 `6ffd0a14ff3a2e80df920bb681bc9905699f16a0ab40564ad6876f6a079b7d4f`；独立窄复核 PASS。正负例状态（READY/UNAVAILABLE）、全部输出 SHA、sender_invoked=false 与生产 D29 未变均保持不变。
- 待 Owner 批准事项：生产接入（版本化合同 receipt 根落位）、每日封存前 TDX 按时可用性的采集时点与负责方、真实传输送达；候选固定与审计 PASS 均不构成生产切换授权。


## Current recovery checkpoint

- 2026-12-07 换席：现 PM `01a24e77-ac70-72d0-8a1c-d855b9811f3d`，从 `origin/codex/p11-mvp@3a350474` 接续；第 7 至 12 条已落档 `16abe19f`。原 PM 和 W2 已停用；原 worktree 保留至 MVP 结论。原 PM 未提交的 R3.3 解释层修法已被决议取代。
- 生产：CN02 `/srv/quanthus/p11-daily` 的运行版本为 R2 `e63291ca3949c974584cecba50946b7891cc81c0`（tree `6a209e08be056e478b4e939af1585b44dbbfae52`）。12-07 09:29 未封存、无发信回执，记缺失日，不追补。事故与采集绑定见下文。
- R3.2 固定版本 `codex/p11-mvp-w1@1d97a6ba` 未过审；独立审计见 `codex/p11-mvp-audit@f7f9e6fb:docs/work-items/p11-mvp-audit-w1-r32-1d97a6ba.md`。历史 R2 部署申请、此前各轮证据索引保留在 `3a350474:docs/work-items/p11-mvp.md`。
- R3 派发意图：由一个新 Worker 关闭实际生产调用链与板块缺口；基底 R3.2，`codex/p11-mvp-w2-r3@4d697d3c` 取作路由/晋升材料，原 W2 首选执行已卡死，按第 3、12 条启用 SWE-2.1 · high。W1 待命，审计席只收一个固定版本，交付对象为现 PM。
- R4/R5 固定版本：R4 修正版实现闭包 `40dcff4065914fce7103ea9ece19a3cc27d0b1f0` 已交审计；R5 下一固定版本实现闭包 `bcdc1ea61fa1d24c364b961b50b25e1b5ecada38` 已完成 CN02 隔离验证，详见 `docs/work-items/p11-mvp-r4-delivery.md` 与 `docs/work-items/p11-mvp-r5-delivery.md`。生产仍为 R2，未经 Owner 批准不切换。
- 下一步：先做 R3 结构收尾的固定交付；12-08 09:25 冻结前检查新闻供给，09:29 R2 封存，09:35 核对封存、发布和发信。以 12-08 生产封存输入做隔离影子对照，拿 Owner 一行反馈再排 R3 之后的解释层。审计和 Owner 批准齐备后才切生产，目标 12-09 09:29 前。

## 目标与验收口径

每个交易日 09:30 前送达一封中文日报：总判断、四张固定视角卡、一张动态主导事件卡（无合格候选留空），系统性硬风险置顶，持仓和观察清单随后单列；无新增事件、催化或硬风险的观察标的折叠为“无重大变化”。各卡先写事实与影响范围，再写一句解释、证据等级、时间与下一观察点。正文不出现内部哈希、枚举、模型概率或交易建议，输入缺失标 `UNAVAILABLE` 或 `PARTIAL`。

R3 上线后首份完整日报开始计五个连续交易日。至少三天可用，且 Owner 点名大事中无输入已到但未入卡事件，才通过。12-02 后量子密码公告与 MiniMax M4 只做必要冒烟；不据此调阈值。12-08 的 R2 日报只收反馈。每日报告请 Owner 给“可用 / 部分可用 / 不可用 + 漏掉的大事”，并列当日最重要的三件事（无论是否入卡），用作独立对照。未按时封存或发信记录实际缺口。

## 产品板块进度

真实样本以 12-04 已评邮件为最近基线；12-07 缺失。R3.2 一栏仅记录固定样张的状态。收到下一固定版本或真实日报后，更新这张表。

| 板块 | 最近真实日报（12-04） | R3.2 固定样张 | 最大缺口及下一步 |
|---|---|---|---|
| 宏观与政策 | 有内容待改 | 有内容待改 | R3：用视角晋升池出卡，核对真实覆盖 |
| 市场温度与宽基 | 有内容待改 | 缺数据 | R3：核对 CN02 astock 的 T 日收盘宽基、成交额及涨跌家数；仅接合格现有数据，缺项按限制显示并向 P10 登记 |
| 行业与产业链 | 有内容待改 | 有内容待改 | R3：修已归因的误路由、未晋升，固定卡从本视角晋升池取内容 |
| 外部市场与跨资产 | 有内容待改 | 有内容待改 | R3：复核原油、汇率、期货及指数主题的路由和晋升 |
| 动态主导事件 | 未实现 | 有内容待改 | R3：接入实际晋升池，保持影响范围、预期外程度、持续性、证据质量四维排序 |
| 硬风险 | 缺数据 | 有内容待改 | R3：保留硬风险语义和单列；**硬风险置顶未实现**，排 R3 后 |
| 持仓/观察清单个股卡 | 未实现 | 未实现 | R3：样张与生产入口共用 `config/sentiment/watchlist.v1.json`；无新增事项时折叠 |
| 总判断 | 未实现 | 未实现 | 按第 9 条补列，排 R3 后；和模型生成一句解释一起安排 |

## R3 交付与生产边界

- 同一个固定版本覆盖封存→路由/晋升→正式渲染入口，固定视角各用自己的晋升候选；删 `global_projection.py` 等生产回落中的案例词。硬风险只收退市、停牌、重整、重大监管、重大诉讼、违约等事项；普通利空不入硬风险。动态排序保持四维。通过同一封存输入验证样张和生产入口输出一致。
- 删除数值锚点拼句；观察条件错配回落到已经审计通过的对象驱动通用句。其余通过的 R3.2 文案冻结；新解释层、总判断和硬风险置顶不进 R3 审计门。
- 先写定现场失败条件。用 12-08 正式 `SEALED` 及其绑定成员做新交易日影子对照，盐值、配置、证据/PIT 边界和版本留痕；保留输入中有但未入卡的事件分桶。DAG/Flash 结论还需同输入的完整 Flash 对照与 Owner 独立事件清单；前次 21 批中 11 批失败须补齐后再裁定。12-08 未成包则如实记录，安排下一个未经调参的真实交易日。
- 先复用现有策略、入口和对照器，删除案例词和拼句分支；新承载仅在现有入口无法保持绑定时引入，需写清冲突风险、兼容退场与同输入字节级核对。单项一个工作日无板块推进则停并换路线；同一事项连续两轮审计失败后停、换或砍。
- 节点隔离：CN02 `/srv/quanthus/work/p11-mvp-<任务>-<日期>/`，从 GitHub 固定版本检出；Mac 仅协调、读写文档、git 和 SSH。R3 部署申请按规范映射 `code/`、`config/node/cn02/`、`run/`、`logs/`、`receipts/`、`data/`，带确切 cron 差异、无发送再生校验和回退到 R2 的步骤。既有邮件凭证读取是共享遗留例外。
- 生产 cron、版本、正式邮件格式/发信、系统服务和端口、付费或新外部服务、共享文件、合并 main 均须 Owner 批准。新源接入继续冻结，只有已归因的 `NOT_IN_INPUT` 才可按第 3 条评估。

## CN02 新闻供给与每日核对

- 12-07 11:08 只读复核：`quanthus-p10-forward-news-trial-c2f96fc2` 为 active/running 的临时 systemd 单元，启动于 10:54:35。代码检出为 `/srv/agentdock/quanthus-ops/p10-news-code-c2f96fc2@c2f96fc20a8984c8b434c4ada379f1a30f6b314d`；状态与产出在 `/srv/agentdock/quanthus-ops/p10-forward-news-trial-20261124/` 的 `state.sqlite3`、`runs/` 等。11:07 已有新运行目录。
- 持久化缺口 12-07 06:47:44–10:54:35；恢复首轮新增 199 条、SQLite quick_check 通过，均见决议第 12 条。缺口内新闻按实际首次可见时间记入；事故备份 `/srv/quanthus/work/p10-news-restart-20261207/`，连续正常 24 小时后再按决议删除。
- 下游 R2 读取 `/srv/agentdock/quanthus-ops/p10-sentiment-supply-owner/daily-eval/news` 的逐小时 owner return；12-08 目录已有 12-07 09:00、10:00、11:00 包。供给盘点继续补齐具体打包调用点和非密配置来源。
- 12-08 09:25 前检查进程、最后持久运行和封存应有小时窗，登记异常与影响；09:35 的现有工作日 heartbeat 已指向现 PM，在 09:29 后检查 `SEALED.json`、`PUBLICATION.json`、`BRIEF-CARDS.json`、邮件状态与 `TRANSPORT-RECEIPT.json`，记录版本、时间与摘要。MVP 结论后删除 heartbeat。
- R3 上线后再向 Owner 提交新闻规范迁移方案：新旧并行核对重叠窗口，切换读取方后停旧单元；把常驻、开机自启一并提交批准。CNBC 影子不续跑；P10 保留 Base 2.7 准入职责。

## 每日判定记录

| 交易日 | Owner 判定 | Owner 点名大事 | 归因/处理 | 证据 |
|---|---|---|---|---|
| 2026-12-07 | 缺失日 | — | CN02 停机，09:29 未封存、未发信；不追补 | CN02 R2 产出目录、决议第 12 条 |
| 2026-12-08 | 待 R2 日报反馈 | 待 Owner 给一行判定和当日最重要的三件事 | R3 影子对照输入；不计正式五日 | 待 09:29 封存与发信 |
| 2026-12-09 起 | 待 R3 审计、批准及上线 | 待逐日更新 | 首份完整 R3 日报起计，至 12-18 裁定 | 待固定生产回执 |

维护记录：本次仅改治理决议与状态文档，按 `docs/maintenance/lessons.md` 固定基线、只读核对节点、保留原审计与部署证据的 Git 引用。未采用原 worktree 的未提交拼句修法。

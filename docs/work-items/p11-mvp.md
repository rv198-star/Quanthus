# P11 舆情专家 MVP 项目状态

状态：`RESUMED_2026-12-08`。阶段结论：**复工；新五日窗口已按时封存并向邮件服务提交三份日报，12-09、12-10、12-11 均待 Owner 判定**。当前执行依据：[P11 治理约定第 31 条](../design/p11-governance-charter.md#2026-12-08-第-31-条复工开一个新五日窗口)。第 30 条停工记录保留作历史。

## Current recovery checkpoint

- **CN02 run1 迁切事故（历史）：** 12-11 12:41（北京时间），W1 首次尝试误用 `cp -al` 加递归删除替代保留原树的改名，删除了原树部分文件后遇只读封存目录权限错误；W1 随后从同盘硬链接备份恢复，未发布软链接。12:44 PM 只读确认原入口 `/srv/quanthus/work/p11-mvp-w1-r3-20261207/run1` 仍为 UID/GID 998 的系统盘实目录，同盘 `run1.cutover-backup-20261211` 与数据盘 `/data/quanthus/work/p11-mvp-w1-r3-20261207/run1` 均在。首次事故回执 `/srv/quanthus/receipts/p11-cn02-cutover-now-20261211/RUN1-CUTOVER-ATTEMPT.json` SHA256 `c3efa046f630ab64224559802c1acb54f3d5916082e653eacbde36b58378daed`；其文件计数和抽样相符只作初证。
- **run1 恢复验收通过，14:07 单次原子交换与验读 PASS（北京时间）。** BATCH1 `batch-w1r3-run1-manifest.json` SHA256 `f09761a9c96e27e0f702be1309738fa6e91a0328eb41f3c435d56ff0dcd57191`：恢复后原入口与回退树 21,357/21,357 共享 inode、文件元数据无差异；原入口与数据盘目标逐项核对 101,272,970 字节、SHA 零差异。第一次 GO 因 PM 未交付 Mac 临时脚本字节而零执行，补交已审脚本 SHA256 `386b520450861e927f1411a22e1adf4886ad6a76a4088bf164bfae9c169007f6` 后，W1 经严格 SSH stdin 以 998 单次执行 `renameat2(RENAME_EXCHANGE)`，退出 0；14:07:55 回读通过、无回退。PM 14:09:51 再读：`/srv/quanthus/work/p11-mvp-w1-r3-20261207/run1` 已指 `/data/quanthus/work/p11-mvp-w1-r3-20261207/run1`，盘 UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`；换出的真实原树 `run1.system-source-20261211-v3` 仍为 64771:4112090，`run1.cutover-backup-20261211` 仍为 64771:4140788。逻辑入口及原树的 `SAMPLE-RECEIPT.json` 都为 `d061e9205206247d4d70caab75babccf5928ac7edf72b966ed7e1b2d3525ed00`。旧树和备份保留，腾盘为 0；以后获授权才可用反向原子交换恢复入口。
- **run2–run5 整批迁切 PASS（14:26–14:28，北京时间）。** 四项均单次 `renameat2(RENAME_EXCHANGE)`、退出 0、无回退；原入口已指向 `/data`，998 读回 UUID、文件计数、样本摘要和旧目录 inode 均通过。run2 21,357 文件／101,272,970 字节，run3 21,379／116,411,003，run4 21,379／116,410,643，run5 21,379／116,410,247，合计 85,494 文件／450,504,863 字节。固定汇总回执 `/srv/quanthus/receipts/p11-cn02-cutover-now-20261211/W1-RUN2-RUN5-EXCHANGE.json` SHA256 `d8fc34d5d0ded254ff978df9e64a28fe867e6f1f1ab1839ae69712f9747d2dd1`; 四个旧目录均以 `runN.system-source-20261211-v3` 保留，实际释放 0 字节。run2 首次参数化脚本在 preflight 因误用 run1 样本 SHA 退出、未发生写入；修正参数后单次交换 PASS。生产、control/logs、代码/venv、D44 和其他根未碰。

- **第 46 条：CN02 迁移清理收口（16:06:57，北京时间）。** POST-CLEANUP 回执 `/srv/quanthus/receipts/cn02-cleanup-20261211/POST-CLEANUP.json` SHA256 `3456521b027ce0799fa5a510a80750a4cb48aa81c369723440ce4e15bd8a8303`：已按白名单清理 run1–run5 五棵系统盘原树（`runN.system-source-20261211-v3`）及 run1 同盘备份 `run1.cutover-backup-20261211`，六个路径已不存在；五个逻辑入口 `/srv/quanthus/work/p11-mvp-w1-r3-20261207/run{1..5}` 继续指向 `/data`，SAMPLE-RECEIPT 摘要与原交换验收回执一致。上方 run1/run2–run5 交换验收、当时“实际释放 0”与“原位反向交换恢复入口”的前提保留作历史记录不改写；**自本条起回退口径修订**：旧原树已清理，原位反向交换不再可用，恢复/回退只能基于现存 `/data` 目标与可查回执（交换验收 `f09761a9…`/`d8fc34d5…`、POST-CLEANUP `3456521b…`）重新组织；`run1.cutover-backup` 的逐文件清单级证据是否足以独立重建属未知项，如实标注待核。清理审批依据：William 在主协调会话明确指令“我觉得迁移走的，已经证实正常工作的，可以清理历史文件了”，本轮据此仅清理已迁移且已验证的 P11 run1–run5 旧源、回退副本及已列白名单 SYN 旧源；PRE/POST-CLEANUP 回执为执行凭据。（前稿“审批依据待核”按 Owner 更正撤销。）生产、cron、CURRENT、D44、迁移现场均未因本条变动，未重跑检查。

- **CN02 存量数据迁移（原派工范围）：12-11 仅恢复已封存的非生产子树。** William 在存储协调会话 `01a2356f-ec84-7792-a53a-a9908d853b31` 明确要求立即继续（人类消息 `01a26362-fcfa-7a82-8bc6-eb2f189ac719`）；W1 接本轮 `cn02-layout/20261211/v3/p11-data-cutover-now`，回合 `01a26364-9ccb-7153-8eb0-a4a955ed5cd9`。原指令仅覆盖第 41 条对本批非生产数据的暂停，要求保留旧文件且禁止删除；执行因 run1 事故收窄为上方只读恢复验收。整根、代码、venv、运行状态、未配对证据、生产、新闻、wheel/D32 探针仍在范围外。

- **第 44 条验收补充（同一 D44 候选）：** 行情封存产出与正文消费均须按正式 `decision_cutoff=09:25`（北京时间）收紧，不能用 `day.opening=09:30` 或仅以计划开盘与实际封存较早者代替；仍保留更早适用的截止，正式决策截止缺失或无效时不放宽。已转现有实现和独审席。优先用标明为合成夹具的 09:26 到件复核两端拒绝，或用等价边界回归加真实迟到例；真实到件时钟不改，历史原窗与隔离演练截止分列。正例必须经正式封存写入并绑定 `MARKET-FACTS.json`，再走同一正式无发送出报入口；不手工加成员替代。负例只降级市场卡，其他正文保持一致。该项随原候选一并交证，尚未验收。
- **D44 干净目录复跑门：** PM 已核 `b4cb6ced` 的 `daily_eval.py` 固定读取 `config/sentiment/market-temperature-minimum.v1.json`，该快照未提交这个文件；旧 `market-data-input.v1.json` 只是静态探测记录。已转原实现席：实跑回件须绑定版本化隔离合同或显式参数/模板及 SHA、候选提交、交易日分区、Astock 实到件回执、实稿和从空隔离目录启动的命令/说明。未说明的临时文件不算闭合；独审对固定交付复核，生产配置不安装。
- **D44 样张已产出，正式封存复跑和独审待结。** 发布候选 `codex/p11-market-tdx-d44-dryrun@5d12acc73cb5e41ee386fe16a2c86bba777cc628`，tree `a0f4d567c9fe2ad2255bb289f8535be45a94f00e`，合同 SHA256 `8ff350177dcc781f4ae6e086e927f4a197b1ffa0e306428cd7097c4fd000fc16`。CN02 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/` 下 `real-20261210/ADAPTER-RECEIPT.json` SHA256 `c1067388cde575b2b73eec99cf211e84a4ec2c699997aafb30eaa1aece1a817d`；12-10 包于 12-11 13:06:05 北京时间实收。同包在 `drill/negative-original-window-20261211/` 无行情成员，正文 `46bceaf9…` 与 D29 正式稿一致；隔离 13:30 截止的 `drill/positive-drill-20261211-v3/` 下 `sealed/SEALED.json` `7cd1d01d…`、行情成员 `41694948…`、正文 `9763adc5…`、邮件包 `a58a1bc4…`。卡面涨 4,361／跌 747／平 115、约 16,660 亿元，上证 +0.49%、深证成指 +1.20%、沪深 300 +0.53%、创业板 +1.52%、科创 50 +0.44%；`drill-results-3.json` `449d2ca4…` 记新闻面一致，两路均无传输回执。另有 12-08 × 12-09 及时历史重放 `drill/positive-replay-20261209/`，与当日演练分列。
- 13:00 断点已回：合同与正式整稿当时尚未落齐，随后收到上述传输前样张。PM、原独审席均读回 CN02 检出仍是 `b4cb6ced`、合同未跟踪；原实现席已确认样张调用行情局部函数并手组成员，尚无完整 `daily_eval.seal` 的实跑证据。原实现席接续从干净固定树复跑正式封存 → 无发送整稿，使用已有的 12-08 及时历史件作正例、12-10 真实迟到件作 12-11 原窗负例，不重取包；预计约 14:37–14:47 回结果或具体阻断。原独审席先核现有固定候选及证据，目标 15:10、最迟 15:30 回件（北京时间）；后续新证据另列。生产仍 `5deb9bf6`，原封存、原正文和 cron 摘要未变，暂不报链路已修通或申请上线。

- **第 44 条：Owner 已批准今天在 CN02 隔离修复并实跑无发送整份日报。** #801 由 P11 PM 归口；原 D32 实现席（`01a256a4-06ac-70f0-bfad-db5e6c427f01`）已接到派发，回合 `01a26356-d63f-70d2-a56f-b185fe6c263e` 正在运行。单一候选从 D29 `5deb9bf6` 出发；隔离根 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/`。优先 12-10 实包与 12-11 完整封存 `efe97888…`；历史 09:25 原窗和明示演练截止分列，保留 CN02 实收到件时间。13:00（北京时间）前要求已实跑首份结果或具体断点；固定后交原 D29 独审席复核两项旧阻断和 D29 无行情保真。当前等实跑回件，生产、旧报、cron、CURRENT 和采集保持原样；生产切换单独决定。第 41 条存量迁移冻结照旧。

- **第 44 条收口：D44 行情 Dryrun 独审 PASS（2026-12-11 定稿）。** 最终候选 `codex/p11-market-tdx-d44-dryrun` 实现头 `ea27410585dfe680c24197a832bc804767b4fa15` / tree `560b317cf8de51d398638263ce76932fc3213a23`；CN02 正确固定树路径 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/fixed-tree/repo`（含 -mvp- 段）。两例均经正式 daily_eval seal 与同一无发送 operator_mail.build，runner `scripts/p11_market_tdx_dryrun.py` 版本化，合同 `config/sentiment/market-temperature-minimum.v1.json` SHA `8ff35017…`：
  - 正例（及时历史重放）`dryrun/final-positive-replay-20261209/`：正式 seal 自动写成员 SHA `de1d96eaba51fd1ac913d29eb28664137b937fc9edc22f4db7fd075fb82801ff`，SEALED `7ba842cc…`、PUBLICATION `17062527…`、DRAFT `93f92484…`、PACKAGE `2704ef96…`；build READY，涨 4,882/跌 306/平 35、成交约 15,571 亿元、五宽基齐全；重放执行晚于历史时钟，原窗资格由实际 2026-12-09 02:59 BJT 到件（早于 09:25）建立；manifest SHA256 `e37cfcdb7231ca033666e153f8093d1d2f269c6f74cd6977f16b319a8f31edf2`。
  - 负例（12-11 原窗真实迟到）`dryrun/final-negative-original-window-20261211/`：正式 seal 无 MARKET-FACTS 成员、市场卡 UNAVAILABLE；SEALED `25e68cf7…`、PUBLICATION `dddeb599…`、DRAFT `7280e00e…`、PACKAGE `7bce28af…`；草稿与生产 D29 正文规范化后逐字节一致（两侧均 `c1f244ba…`）；manifest SHA256 `6ffd0a14ff3a2e80df920bb681bc9905699f16a0ab40564ad6876f6a079b7d4f`。
  - 两例 sender_invoked=false、无 TRANSPORT-RECEIPT。独审固定对象 `32f34361` 功能 PASS 的适用范围：仅限本隔离 dryrun 链路（正式 seal 写绑成员、消费降级、五只身份、单次读取、09:25 PIT、no-send 与保真对照）成立的工程验收；生产切换、cron 变更、跨节点传送、正式日报切换仍待 Owner 批准，未申请上线。
  - 审计过程记录：原独审席首轮 429 systemError 未能完成功能复审；替代独立路径复核就 manifest 路径修正作只读窄复核 PASS，范围限于 candidate.repo 路径与两份 manifest SHA 核验，不扩展功能审计结论。生产 `5deb9bf6`、cron 摘要 `dee2023d…`、12-11 正式封存 `efe97888…` 全程未变。

- **第 41 条：CN02 存量迁移续作冻结至 12-15 收盘后 MVP 结论。** 下方 [续作清单](#12-11-p11-存量迁移续作清单)保留作历史，含 wheel、D32 探针和 editable 复建、三处旧 venv、旧 W1 克隆、旧作业根改读；不再索取续作证据、排窗或复判。PM 已向 W1 发出停令，未提交 venv 退役审批。四根已验副本、旧入口及原件保留，实际释放 0 字节。仅当系统盘空间或 I/O 直接威胁 09:29 封存发信时，限处理当天出报风险并登记日期与处置。
- 12-11 至 12-15，P11 的执行与审计资源只用于正式日报每日核对、合格新日封存的 SEL-v2 完整 5+1 无发送对照、Owner 判定收集。存量迁移冻结只约束 P11 自己的人力安排；D32 原停线和日报验收条件照旧。
- **第 42 条：市场温度实测 3/5 天“资料不足”，触发第 3 条多数天不可用。** 12-09、12-10、12-11 三份正式稿逐日核对；12-14、12-15 继续照实记。12-15 结论由 PM 提出改定义或改输入的取舍及读者可核验的依据；验收窗口内 D32 保持停线，沿用现有供给。
- **第 43 条机制归因：来源已收包，正式日报未接通行情消费。** 三份正式封存均无行情事实成员，邮件包的 `market_data_input` 是同一份静态探测说明。CN02 09:25 前没有已核实的逐日生产交付回执或明确交付承接；P11 #801 归口，但 R5/D29 均未接行情封存入口。[三日对照与最小接入选项](#第-43-条三日归因与最小接入选项12-11)保留；第 44 条只放行一次隔离修复和无发送实跑。

- 第 40 条收口：**停止 12-10 D38 样张返修。** 原稿和 R1 连续两轮独审未过后仍组织 R2 第三审，偏离第 7 条停止条件。保留全部稿件与审计；R2 对加息结果与官方点阵的呈现仅作人工诊断参照，不再出新版或开第四审。人工 PASS 不计入自动改善、生产资格或正式日报验收。D29 及五日验收规则照旧。
- **12-11 新交易日整稿对照：两处实质改善，整体独审 FAIL。** 首稿动态卡不再重复固定政策事项；12 个可区分的观察点替代正式稿 10 条同一套话，仍有一组观察项跨卡重复。首稿原样保留作一次性人工诊断，当天选编关闭，不返修、不进入生产。正式 D29、邮件提交记录、市场温度实测 3 天及待 Owner 判定均按原口径。
- 新日对照 `P11/SEL-v2/2026-12-11-FIRST`：原 W1 已交固定 5+1 首稿，自报首稿固定前未读正式邮件正文、邮件包或当日评价。PM 只读核对 CN02 `/srv/quanthus/work/p11-mvp-sel-v2-new-day-20261211/` 四件 SHA256：`SEL-V2-FIRST-DRAFT-20261211.md` `c14d4cd23aed16c35224e06b194685a627925d06e3bb447dd01d6c3f53281f3d`、`SEL-V2-FIRST-EVIDENCE-INDEX.md` `7006b30579b9e8d773f041e94f3f74a57dbf078a8b8449cfd913b4eb969dba9f`、`SEL-V2-FIRST-RECEIPT.json` `a6b659b27bafdb5ca917c33ba0b8cc5663f1a680a4ca7c363c35cfd858886076`、素材清单 `5983e048199a2ddb036a7a1e7aa47a6b07a1c579bfded8e48e4fbb7de7573e1a`。正式封存 `efe97888…`、正式稿 `46bceaf9…` 及邮件包 `3fabb385…` 摘要仍一致。
- 首稿独审固定（原 D29 审计席，12-11 10:14，北京时间）：`codex/p11-mvp-audit@0a21d2fc1705cdecc00805796868475700c5004a`，tree `b93640c955a09bfdaa0a922d170e196b2e93c0ad`，`docs/work-items/p11-mvp-audit-sel-v2-first-20261211-c14d4cd2.md` SHA256 `d60c6b274209b5bcc9af5513f70ccee46c4e4e3ec1883dc7043ee46e3315537b`。阻断为观察清单语义、硬风险漏列与索引错绑、跨日/窗口外事实误用、行情标的与数值混用、证据时间范围与索引不完整。观察清单的固定配置注释与实际 D29 入口冲突，以正式包 `configured=true, entries=[]` 为当日运行事实。W1 自报首证及完成时刻互相矛盾（09:52 未完、09:47 完成），文件 mtime 为 09:43–09:45；无独立读取日志，未提前看对照只记 W1 自述。未跑第二个新日、未重跑选编。第 40、42 条收口照旧，D38/D32 保持停线。
- 12-11 正式 D29 按时产出，25/25 窗口就绪，2,322 条，邮件服务 09:29:12 HTTP 200 接收提交，实际收件待确认。负责人读稿意见与 Owner 可用性判定分列，详见每日记录。

- CN02 wheel `cn02-layout/20261210/v2/p11-wheel-readback-0940-overdue`：**09:40 未找到固定回件，09:51–09:53 补核后登记一次 HOLD。** I/O 已回低位，日报流程已退出，W1 单点未见相关锁或接收器在途；仍缺 #759 与维护接收器的整窗证据，未签租约。只凭新的整窗兼容与资源回件复判，不滚动找窗，包体和 D32 均未启动。

- 12-10 09:35 正式日报及第 38 条简报更正：D29 `5deb9bf6`，09:29:10 封存与发布，09:29:11 邮件服务提交（HTTP 200，`submitted_unverified`），25/25 新闻输入，无缺窗。市场温度显示“资料不足”，指定流程词零命中。负责人核见两项产品缺口：美联储加息 25 个基点正文未列；国内 11 月 CPI、PPI 已在输入但未列，逐版本归因见每日记录。Owner 已点名加息与会后官方点阵；实际收件与可用性判定仍分别待回。

- CN02 wheel 补核 `cn02-layout/20261210/v2/p11-wheel-readback-0705-overdue`：**07:05 漏回件，07:21–07:23 补证后仍为 NO GO；未签租约，未开始包体校验。** 归档、apt 和最近权限巡检均已成功退出，整机 I/O PSI full 5 分钟均值仍约 60%–61%，#759 与接收器同窗余量未过门。持续压力交 CN02 节点运维经存储协调席归口。北京时间 **09:40** 由 PM 汇总资源与日报回执、调度席只读复判；条件缺失记一次 HOLD，之后凭新证据复判，不滚动试窗。

- CN02 P11 wheel 包体验证 `cn02-layout/20261210/v2/p11-wheel-readback`：**12-10 05:50–06:10（北京时间）未放行，已通知 W1 关窗。** 05:45 未取得调度租约；W1 05:44–05:46 核到归档、权限巡检当轮成功退出，#759 当轮正常，但 CN02 I/O full avg10 为 75.68% → 73.48% → 60.33%，avg300 约 70%，与 #759、维护接收器同窗的资源余量没有过门。27 件固定清单 SHA256 `fee3d92707f7dae2be85fc804690215cd0e0cfe068e3737f4f28d83c295f06f6`；本窗未给 GO，零通过的本轮包体校验，不顺延。调度终态已固定；原计划的 07:05 只读预检未收到固定回件，见同日补核。D32 探针不启动。

- CN02 venv 复建预检 `cn02-layout/20261210/v2/p11-venv-rebuild-preflight`：W1 已交包索引和现场保全，D32/R6/R4 原独审均回件。三处旧环境均非原独审必留件。**排程就绪，冷复建未签发**：包体须逐个校验；正式 editable 构建缺历史工具链锁。05:45 北京时间由 PM 核下一窗口及协调席放行。W1 执行、原席分线验收；旧件保留。D32 改读不重做，56.4 MiB 旧克隆删除另案待批。

- CN02 存量处置落地 `cn02-layout/20261210/v2/p11-disposition-apply`：D32 两份现行终审 JSON 的 **PM/D32 当前只读来源已改为数据盘副本**。W1 04:31 以 998 实读并通过旧 `code/` 删除前终核（计划释放 59,113,472 字节，待数据 Owner 另行批准）。三处 venv 的完整版本矩阵已回件；PM 先协调 CPython 3.10 所需 wheel 和 editable 源的隔离复建验证，执行席 W1，原独审分线验收。旧原件保留，本轮无删除、软链接或生产变更，实际释放 0 字节。

- CN02 存量依赖核验 `cn02-layout/20261210/v2/p11-disposition-next`：**第一份升级清单已收口。** W1 04:08 交首证、04:14 补齐旧 `code/` 退役证据；D32 原独审 04:15 签收两份现行 JSON 归档，D32/R6 原独审均已答复 venv 依赖。可提请退役评审一项（59,113,472 分配字节）；可提请改读两条具名 JSON 引用。保留三个 venv、共享克隆、旧证据及回退原件，当前实际释放 0 字节。下一节点为 PM 把上述两项交数据 Owner 按既有规则安排；执行前由 W1 终核并须另行放行。本轮只有只读验证，无删除、切换或生产改动。

- CN02 源目录处置 `cn02-layout/20261210/v2/p11-source-disposition`：**清理与迁切白名单均为空，确认可释放及实际释放均为 0 字节。** W1 12-10 03:12（北京时间）交只读核对；三个 venv 及限定克隆共 1,714,155,520 字节为待核占用，不作腾盘承诺。旧证据路径仍被固定回执引用。下一节点：PM 协调独立审计席确认复现依赖，并由 W1 在另排的读取时段核克隆 Git 对象及引用；证据本体到 MVP 结论时复核留存。逐项清单见 CN02 存储节。

- CN02 存量作业 `cn02-layout/20261210/v2/p11-existing-work`：**四个作业根内选定的闭合证据已复制到数据盘并验收。** W1 分两批核验清单内 298,267 个文件、1,626,240,868 逻辑字节；PM 复核固定回执、清单 SHA 和四个目标的盘 UUID。旧入口及源仍在、无确认候删，实际释放 0 字节。预迁阶段收口；若要切入口或腾盘，下一节点是逐根核对运行、回退和留证引用，再按原权限单独排窗。固定回执见下。

- CN02 窗口 `cn02-layout/20261210/v2/cutover-0146`：**P11 隔离链接切换通过。** 12-10 01:49:01（北京时间）W1 原子切换唯一作业链接至 `/data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`，在窗口内完成文件及读写验收，无需回退。PM 核门并验收；共享挂载由指定节点席执行。旧挂载、旧样本、D29 生产和采集保留，详情及固定 SHA 见“CN02 存储规范 v2”。

- CN02 共用切窗 `cn02-layout/20261209/v2/cutover`：**12-09 22:30–22:55（北京时间）未过门，已取消本窗放行。** 现役 P12 timer 在 22:35、22:45 仍有触发，无法保留连续 15 分钟验收及回退。一次性续接已删除；W1 只完成预检，已下达 STOP，未发 GO。旧链接及已预落位数据保留，下一窗口由协调席复核后另行确认。

- CN02 存储规范 v2：隔离样本预落位与最终入口验收均通过，固定清单为 4,579 个文件、26,758,940 字节。此次只验收隔离作业；CN01 生产迁移仍按治理第 13、19 条另排。

- 第 37 条转向条件已达到：12-09 R5、12-10 D29 连续两交易日均在 09:30 前自动封存完整日报并取得单次邮件服务提交回执，未见人工补跑或补发。**出报稳定性 2/2，新增工作的重心转向成稿质量。** 实际收件、Owner 可用日判定及点名大事另记；五日验收、运行告警和生产批准规则照旧。
- 第 38 条派工 `P11/D38-WHOLE-REPORT`：已派原完整日报执行席 W1（`01a24bad-5758-7581-91c1-e820de73c611`）。已核实新回合 `01a25e5e-6c60-7a90-81aa-abdf885fbb30` 进入运行态，首次证据或具名阻断目标为 12-10 14:00，固定整稿或阻断目标为 16:00（北京时间）。CN02 隔离证据根 `/srv/quanthus/work/p11-mvp-d38-whole-report-20261210/`；原封存与邮件只读。原 D29 独审席（`01a25136-bd1b-7d51-8618-f9ce10b80e8c`）列为复核责任席，等 W1 固定交付后由 PM 送审，当前未送审。PM 负责验收并在现有 09:35 简报展示整稿改善或明确阻断。此为质量验证交付，不排生产日期。
- 第 38 条固定交付和审计状态 P11/D38-WHOLE-REPORT：原版 D38-SEL-v1 于北京时间 14:05 收到原 D29 独立审计席固定结论 **FAIL**，不可作为最终质量验收或正式批准依据。审计记录 codex/p11-mvp-audit@d6b073d910f95bd9848c66dc239f353ebafbc990 / tree 4be536819cffed954144e321d1aaad99eb76d060，docs/work-items/p11-mvp-audit-d38-whole-report-c0eb36b6.md。五项阻断：① PPI 5266811 在 v2.6.14/15 实为 JUDGED ordinal=2、NEUTRAL_OR_UNCLEAR、BRIEF 排名 149/186、139/186；CPI 5266810 才 FILTERED，原归因错。② 现货黄金 5268646 与纽约期金 5268648 混淆；三大指数“均跌超 1%”与纳指 -0.94%矛盾。③ 总判断将稿中自称“不是已发生事件”的惠誉评论计作已发生事实。④ Flash 对照器应为 deepseek-v4.1-flash / p11_flash_screen.py，非 gemini-decision。⑤ D38-SEL-v1“主题不同事实分列”与每卡最多 4 条约束不自洽。原 D38 与生产原件均保留，不采纳、不回写、不发送；D29 继续生产。PM 已把阻断与审计余项退回原 W1 做独立修订，原 D36 整版停线不重开；待新固定 SHA 后送原独审复审，当前没有可宣称通过的样张。`P11/D38-WHOLE-REPORT`：W1 于北京时间 13:24 完成人工选编诊断对照稿；PM 在 CN02 核三份 SHA：`D38-WHOLE-REPORT.md`（13,801 字节）`c0eb36b6781c6df6da53f497a1b3929bd4b204ecd6913bb2f17844340bd5b503`、`D38-ATTRIBUTION-AND-COMPARISON.md` `b86aa2893095862bb3e72ed9ecc42a27136e2c04026d52c9797e67ee06c783d9`、`titles-inventory.txt`（2,165 条）`3bdaa6562400a284bd65fe1562f3d7c304ddb91cfaba74d7fe366c10f4569a6f`。封存及 D29 副本的 SEALED/DRAFT 摘要与派发值相同。稿件为隔离纯文本组稿、零模型/网络/发送；非自动改善证据，不写为生产通过。原 D29 保持生产、邮件未回写。Flash 对照缺同封存产物且需活模型，按约定不调活模型；本项未做该基线对照。审计已交原 D29 独审席（`01a25136-bd1b-7d51-8618-f9ce10b80e8c`），新回合 `01a25e6b-31df-7900-925b-5100cbcaf447` 已运行，PM 待 PASS/FAIL 固定意见后采纳；当前未审结、未修、未提上线。
- D38-R1 独立复审：原审计席 12-10 14:39 固定结论 **FAIL**，记录 codex/p11-mvp-audit@da5030b7cacde409a8f96ecc07acc97e9b2bda8f/tree 303c72b7a9ddd0fbe7d72a08570f0c4932c4f018，docs/work-items/p11-mvp-audit-d38-whole-report-r1-deaeaf63.md。原五阻断关闭四项正文修正但有相应余项；SEL-v2 总判断应用未闭合。新增四项阻断：①伊朗制裁来源 5267169 first_seen 12-09 14:28:26，稿内证据窗从 21:31 起未覆盖；②“环比转降”缺上月值且同句承认缺口；③总判断将 CPI/PPI 合并、将含 2027 预测的段落称“不是预期”；④归因称正文标注 5268667，正文未标。余项为“相互独立”“多条互证”用语、Flash 绝对路径、“后者”指代、业绩与指引的分句。
- R1 返修已固定：原 W1（01a24bad-5758-7581-91c1-e820de73c611）于 12-10 14:45 交付 R2，原稿/R1 文件与 SHA 均保留。
- R1 独立审计已定 **FAIL**；本条记录 R1 关闭与剩余阻断，不再写旧的“等审”状态。
- D38-R1 修订固定（W1，12-10 14:11）：原 D38-SEL-v1 保持 FAIL 原件和 SHA，不覆盖。R1 整稿 /srv/quanthus/work/p11-mvp-d38-whole-report-20261210/D38-WHOLE-REPORT-R1.md SHA256 deaeaf630f88d3d24bda26c3365e6de684c8cf23557203013e1eb2b1b3a69555（15,734 字节）；归因 D38-R1-ATTRIBUTION-AND-COMPARISON.md SHA256 c9aa0942a44d41d34160c64ba5fb6cff2fe64ded04e43e79b3bb70f70c248a26。W1 报告已更正 PPI 5266811 的逐版层级（v2.6.14/15 JUDGED 后 BRIEF 排名沉没）、黄金现货/期金标的与指数数值、惠誉评论不列已发生事实、Flash 工具身份，重写 SEL-v2 的分列与四条上限顺序；其余审计余项写入归因。人工选编、零模型/网络/发送，生产不动。PM 待原独审席复审，未采纳、未作为通过件、未报 Owner。
- D38-R2 固定交付（W1，12-10 14:45）：正文 `/srv/quanthus/work/p11-mvp-d38-whole-report-20261210/D38-WHOLE-REPORT-R2.md` SHA256 `1eb5c5762801e982856f849b73ed974415c9b0ff29f116affbce7b8896faa6e1`；修订对照 `D38-R2-REVISION-COMPARISON.md` SHA256 `49afa610b8dba6768f8ba432c8cc20b642c722eb36c51c626f9f8d9d33a47b60`。W1 按 R1 阻断修正制裁证据时点、PPI 趋势表述、总判断中的 CPI/PPI 与结果/预测分类、5268667 正文引用，并收口惠誉互证措辞、Flash 路径、指代、匿名占位符等余项。仍为 12-10 封存上的人工诊断稿，未做新交易日验证；未调用模型/网络/发送，生产及代码不动。
- D38-R2 由原 D29 独审席（`01a25136-bd1b-7d51-8618-f9ce10b80e8c`）复审 **PASS（无阻断）**；审计已推送 `codex/p11-mvp-audit@145631c2e7e69fa1cc3805cbe2f950996508c773`，tree `abe291021731d7be79144ea716c9eb7aa741bc60`，`docs/work-items/p11-mvp-audit-d38-whole-report-r2-1eb5c576.md` SHA256 `4b9d3717802a98b7e37d8593c1a8c99dca7e8cd0232d09bddebd221641eb8172`。R1 四项阻断关闭，审计重核正文、对照、正式封存 `d2eafe24…` 与 D29 正文 `6eaad251…`。七项非阻断余项见固定报告，其中“终端利率预期上移”有比较歧义，简报只转述官方 2027 年末中值及其对应的 50bp，不写较会前更鹰。R0/R1 两份 FAIL 与所有固定文件照存。本次采纳范围限人工诊断，市场温度仍缺行情，新日尚未复核；D29 继续生产，已发原件不回写、不补发。
- R1 独立复审已交原 D29 审计席（01a25136-bd1b-7d51-8618-f9ce10b80e8c），对象仅新稿和归因两份 SHA；原 D38 FAIL 结论保持。新回合完成并固定结论前，D38 诊断稿的 Owner 采纳暂停。
- 第 38 条审计与返修交接（12-10 14:05，北京时间）：复审所需补核还包括 CPI/PPI 拆条和环比依据、“首次/五分之一”等封存外背景、5268633 结果性质、博通 AI 收入 260 亿美元在输入已有、正文须明示新日复核未做，以及 D38-SEL-v1 未经过新日验证。上述返修仅针对隔离诊断稿与归因附件；仅限封存证据，缺证据则删除或明示缺口，不补采、不加案例词，不启动活模型。原执行席 W1 收到定向回件后做修订，旧稿和旧 SHA 保持不动；PM 验收新 SHA 后再交原审计席独立复审。
- 第 38 条首证（W1 13:44，北京时间）：输入身份逐字符核对通过；加息 25bp 条目已在输入且三个版本均为 JUDGED，漏在 BRIEF 单条 item 竞争（FOMC 结果被评论和预测挤出前 5）；CPI/PPI 条目已在输入但三个版本在 entry 初筛被 NO_EVENT_SHORT_CIRCUIT／ordinal=1 拦截，未到判定。封存件没有同输入 Flash/DAG 对照产物，按派发边界不阻塞整稿；W1 继续组稿，尚未形成固定整稿。
- 第 38 条下一份质量交付：以 12-10 正式封存 `d2eafe24…` 为共同输入，以 D29 正式整稿 `6eaad251…` 为对照，先用第 3 条已有的简单基线，在无发送整稿中核对事实选择、呈现与初筛损失。交付完整 5+1，逐项说明独立事实是否改变判断、影响谁、下一观察点是什么，以及仍漏了什么；区分已发生结果、会前预期、未来预测与评论。若用 12-10 调整，另用未参与调整的交易日无发送复核。PM 以对照整稿为验收对象，在现有 09:35 简报展示改善或明确阻断。交付与生产日期分开；不扩采、不加案例词、不沿第 36 条停线版本继续修，D29 维持生产，独审和 Owner 上线批准照旧。
- CN02 目录规范核查（`cn02-layout/20261209/p11-mvp/dispatch/v1`）：Owner 12-09 在目录盘点会话点名本 PM 负责；12-09 约 20:14（北京时间）由 W1 独立席执行。**D29 无发送内容对照通过；物理落盘不合规，生产目录未迁，无可清理项。** 详见下方目录回执。按第 13、19 条保留 CN02 遗留生产根，待 MVP 结论后随 CN01 计划另报 Owner；D29 和 12-10 09:35 验收优先。
- 第 36 条定向修复首审 **FAIL**：交付头 `codex/p11-d36-text-gaps@9fab5a8c61f6b11bff3d52913f4e2f6120971aa2`，实现 `50fd7b0887f6530a565cc4559502d039e883b3e6` 的实际 tree 为 `8a0fa268929ea4caf9aadc0447c5d541f5a7e043`；交付误写了父提交的 tree `d008199f…`。通用去助词规则误合并不同公司或交易对象，压掉独立事实。审计在 12-09 同封存上确认车规芯片项目暂停只计一次、独立国防法案保留、利空 3→2 且仍偏冷，工信部事项显示证据支持的“新能源车”；已知日的改善不替代新日验证。独审 `codex/p11-mvp-audit@cc750583f37f9b41c29970e356a1422f2c70068a`（`docs/work-items/p11-mvp-audit-d36-text-gaps-50fd7b08.md`），CN02 `/srv/quanthus/work/p11-mvp-audit-d36-text-gaps-20261209/AUDIT-HASHES.json` SHA256 `0c8cfa45c0c57ec919ee514d29a97a3ed11ac8ee2b0dd38991029b6ce43c2533`。当时返原执行席仅修两个阻断；隔离证据留 `/srv/quanthus/work/p11-mvp-d36-text-gaps-repair-20261209/`。续见返修复审结论。

- 第 36 条首日更正：12-09 正式 R5 日报按时封存并提交，计新窗口第 1 天；“部分可用”是负责人的阅读意见，Owner 业务判定待回复。收件和简报另记，见每日判定记录。现有缺陷为同一次车规芯片项目暂停在行业卡第 1、3 条重复、总判断重复计为利空，多处影响对象只写“其他行业”，以及正文含内部流程词。D29 仅修措辞，已获 Owner 单独批准；其余两项另行固定和独审。人名误报已撤回；第 35 条原文和正式日报留存。
- 第 36 条派工：原独立验证席核对 D29 与 12-09 正式 R5 同封存整稿；另由 Worker 用独立工作树在 D29 上定向修复事项重复与影响对象，不扩大来源。D29 同封存整稿复核已完成；定向修复固定回件与独审安排见上。
- D29 同封存整稿复核：独立验证席用 12-09 正式 SEALED（c5a7d2a0…）无发送重生 R5 与 D29；R5 正文及邮件包复现正式摘要 2138f596…、cdb6114b…。D29 正文位于 CN02 /srv/quanthus/work/p11-mvp-d29-r5-12-09-verification-20261209/d29/2026-12-09/EMAIL-DRAFT.md，SHA256 a08c7324dc0a0d92ace3289be9ebbf955e04be9cbfdc160c0e4c58680a5ad7b6。D29 清理流程词和英文状态码；总判断仍偏冷（1 利好、3 利空、4 分歧），车规芯片同一事项仍重复计两条利空，六处影响对象仍为“其他行业”。未生成传输回执，生产 SEALED/SESSION/PUBLICATION 前后摘要相同。已于 12-09 约 18:34（北京时间）在本 PM 会话单独向 Owner 提交 D29 生产批准请示，12-10 08:30 为截止；未获批保持 R5。
- D29 生产授权：Owner 在本 PM 会话答复“批准 D29 原地切换”。北京时间 12-10 08:30 前，CN02 仅切换 R5 到 D29 的代码、CODE-REVISION 及 PRE-RUN 版本/tree 绑定；cron、rolling 输入、control 和生产产物保留。失败恢复 R5，不补发。切换执行及独立验收见下。
- D29 生产切换：12-09 18:45:10（北京时间）在 CN02 原地切换。执行回执核对生产 HEAD、tree、CODE-REVISION 和 PRE-RUN 绑定为 5deb9bf655e793c762e8fdde4bf86da743a76487 / 6e19a8d1942f23ecf1f233b2648fc23dfd05eabf，激活门及正式入口只读检查均通过。切换锁内 cron 和 22 项受保护路径状态前后一致，未触发封存或真实发信。R5 回退代码和两份原绑定留在同一作业目录，已读回回退 HEAD/tree。执行回执：CN02 /srv/quanthus/work/p11-mvp-d29-cutover-20261209/D29-CUTOVER-RECEIPT.json，SHA256 f17704254f69e14dd46bb279667e2ed15ea47c444630d2db5d75ff594a3481e3。
- D29 切换后独立只读验收 PASS：回执摘要、生产 HEAD/tree、CODE-REVISION、PRE-RUN 与 cron 摘要均对上；12-09 正式封存、会话、发布、邮件正文、邮件包和传输回执六份文件与基线摘要一致；12-10 control、INPUTS、TITLES、SENTINELS、SESSION 逐字节保留，仍在原滚动窗口，无提前封存或发信。CN02 基线 /srv/quanthus/work/p11-mvp-d29-cutover-baseline-20261209/BASELINE.json（SHA256 4c147b623cccd3a6d972f56992be2407bdec68fc1ff45dfec81e7a3f1e9f3b8b）；复核 /srv/quanthus/work/p11-mvp-d29-post-cutover-audit-20261209/POST-CUTOVER-AUDIT.json（SHA256 7aba33bf1d125402fdd41ccd661c16a90d7581af2b1cd08cceedfb675d270f20）。

- 当前适用第 31–37 条新窗口：验收交易日为 12-09、12-10、12-11、12-14、12-15，12-15 收盘后给结论、最迟 12-18；12-08 仅作历史样本，不计数。R5 `b12df522` 独立审计 `5cc15a09` PASS，Owner 已批准，于 12-09 00:36:06 在 CN02 原地切换，作为 12-09 正式日报版本。D29 `5deb9bf6` 独立审计 `54c8ed96` PASS，Owner 已批准并于 12-09 18:45:10 完成原地切换。Owner 已定：TDX 是唯一行情来源，TDX 无包或读取失败时市场温度显示“资料不足”，不回退 Daily；CN02 Astock 提供 TDX 能力，P11 只消费。D32 Astock 消费路线首审 FAIL；限定修复 `0d0f6dba` 独立复审第二次 FAIL，审计确认记录字节绑定仍有重新读取竞态，五指数清单只验数量未锁定身份。依据治理第 7 条，路线停线，不开第三轮；分支、真实包与节点证据保留。D32 不进入生产，D29 市场卡继续“资料不足”。Daily 由 Owner 保障变更期每日 READY。
- 12-09 06:05 北京时间封存前只读核对：CN02 /srv/quanthus/p11-daily 的 CODE-REVISION、PRE-RUN.json 的 code_revision/code_tree、control/2026-12-09.json 的 runtime_revision 均绑定 R5 b12df522f4fc0ed8328feb03f1a458094cc12ad7 / tree 7502edef205dd9548b35e0a77b951752dbd82669。SESSION.json SHA256 8fb03701b4f24a84257a1cd3d74042b43f811f48f6cfc25de44d91610b138357，mtime 为 12-08 09:05:02，保留切换前的 R4 runtime_revision=ddd935f9c8ae3367b0f292b9f73d2c29ef6679c4；判定为创建时的历史版本元数据，不改写文件，并在 12-09 正式验收披露此差异。PRE-RUN.json SHA256 45984f7990d3738acc52515f6043e4ce183295b9023908e426835f21eb7e1f10，control/2026-12-09.json SHA256 aee04e9f273e70389a2744ba6f5fe015d8cb8345aa3a1ddbbd23d89d8044b600。当时 control 有 22 项（21 个小时窗口至 05:00 加 day），SEALED.json 尚未生成；cron SHA256 dee2023d19d2823e8033b85d9df32f066985df82dc2e748bd774167ef879bc2c。核对未改生产、滚动或封存。
- D32 修复版最终独立复审已收口：固定实现 0d0f6dba9eb481fd5982af8abd0cc77a93c4d5c3 / tree 22729ef625fbba2b42504c994c963dc45debff3d，交付头 a44ccbbdf16a37a25f242568a74246d0ebd5b011；审计 FAIL（第二次失败），依据治理第 7 条该路线停线，不开第三轮。审计提交 codex/p11-mvp-audit@fb566e6886b972ccf018eba4220f16be7832b05a / tree 583906d979d6e10b499c2e69e5631dd96e92aa60，记录 docs/work-items/p11-mvp-audit-market-temperature-tdx-d32-repair-0d0f6dba.md。CN02 审计回执 /srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/audit.HvTwRixz/AUDIT-RESULTS.json SHA256 9381ec997ff05aff49c7f5943c23ff8095f67537bdec1f001f8830aa95c8a400，AUDIT-HASHES.json SHA256 4c1ace5b0a9c44099b2af51cc1bdf3176127f4e1cdfe9e454fb0ae5a490a416e。阻断：① records 文件先解析、后重读计算摘要，二次读取间替换内容会被接受；复现 race-bytes-binding.json SHA256 a40e6fa3272a31023504143539ba72b23cc7e7b7fe6940bfb82af9c478c4ff73。② 五只宽基身份未锁定，任意五个不同证券被消费端接受、重复指数合同在生产端接受；复现 five-fixed-identity-wrong-set.json SHA256 1a25e141f6f8b6ef7d646cace3f591581d99c5ba4418b59423ca91a85e10dd78，five-fixed-identity-contract-gap.json SHA256 fcd814275eaff2857da708f5afc3d0d0be587626946f84e9929b248cff8f5aa7，重复合同 contract-five-duplicate-identities.json SHA256 d03d8af0de7dd0c58923d81c5f5ecd69f66315e1b4e32c95ef77566f89aa7afa。通过项包括 R5 无行情输出逐字节一致、真实 TDX 包复算及正式入口行情降级时新闻保全；facts 23/23、operator 19/19、sentiment 309/309、compileall 均通过。生产合同未部署，市场卡继续“资料不足”；未改候选、生产、cron、Astock、P10、CURRENT、SEALED 或 SESSION。
- 市场温度本窗口仍显示“资料不足”；自写 P11 TDX parser 路线按两轮审计失败规则停止，已改为使用 Astock `astock.tdx` 能力的隔离消费验证。模型解释按第 28 条退场，本窗口使用已过审模板句。09:15 供应核对、09:35 验收简报恢复并挂在本 PM 会话；每日判定按交易日更新；12-09 简报为当日后补提交，后续交易日于 09:35 提交。
- 第 32–34 条行情现状：CN01 的 Astock Daily READY 与 TDX 包均已存在；Owner 选择 TDX 整包单源、TDX 不可用时不回退 Daily，并指定由本地 Astock 容器提供 TDX 能力、P11 仅消费。CN02 Astock 0.9.12 对应 revision `d1d152797a567cfeab05215b6887fc482bbf6080`、wheel SHA256 `f72df0a0229f58414d3139fe4db3ffbcf8d3f372771ea79ad02ff6c0f4db64b2`，镜像 digest `9e2085c66aee5be532626f0094b9e7f11fdf47fe33cdd9ecb27f6be95206c1c7`；0.9.11 回退配置保存在 `/srv/quanthus/config/node/cn02/astock/astock.env.rollback-0.9.11`。Astock `presence` CLI smoke 及后续 D32 一次授权下载均落在 `/srv/quanthus/work/` 规范目录。D32 固定候选 `codex/p11-market-temperature-tdx-d32@8dfebc87edca7935f531a1835051b556360abef5`，tree `8ac5dc9291015fc3c3af9406f833b34aa712fdb9`，以 R5 `b12df522` 为基底；自写 TDX 二进制解析器已删，P11 通过正式 Astock launcher 消费 `astock.tdx` 解析记录，保留本地 5+1 汇总、PIT/封存摘要绑定与严格校验。真实 2026-12-08 包于 12-09 02:59 北京时间收到，早于 09:29 封存；raw SHA256 `b2e9f0785b27b344f469277ff1aa304979af90942163fea16e9503f6540adf6f`，53,340 行、53,023 有价，生成市场事实涨 4,882/跌 306/平 35、沪深股票 5,225 行/5,223 有价、成交额约 1.557 万亿元、五只宽基齐全；事实 SHA256 `fbb8ee0b561f59ee7888c3a3dcfd6cd70206bae757d6181dc13f9db573ba9f0f`。正式 operator build 正例 READY；错日、迟到、bool 类型损坏、缺成员四类反例均只降级市场卡、新闻面与无行情基线逐字段一致。CN02 聚焦 21/21、operator/resend 22/22、sentiment 305/305（R5 同环境 278/278）、compileall 通过、maintenance selected/executed 为空；全仓 pytest 候选与 R5 基线均 147 个收集错误且清单相同，`make check` 两侧同因隔离副本缺 `origin/main` 而失败。D32 修复版第二次独立审计 FAIL，按治理规则停线；定时安排、合同配置生产落位和固定版本接入均未批准，市场温度生产卡保持“资料不足”。12-04/07/08 Daily 定时失败已转记 #808；Owner 保证变更期每日 READY 产出。
- R5 切换回执：CN02 `/srv/quanthus/work/p11-mvp-r5-cutover-20261209/R5-CUTOVER-RECEIPT.json`，SHA256 `b09532db2f2d2827b0902e5186d8886b2607c0a56deb17580d22e25414a86e16`。固定 HEAD/tree 为 `b12df522`/`7502edef`；`CODE-REVISION` 与 `PRE-RUN.json` 提交/tree 绑定一致，`activate_gate` 与无发送入口 `check` 均通过。仅换代码及两项绑定，cron 摘要仍为 `dee2023d19d2823e8033b85d9df32f066985df82dc2e748bd774167ef879bc2c`；切换瞬间的 12-09 control、SESSION、INPUTS 摘要为 `0b14746a…`、`8fb03701…`、`4f4a0006…`，滚动 control/INPUTS 随原五分钟任务继续更新。R4 代码与两项原绑定留在同一作业目录供原地回退；本次未封存、未发信。
- 12-09 00:02 北京时间只读核对（历史）：CN02 `CODE-REVISION` 为 R4 `ddd935f9`，三个 cron 条目的摘要为 `dee2023d...`。R5 `b12df522` 的 12-08 同封存样张与通知器传输前正文 SHA256 均为 `17d67fd5…89e802f`；这份只作上线审查材料，不计新窗口日报。PM heartbeat `p11-09-15` 与 `p11-09-35` 已恢复为工作日 09:15、09:35 ACTIVE，目标均为现 PM。12-09 00:36 R5 切换已完成，详见当前检查点。

- 第 36 条限定返修历史交付：远端交付 `codex/p11-d36-text-gaps@b4a66fac7978316cd4d84bcf91b1cb57daffc599` / tree `fd76be4847f13d3aa39712756230f3021b267083`，实现 `c040dc2730a745bd9c7dc7a1b92654f6df75a49a` / tree `1eff7186c42ff21f966ae69e58240d78e3ce72ed`，基底 D29。撤回按字符删助词；12-09 同封存正文与 D29 逐字节一致，车规芯片重述和重复计数仍未解决。当时只复核影响对象证据修复是否可单独采纳；整版结论见下。

- 第 36 条返修复审总体 **FAIL**：审计 `codex/p11-mvp-audit@4f088fa17b4b1dbf1d20082b73a00a5582115af0`；CN02 `/srv/quanthus/work/p11-mvp-audit-d36-text-gaps-repair-20261209/AUDIT-HASHES.json` SHA256 `6500840845f1bbac5ada1d36edd0870d27f3331e2def960aca13a06812c56e75`。固定对象绑定已修；受控正式构建的影响对象证据验证单项通过（有封存 target 显示新能源车，无证据显示无明确对象）。已知 12-09 整稿与 D29 逐字节一致，车规芯片两条重述、重复计数仍在。未做新日验证。第 38 条确认整版两次独审 FAIL，保持停线，不再返修或送审，不提整版上线；已通过的单项证据保留，生产维持 D29。

## CN02 目录核查回执（12-09）

- 固定证据在 CN02 `/srv/quanthus/work/p11-mvp-cn02-layout-20261209/`：`ISOLATION-RECEIPT.json` SHA256 `0a5cdb02e91d4af6da88f322e38ccfffd46d48505a3a1afc5d9a5f280974d081`，`PATH-MATRIX.md` SHA256 `b05f3b90c5acabdb54f34302df798a864e01cc845781cd76ec66fafed3aa97dd`。PM 已读回两份摘要和同封存产物。D29 `5deb9bf655e793c762e8fdde4bf86da743a76487` / tree `6e19a8d1942f23ecf1f233b2648fc23dfd05eabf`，12-09 SEALED `c5a7d2a0137125c520cadc5def0f1f339175ba890833f97b3f0c8d163b37e592`，仅运行传输前 build；草稿 `a08c7324dc0a0d92ace3289be9ebbf955e04be9cbfdc160c0e4c58680a5ad7b6`、邮件包 `bb45499fd5412bafaeab15950baba9098d0bc8bad9badc0bc4f3b1e8ca55985f` 与原 D29 无发送样张一致，隔离无传输回执。当天正式发送的是 R5；核对时生产检出仍为 D29、cron SHA256 仍为 `dee2023d19d2823e8033b85d9df32f066985df82dc2e748bd774167ef879bc2c`。
- 路径、容量及处置：#759 与 D29 共用 `/srv/quanthus/p11-daily`（约 543M，系统盘 `/dev/vda3`）；三条 cron 启动滚动和封存/发信。代码（57M）拟归 `code/releases/<sha>` 与 `code/current/p11-sentiment`；节点配置、状态/锁、日志分别归 `config/node/<node>`、`run/p11-daily/{state,locks}`、`logs/p11-daily`；封存（429M）和邮件正文按现行规范落 `data/news/{evidence,reports}/<product>`，回执与回退存证归 `receipts/p11-daily`，均待 CN01 实际路径及设备复核。P10 采集根与 owner return（约 525M、1.2G）仅记录依赖和责任；Pulse、回退副本、P11 历史作业保留。矩阵中的分组容量是估值，未列精确值的不得据此释放空间。
- 处置更正补记已复核：CN02 `DISPOSITION-CORRECTION.md` SHA256 `f939ca296f93f54ac5bef1f092d4a8b3a027b4e84efe76568308f73f3f3f1f73`；固定矩阵 `PATH-MATRIX.md` SHA256 `b05f3b90c5acabdb54f34302df798a864e01cc845781cd76ec66fafed3aa97dd`，隔离回执 `ISOLATION-RECEIPT.json` SHA256 `0a5cdb02e91d4af6da88f322e38ccfffd46d48505a3a1afc5d9a5f280974d081`。补记纠正：`sealed/.lock` 是 `daily_eval.py` 每次 launch 对 `out/.lock` 获取的排他非阻塞锁；加上 `.launcher.lock` 及运行中的 unit 都需排空。cron 每五分钟触发，09:30 非天然停点。未来迁移须先按批准冻结触发、快照迁移时 cron/代码/状态/回执，再排空所有写者；回退恢复迁移前 D29 路径和状态，R5 版本回退另批，12-07 R2 cron 备份仅为历史证据。跨节点先并行只读或无发送，核对窗口/PIT、固定封存与 SHA 且保持唯一发送者，已有提交回执的日报不补发。
- 盘点通过范围是同 SEALED、同配置的内容重建逐字节一致，不是物理迁移验收。171M 隔离树及 47M 封存副本在 `/dev/vda3`，没有合规 vdb1 work 映射，因此本轮不再写大件；矩阵中“小/—”及按组大小为估算或未核，目录保留、零可清理。目标生产为 CN01，实际设备与挂载待现场核查。矩阵中的 CN02 迁移步骤仅作备案，不是可直接执行的生产 runbook；届时另提 CN01 方案、另排窗口并取得 Owner 批准。

## CN02 存储规范 v2（12-09）

### 12-11 P11 存量迁移续作清单

**四个作业根的清单内证据已落数据盘并验收，原处置回件时旧入口仍在系统盘，实际释放 0 字节。** 本节保留第 41 条前的处置记录。12-11 获授权的非生产子树迁切见当前检查点；下表其他责任节点、候选窗口和审批事项仍冻结。

| 分类 | 事项与处置 | 解阻证据、责任及最早交付 |
|---|---|---|
| 已迁并验收 | 四根的选定证据共 298,267 文件、1,626,240,868 逻辑字节，已在 `/data/quanthus/work/` 对应作业目录按 SHA 和大小验收；独立 layout-v2 样本链接已切，4,579 项验收通过。D32 两份现行审计 JSON 已由 PM/D32 原席改读数据盘副本。 | W1 验读、PM 签收已完成。依据下方 BATCH1/BATCH2、CUTOVER 回执和 D32 两条读源记录；无需重验。 |
| 必须留系统盘 | D29/#759 现役代码及执行环境、节点配置与凭据、锁和小型运行状态、当期日志和回执按 CN02 规范留原路径；现役 D29 回退件保留。数据盘为 `noexec`，继续执行的 venv 和冷复建临时运行环境均用系统盘。 | P11 运行责任席维护现役路径。现役迁切另按 P11 治理报批；本轮没有现役迁切交付。已退役的环境另按下列退役门裁定。 |
| 待迁／待切 | 四个旧作业根仍是实目录，含历史绝对引用、未复制的执行件与回退材料。只考虑按子路径归档或改读，已验证的局部副本不接管整根。D32 历史摘要与索引下级证据仍读原路径；D32 共享 Git 对象两处及 R3/D29 余下克隆原位保留。 | PM 与引用所有者、原独审核准逐路径对应的 manifest、消费账号实读、回退办法和旧路径保留期；D32 原席释明历史摘要，W1 排除本地 ref、共享对象和未推送内容后再报候选。证据本体最早在 12-15 收盘后的 MVP 结论节点复核留存，实际切换另排。 |
| 待独立审批 | 旧 W1 克隆 `/srv/quanthus/work/p11-mvp-w1-r3-20261207/code` 已完成可复建及无引用终核；拟释放 59,113,472 分配字节。 | 数据 Owner 向 William 取得明确的单路径删除批准；W1 在获准窗口终核 GitHub 固定 HEAD/tree、工作树、现场占用和共享引用，保留重检出回退。最早为 12-11 日报窗后的首个获准窗口；独立于 wheel/D32，不等它们解阻。 |
| 待退役裁定 | 三处旧 venv 共 1,585,041,408 分配字节。R6 的 `final-code/.venv`、R4 的 `r4-snapshot/.venv`、D32 的 `repo/.venv` 均已有原独审签认：原独审使用系统 Python，三套旧环境不属独审必要原件。R6 现场差异已保全，R4 四处未提交改动仍留原处；D32 旧 editable 指向 R3 现场。 | 数据 Owner 先决定仅保留正式审计复现，还是还要保留历史工具环境的精确复现。前者可由 PM 整理逐路径退役审批件，W1 先核其他现场依赖；后者须先验证固定包体、editable 和相应源码现场，再由 R6/R4/D32 原席分线验收。最早在保留口径确认后 30 分钟内由 PM 交门槛明确的审批清单；退役时间另批。 |
| 阻断 | **wheel 包体验证 HOLD**：27/27 仅完成索引与公布摘要核对，包体为 0/27。现有调度回执 `6831d20b…` 缺拟窗全程的 #759／维护接收器相容性和一次性人工租约。 | CN02 节点运维经存储协调席交拟窗资源、锁与活动租约证据；#759 及接收器责任席交整窗避让或共存证据；调度席据此签一次性租约。证据齐备后的首个获批窗，W1 逐包实算 SHA，下载与校验上限 10 分钟。当前无已签窗口。 |
| 阻断 | **D32 功能探针 HOLD；正式 editable 复建另缺固定构建后端**。现有运行矩阵不能直接代替 `setuptools>=61` 与 `wheel` 的构建锁。 | 先有 27 件包体实算回执，再由调度席单独排系统盘隔离窗，W1 用干净 D32 固定源码验证 `PYTHONPATH` 导入，D32 原席验收。正式 editable 如需复建，再由 W1 固定构建依赖版本及 SHA，并交原席复核。最早为包体通过后的首个独立获批窗；D32 产品仍按原 FAIL 停线。 |

第 41 条生效后原续作承诺停止；12-11 William 的覆盖仅限当前检查点所列的非生产历史数据子树，保留旧文件和回退，不恢复其余排窗或审批。正式出报风险例外仍按第 41 条。

**第 46 条收口注记（2026-12-11 16:06:57 后）：** run1–run5 五棵系统盘原树与 run1 同盘备份已按白名单清理，六个路径不存在（POST-CLEANUP `3456521b…`）。上文及 checkpoint 中“实际释放 0”“原位反向交换恢复入口”保留作当时事实的历史记录；现行回退/恢复只能基于现存 `/data` 目标与可查回执重新组织，不再具备原位反向交换条件。清理审批依据为 William 在主协调会话的明确清理指令（详见当前检查点条目）。

### CN02 P11 wheel 包体验证：05:50 窗口未放行（12-10）

`cn02-layout/20261210/v2/p11-wheel-readback`，承接 `2d112411`。调度候选 `SCOPE_RESERVED_NOT_GO` 固定件 `/Users/william/.codex/worktrees/scheduler-core-20261203/Quanthus/docs/operations/p11-wheel-readback-disposition-20261210.json`，SHA256 `ca17a093de4c0c763478f63c3bf9e0a82b65eda54252b03ef208af7f4b7177e4`。W1 是唯一执行席，05:45 截点没有已签一次性租约。PM 判定本窗 NO GO 并发关窗通知。

- CN02 实钟：05:27:46 归档成功退出（下次 06:25:39），巡检 05:44:03–05:44:08 成功退出（下次约 06:14）；#759 当轮 8.976 秒正常，维护接收器无在途，推荐操作四件归档无复制拖尾。05:44:29–05:46 三次 I/O full avg10 为 75.68%、73.48%、60.33%，avg300 约 70%，vdb1 利用率约 49%；CPU、内存压力为 0，/data 可用约 105.6 GB。后台索引是观察到的读压线索，未停任何任务。共享 I/O 余量尚未核足。
- 清单：27 件、152,071,763 字节，pip 26.3 首件。CN02 `/tmp/p11-wheel-manifest.json` 11,594 字节、SHA256 `fee3d92707f7dae2be85fc804690215cd0e0cfe068e3737f4f28d83c295f06f6`；逐件名称、登记源 URL、尺寸与公布 SHA 均在清单。暂存路径易失，按预检中已固定的两份索引证据可重建同一清单。
- 执行实绩：W1 已确认 0 字节下载、0/27 包体实算校验，未创建 `/data/quanthus/work/p11-mvp-r3-structure-20261207/venv-rebuild-preflight-20261210/wheel-readback-20261210/`。无安装、探针、旧 venv 或旧 code 变更；D29、新闻供给与定时未动。无新作业回执或逐件实算摘要，W1 关窗回件即本窗零执行证据。

- 调度终态 `NO GO` 已核，固定回执 `/Users/william/.codex/worktrees/scheduler-core-20261203/Quanthus/docs/operations/p11-wheel-readback-0545-decision-20261210.json`，SHA256 `46ab61cabafa87f6307f77dce61d7a887b2e71e5a3da3e8b670a38e6ca151587`。调度 05:47:58 独立复测 I/O full avg10 为 66.03%、avg300 为 71.13%，复核无签署租约、#759 和维护接收器同窗条件未闭合。
- 下一只读预检节点为北京时间 **07:05**，由 PM 督办 W1 复核 06:25:39 归档、06:42:27 apt 升级和约 06:44 巡检当轮终态、锁释放及下一触发，再量 I/O，交调度席确定下一候选。07:05 不下载、不自动开工；后续保护日报 09:15–09:35。原建议 06:50–07:10 的 D32 探针不启动，待包体实证和独立排窗。

### CN02 wheel：07:05 漏回件后的补核（12-10）

`cn02-layout/20261210/v2/p11-wheel-readback-0705-overdue`，承接 `a718f18f`。07:05 未找到固定回件；W1 找到的是约 05:47 的原关窗回件，证明原窗零执行，保留其原身份。07:21–07:23 为迟到补证。**PM 维持 NO GO，未发开工指令；调度未签租约。**

- 已核现场：协调席于 07:21:42 核到 06:25:39 归档、06:42:37 apt、07:14:07 最近一轮权限巡检均成功退出，数据盘 UUID 和 UID 998 访问正常；06:44 那轮巡检终态未单独回读。协调席 PSI full avg10/avg300 为 60.63%/60.06%；W1 在 07:23 唯一一次短读为 57.28%/60.92%（avg60 61.82%），CPU 与内存 PSI 为 0。这与 05:47 调度高压采样一致，中间未作连续测量。
- 压力与冲突分别记：W1 采样点 #759 rolling 当轮 7.5 秒正常退出，未见 P11 作业锁或维护接收器在途。观察到旧迁移树上已有索引器读锁和 mysqld 写锁，来源仍未归因。节点运维若需归因，应把同一时段的设备延迟、队列和 I/O 增量对应到实际任务的起止、锁持有者和共享写位。整机 PSI 与盘利用率、剩余空间分别看；单点任务空闲不足以确认整个执行窗无冲突。
- 开工门：按节点现有资源预算核对拟窗的实际 I/O、CPU、内存和网络余量，排除归档/apt/巡检/P12/forward-news/其他租约与真正重叠的持锁和写入；#759 跨轮须有共存证据，否则须把下载、逐件 SHA 和清场全限制在独立空档；维护接收器须证明全窗净轮询或已有互斥与资源隔离。调度席签独立一次性人工租约，绑定 W1、UID/GID 998、固定 27 件清单、数据盘独占写根和硬截止，维持单流 4 MiB/s、200 MiB、下载校验最多 10 分钟。PM 临门复核后才给 GO。
- 下一个判定节点：北京时间 **09:40，只读**。持续高压由 CN02 节点运维取证，存储协调席归口；PM 汇总节点资源回执和日报状态，调度席复判，W1 只在缺关键现场字段时做一次短读。保护 09:15–09:35 日报和 09:29 封存，生产仍在途则继续让路。缺节点回件、仍高压或同窗证据仍缺时只记一次 HOLD，随后只凭新证据复判；不重试、不补签、不设自动触发。
- 调度固定裁定：`/Users/william/.codex/worktrees/scheduler-core-20261203/Quanthus/docs/operations/p11-wheel-readback-0705-overdue-decision-20261210.json`，SHA256 `776d5d7b256b7ff88bb929241a832fbe1c5a0f00529737286cc86a29c4a7f07c`；W1 现场回件留原执行会话。本轮 0 字节下载、0/27 包体实算，未建作业写位；不安装、不运行 D32 探针，无生产、接收器、定时或旧环境变更。

### CN02 wheel：09:40 漏回件后的复判（12-10）

轮次 `cn02-layout/20261210/v2/p11-wheel-readback-0940-overdue`，承接 `2915ee2a`。PM、W1 与调度席未找到 09:40 的固定回件；以下保留补证的真实时刻。**调度裁定 HOLD，未签发一次性人工资源租约，PM 未发 GO。**

- 09:51:46（北京时间）协调席严格 SSH 核对：`/data` UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`，UID 998 两条隔离入口可读；I/O PSI full avg10/60/300 均 0.00%，此前的 grep PID 3690143 已不在进程表。W1 为补锁和在途字段于 09:53:13 单次低负载只读取样：I/O full 0.00% / 0.03% / 0.01%，CPU 与内存 PSI 为 0；当前两点均已回低位，历史高压结束时刻与原因未定位。
- D29 09:29:10 封存、09:29:11 单次 HTTP 200 提交，`submitted_unverified`，实际收件待确认。W1 核到正式邮件三件在位、封存和传输已退出，#759 最近滚动 421 ms 正常退出；采样时未见 P11 锁残留或维护接收器在途，09:28 归档和 09:44 巡检均已成功退出。旧迁移树和 Docker 仍有既有锁，未见引用本作业目标。该读数覆盖日报结束后的单点；拟窗全程的 #759 与接收器相容性仍缺证据。
- 恢复条件与责任：CN02 节点运维经存储协调席给出拟窗内可用的盘、网络与主机资源预算，以及实际锁、共享写位、在途任务和活动租约回件；P11 #759 运行责任席提交避让方案或同窗证据，维护接收器责任席提交全窗净轮询或互斥与资源隔离证据。PM 收齐带观察时钟、路径及 SHA 的固定件后交现任调度席复判。仅在门齐并取得新的一次性人工租约后，PM 方可在现场复核后给 W1 开工；租约仍绑定原 27 件清单、独占写根、单流 4 MiB/s、总盘量 200 MiB、下载校验 10 分钟上限和清场硬截止。继续保护 09:15–09:35 日报段；本轮只登记一次 HOLD，停止轮询和试窗。
- 调度 09:53:50 固定裁定：`/Users/william/.codex/worktrees/scheduler-core-20261203/Quanthus/docs/operations/p11-wheel-readback-0940-overdue-decision-20261210.json`，SHA256 `6831d20be81f5e1d9c10f67beeb3d7c20919099fdc0ead48cd38d46b7848ba15`。W1 补证已交调度，原回执身份不变，W1 观察另记于本节。原 05:50–06:10 窗保持关闭；本轮无下载、安装、D32 探针或节点写入，生产、接收器和定时未动。

### CN02 三处旧 venv 复建预检决定（12-10）

轮次 `cn02-layout/20261210/v2/p11-venv-rebuild-preflight`，承接 `cf41df1d`。**源码与包索引准备通过；包体还未下载校验，冷复建未放行。** 三处旧 venv 约 1.48 GiB 全部保留，系统盘实际释放 0 字节。

| CN02 旧环境 | 独审留存与可复建范围 |
| --- | --- |
| `/srv/quanthus/work/p11-mvp-r3-structure-20261207/final-code/.venv` | R6 原席签认：原独审走系统 Python 3.10.12 / pytest 6.2.5；旧 venv 使用 pytest 8.4.2，非独审必留件。固定源 `e828d4c488d5c4820dbdac4804381eea3a1b01d9` / tree `60f1dc720262b280f06bf654fda1802a5dcf85a4`；现场 9 处修改和 1 个未跟踪脚本已单独保全，若复现现场行为须在隔离树重放、与正式固定版分开。 |
| `/srv/quanthus/work/p11-mvp-r3-structure-20261207/r4-snapshot/.venv` | R4 原席已签收解除留存依赖，固定审计 `525887b2` 绑定正式 R4 `ddd935f9`、实现 `40dcff40` / tree `5d2ed655`。原审计走系统 Python + PYTHONPATH，44/44 与四天无发送样张见 `/srv/quanthus/work/p11-mvp-audit-r4-20261207/{sample-checks.json,cli-regen/}`。旧现场 HEAD `0299fbb2` / tree `58242bd9` 有 4 处未提交改动，本轮未封存该差异，原样保留。 |
| `/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/repo/.venv` | D32 原席签认：原终审用系统 Python + PYTHONPATH，绑定干净 D32 `0d0f6dba9eb481fd5982af8abd0cc77a93c4d5c3` / tree `22729ef625fbba2b42504c994c963dc45debff3d`。旧 editable 实际指向上述 R3 final-code 现场；按 D32 固定源验证和重现旧 editable 行为分开。D32 产品仍 FAIL、停线。 |

W1 证据根为 CN02 `/data/quanthus/work/p11-mvp-r3-structure-20261207/venv-rebuild-preflight-20261210/`，实核 `/dev/vdb1` UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`，UID/GID 998，模式 0700。PM 核对的 SHA256：

| 固定件 | SHA256 |
| --- | --- |
| `PREFLIGHT-RECEIPT.json` | `298ed313dfecbff64388e4b2397b3844d42afd65d58c0bb00c7abf95e9f8844b` |
| `MANIFEST.json` | `66b5bbb55fc7d4c3b59ae2fc8d8b42ea5a58ca07f2022301193679dd67f34469` |
| `tracked-diff.patch` | `8bbf45d87b46a84109397f3c7cf7be8acad2a8c6e6c3f1bcd6b50373b6cce2d9` |
| `p11_pregenerate_explanations.py` | `df8124c799bf6494907ba385f2800b84a3b34f71f76d81afdf9aa269b1d90a7c` |
| `tsinghua-matrix-probe.json` | `562a2b34efaad6522ae622347e5d789db6a5ae8f3ea7caaba7effd9789c0d4f5` |
| `ruff-resolution.json` | `ae2a60d94d3c3ed6a3a34a8c39464a1d4fbd32477417845e5e3a1be64bf8fee5` |

- 包体门：清华镜像已核 27/27 个固定第三方 wheel 的 CPython 3.10 / x86_64 兼容标签和索引公布 SHA，R4 为其中 22 个。pip 26.3 官方 HEAD 200，双源公布 SHA256 同为 `f3b60b20ffaadd4415ed7957212a38ac63fa4c5fa375bd0f4a797777940fad13`（1,950,951 字节）。未下载包体；本机解包缓存和已安装 RECORD 不作冻结 wheelhouse。
- Editable 门：三个目标的构建要求为 `setuptools>=61` 与 `wheel`，运行矩阵为 setuptools 59.6.0、无 wheel。W1 确认原构建日志未锁后端版本，记 `BUILD-BACKEND-UNPINNED`。正式 editable 冷复建如需推进，须先固定单独的构建依赖及包体 SHA；运行矩阵不变，不允许构建时隐式联网。首个较小的功能验证沿原独审方法，用隔离环境和干净 D32 源的 PYTHONPATH 核对实际导入，不手拼 dist-info、入口包装或宣称已重建 editable。若验收要求完整 editable 或历史字节级复现，仍保留旧环境并单独过构建门。
- 下一节点（北京时间）：05:45 PM 核协调席放行和 CN02 现场。05:50–06:10 候选窗只办 W1 下载并实算 SHA，实际阶段最多 10 分钟；失败或到点即停，部分件不入已验清单。单个 D32 固定源的功能探针拟 06:50–07:10，包体与源码过门、协调席放行、W1 到场且归档、权限巡检、占用和租约均核清后才开工。两个窗口均未签发，不自动顺延。W1 用 UID 998、CN02 系统盘独立空目录，至少 2 GiB 可用；数据盘只存非执行证据。安装与导入分别限 8、5 分钟，记录逐包版本与哈希、系统解释器和导入路径；D32 原席收功能探针，R6 原席收后续 R6 复建。避开日报 09:15–09:35、P12 及共享切窗；不跑全量测试，不改旧件、生产或定时。

- **D32 现行终审只读来源（12-10，`p11-disposition-apply`）**：当前 PM/D32 人工验收按下表读。仓库的现行配置、生产代码和脚本没有命中这两个终审条目的读取路径；本轮变更的是本看板的两条人工读取引用，无已切换的应用配置、自动消费者或软链接。终审实现仍为 `0d0f6dba9eb481fd5982af8abd0cc77a93c4d5c3`，结论仍为 FAIL。

| 当前验收读源（CN02） | 固定身份 | 旧读源（保留并可恢复） |
|---|---|---|
| `/data/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/audit.HvTwRixz/AUDIT-RESULTS.json` | 5,867 字节；SHA256 `9381ec997ff05aff49c7f5943c23ff8095f67537bdec1f001f8830aa95c8a400` | `/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/audit.HvTwRixz/AUDIT-RESULTS.json` |
| `/data/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/audit.HvTwRixz/AUDIT-HASHES.json` | 3,097 字节；SHA256 `4c1ace5b0a9c44099b2af51cc1bdf3176127f4e1cdfe9e454fb0ae5a490a416e` | `/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/audit.HvTwRixz/AUDIT-HASHES.json` |

- W1 于 04:31 以 998:998 读取、解析两份 JSON，核实现行 SHA、旧原件及 `/srv/quanthus/receipts/p11-cn02-existing-work-20261210/batch2-d32-audit-evidence-manifest.json`（SHA256 `eba5f0aff70c373fa8775704699239332099b313e779ffa709f47d55bb9c4128`）的对应条目一致，`/data` 物理盘 UUID 为 `e80bc995-16f9-4722-90ea-fe8b68e41474`。D32 原独审 04:29 也复核一致，并确认无程序消费配置。若挂载或任一摘要不符，恢复表中相应的旧读源并核同一身份。两份 JSON 内嵌的路径、索引下级证据及固定审计文件的历史 SHA `92e7442d…` / `a53b23aa…` 保持原样。本表只接管这两份现行 JSON 的读取，绝不接管整根。

- **W1 旧克隆执行前终核 PASS，待单独批准**：只针对 `/srv/quanthus/work/p11-mvp-w1-r3-20261207/code`。04:31 现场工作树干净，无未跟踪、stash、锁、活跃进程、cron、生产或回退引用；检查四根、R2 和 layout-v2 范围的深层 alternates，无指向该克隆者，D32 的两处内部依赖原位保留。3,336 文件、0 符号链接、0 共享硬链接；按 inode 去重的文件分配为 59,113,472 字节（含目录块是 59,916,288 字节，不计入计划释放量）。GitHub `refs/heads/codex/p11-mvp-w1` 读回 `1d97a6baff75a2f7d0dfc9f954587a7e13c3671d`，覆盖固定 HEAD 和九项 reflog，含交付提交。恢复时在空白临时路径从权威 GitHub 全新 clone：固定 HEAD `016581f0bfff68461c4cb0e997bcf93f8bba47ad` / tree `0040dea6368af9a327233ca09fad76b8ee1d7bc8`；交付 `2f7d542559e65cd8bafbd579d8b7904bb1647850` / tree `1c78702ce0948963451af51a389a685facdd6b2e`。验证对象后按需恢复旧路径，不依赖当前指向本机 R2 的 origin。W1 未执行删除，窗口前复核未变化；删除放行由数据 Owner 另请 William。

- 12-10 `cn02-layout/20261210/v2/p11-disposition-apply`，R6 原独审固定回件：两套 R3 旧环境基于 CN02 Linux x86_64、glibc 2.35、系统 CPython 3.10.12（GCC 11.4.0），不加载系统 site-packages。 `final-code/.venv` 的 editable 指向 `final-code/src`（源码 `e828d4c488d5c4820dbdac4804381eea3a1b01d9`），`r4-snapshot/.venv` 指向 `r4-snapshot/src`（快照 `0299fbb2a393ba9772a48837d1801f17fe2c0c54`）。以下按现场 `dist-info` 冻结版本；`quanthus` 从对应 Git 固定提交 editable 安装，不从 PyPI 获取。
  - 两套共有：`coverage==7.16.2 duckdb==1.5.6 exceptiongroup==1.3.2 iniconfig==2.3.1 librt==0.17.0 mypy==1.20.2 mypy-extensions==1.2.0 packaging==26.4 pathspec==1.1.1 pip==26.3 pluggy==1.7.0 polars==1.44.2 polars-runtime-32==1.44.2 pyarrow==23.0.1 pygments==2.21.0 pytest==8.4.2 pytest-cov==6.3.0 pytz==2026.6 quanthus==0.1.0.dev0 ruff==0.17.6 setuptools==59.6.0 tomli==2.5.0 typing-extensions==4.16.0`。仅 `final-code` 另有 `certifi==2026.11.20 charset-normalizer==3.5.3 idna==3.21 requests==2.34.2 urllib3==2.8.0`。来源：同根 `bootstrap-and-check.sh`、`pip-install-tsinghua.log`、`pip-requests.log`，历史日志可定位 CPython 3.10 / x86_64 manylinux wheel。
  - 本地可枚举 pip wheel 缓存未覆盖 duckdb / pyarrow / polars，HTTP 缓存未验证；当前官方/镜像可取得性未实测。解除条件：经数据 Owner 放行，W1 在 CN02 系统盘空白隔离目录先固定全量相容 wheel 的名称、来源与 SHA256，再从固定源码与清单做无生产依赖的冷重建；不得改用裸 `.[dev,p1]` 的浮动解析。只测六个大包可作第一道门，全套仍须复核。
  - 其他使用者：定向核查未见生产 systemd、cron、进程实际使用两套 venv，命中是历史 bootstrap/make-check；D29 和 P10 新闻生产使用各自路径。R4 独审责任席为 `01a24bd7-e851-71e0-8af1-88be7b3008cb`，固定审计 525887b2 绑定 `final-code@40dcff40` 及独立审计作业，不引用 `r4-snapshot/.venv`；R6 席只确认自己的依赖，不代 R4 签收。PM 保存该责任点；本轮两套原件继续保留。
- D32 原独审 04:29 固定回件：在 D32 固定仓库、节点配置、P11 control 和 BATCH2 元数据中只见文档/清单引用，没有可编辑的运行读取配置；本节两条人工读源是唯一改动。D32 `repo/.venv` 的完整 28 个版本与上文 `final-code/.venv` 矩阵一致（规范矩阵 SHA256 `ce592270fdd6bb557f1ca1000ca32a8c4db2d9bea0c445bd7db0498eaf724679`）。系统为 Ubuntu 22.04.5、x86_64、glibc 2.35，解释器为 `/usr/bin/python3.10` CPython 3.10.12（包 `3.10.12-1~22.04.18`）。未见现役进程、systemd、cron 或已检查历史命令使用它；D32 终审另用系统解释器。
  - 来源可用性：D32 席在 uv 活动缓存找到 25 个非项目包的同版 METADATA 和 WHEEL 元数据，`setuptools==59.6.0` 有本机 wheel（SHA256 `99f782cb9f22e0276ca49d435e9eac9c7fa5ca936ac6d2a70501844f4bdc5c17`）；未找到 `pip==26.3` 精确 wheel。展开缓存/元数据并非受控 wheelhouse；后续必须确认 CPython 3.10/x86_64 ABI 及可重建的完整包体，不能拿 3.12 条目替代。
  - Editable 实物：D32 venv 指向 R3 `final-code/src`（本地来源为该作业的 bare `pushrepo`），非 D32 实现树。历史 R6 闭包仍是 `e828d4c4…` / tree `60f1dc72…`；当前 editable 源现场有 9 个已改 tracked 文件、1 个未跟踪脚本。原席固定 tracked diff SHA256 `8bbf45d87b46a84109397f3c7cf7be8acad2a8c6e6c3f1bcd6b50373b6cce2d9` 及 794 个非 pyc 源文件的规范摘要 `74f87bb2584eea5a32a12081b1c301e1428f1a8230b4233793390ecbf3ad21cf`；现场源、Git 及 editable 指针均保留。若要复建现场行为，先固化差异和未跟踪源码及指针，历史审计复现仍用原固定闭包和系统解释器，不能用现场 dirty 树代替。
  - 下一责任节点：由 PM 请数据 Owner 安排低负载隔离复建验证，W1 执行，D32/R6 两个原席按各自范围验收；先补 `pip==26.3` 和适配 CPython 3.10 的缺失 wheel，再把三套完整约束及包体、editable 固定源或现场差异分开绑定，冷重建比对版本矩阵后再议 venv 退役。R4 留存由原审计席负责。当前不造新环境、不清理，1,585,041,408 分配字节暂不记为可释放。

- 12-10 依赖核验 `cn02-layout/20261210/v2/p11-disposition-next`：复用 BATCH1/2 清单和 `cd8e0198` 的实占口径。W1（`01a24bad-5758-7581-91c1-e820de73c611`）、D32 原独审席（`01a25136-bd1b-7d51-8618-f9ce10b80e8c`）、R6 原独审席（`01a25125-317f-7531-a890-80b564e42345`）均已接手并实际开始检查。R6 的 NexusDock 调用失败后已切换到既有严格 SSH；三处解释器和留存依赖分别判定。生产、定时、旧源和回退原件保持现状。
- W1 单引用只读实证：现行 D32 终审 `/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/audit.HvTwRixz/AUDIT-RESULTS.json`（5,867 字节）与同相对路径的 `/data/quanthus/work/` 副本、BATCH2 D32 清单的 SHA256 均为 `9381ec997ff05aff49c7f5943c23ff8095f67537bdec1f001f8830aa95c8a400`；UID/GID 998 解析 JSON 成功，时点、R5 基底和 D32 阻断字段在位。实际读者为 PM 验收和 D32 独审。最小迁切单位为这一个只读引用；改读后保留原件，恢复原引用即回退。审计文档 `4f088fa1:docs/work-items/p11-mvp-audit-market-temperature-tdx-d32-repair-0d0f6dba.md` 所引 `92e7442d…` 是不同的证据摘要，只检阅到文档记录，未找到对应字节；身份未释明前保留该引用，不能用当前副本覆盖。
- **可退役候选（只列一项）**：`/srv/quanthus/work/p11-mvp-w1-r3-20261207/code`，59,113,472 个去重分配字节，旧源保留。W1 固定回件和补证：工作树干净、无 stash、唯一非远端 ref 为 `codex/p11-mvp-w1`，HEAD `016581f0bfff68461c4cb0e997bcf93f8bba47ad` 及九项 reflog 提交均被 GitHub 同分支覆盖；本地 origin 为滞后的 R2 镜像，不作 GitHub 缺失依据。该克隆无出向 alternates；四根及 D29 相关克隆的限定检查无指向它的入向 alternates。历史日志和样张回执的 `code_root` 是复现记录，固定提交可在任意克隆使用；交付还锁定 `2f7d5425`。以后单独批准执行前，重新校验 GitHub 固定提交、工作树、对象引用和现场占用，记录旧路径→固定提交；如需要回退，从 GitHub 检出同 SHA 到旧路径。未跑全量 fsck，未授权删除，已释放 0。
- **其他 Git 项留存**：D32 `repo/.git` 与 `audit.HvTwRixz/repo/.git` 有入向共享对象关系，合计待核 18,395,136 分配字节，两处原位保留；W1 须确认本地 `local/r3`、`local/r4`、`local/r5` 各 ref 与审计复现依赖，先保全依赖克隆，不能先拆共享目标。D29/R3 克隆未逐对象展开；D29 生产回退仍为独立 cutover 根。
- R6 原独审接手后用既有严格 SSH 验证，判两个环境均非其固定结论的复现前提：`/srv/quanthus/work/p11-mvp-r3-structure-20261207/{final-code,r4-snapshot}/.venv`。`r4/r5/r6-validation.nohup` 记录系统 `/usr/bin/python3` 3.10.12 与 pytest 6.2.5；两个 venv 的解释器均连到系统 Python，而 venv pytest 为 8.4.2，供 bootstrap/make-check 支线使用。源码复建分别绑定 `e828d4c488d5c4820dbdac4804381eea3a1b01d9`、`0299fbb2a393ba9772a48837d1801f17fe2c0c54`（后者是快照实际 HEAD，并非正式 R4）。两个环境按上轮 `st_blocks` 共 1,055,584,256 分配字节，不用本轮逻辑字节替代。
- 复建依据：同根 `pip-install-tsinghua.log` 的 `Successfully installed` 行、`pip-requests.log` 和两套 `dist-info`；`pyproject.toml` 只有版本区间。以 CN02 系统 Python 3.10.12 建新环境、使用固定提交的 editable 源和当年已解析版本；不以裸跑 `.[dev,p1]` 当固定复建。R6 席核得主要版本：duckdb 1.5.6、pyarrow 23.0.1、polars 1.44.2、pytest 8.4.2、mypy 1.20.2、ruff 0.17.6、coverage 7.16.2、pytest-cov 6.3.0；`r4-snapshot` 比 `final-code` 少后装的 requests、certifi、charset-normalizer、idna、urllib3。两套原件先保留，退役前应按环境固定完整安装清单并确认下载/缓存可用、无其他引用；R6 席不代 R4 原独审签收其留存依赖。未执行重建。
- D32 原独审 04:15 固定答复：`/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/repo/.venv` 非终审依赖。终审在独立 `audit.HvTwRixz/repo` 的固定实现 `0d0f6dba` 上使用系统 Python 3.10.12、pytest 6.2.5、`PYTHONPATH=src`；该审计克隆无 .venv。候选 venv 的 `pyvenv.cfg` 为系统 Python 3.10.12、禁用系统 site-packages，28 个 dist-info 记录 pytest 8.4.2、pytest-cov 6.3.0、mypy 1.20.2、ruff 0.17.6、duckdb 1.5.6、polars/runtime 1.44.2、pyarrow 23.0.1、requests 2.34.2、pip 26.3；editable 反指 R3 `final-code/src`，不绑定 D32 固定源码。按普通文件分配口径为 529,457,152 字节；本轮含目录的 du 和逻辑字节不是可释放量。现役进程、systemd/cron 未见引用，但两份 runtime lock 不覆盖完整 dev 安装。W1 负责补齐依赖版本与来源、可取得的 wheel 或重建记录及共享路径排除；如需复现原 dev 环境，保留原件直至完整约束/工件被固定。
- **可申请单引用改读（D32 原独审签收 PASS）**：仅现行 `audit.HvTwRixz/AUDIT-RESULTS.json`（5,867 字节，`9381ec99…`）及 `AUDIT-HASHES.json`（3,097 字节，`4c1ace5b0a9c44099b2af51cc1bdf3176127f4e1cdfe9e454fb0ae5a490a416e`）；审计席以 998 读回复核两个副本与当前原件一致，允许 PM/D32 席按 BATCH2 D32 清单从新证据路径临时只读读取。未来最小动作是在获批后只定向更新这两条读取引用，原件不删；回退是恢复对旧路径的引用。索引的下级证据不在此签收范围，仍从原路径读取；不改软链接、不迁整个审计树。历史审计 SHA `92e7442d…` / `a53b23aa…` 由原 D32 席保留并待释明。
- **保留与时间**：三个 venv（1,585,041,408 分配字节）均已排除为相关独审主链的必要解释器，但尚未完成其他使用者、完整复建输入及 R4 责任归属复核；D32/R6 审计证据及其他明确旧路径引用原位保留。W1 负责候选执行前复核 Git 和版本记录，PM 负责约定签收及窗口，D32/R6 原审计席分别对证据留存负责，R4 审计留存不由 R6 代签。首证与本清单均在 05:15 前；补证齐备后 30 分钟内由 PM 复核更新。当前不申请整根迁切，不授权删件；59,113,472 字节只作复核后的计划量，实际释放 0。

- 12-10 源目录处置回执（`cn02-layout/20261210/v2/p11-source-disposition`）：W1 于北京时间 03:12 完成，限四个已预迁作业根；使用既有 BATCH1/2 清单，无节点写入、无全盘扫描、未重算证据树 SHA。核对范围内，P11 三条生产 cron 仍使用 `/srv/quanthus/p11-daily`；systemd、活动进程、锁（当时 130 条）、生产 control/REGISTRATION/PRE-RUN 未命中四个旧根。归档上轮 02:28 正常退出，节点核对在 03:29 归档和 03:35–03:40 推荐操作窗口之前完成。固定交付及审计记录仍读旧证据路径；未观察到活跃写入，不解除这些读取和复现依赖。
- **核准前保留全部旧入口和原件。** 下表每行旧根为 `/srv/quanthus/work/<作业名>`，已验收证据副本在 `/data/quanthus/work/<作业名>`（同相对路径，归档身份由下方批次表和两份固定回执的 manifest/SHA 绑定）。这里列出的执行件是下一轮核对范围，未列入归档或清理白名单。

| 作业名 | 仍保留的证据和引用 | 待核的执行件及实测文件分配字节 | 责任与解除条件 |
|---|---|---|---|
| `p11-mvp-w1-r3-20261207` | `run1`–`run5` 封存样张、历史 `control/`、`logs/`；交付仍引旧路径，副本为 BATCH1 | `code/`：59,113,472；传输 bundle 原样保留，未计量 | W1 核固定提交、工作树内容、未推送对象和共享 Git 对象依赖；PM 核对交付留证 |
| `p11-market-temperature-tdx-d32-repair-20261209` | `audit.HvTwRixz/` 的终审结果和反例仍被 D32 FAIL 回执引用；副本为 BATCH2 的 D32 清单 | `repo/.venv`：529,457,152；`repo/.git`、`audit.HvTwRixz/repo/.git`：18,395,136 | 原 D32 独立审计席确认终审复现不依赖这份 venv；W1 核两个 Git 对象库及引用 |
| `p11-mvp-reader-language-d29-20261208` | 历史比对和样本仍被正文审计引用；副本为 BATCH2 的 D29 清单。R5 生产回退包在另一个 `p11-mvp-d29-cutover-20261209` 根，保持原样 | `code/.git`、`r5-baseline/code/.git` 合计 1,290,240；共享 inode 已扣减，不能按各目录占用相加 | PM 依据 D29 切换回执守住回退；D29 独立席确认历史对照引用，W1 核 Git 未推送对象和共享对象依赖 |
| `p11-mvp-r3-structure-20261207` | `audit-r6-run/`、R3/R6 冻结样张与复现探针仍被独审引用；副本为 BATCH2 的 R3 清单 | `final-code/.venv`、`r4-snapshot/.venv` 合计 1,055,584,256；`code/.git`、`final-code/.git`、`r4-snapshot/.git` 合计 50,315,264；`source/.git`、`pushrepo/.git` 不存在，未计入 | R6 独立审计席及 W1 确认两个 venv 的复现依赖、固定依赖版本和可重建依据；W1 核 Git 对象及引用 |

- 计量及决策：以上合计 1,714,155,520 字节（约 1.60 GiB），按 `st_blocks × 512`，按设备号和 inode 去重；硬链接总数超过同一计量集合内路径数的 inode 计零，目录及文件系统元数据未计。三个 venv 合计 1,585,041,408 字节，是优先核对项。以上为待核文件分配量；**清理白名单 ∅，迁切白名单 ∅，确认可释放 0 字节，实际释放 0 字节。** 无新增归档内容或单独节点回执；本节为固定处置记录。
- 下一步及窗口：12-10 日间由 PM 协调 D32/R6 独立席确认三处 venv 的解释器、锁定依赖与现场复现是否仍需原件；Git 由 W1 在另排低负载时段核工作树状态、未推送对象、远端固定 SHA、共享对象和外部引用，预计 30 分钟。W1 可在上述证据齐备后 30 分钟内交升级清单。证据本体在 MVP 结论时由 PM/Owner 与原审计席确认保留期与新路径可读后再议；如获批准，只选择覆盖完整且经消费验证的子路径，在停写及无占用时保留原目录为回退再原子切入口；失败停该子路径的新读写并恢复原目录、读回原引用。未核准不切不删，部分证据副本不得接管整个作业根。

- 12-10 存量第二批 `BATCH2_COMPLETE_ALL_EVIDENCE_COPIED`：W1 于北京时间 03:05:53 固定回执，复制后以 UID/GID 998 逐文件验读大小与 SHA256，源重核零变化，目标零不符。第二批 191,407 个文件、1,074,389,730 逻辑字节；两批合计 298,267 个文件、1,626,240,868 逻辑字节（仅计入清单条目）。PM 读回第二批回执和三份清单，SHA256 均对上；四个目标为 998:998/0700，实测均落 `/data` 的 `/dev/vdb1`，UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`、`nosuid,nodev,noexec`。四个旧入口仍为系统盘上的实目录。
- 固定回执：CN02 `/srv/quanthus/receipts/p11-cn02-existing-work-20261210/BATCH2-SUMMARY-RECEIPT.json`，SHA256 `2b97fdd8f562b6ed524cbc09c85aeaa67335abb3841b94eda2f25df5f2b91bcb`。以下作业名分别拼接旧入口 `/srv/quanthus/work/` 和新副本 `/data/quanthus/work/`；第二批清单与回执同目录。

| 作业目录 | 已验收证据 | 文件数 / 逻辑字节 | 固定证据 |
|---|---|---:|---|
| `p11-mvp-w1-r3-20261207` | 五组封存样本及闭合回放附属证据 | 106,860 / 551,851,138 | 首批回执绑定七份清单，见下 |
| `p11-market-temperature-tdx-d32-repair-20261209` | D32 终审及对照证据 | 16 / 19,431,388 | `batch2-d32-audit-evidence-manifest.json`：`eba5f0aff70c373fa8775704699239332099b313e779ffa709f47d55bb9c4128` |
| `p11-mvp-reader-language-d29-20261208` | D29 历史比对、样本和审查证据 | 83,105 / 462,309,393 | `batch2-d29-reader-language-evidence-manifest.json`：`48964351dde423b647b6d0af3390979642741bda074c925372a2839c468249e3` |
| `p11-mvp-r3-structure-20261207` | R3/R6 历史样张、复审与探针证据 | 108,286 / 592,648,949 | `batch2-r3-structure-evidence-outputs-manifest.json`：`7e97199154bd656fe215aa782fee2416d9d2980d437683bae4a2a70c0da4fdb0` |

- 处置：本轮完成的是清单内证据预迁，四个旧入口均未切。保留代码检出、venv、传输件、测试夹具和回退原件；第二批未复制原始 control/run/DB 或当前服务日志。系统盘实际释放 **0 字节**，确认可清理项 **0**，潜在可释放量待核。后续如需切换或清理，先按子路径确认运行、固定证据、回退引用及实际可释放占用，再另报切换窗口和删除批准；避免把只含证据副本的目标当作整个作业入口。D29 HEAD 与 crontab 摘要读回仍一致，现役目录、发信、新闻供给、已验隔离链接及 CN01 计划维持原边界。

- 12-10 解阻后首批 `BATCH1_COMPLETE_PARTIAL_ROOT`：W1 再核四个独占目录 `998:998/0700`；共享父树仍仅可遍历，`/data` 为 `/dev/vdb1`、UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`、`nosuid,nodev,noexec`。已闭合 `run1`–`run5` 样本/无发送产物和附属证据由旧逻辑入口 `/srv/quanthus/work/p11-mvp-w1-r3-20261207` 预迁到对应的 `/data/quanthus/work/p11-mvp-w1-r3-20261207`，旧入口未切。运行账号 998 逐文件比对大小和 SHA256，源复制后重算零变化、目标零不符；清单内 106,860 文件、551,851,138 字节，目标实际分配约 1.3 GiB。独立核对的顶层证据不加到清单总数。
- W1 固定回执 CN02 `/srv/quanthus/receipts/p11-cn02-existing-work-20261210/BATCH1-SUMMARY-RECEIPT.json`，SHA256 `b9a2a373614e911d8a197e8f088dc4a09d328139cd07dab02ff3e1cd7cf47820`。回执绑定七组逐文件 manifest（五个样本、历史 control、历史 logs）；其中 `batch-w1r3-run5-src-manifest.json` SHA256 `242f64b48fb7427e0e42c892c3578366080df7115335f9acf6928467e2b5cca1`。附带的历史 `control` 4 个和 `logs` 5 个为已结束隔离回放的描述文件与日志，经 W1 查无现役进程、cron 或持有者，与生产 `/srv/quanthus/p11-daily/control` 分离；仅作为证据副本。其余原始运行状态、DB、执行代码、venv、当前日志、传输 bundle 留原处。
以下为旧的权限阻断及目标映射记录；当前状态以上方两批验收回执为准。

- 12-10 存量回执 `cn02-layout/20261210/v2/p11-existing-work`：续办四个旧作业大件，沿用 William 指定的 PM/W1 分工。W1 固定 `BLOCKED_PARENT_NOT_WRITABLE`：CN02 `/srv/quanthus/receipts/p11-cn02-existing-work-20261210/BLOCKED-RECEIPT.json`，SHA256 `8886d0c26d83f8eacba4d761fe5802206ab3d61da8741fb9b18b24ca54b41450`。目标盘 `/data` 为 `/dev/vdb1`，UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`；`/data/quanthus/work` 为 `root:root 0711`，运行账号 `agentdock`（UID/GID 998）只可遍历。创建首个目标返回 `Permission denied`；未提升权限、复制、切换链接或删除。
- 待节点负责人准备的专用目录：下表各目标归 `998:998`、模式 `0700` 或等价独占 ACL；共享父级只需可遍历。源为实际现有入口；本轮不替换，表中容量为 W1 初查的目录磁盘占用，尚非可归档或可释放字节。

| 旧路径及现行逻辑入口 | 数据盘独占目标 | 源占用与待确认事项 |
|---|---|---|
| `/srv/quanthus/work/p11-mvp-r3-structure-20261207` | `/data/quanthus/work/p11-mvp-r3-structure-20261207` | 约 2.6 GiB；封存、样张和审计留证与代码、venv 分开，执行件留系统盘 |
| `/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209` | `/data/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209` | 约 2.1 GiB；优先审计留证，`repo/.venv` 不作 noexec 盘执行路径 |
| `/srv/quanthus/work/p11-mvp-w1-r3-20261207` | `/data/quanthus/work/p11-mvp-w1-r3-20261207` | 约 1.3 GiB；逐项区分历史输出、代码及 control 引用 |
| `/srv/quanthus/work/p11-mvp-reader-language-d29-20261208` | `/data/quanthus/work/p11-mvp-reader-language-d29-20261208` | 约 1.2 GiB；样张/审计证据与代码、部署回退引用分开，回退材料留原位 |

- 初次阻断时归档和释放均为 0 字节，未改入口。四个独占目录随后由节点负责人准备，解阻后的实际迁移量以上方两批清单为准。

- 12-10 同窗完工回执 `cn02-layout/20261210/v2/cutover-0146`：窗口为北京时间 01:46–02:11，经协调会话征求 William 确认后条件式放行。共用回执 CN02 `/srv/quanthus/receipts/cn02-layout-v2-20261209/CUTOVER-MOUNT-READY.json` SHA256 `69ef4e139229ab4c8c875c74d151abed333a4c92aa226c6f5b129aa4e2ac75b3`，01:46:02.492148 签发、事件与本窗一致。PM 在 01:46:29 复核：P12 12-09 23:00:00 启动并退出，业务终态 INPUT_BLOCKED、run_id `20261209T230000468075+0800`，下次 20:00；归档 01:27:01 启动并正常退出，下次 02:28:03；权限巡检 01:44:01–01:44:04 正常结束，下次 02:14:01。共享回执没有重叠 lease、关联进程、相关锁或跨窗触发；本作业现场无文件或锁占用，两席按窗口接手。PM 向 W1 发一次 GO。
- 本窗唯一变更：W1 以 998:998 于 **01:49:01** 原子替换 `/srv/quanthus/work/p11-mvp-cn02-layout-v2-20261209`，从 `/srv/quanthus-base22-data/quanthus/work/p11-mvp-cn02-layout-v2-20261209` 指向 `/data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`；两目标同设备和 inode `64785:12713987`、998:998/0700。旧挂载与 `/data` 均为 `/dev/vdb1` 整盘入口、UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`，`nosuid,nodev,noexec`；未重新复制。
- 验收：W1 复核固定 manifest 的 4,579/4,579 项，01:50:02 前完成 UID/GID 998 写入、读回及清除专用探针；PM 01:49:46 从新入口只读复核 4,579 文件、26,758,940 字节及 SHA256 全数一致。复用 D29 原无发送对照，未触发发送、无新传输回执。生产 HEAD 仍为 `5deb9bf6`，CODE-REVISION、PRE-RUN 和 crontab 摘要均与切前一致，D29、锁、发信和新闻供给保持原路径。
- W1 固定回执：CN02 `/srv/quanthus/receipts/p11-cn02-layout-v2-20261209/CUTOVER-RECEIPT.json`，SHA256 `6919da802d8e99948ebf205ad642562295857fccb21bcafe44034fea3e3f2dc3`，`CUTOVER_COMPLETE_VERIFIED`。本窗验收通过，无需回退；旧入口目标、v1 样本和全部回执保留，零清理候选。P11 未操作或撤销共用挂载；本结果不改变 CN01 生产迁移排期。

下列为历史预检和预落位记录。

- 12-10 只读排窗回执（`cn02-layout/20261210/v2/preflight-0146`，北京时间 00:56–01:00）：`READY_TO_SCHEDULE`。W1 已确认可执行 01:46–02:11 窗口，按新放行由 PM 唤醒，PM 在窗负责核放行条件和验收；节点级共用挂载由协调席安排的执行席负责，P11 不操作。当前回合未写 CN02、未挂盘、未改链接或启动自动化，不重做预落位。
- 现场：旧链接 `/srv/quanthus/work/p11-mvp-cn02-layout-v2-20261209` 仍指 `/srv/quanthus-base22-data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`；目录 998:998/0700，设备号与 inode `64785:12713987`。旧挂载为 `/dev/vdb1`，UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`，`nosuid,nodev,noexec`；`/data` 未挂。PM 经 UID/GID 998 复算原 manifest/回执 SHA，与下方预落位记录一致；`lslocks`、`lsof`（UID 998）及 `fuser` 未见本隔离作业占锁或活跃引用，无探针残留。
- 写入关系：现场三个 cron 条目均将 `QUANTHUS_759_DAILY_ROOT` 指向 `/srv/quanthus/p11-daily`；D29 启动器及执行入口在该生产根写 `control`、`sealed`、`operator-mail`，使用根内 `.launcher.lock` 和 `sealed/.lock`。生产实体路径位于设备 64771，隔离目标位于设备 64785；cron 未引用该隔离入口，两者不共用写目录或锁，五分钟 rolling 可照常运行。生产仍为 `5deb9bf6`，完整 crontab SHA256 为 `dee2023d19d2823e8033b85d9df32f066985df82dc2e748bd774167ef879bc2c`。
- 共用窗口复核：P12 timer 的 12-09 23:00 批次实际启动及退出均在 23:00，systemd 终态 success（InvocationID `5578479622c84fc49cd43aa47c6d71a2`）；协调席记录业务结果 INPUT_BLOCKED、run_id `20261209T230000468075+0800`。下次 P12 触发为 12-10 20:00。归档预计 01:27，开窗前须核当批已退出；纳入约 01:44 和 02:14 巡检的时间边界，发现延期、跨窗或持锁时先停。
- 待批准窗口步骤：01:46 后先核现场没有相关任务或占锁；未在 01:52 前获得指定共用 `CUTOVER-MOUNT-READY.json` 并复核到 `/data` 精确挂载同 UUID、同安全选项、旧挂载仍在、新旧目标同设备同 inode、旧链接指向未变，就保持旧链接。门通过且 PM 明确 GO 后，W1 在同目录原子替换唯一隔离链接，指向 `/data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`；01:52–02:07 用 998 逐项验证固定清单 4,579 文件及 SHA/大小、实路径和权限、读写探针清除，沿用无发送证据。02:07 尚未通过或中途失败即恢复原链接，02:11 前回读；保留新旧副本及回执，不撤共用挂载、不重试。D29、新闻供给、cron、生产配置及 CN01 计划照旧。

- 本窗未过门回执（事件 `cn02-layout/20261209/v2/cutover`）：12-09 22:07:15（北京时间）PM 在 CN02 只读复核 `quanthus-p12-daily.timer`，22:00 当批实际启动、退出均为 22:00:00，`Result=success`，InvocationID `9fb5622bba5844db837c4334efa48e84`；同一 timer 下一次为 22:35，之后还有 22:45、23:00。22:35 和 22:45 落在原窗口，取消放行，不改 timer、不顺延、不自动重试。
- 停止与现场：已删除一次性续接 `p11-cn02-12-09` 并核对本地配置已不存在，已通知 W1 停止，未发 GO。22:07:15 现场 `/data` 未挂载，共用放行回执 `/srv/quanthus/receipts/cn02-layout-v2-20261209/CUTOVER-MOUNT-READY.json` 未生成；P11 未改挂载、fstab 或作业链接，无需回退。UID/GID 998 读回旧链接 `/srv/quanthus/work/p11-mvp-cn02-layout-v2-20261209` 仍指向 `/srv/quanthus-base22-data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`，目标权限 0700，设备号与 inode `64785:12713987`；盘 UUID、两份预落位固定件 SHA 和下列记录一致。D29 仍为 `5deb9bf6`，cron 摘要未变。保留全部原件及预落位证据，零清理候选；本节为固定未过门回执，未另写节点回执。

- 解阻后验收（12-09 21:09，北京时间）：协调席已预建专用目录，W1 以 `agentdock`（UID/GID 998）执行；目录为 0700、共享父级仅可遍历。旧样本 `/srv/quanthus/work/p11-mvp-cn02-layout-20261209/` 原样保留。新的单作业软链接 `/srv/quanthus/work/p11-mvp-cn02-layout-v2-20261209` 指向 `/srv/quanthus-base22-data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`，解析落在 `/dev/vdb1`，UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`，仍为 `nosuid,nodev,noexec`；`/data` 未挂。
- W1 验证 4,571/4,571 个封存成员；通过逻辑入口实测读、写并撤除专用探针。PM 用同一运行账号逐文件复核 4,579 个预落位文件、26,758,940 字节，与完整 manifest 一致。封存及 D29 无发送正文、邮件包的 SHA 与 v1 固定证据一致；复用原 D29 对照，无传输回执。生产 HEAD 仍为 D29 `5deb9bf6`，cron SHA 仍为 `dee2023d19d2823e8033b85d9df32f066985df82dc2e748bd774167ef879bc2c`。
- CN02 固定件留在系统盘 `/srv/quanthus/receipts/p11-cn02-layout-v2-20261209/`：`PREPLACEMENT-RECEIPT.json` SHA256 `74a78fe38eb078c71c0f3288f313961dc3af4fee8cb7bd36a35dcf2a73960a99`；`PREPLACEMENT-MANIFEST.json` SHA256 `581b59ceaedea2394ebcf37324ec3fb83dadf6080a3162a9173e69428f3e5c75`。原阻断回执保留。
- 待切：节点负责人统一排窗，避开 09:15–09:35 北京时间，先验同一 UUID 精确挂在 `/data`；P11 再把单作业链接改指 `/data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`，验证 realpath、SHA 和 UID 998 的读写。失败停隔离作业，旧挂载及 UUID 恢复后才恢复旧链接。PM 裁定本轮保留新旧副本及回执，不执行回执中提到的可选删除，零清理候选。CN01 正式生产迁移仍按第 13、19 条另行报批。

以下保留初次预落位阻断记录；当前处置以上述解阻后验收为准。

- 任务 `cn02-layout/20261209/v2`：Owner 12-09 确认 CN02 特有布局，要求 PM 督办并向协调席回一次固定结果。规范 `docs/operations/cn02-storage-layout-v1.md` 的 SHA256 为 `c7354580259f10c1296d0f6a09935bdca17c26d208785fbe1d0cb0695e3483ee`，已核对。W1 独立执行，沿用 v1 已验收的 D29 同封存无发送字节对照。固定阻断回执：CN02 `/srv/quanthus/receipts/p11-cn02-layout-v2-20261209/BLOCKED-RECEIPT.json`，SHA256 `143463de52fad59579e7e55abb5dd5b52e252ca896e5aabefc3f26b2ff474664`，PM 已复算；回执位于系统盘 `/dev/vda3`。
- 现场：`/srv/quanthus-base22-data` 精确挂载 `/dev/vdb1`，UUID `e80bc995-16f9-4722-90ea-fe8b68e41474`，`nosuid,nodev,noexec`；`/data` 尚未挂载。实际运行账号 `agentdock`（UID/GID 998）；盘根 `root:root 0750` 且该账号 ACL 为 `r-x`，`quanthus` 父目录不存在，创建返回 `Permission denied`。逻辑入口未建，没有悬空链接；未改共享权限，没有复制或读写探针。
- 预落位映射（未切换）：旧样本在 `/srv/quanthus/work/p11-mvp-cn02-layout-20261209/`（隔离树约 171M，封存副本约 47M；D29 草稿、邮件包及封存 SHA 见 v1 回执）。拟只复制固定封存、已验无发送输出及必要证据，经单作业逻辑入口 `/srv/quanthus/work/p11-mvp-cn02-layout-v2-20261209` 指向现挂载 `/srv/quanthus-base22-data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`，共用挂载切换后目标为 `/data/quanthus/work/p11-mvp-cn02-layout-v2-20261209`。数据盘新增 0 字节；目标文件大小、内容 manifest、链接后实路径 UUID 和应用账号冒烟均待预落位。代码、配置、锁、当期状态及小型回执留系统盘。原件及阻断回执保留，零清理候选。
- 恢复条件：请节点负责人预建专用作业目录，目录归 `agentdock:agentdock` 独占读写（0700 或等价 ACL），盘根及共享父树只需可遍历。也可在共用窗口已核准从 `/data` 精确挂载同一 UUID 后，直接准备最终目标。盘或父树不符即停。权限到位后由 PM 让 W1 核对样本 SHA、实测字节、`realpath`、`findmnt -T`、运行账号读写与无发送消费；预落位通过才记就绪。
- 切窗与回退：节点负责人统一处理 UUID 挂载及共用依赖，避开 09:15–09:35 北京时间的日报主线；PM 督办该作业单链接切向 `/data` 并复验。不动现役 D29 路径、cron、锁、发信及新闻供给。当前无作业入口可回退；未来切窗先保留链接快照，失败停该隔离作业，只有旧挂载恢复且 UUID 复核通过才恢复旧链接，v1 原件继续可读。CN01 正式迁移按治理第 13、19 条另报 Owner，保留重叠窗口/PIT、停写排空两把锁和单一发送者要求。

## 停工状态（历史）

2026-12-08（北京时间），Owner 按第 30 条 `46dd9812` 终止舆情专家模块的推进，保留既有采集与待另行决定是否停发的当前日报。**停工，未完成五日验收。**

| 线 | 终止点与最后审计／验收 | 已交付、未关闭事项 |
|---|---|---|
| 正式日报与验收 | R4 `codex/p11-mvp-r4-structure@ddd935f9` 在 CN02 生产；独审 `525887b2` PASS；R2 `e63291ca` 仅为同封存无发送对照 | 12-08 09:29:09 正式封存，09:29:12 邮件服务接受；有总判断、四个固定视角、动态事件、硬风险置顶及观察清单折叠。只完成一次正式运行核对，实际收件时间及 Owner 业务判定未完成，不追评。市场温度缺行情、正文仍含部分流程词、已知后量子/MiniMax 冒烟仍未满足；万科展期及其他可能漏项未由 Owner 判定 |
| R5 结构调整 | `codex/p11-mvp-r5-structure@b12df522`（实现 `bcdc1ea6`）；独审 `5cc15a09` PASS，12-08 同封存影子通过 | 样张已交付，生产请示撤回，未上线；不同措辞的同事件合并仍有限，解释仍是模板句 |
| R6 / 模型解释 | `codex/p11-mvp-r6-structure@51c81e2f` 独审 `8f7f8b22` FAIL；返修 `codex/p11-mvp-r6-repair@7d5b455e` 复审 `1380a377` FAIL；窗口外改道 `codex/p11-mvp-explanation-detach@7e21f0a2` 条件通过 `af5efcdb`，共同闭包 `87da7255` 最终独审 `51bde4e2` FAIL | 保留隔离样张与失败证据，模型解释未上线；预生成工件没有绑定同一次最终封存，正式入口未核对该绑定 |
| 行情 #801 | `codex/p11-market-only-d28@252a0176` 独审 `947b5d0f` FAIL，最终 `6f547be5` 复审 `fa76f199` FAIL | 已用真实 TDX 日包核验最低行情计算；未接生产。广度与有价样本未对账、布尔指数值可误判合格；市场温度继续显示“资料不足” |
| 正文措辞 D29 | `codex/p11-mvp-reader-language-d29@5deb9bf6`；首版 `7dd16b10` 独审 `3b229173` FAIL，返修独审 `54c8ed96` PASS | 固定样张、同封存无发送对照与隔离回退演练已交付；生产请示撤回，未上线。12-08 正式邮件不回写、不补发 |
| 现有数据采集 | CN02 `quanthus-p10-forward-news-trial-c2f96fc2` 与 CN01 `quanthus-cn01-news-collect.service` 固定 `c2f96fc2`；CN01 并行第一步 PM 验收回执已留存。CN01 `astock-daily.timer`、`astock-tdx.timer` 保留既有版本和任务 | 双节点继续采集，故障走原告警。CN01 的日报封存、发信与归档迁移未执行；不再因舆情项目改造采集、迁移节点或改变任务 |

- 一次性停工核对（12-08 13:16，北京时间）：CN02 生产 Git 和 `CODE-REVISION` 均为 R4，crontab SHA256 为 `dee2023d19d2823e8033b85d9df32f066985df82dc2e748bd774167ef879bc2c`，两个滚动条目及 09:29 条目原样。两个新闻单元为 active；CN01 列有 Astock Daily 与 TDX 两个原定时器。只读核对，未改生产版本、cron、配置或目录。Owner 单独决定前保持 09:29 发信，失败不人工补发。
- 保留分支与固定提交：主线 `codex/p11-mvp`、上表各发布及候选分支、行情共同分支 `codex/p11-market-tdx-integration-d28-final@87da7255`、`codex/p11-mvp-audit@54c8ed96` 及所列审计历史、R2 `codex/p11-mvp-w1@e63291ca`。保留 PM、Worker 与审计的 Git worktree，不删分支、不清理证据。
- 保留节点证据：CN02 正式 `/srv/quanthus/p11-daily/{sealed,operator-mail}/2026-12-08/`，及 `/srv/quanthus/work/` 下的 `p11-mvp-r4-cutover-20261208/`（含正式对照、切换回执与 R2 回退副本）、`p11-mvp-r5-shadow-20261208/`、`p11-mvp-audit-r5-20261207/`、`p11-mvp-r3-structure-20261207/`（R6 首审）、`p11-mvp-r6-repair-20261208/`、`p11-mvp-audit-explanation-detach-20261208.KnebsM/`、`p11-mvp-audit-market-tdx-final-20261208.4sHteI/`、`p11-mvp-reader-language-d29-20261208/` 和 `p11-mvp-reader-language-d29-repair-20261208/`；CN01 `/srv/quanthus/receipts/p11-news-collect/`、`/srv/quanthus/work/p11-mvp-market-only-d28-20261208/audit.4iF1ep/`；OCI-US `/srv/quanthus/work/p11-mvp-market-only-d28-20261208/audit.hS11Vo/` 与 `/srv/quanthus/work/p11-mvp-market-only-d28-repair-20261208/audit.6F547be/`。保留期：本次停工不设置清理日期，保留到 Owner 单独批准清理或重启时重新明确；各采集服务原有数据保留规则不变。
- 停工时不再执行：09:15 供应核对、09:35 验收简报、实际收件追查、Owner 一行判定、日报追评、同封存影子和 DAG/Flash 对照、后续修版及审计、任何 R5/R6/行情/D29 上线或旧回退计划。`p11-mvp-daily-acceptance` 已暂停（`PAUSED`）；3 个 Worker 和 4 个审计会话已归档，原 PM 与旧 W2 维持停用。第 31 条已结束停工并恢复 09:15、09:35 核对，按需重开席位；本段仅记历史。
- 重启条件：由 Owner 明确指示，并给出新的工作范围、验收口径和授权。只询问当前生产邮件是否停发，不构成重启模块；若有单独决定，按该决定处理。

## 停工前恢复记录（历史）

以下各节保留截至 12-08 停工前的进度、曾提出的请示和核对计划，仅作存证。

- 2026-12-07 换席：现 PM `01a24e77-ac70-72d0-8a1c-d855b9811f3d`，从 `origin/codex/p11-mvp@3a350474` 接续；第 7 至 12 条已落档 `16abe19f`。原 PM 和 W2 已停用；原 worktree 保留至 MVP 结论。原 PM 未提交的 R3.3 解释层修法已被决议取代。
- 生产：Owner 已批准在 12-08 08:30 前原地切换；CN02 `/srv/quanthus/p11-daily` 于 12-08 04:16:40 北京时间切到 R4 固定头 `ddd935f9c8ae3367b0f292b9f73d2c29ef6679c4`（tree `c7ba6673b267ad4fca3cdadfc5a0ec726c0563b0`）。`CODE-REVISION` 与 `PRE-RUN.json` 的提交和 tree 绑定一致，`activate_gate` 通过；cron、control、12-08 `SESSION.json` 和滚动 `INPUTS.json` 的摘要在切换期间不变。首次 GitHub fetch 遇 TLS 中断，生产保持 R2；随后用 CN02 已从 GitHub 精确检出的隔离副本导入同一提交完成切换。回执与 R2 回退副本在 `/srv/quanthus/work/p11-mvp-r4-cutover-20261208/`。切换未执行封存或发信，待 09:29 正式运行。12-07 09:29 未封存、无发信回执，记缺失日，不追补。
- 12-08 对照准备：CN02 隔离检出 R2 `e63291ca` 于 `/srv/quanthus/work/p11-mvp-r4-cutover-20261208/r2-shadow-code`，用 12-04 正式 SEALED 做传输前 `operator_mail.build` 无发送预检，产出 EMAIL-DRAFT SHA256 `35fa88c31595166ead39787a8acd0a0b01e12caaa12f742ed3db7cd5f1225262`，未写传输回执；R5 已过审固定头 `b12df522`（tree `7502edef`）也精确检出于 `/srv/quanthus/work/p11-mvp-r5-shadow-20261208/code`。两者待 12-08 正式 SEALED 后才做新日对照，不把历史预检计为验收进度。
- R3.2 固定版本 `codex/p11-mvp-w1@1d97a6ba` 未过审；独立审计见 `codex/p11-mvp-audit@f7f9e6fb:docs/work-items/p11-mvp-audit-w1-r32-1d97a6ba.md`。历史 R2 部署申请、此前各轮证据索引保留在 `3a350474:docs/work-items/p11-mvp.md`。
- R3 结构固定头 `0299fbb2a393ba9772a48837d1801f17fe2c0c54`（tree `58242bd9c4b36df4cfab93092d9f820092a5c05b`）已由 GLM-5.4 · max 审计判定 FAIL。八项通过，两项阻断：主题族配置加入已知案例反推词；W2 路由/晋升脚本未进入封存→路由→渲染实际链路。审计记录为 `codex/p11-mvp-audit@8b8e64b3:docs/work-items/p11-mvp-audit-r3-structure-0299fbb2.md`，CN02 固定检出与生产状态均未变，生产继续 R2 `e63291ca`。
- 当前改道：不再对同一结构问题开第三轮原路线审计。下一固定版本必须删除五个案例词并恢复禁用词测试，同时把 W2 repair 逻辑作为实际调用点接入生产链路，或明确降级为未接入并停止该候选。修复完成后再以“新调用路径”作为独立固定版本申请一次审计；12-08 若仍未形成可审 R3，按第 15 条用 R2 计第一天。
- R4 修正版 `codex/p11-mvp-r4-structure@ddd935f9c8ae3367b0f292b9f73d2c29ef6679c4` 已通过 GLM-5.4 · max 独立审计，审计记录 `codex/p11-mvp-audit@525887b2:docs/work-items/p11-mvp-audit-r4-ddd935f9.md`。实现闭包 `40dcff4065914fce7103ea9ece19a3cc27d0b1f0`，tree `5d2ed65520f94dcdbfb44600b2d7e3a23717abbe`；固定头 tree `c7ba6673b267ad4fca3cdadfc5a0ec726c0563b0`。R3 两项阻断均关闭，44/44 聚焦、四天样张与入口逐字节一致。Owner 已批准并完成 CN02 原地切换；新交易日复核用正式发出的 R4 加同封存 R2 无发送对照。
- R5 固定交付已从 R4 实现闭包开工：分支头 `b12df522f4fc0ed8328feb03f1a458094cc12ad7`，实现闭包 `bcdc1ea61fa1d24c364b961b50b25e1b5ecada38`，tree `caa85fe7446277644eca9716dadf7cc123d096ba`。总判断点名最多三条不同固定视角事实；标题规范化后完全相同的一事多报合并；动态主导事件从固定视角候选排除。CN02 聚焦 48/48、sentiment 278/278、四天样张与入口逐字节一致。生产未切换，立即送独立审计。
- R5 固定版本已通过 GLM-5.4 · max 独立审计，审计记录 `codex/p11-mvp-audit@5cc15a09:docs/work-items/p11-mvp-audit-r5-b12df522.md`。固定头 tree `7502edef205dd9548b35e0a77b951752dbd82669`，实现闭包 `bcdc1ea6` tree `caa85fe7`；48/48、278/278、四天入口逐字节一致。总判断依据、同一事项合并、动态/固定去重和一句解释均通过，无窗口修复。生产仍 R2，R5 不改变第 19 条 R4 今晚原地切换范围。
- 第 20 条更正：R5 的一句解释实际仍为模板句，不能记为通过；不同措辞的同一事件也仍可能分列。下一固定版本必须接入模型解释，模型无输出标“暂缺”，并合并美国 11 月就业数据两种说法；期限 12-11 09:29。
- R6 固定交付已完成第 20 条两项：分支头 `51c81e2f8fa3b6b9c4d112e35d6cd2301d524c60`，实现闭包 `e828d4c488d5c4820dbdac4804381eea3a1b01d9`，tree `60f1dc720262b280f06bf654fda1802a5dcf85a4`。模型解释、暂缺校验和美国 11 月就业两种说法合并均已实现；CN02 聚焦 57/57、sentiment 287/287、四天入口一致。生产未切换。
- 第 27 条（`499cb05d`）：#801 继续由 P11 承接，验收期只读同一交易日已收到的合格 TDX 日包；缺包或不合格时行情显示“资料不足”，新闻供给独立。第 24、25 条的 Daily 主备和混用方案顺延至 MVP 结论后。
- 第 26 条审计存证：旧替代席未产出 R6 审计。新席 `01a25125-317f-7531-a890-80b564e42345`（GPT-6.2 Sol · xhigh）启动后完成独立审计，2026-12-08 判定 R6 `51c81e2f` / 实现 `e828d4c4` **FAIL**，记录已推送 `codex/p11-mvp-audit@8f7f8b22:docs/work-items/p11-mvp-audit-r6-51c81e2f.md`。真实发信链路没有启用解释，四天全显示“暂缺”；就业合并把 ADP／非农等不同指标及六个月均值混在一起。未申请上线。
- 审计席模型记录：Owner 在 PM 会话允许 GLM-5.3，并已手动设为 Max；该会话配置由 Owner 保留。上条记录的是按第 26 条接手并实际完成 R6 审计的独立席模型。
- `MARKET-MINIMUM-001` 适配器固定闭包 `1df751bf737c6fb6a756eac7c608aae9dff26515`（交付头 `f7e3ed90`）独立审计 **FAIL**。审计席 `01a25136-bd1b-7d51-8618-f9ce10b80e8c`（GPT-6.2 Sol · xhigh）已回传并推送审计记录 `codex/p11-mvp-audit@750218df:docs/work-items/p11-mvp-audit-market-minimum-001.md`。TDX 12-07 整包独立重算通过；混合来源可知时间回溯、主包覆盖不足不回退两项阻断。先修数据合同并完成正式入口隔离验证和独立复审，再报行情上线。
- 第 27 条返修启动存证（12-08 00:33 北京时间，`wait_threads` 均核到新回合 `active/inProgress`）：
  - `R6-REPAIR-D27`：原结构 Worker `01a24e7c-64ef-7860-b74a-994b1f6497a2`，回合 `01a2515a-297c-7413-a991-ea33f826c24c`，12-08 00:54 固定头已交付 `codex/p11-mvp-r6-repair@7d5b455ed816391b89dccdb3ab4a2e0763509254`，实现 `bacbde6b1d03d1ae4b144d79e74ea5a2894df69f`、tree `aa617a38a889a2bc58eaab558f7910b34d013eeb`，远端引用与 CN02 `/srv/quanthus/work/p11-mvp-r6-repair-20261208/code` 干净检出已核对。两项修复为 Worker 交付结论，尚未复审通过。
  - R6 复审 **FAIL**，以推送记录 `codex/p11-mvp-audit@1380a377:docs/work-items/p11-mvp-audit-r6-repair-7d5b455e.md` 为准。入口已接模型，但冷启动解释两次 33.707／58.85 秒，慢流可越过预算，非法 UTF-8 和缓存写失败会中止事实稿；相邻就业口径和观察期仍有误并。冻结这条实时解释路线，未申请上线。
  - `MARKET-TDX-REPAIR-D27`：原行情 Worker `01a25100-33d4-7223-8e49-dd8d1b0ed49c`，回合 `01a2515a-2ac1-7da1-98d4-24584564dd2d`，12-08 00:57 固定头已交付 `codex/p11-market-tdx-repair-d27@941eb88a4d88e40f435b0b65cf2a01e3b36cf69e`，实现 `227161b85dd6ab89a00387ebf5c891bac15115cb`、tree `2d643212810e51896a9916a4eef87de8f4717137`。PM 已核 GitHub 头和 OCI-US `/srv/quanthus/work/p11-mvp-market-tdx-20261208/repo` 干净检出；固定头在实现上仅追加交付说明。
  - 行情复审 **适配器限定 PASS，接入 FAIL**，以推送记录 `codex/p11-mvp-audit@926db770:docs/work-items/p11-mvp-audit-market-tdx-repair-941eb88a.md` 为准。TDX-only 删除了 Daily 相关路径；正式构建仍可能接纳旧包、因坏包中止整稿，正文丢失 UTC 标记，封存和通知器未绑定行情摘要。新实现尚无真实包重跑。
- 第 28 条（`b253f9f7`）返修存证：北京时间 12-08 01:31，两个新回合均核为 `active/inProgress`。
  - `EXPLANATION-DETACH-D28`：原结构 Worker `01a24e7c-64ef-7860-b74a-994b1f6497a2`，回合 `01a2518f-143e-7603-8f77-0e653951cace`；从已过结构审计的 R5 `bcdc1ea6` 持有正式入口的唯一写入权。09:29–09:30 正式路径不发模型请求、不等待解释、不写解释缓存；已就绪且绑定事实的工件可消费，否则“暂缺”。统计口径或观察期不明确就分开。最后一轮复审失败或 12-11 09:29 前未能上线，窗口退回已过审模板句。
  - `EXPLANATION-DETACH-D28`：原结构 Worker `01a24e7c-64ef-7860-b74a-994b1f6497a2`，回合 `01a2518f-143e-7603-8f77-0e653951cace`，12-08 01:55 固定头 `codex/p11-mvp-explanation-detach@7e21f0a29cc7df3b9d836030aec1d5dc8dc563bf`，实现 `12c344e00c1186347407efca75443f2e15958d03`、tree `f795c8962324a9c7ac55367d9dbac545e5b77630`。原独立席已复审 **PASS WITH RELEASE CONDITIONS**，审计记录 `codex/p11-mvp-audit@af5efcdb:docs/work-items/p11-mvp-audit-explanation-detach-7e21f0a.md`。正式窗口零模型 I/O，窗口外 artifact 可选消费，统计合并按指标/观察期保守拆分。放行需绑定预生成步骤、artifact 路径、结果日、SEALED 摘要、schema/policy、事实键覆盖；真实传输另行批准。行情写位可在本固定闭包上叠加。
  - `MARKET-TDX-INTEGRATION-D28`：原行情 Worker `01a25100-33d4-7223-8e49-dd8d1b0ed49c`，回合 `01a2518f-15e5-7df2-bca3-8dcff8b10544`；先准备 TDX 适配器和隔离验收等非共享改动，不另建正式入口。达到可接入状态即回 PM；先完成的一方先固定、独审、报上线，PM 将正式入口写入权和准确候选基线交给后续 Worker 叠加。目标 12-10 09:29，最晚 12-11 09:29。
  - 行情里程碑（12-08 01:49 修正固定）：`codex/p11-market-tdx-integration-d28@57056309a7f2b7afa64fea7f5e86d21109e8039b`，tree `54490008ca7267b9e57a45a82f77a4c2bf454b2a`，叠加 `f84c166a`，基底 `f7e3ed90`。PM 核 GitHub 头、OCI-US `/srv/quanthus/work/p11-mvp-market-tdx-integration-20261208/repo` 干净检出及差异；非共享层修正了未绑定 session/计划截止降级、单次读取摘要与解析、计划截止和实际封存取较早值、错日优先和五只宽基夹具。OCI-US 14/14、compileall、八用例样张通过，真实包在新代码上再生仍待授权。无正式入口改动。
  - D28 入口集成已释放：解释候选 `12c344e00` / tree `f795c896` 已通过 PASS WITH RELEASE CONDITIONS。行情 Worker `01a25100-33d4-7223-8e49-dd8d1b0ed49c` 新回合 `01a251c3-dd75-7af1-9765-75515d0fa37f` 为 `active/inProgress`，正在该基线上叠加 TDX 绑定与 artifact 绑定；最终闭包须由两席复审。
  - 最终共同闭包已固定：`codex/p11-market-tdx-integration-d28-final@87da72559519b404fb596e5fa7305bfe07479988`，tree `91aa952b049ff66e0ca4e5e4ac05e305cdae9875`，上游 `12c344e00`。正式入口已叠加 TDX 绑定与解释 artifact 绑定，最终审计席 `01a25136`（行情）和 `01a25125`（解释）均已启动复审。OCI-US 交付聚焦 80/80，真实 TDX 包在最终代码上的再生仍未授权，合成夹具与真实包证据分开保留。
  - 最终共同闭包的解释独审 **FAIL**：`codex/p11-mvp-audit@51bde4e2:docs/work-items/p11-mvp-audit-market-tdx-final-87da7255.md`。预生成脚本须等最终 SEALED 才能运行，正式入口不核对预生成回执的 SEALED SHA；旧 artifact 在行情成员改变、SEALED SHA 不同后仍被 10/10 接纳。按第 28 条第 3 项，模型解释路线退场，不再修补。共同闭包 `87da7255` 不作上线候选，保留为行情移植来源。
  - 同一共同闭包的行情独审 **FAIL**：`codex/p11-mvp-audit@dd736e71:docs/work-items/p11-mvp-audit-market-tdx-final-87da7255.md`，行情结论按原解释记录之后追加。合成封存→无发送通知器的交易日、时钟、TDX 单源、摘要、北京时间和普通异常降级已过；SHA 正确但字段类型/数值损坏仍中断整份新闻草稿，封存层重复生成同一 TDX 工件。OCI-US 聚焦 72/72、完整 sentiment 316/316；全仓与上游同为 149 项收集错误。真实 TDX 包在该闭包仍未再生。
  - `MARKET-ONLY-D28` 原行情 Worker `01a25100-33d4-7223-8e49-dd8d1b0ed49c` 的 R5 基底候选 `252a01762a1bb4c6afc8d85d27cbb55787d8a4ad`（tree `a61dfafe9b456b884ee56e5ee377468e6686ee9c`）独立复审 **FAIL**，固定记录 `codex/p11-mvp-audit@947b5d0f:docs/work-items/p11-mvp-audit-market-only-d28-252a0176.md`。TDX 单源、交易日日历/PIT、成员摘要、封存单次生成及普通坏类型降级通过；SHA 正确的 NaN/Infinity/超大成交额使正式草稿中断，部分非法数值误判 READY。CN01 在此固定版上只读再生真实 12-07 TDX 包：5,225 行、涨跌平 1,534/3,554/134、成交额约 1.574 万亿元；真实包与新闻共用的完整构建尚未验收。
  - Worker 的数值返修 `codex/p11-market-only-d28@6f547be50c5de67e06d7b5f6dace98f315acc3e7`（tree `fce6da03a965bdcccd610406463fefd52e32a4ef`）复审仍 **FAIL**，固定记录 `codex/p11-mvp-audit@fa76f199:docs/work-items/p11-mvp-audit-market-only-d28-repair-6f547be.md`。NaN/Infinity/明显越界值已仅降级行情并保留新闻草稿；广度与 `priced_rows` 不一致、负 `priced_rows`、布尔型指数值仍可误判 READY。按第 7 条同一事项连续两轮审计失败规则，已叫停原行情接入路线，不开第三轮原路线审计。Worker 丢弃未提交的第三轮修补，干净工作树停在 `6f547be5`；换路评估认为 12-10/11 前没有更短的合格路径，验收期该卡维持“资料不足”，五日结论按第 3 条证伪条件处理，生产继续 R4。
  - 审计分支以已推送记录为准，PM 看到即处置，不等回传消息。维护检查、编译、测试和项目探针仍限 CN02 或 OCI-US 隔离目录；Mac 只协调、编辑、Git、SSH。
- 并行任务：W1 `01a24bad-5758-7581-91c1-e820de73c611` 已交付 `P11/CN01-NEWS-PHASE1`。PM 复核 CN01 常驻并行采集，撤下超出第 13 条的 PDF 归档覆盖代码；修订后首轮持久化通过，完整小时对照待核。[PR #800](https://github.com/rv198-star/Quanthus/pull/800) 的节点分工已合并到 main `752ed338`，正式日报仍由 CN02 供数、封存和发信。
- 下一步：12-08 R4 正式封存按时、同封存 R2 对照和 R5 新日影子已完成，证据见每日判定。待 Owner 确认实际收件时间和一行可用性判定，并点名三件大事，逐条归因。09:35 核查无触发 R2 回退的已证实结构或发送失败；若确认未按时收件或有回退判据，按第 18、19 条处置。R5 `b12df522` 可单独报批，目标为 12-09 09:29 日报，最晚 12-09 08:30 批准才切，回退到 R4 `ddd935f9`；Owner 未批准则保持 R4。解释 D28 已按第 28 条退场，市场温度维持“资料不足”，到五日结论按第 3 条证伪。
- 第 29 条（`f9a1793f`）：12-08 已发出的 R4 正文保留原样。`P11-READER-LANGUAGE-D29` 从已过审 R5 `b12df522` 单独定版，已发原结构 Worker `01a24e7c-64ef-7860-b74a-994b1f6497a2`，沿用 SWE-2.1 席，新回合 `01a2539c-0e7f-7af0-a859-910b3cf3a321` 核为运行中；固定交付回 PM 后送独立审计。只改读者可见措辞，保留事实、来源与时点、方向、缺项、证据绑定、事件排序和结论；以 12-08 正式封存逐板块对照。目标 12-10 09:29，须独审及 Owner 另批；R5 的 12-09 09:29 切换请示照旧，措辞修复另报。
  - `P11-READER-LANGUAGE-D29` 已固定 `codex/p11-mvp-reader-language-d29@7dd16b10a0c91778509cf08166bf9c1aa190c2f3`（tree `5d3a1a330c1dab977e42ab59f76f5cb9c79c4bee`）；GitHub 与 CN02 隔离检出一致，父提交为 R5。Worker 报五天同封存正文禁词零命中、结构对照通过，12-08 正文 SHA256 `92f0dd8f2420e4388df7bdcac40b6f20988c3212f964a54a485c50e8f9178f75`，传输前构建与直接产物一致；聚焦 48/48，sentiment 278/278，`make check` 与 R5 基线均为 147 项收集错误。证据根 `/srv/quanthus/work/p11-mvp-reader-language-d29-20261208/`。独立席 `01a25136-bd1b-7d51-8618-f9ce10b80e8c` 新回合 `01a253c0-7515-7823-8b2f-33572a40d0ea` 已核为运行中，重点查“已确认事实”“证据强度居前”有无提高证据确定性，以及缺影响范围时的排序是否等价。审计结论以推送记录为准，通过后另报 Owner。
  - `7dd16b10` 独审 **FAIL**：`codex/p11-mvp-audit@3b229173:docs/work-items/p11-mvp-audit-reader-language-d29-7dd16b10.md`。同一 12-08 正式封存的构建重现、流程词清理、结构与排序等价通过；正文把媒体快讯等已判读条目写成“已确认事实”，动态卡写“证据强度居前”，而真实 171 条候选来源等级相同。审计记录的生产 R2 标注有误：PM 复核 12-08 正式 control、PRE-RUN、CN02 代码均绑定 R4 `ddd935f9`，正式正文摘要 `733f0201…` 未变。不申请本版上线。
  - 两项措辞语义阻断已交原结构 Worker 在 `7dd16b10` 上定向返修，回合 `01a253d5-9218-71c3-8c4f-d8491a6ab862` 已核为运行中。保留所有已过结构与排序；复跑真实封存的冲突、方向不明和动态卡，收到固定新头后交独审复核。R5 的独立批准范围不变。
  - 定向返修已固定 `codex/p11-mvp-reader-language-d29@5deb9bf655e793c762e8fdde4bf86da743a76487`（tree `6e19a8d1942f23ecf1f233b2648fc23dfd05eabf`），父为 `7dd16b10`。PM 已核 GitHub/CN02 绑定、12-08 正文摘要 `e5f4321b…`、流程词及两个原失败措辞零命中；同日样张仍明示万斯出口管制“多空冲突”、伊拉克原油船货“方向不明”。同一独立席回合 `01a253dc-0c56-7ab0-b620-d9c724ffba13` 已运行，宿主 turn_context 配置为 DeepSeek V4.1 Flash · xhigh（上一轮同配置）。等审计分支结论；本版未申请上线，原 R5 审批无变更。
  - 定向返修独审 **PASS**：`codex/p11-mvp-audit@54c8ed96:docs/work-items/p11-mvp-audit-reader-language-d29-repair-5deb9bf6.md`。12-08 真实封存两项原阻断关闭，R5→返修 32 个差异全为展示措辞，顺序、方向、来源、时点、风险和缺项不变；正式传输前与独立构建字节一致。聚焦 37/37、sentiment 278/278，`make check` 与 R5 基线均为 147 项收集错误；本轮未真实发信。PM 在 CN02 隔离完成 `R4 → D29 → R4`、`R5 → D29 → R5` 的切换绑定检查和还原，回执目录 `/srv/quanthus/work/p11-mvp-reader-language-d29-repair-20261208/release-preflight.JDy0lA/`。独立请示：最晚 12-10 08:30 获批，目标当天 09:29。若 12-09 正常使用 R5，从 R5 切；若当日沿用 R4 且未触发回退判据，可由 R4 直切（包含已过审的 R5 改动，须纳入本次明确批准）。只改代码、`CODE-REVISION` 与 `PRE-RUN.json` 提交绑定；保留 cron、滚动输入、control 和发信安排，失败恢复切换前版本及两份绑定，不补发。若触发第 18 条回退判据或未获本项批准则不切 D29。12-09 的 R5 原请示不变。
- `/srv/quanthus/p11-daily` 是已知遗留生产路径，MVP 结论前不新增 CN02 生产路径；规范目录映射与两项布局问题改随第 13 条第二步在 CN01 迁移时一并报 Owner。

## 目标与验收口径

每个交易日 09:30 前送达一封中文日报：总判断、四张固定视角卡、一张动态主导事件卡（无合格候选留空），系统性硬风险置顶，持仓和观察清单随后单列；无新增事件、催化或硬风险的观察标的折叠为“无重大变化”。各卡先写事实与影响范围，再写一句解释、证据等级、时间与下一观察点。正文不出现内部哈希、枚举、模型概率或交易建议，输入缺失标 `UNAVAILABLE` 或 `PARTIAL`。

新五日验收日为 12-09、12-10、12-11、12-14、12-15，12-15 收盘后给 MVP 结论，最迟不超过 12-18。12-08 只保留为历史样本，不计入窗口。Owner 已批准 R4→R5，12-09 00:36 切换完成；12-09 正式日报按 R5 计新窗口第 1 天，负责人阅读意见为“部分可用”，是否计可用日待 Owner 本人判定；简报与收件状态见每日判定记录。计数规则、至少三天可用、Owner 点名大事中无“输入里有但未入卡”均不变。每日 09:35 PM 给 Owner 一份简报，包含各板块状态、Owner 一行判定、当天最大问题、下一步修复和预计上线日。

## 产品板块进度

12-04 为已评基线，12-07 缺失；12-08 R4 栏保留历史正式日报内容，不计新窗口。R3.2/R4/R5/R6 样张列均不计作验收日；12-09 R5、12-10 D29、12-11 D29 为新窗口前三份正式日报。

| 板块 | 12-04 已评日报 | R3.2 固定样张 | R4 样张 | R5 样张 | R6 固定样张 | 12-08 正式 R4 | 12-09 正式 R5 | 12-10 正式 D29 | 12-11 正式 D29 | 最大缺口及下一步 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 宏观与政策 | 有内容待改 | 有内容待改 | 已实现 | 已实现 | 已实现 | 就绪，3 条；含政治局稳市、出口管制、社保基金投资范围 | 3 条：山东商业航天财政奖补、美国财政部长谈伊朗石油、北达科他州原油减产 | 就绪，3 条：日本央行潜在通胀与价格风险、美国对伊朗新制裁、日央行加息表态 | 就绪，3 条；含中央经济工作会议财政、货币政策及日本央行消息 | 12-10 CPI 三版在初筛被滤；PPI 快讯 5266811 在 v2.6.13 初筛被滤、v2.6.14/15 已判断但选取时落选 |
| 市场温度与宽基 | 有内容待改 | 缺数据 | 资料不足 | 资料不足 | 资料不足 | 资料不足：宽基、成交额、涨跌广度、波动代理均缺 | 资料不足：宽基、成交额、涨跌广度、波动代理均缺 | 资料不足：宽基、成交额、涨跌广度和波动代理缺合格输入 | 资料不足；五日窗口实测第 3 天 | 已触发第 3 条多数天不可用；12-14、12-15 逐日记录，12-15 结论提改定义或改输入；D32 窗口内停线。D44 隔离 dryrun 独审 PASS（`32f34361`）：候选 `ea274105`/tree `560b317c`，正例 READY、负例 UNAVAILABLE、无发送；生产未接入，上线待 Owner |
| 行业与产业链 | 有内容待改 | 有内容待改 | 已实现 | 已实现 | 已实现 | 就绪，3 条；光伏、铜锌、半导体 | 3 条：台积电、三星暂停部分先进制程车规芯片项目的两条快讯重复；美国众议院国防法案另列 | 就绪，3 条：博通财报、美国 AI 经济情报消息、惠誉 AI 融资风险 | 就绪，3 条；含碳排放双控、USDA 棉花库存报道与“人工智能+” | 等 Owner 点名后核对漏项 |
| 外部市场与跨资产 | 有内容待改 | 有内容待改 | 已实现 | 已实现 | 12-07 就业不重复 | 就绪，3 条；美国消费信贷、伊拉克原油船货、WTI | 3 条：苹果 HomeView 消息、中东油轮袭击与原油出口风险、日本防卫预算；影响对象多处笼统 | 就绪，3 条：美联储发布会开场、会前升息预期、未来路径预测；本次加息 25 个基点的结果未列 | 就绪，3 条；含加息相关表态／券商解读和现货黄金下跌 | 负责人核见加息结果已判断；主动核对判断后为何未呈现，并区分结果、预测和评论 |
| 动态主导事件 | 未实现 | 有内容待改 | 已实现 | 已实现 | 12-07 就业单列，原版误并六个月均值 | 政治局财政货币政策；主导理由误写“没有高影响晋升候选” | 10 年期国债期货主力合约续刷历史新高，报 110.36 元；多空冲突，影响全市场（沪深 300） | 摩根大通评论美联储点阵图，判偏利空，影响全市场；头卡选了评论 | 中央经济工作会议货币政策表述；与宏观固定卡同一事项、不同标题 | 首稿固定后对读同一事项是否重复占位，按封存证据看仍漏什么 |
| 硬风险 | 缺数据 | 有内容待改 | 已实现 | 已实现 | 已实现 | 硬风险清单无命中 | 无系统性硬风险列示 | 无单列系统性硬风险 | 无单列系统性硬风险 | R2 两条为普通利空；万科拟审议展期保留为漏项候选，不视为已违约 |
| 系统性硬风险置顶 | 未实现 | 未实现 | 已实现 | 已实现 | 已实现 | 置于总判断之后、固定卡之前 | 位于总判断后、固定视角前 | 总判断之后、固定视角之前 | 总判断之后、固定视角之前 | 保持硬风险单列 |
| 持仓/观察清单个股卡 | 未实现 | 未实现 | 已实现 | 已实现 | 已实现 | 已配置，折叠为“无重大变化” | 清单已配置，折叠为“无重大变化” | 已配置，折叠为“无重大变化” | 清单已配置、无条目；折叠 | 无新增事项维持折叠 |
| 总判断 | 未实现 | 有内容待改 | 偏向已给、依据待增强 | 点名三项事实和风险 | 已实现 | 偏暖：偏利好 4、偏利空 0、多空冲突 4；未点名主要事实 | 偏冷；报出 1 条偏利好、3 条偏利空、4 条多空冲突，车规芯片项目暂停重复计为利空 | 偏冷，1 利好、3 利空、3 分歧；第三项依据只是发布会开场，本次加息结果未列；重点风险为惠誉提示的 AI 融资结构变化 | 偏暖，4 利好、2 利空、1 分歧；跨卡重复占据一个独立信息位置 | 以独立事实为判断依据，复核去重、排序和可观察风险，不预设改判 |
| 一句解释 | 未实现 | 模板句 | 模板句 | 模板句 | 隔离样张模型生成，部分暂缺 | 模板句，信息增量有限 | 沿用模板句；正文含内部流程措辞，部分影响对象仅写“其他行业” | 仍为模板；影响对象有一条“其他行业”，正文共出现 5 次 | 沿用模板；10/10 个下一观察点均含同一句套话 | 对照具体观察点能否指向可跟踪对象与事实，先固定首稿再比对 |
| 正文用语自检 | — | — | 含流程词 | 含流程词 | — | 含“高材料性候选”“四维排序”“晋升候选”“入卡”“三个版本” | 未通过：正文含“高材料性候选”“三个版本”“入卡”“四维排序”等内部流程词 | 指定内部流程词、英文状态码及“已确认”“证据强度居前”零命中 | 指定内部流程词零命中；具体观察点仍待改善 | 已在正式正文核对 D29 措辞修复，后续每版继续自检 |

## 停工前 R3 交付与生产边界（历史；当前以第 31 条及检查点为准）

- 同一个固定版本覆盖封存→路由/晋升→正式渲染入口，固定视角各用自己的晋升候选；删 `global_projection.py` 等生产回落中的案例词。硬风险只收退市、停牌、重整、重大监管、重大诉讼、违约等事项；普通利空不入硬风险。动态排序保持四维。通过同一封存输入验证样张和生产入口输出一致。
- 删除数值锚点拼句；观察条件错配回落到已经审计通过的对象驱动通用句。其余通过的 R3.2 文案冻结。R3 审计门不扩展到总判断、硬风险置顶和模型解释层。R3 交付后合成下一固定版本，12-10 09:29 前上线总判断和硬风险置顶，一句解释最迟 12-11 09:29，单独走审计和 Owner 批准。
- 先写定现场失败条件。用 12-08 正式 `SEALED` 及其绑定成员做新交易日影子对照，保留输入摘要、配置、证据/PIT 边界和版本；保留输入中有但未入卡的事件分桶。DAG/Flash 结论还需同输入的完整 Flash 对照与 Owner 独立事件清单；前次 21 批中 11 批失败须补齐后再裁定。12-08 未成包则如实记录，安排下一个未经调参的真实交易日。
- 先复用现有策略、入口和对照器，删除案例词和拼句分支；新承载仅在现有入口无法保持绑定时引入，需写清冲突风险、兼容退场与同输入字节级核对。单项一个工作日无板块推进则停并换路线；同一事项连续两轮审计失败后停、换或砍。
- 节点隔离：CN02 `/srv/quanthus/work/p11-mvp-<任务>-<日期>/`，从 GitHub 固定版本检出；Mac 仅协调、读写文档、git 和 SSH。R3 部署申请按规范映射 `code/`、`config/node/cn02/`、`run/`、`logs/`、`receipts/`、`data/`，带确切 cron 差异、无发送再生校验和回退到 R2 的步骤。既有邮件凭证读取是共享遗留例外。
- 生产 cron、版本、正式邮件格式/发信、系统服务和端口、付费或新外部服务、共享文件、合并 main 均须 Owner 批准。新源接入继续冻结，只有已归因的 `NOT_IN_INPUT` 才可按第 3 条评估。
- 第 16 条内容修复只改总判断和市场温度呈现合同，不新增 provider，不把新闻映射成行情。第 18 条窗口首修增加总判断依据点名和同一事项单位置合并，照常审计和批准，窗口内修复不重置计数。下一固定版本立即开工，不等待 12-08 判定。
- #801 已转由 P11 承接，只覆盖市场温度卡最低行情事实，和 #757 全量范围分开；窗口内只读既有 TDX 日包，缺失时显示“资料不足”。
- 第 19 条今晚只允许原地代码版本切换，cron 三行、滚动输入、control 和当前生产路径不变；CN01 迁移阶段再处理规范目录、封存/发信搬迁和布局问题。
- R5 窗口版本审计只覆盖第 18 条第 3 项的总判断依据点名、同一事项单位置合并、动态/固定去重和既有解释层，生产切换仍只受第 19 条 R4 批准范围控制。
- R5 审计 PASS 后不追加窗口修复。下一验证只做 12-08 正式 SEALED 后的新日影子对照，固定提交、封存成员、topic-families 和 watchlist 必须一致，输出须与生产入口无发送模式逐字节一致。
- 第 20 条将 R5 的解释层状态改为“模板句，待模型解释”。下一固定版本复用事实字段，模型没有给出时写“暂缺”，不回落为统一模板；同时处理不同措辞同一事件的合并，生产切换范围仍不变。
- 第 28 条解释层最后一轮已在共同闭包复审 FAIL。验收窗口退回 R5 已过审模板句，原因记录为预生成工件无法在最终 SEALED 前绑定同一封存、正式入口未校验该绑定。解释相关候选保留审计引用，不进入行情版本，不再投入模型解释返修。

## 行情供给

### 第 43 条：三日归因与最小接入选项（12-11）

**结论：三份“资料不足”源自正式入口未消费行情。** R5 和 D29 的 `operator_mail.py` 先用新闻结果构卡，再把 12-07 02:10（北京时间）的静态探测（SHA256 `fdec913d96f07ed42665cf5f2e94115d0aa94e8a3a7d33e622cdc0368828b4ae`）附入邮件包。该元数据不进入市场温度卡的计算。CN01 的成功收件与 CN02 生产消费是两个独立环节。

| 日报日 → 前收盘日 | CN01 来源收件（北京时间；SUCCESS，回执与原包 SHA256 一致） | CN02 09:25 前生产消费可用性 | 正式封存采用 |
| --- | --- | --- | --- |
| 12-09 R5 `b12df522` → 12-08 | 12-08 16:23:12，`b2e9f0785b27b344f469277ff1aa304979af90942163fea16e9503f6540adf6f` | 未证实；同包有隔离验证，未见该日现役交付回执 | `c5a7d2a0…` 无 `MARKET-FACTS.json`；资料不足 |
| 12-10 D29 `5deb9bf6` → 12-09 | 12-09 16:23:12，`8063980964d71b5ec25baf68e34c244b5f662187e2d66869dcd1f8aee8d87b6b` | 未证实；未见该日现役交付回执 | `d2eafe24…` 无 `MARKET-FACTS.json`；资料不足 |
| 12-11 D29 `5deb9bf6` → 12-10 | 12-10 16:28:14，`eeabcf6c2b4683fc9a135eebff400eaaadadcd951678570e072753e80a3ed372` | 未证实；未见该日现役交付回执 | `efe97888…` 无 `MARKET-FACTS.json`；资料不足 |

证据：CN01 `/srv/quanthus/receipts/cn01-daily-collection/tdx-presence/{20261208,20261209,20261210}/` 的 `evidence.json`、`stdout.json` 与 `tdx-package.zip`；对应 Astock Daily 的三份 `package/READY` 均在，分别为 `astock-daily-20261208-manual`、`astock-daily-20261209-scheduled`、`astock-daily-20261210-scheduled`，仅作旁证，不作 TDX 回退。CN02 三日正式 `SEALED.json` 与 `EMAIL-PACKAGE.json` 均已只读核对。三天空卡不归为供应商漏采或三次拉取失败。

同一 12-08 原包经 CN02 既有 Astock 0.9.12 隔离解析及 D32 独审复算，产出五只宽基、成交额 1,557,138,509,913.65 元、涨 4,882／跌 306／平 35，快照 SHA256 `b366e406…`。D32 未上线：复审发现解析与哈希分两次读取，摘要未必绑定实际使用的记录；只验指数数量，未锁定五只指定指数身份。详见本节原终审回执。

最小选项（仅评估）：复用 CN02 既有 Astock 的 TDX 单源能力。**技术供给依赖 CN02 Astock；#801 的每日到件核验、异常处置和封存消费由 P11 PM 归口，具体执行席及现役交付路径尚未落实。** 建议以日报日 09:25 为核验时点，收一份前一完整交易日的只读行情工件与交付回执。回执记录交易日、数据口径、TDX 原包 SHA、工件 SHA、来源收件和 CN02 实际到达时间；固定五只指数身份、成交额和涨跌平字段。封存使用同一份字节解析及核 SHA，检查日期、到达时点和指数身份，并把合格成员及摘要写入当日封存。R5/D29 现役入口尚未接通；CN01 TDX/Daily 仅作本次来源核对证据。

12-15 由 P11 PM 按第 42 条提出是否保留市场温度视角定义及最小接入建议；具体执行承接、到件验核和路径由 PM 先写清，实际生产变更再另行报批。验收仍用一个未参与调整的交易日在同一正式构建入口做无发送完整 5+1，对照前收盘日期、CN02 真实到达时点、五只指数精确身份及摘要，检查正文能直接读出宽基涨跌、成交额和涨跌家数。错日、迟到、缺失、身份或摘要不符仅降级市场卡，新闻照常。三日旧报保留，本窗口 D32 维持停线。

- Owner 已将 #801 转由 P11 承接，和新闻供给分开运行。新闻仍由 CN02 正式供数、CN01 并行采集，行情线单独产出，任一路失败只影响依赖它的卡。
- 最低事实只有沪深主要宽基涨跌、成交额和涨跌广度，取封存前最近一个完整交易日的收盘，保留来源、数据时点和快照摘要。它们作为市场温度卡和总判断的背景证据，不构成事件。波动、ETF 折溢价和外部市场行情本轮不做。
- 两轮审计失败后的自写 TDX 解析器路线已退场。Owner 选择由 CN02 本地 Astock 服务通过 TDX 获取行情，Astock 0.9.12 固定版本已部署；TDX 是唯一行情来源，缺包、错日或读取失败时只令市场温度显示“资料不足”，不回退 Daily。
- CN02 隔离 smoke 经正式 Astock launcher 获取并解析真实 2026-12-08 TDX 包：包 SHA256 `b2e9f0785b27b344f469277ff1aa304979af90942163fea16e9503f6540adf6f`，`record_count=53340`、`priced_count=53023`、`received_at=2026-12-08T18:23:43.433011+00:00`；evidence SHA256 `e445473534359800fae4bc3a41aae38ebe9b0446fe4020667a0f8c9b2f04b68e`。文件位于 `/srv/quanthus/work/astock/tdx-smoke-20261209/launcher/`。这证明 Astock 获取/解析能力，不作为 P11 5+1 日报事实或生产接入验收。
- D32 独立审计 **FAIL**，固定审计摘要：CN02 `/srv/quanthus/work/p11-market-temperature-tdx-d32-20261209/audit.Jz5ZjQJo/AUDIT-RESULTS.json`（SHA256 `f3cf5afe257bb288ae3a4858a0d70c620d42b546803bce7074e838b67d6151f6`），哈希索引 `AUDIT-HASHES.json`（SHA256 `ddfb3f84e9e0d967691f1ce79d8978a2e55c45dc5a24c4fccd767432869d42ab`）。阻断：无生产合同/部署时正文不等价 R5；消费端未核验 Astock adapter receipt 中的 records SHA，记录文档的 received_at 与行情值可在原包 SHA 不变时被篡改；SEALED 未绑定 SESSION 时仍信任 previous_session。另需固定 5 个宽基是否都为 READY 硬门槛；若“5+1”要求五只全部在场，合同应为 5 并校验固定指数身份。审计其余项包括真实包计算、实际收件时间早于 09:29、四类新闻保全降级、聚焦与 sentiment 验证均通过。
- D32 CN02 验证记录：market facts 聚焦 21/21，operator/resend 22/22，sentiment 305/305（R5 同环境 278/278），compileall 通过，maintenance checks selected/executed 空；全仓 pytest 候选与 R5 基线均 147 errors 且错误清单一致。`make check` 两版均因隔离副本缺少 `origin/main` 在维护检查前退出 2。固定候选与真实包材料保留于 `/srv/quanthus/work/p11-market-temperature-tdx-d32-20261209/`。依据第 33 条，首轮 FAIL 后只允许一次定向修复；修复版复审仍 FAIL，故路线已停，不再开第三轮。生产仍 R5、“资料不足”，cron SHA256 dee2023d。
- D32 定向修复固定交付：实现/验证闭包 `codex/p11-market-tdx-d32-repair@0d0f6dba9eb481fd5982af8abd0cc77a93c4d5c3` / tree `22729ef625fbba2b42504c994c963dc45debff3d`；交付头 `a44ccbbdf16a37a25f242568a74246d0ebd5b011` / tree `ab80834afdc7a2972bcb731d57b6548c99f3844f`，差异只在交付文档。无行情成员时同 12-08 生产 SEALED 的 EMAIL-DRAFT/PACKAGE 与 R5 字节一致（`17d67fd5…e802f` / `c5aad05c…e60ad`）；adapter receipt records/received_at/raw SHA 绑定及四类篡改拒绝、SEALED SESSION members 严格绑定、五只固定指数强制门槛均通过。CN02：facts 23/23、operator/resend 24/24、sentiment 309/309，compileall/maintenance 通过；候选与 R5 全仓收集错误均 147 且清单相同。证据目录 `/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/`；真实快照 SHA256 `b366e406d9bd4a703fb69b6d7bf50725c5852239fa10e56896734664c358ab83`。修复版最终复审 FAIL（第二次），已按治理规则停线；详情与证据哈希见当前检查点，生产合同仍缺席，日报继续“资料不足”。
- `MARKET-MINIMUM-001` 的 TDX 单包证据通过独立复核：CN01 `/srv/quanthus/work/p11-mvp-market-minimum-001-20261207/isolated-output/MARKET-FACTS-20261207-tdx.json`（SHA256 `0edc2124916a825daa0d06f610eb1132c48ad4a52abc2fef90bad008e3bfce1d`）。快照含沪深涨 1,534、跌 3,554、平 134，成交额 1.574 万亿元，五只宽基齐全。审计复现目录 CN02 `/srv/quanthus/work/p11-mvp-market-minimum-001-20261207/audit-verify.M4UE0y/`；全仓 `make check` 止于 147 项测试收集错误。
- TDX 单源返修 `941eb88a` 在 OCI-US 独立复跑聚焦 14/14；全仓 `make check` 基线与实现同为 149 项收集错误、6 跳过。真实构建证伪见 `926db770`：迟到/无效输入中断构建，比较样张是第二次手动取消载入；旧日期也可显示 READY。CN01 原包只读绑定，未跨节点搬运，真实包尚未在修订版重跑。
- 第 27 条验收门：正式入口按交易日历绑定最近完整交易日，核对 TDX 包摘要、覆盖和实际收到时间；只接收封存前可见的合格数据。该快照作为市场温度卡和总判断的背景，行情缺失只影响依赖它的内容；缺包、迟到、错日或摘要错误/覆盖不足时显示“资料不足”。
- 第 28 条里程碑证据：绑定说明 `57056309:docs/work-items/p11-mvp-market-tdx-integration-d28-binding.md`。Worker 报 OCI-US 聚焦 14/14，`make check` 卡在与基线相同的 149 项收集错误。PM 对照 OCI-US 记录：valid_same_day/weekend 通过，错日单独命中 `MARKET_FACTS_MARKET_DATE_MISMATCH`，迟到和计划截止不放宽命中 `MARKET_FACTS_KNOWLEDGE_AFTER_SEAL`，全部 `news_preserved=true`，北京时间显示通过。样张仍是组件/合成证据，真实 TDX 仍只读首审证据。集成须在单次正式无发送调用验证真实新闻内容与排序，并维持绑定元数据错误不外抛、同一份字节摘要与解析、晚封存不放宽计划截止。

## 新闻供给与每日核对

- 12-07 11:08 只读复核：`quanthus-p10-forward-news-trial-c2f96fc2` 为 active/running 的临时 systemd 单元，启动于 10:54:35。代码检出为 `/srv/agentdock/quanthus-ops/p10-news-code-c2f96fc2@c2f96fc20a8984c8b434c4ada379f1a30f6b314d`；状态与产出在 `/srv/agentdock/quanthus-ops/p10-forward-news-trial-20261124/` 的 `state.sqlite3`、`runs/` 等。11:07 已有新运行目录。
- 持久化缺口 12-07 06:47:44–10:54:35；恢复首轮新增 199 条、SQLite quick_check 通过，均见决议第 12 条。缺口内新闻按实际首次可见时间记入；事故备份 `/srv/quanthus/work/p10-news-restart-20261207/`，连续正常 24 小时后再按决议删除。
- 供给读取：R2 滚动 cron 经 `config/sentiment/daily-eval/launch.py:load_p10_slot` 读取生产根 `P10-INTERFACE.json`；从锁定的 `daily-eval/code-6e089b79@6e089b79` 调 `quanthus.forward_news_window` 读取既存采集归档，按声明的起止时间从 `daily-eval/news/<日报日>/<批次>/P10-OWNER-RETURN.json` 取回执，校验日期、批次、路径和摘要后写进日报 control。12-08 目录已见 12-07 09:00、10:00、11:00 包。
- 现有工作日 heartbeat 已复核指向现 PM：09:15 查进程、最后持久运行和截至当时应有小时窗，在 09:25 冻结前登记异常；09:35 检查 09:29 封存的 `SEALED.json`、`PUBLICATION.json`、`BRIEF-CARDS.json`、邮件状态与 `TRANSPORT-RECEIPT.json`，记录版本、时间与摘要。MVP 结论后删除 heartbeat。
- 每版交付前和每天 09:35 逐段核对读者实际看到的 `EMAIL-DRAFT.md`：总判断、硬风险、四张固定视角、动态卡、持仓/观察和数据说明都查内部流程词与英文内部状态；证据只写来源、时点和分歧。只改后续版本的语言，保留同封存的事实、排序、方向和总判断；已发邮件只在本表记录，禁止回写或补发。
- CN01 `quanthus-cn01-news-collect.service` 已 active/enabled，固定版本 `c2f96fc2`，失败自动重启。两节点 `SOURCE-HOLDS.json` SHA256 相同（`754b43c6…`），巨潮暂停单继续生效。W1 交付记录有五轮采集；早期对照称覆盖了 CN02 的 48 条新浪条目，包含首次全量扫描，仅作启动旁证。
- PM 在 12-07 11:52:06 将 CN01 运行时恢复为 GitHub 固定版本原模块，移除 PDF 归档覆盖路径。原版配置 `pdf_per_run=0`，PDF 待处理，不归档、不上传；合成探针中一条待办保持未处理。校正后首轮 `20261207T035206963114Z-c19d2c54` 已持久化，新浪采集正常、SQLite quick_check 为 ok、真实 PDF 归档和云归档请求均为零。CN01 回执：`/srv/quanthus/receipts/p11-news-collect/PM-PHASE1-ACCEPTANCE-20261207.json`；旧配置和探针证据留在 `/srv/quanthus/work/p11-mvp-cn01-phase1-audit-20261207/`。
- 12-08 09:15 封存前核对：CN01、CN02 的采集单元均运行，最近持久轮次分别为 09:13:58、09:13:02（北京时间）。CN02 正式日报的 25 个输入窗口连续齐全，逐份 owner return 摘要与 control 一致，INPUTS 与 control 窗口相同，运行绑定为 R4；正式封存待 09:29。
- CN01 并行核对：首个完整小时 12-07 12:00–13:00 两边均为相同的 49 条新浪记录；截至 12-08 09:00，两边 21 个完整小时均有记录，按实际首次可见时间合计两边共见 1,826 条、CN01 独有 1 条、CN02 独有 2 条（限该时段）。保留双边差额；正式输入仍只用 CN02 的 owner return。
- 验收 heartbeat 已加入双节点条件检查。CN02 封存单元已有 3 GB 内存上限；12-08 日志只留下耗时（封存单元 10.728 秒、CPU 5.343 秒），未取得瞬态 cgroup `memory.peak`。迁移容量评估前需在封存运行时另行取实际内存峰值。
- 正文 PDF：先保留现有暂存和排队退让的上限（512 MiB 或 256 文件），把积压与归档分开记账；12-07 CN02 暂存约 12 MiB。正式归档优先保留既有内容摘要、完整读回和持久回执语义。比较原 Drive 的合规访问路径与已有可用私有归档位置；选型前不装代理、不写现用 Drive、不改变保留策略。
- 12-18 MVP 结论后再提打包、封存、发信切换申请，先给出正文 PDF 归档选择和 CN02 日报封存实际内存峰值，再核对重叠窗口、请 Owner 批准切换读取方、最后停 CN02 采集并归档。验收期间 CN02 再宕机，提前切换仍须 Owner 批准。CNBC 不续跑；P10 保留 Base 2.7 准入职责。

## 每日判定记录

| 交易日 | Owner 判定 | Owner 点名大事 | 归因/处理 | 证据 |
|---|---|---|---|---|
| 2026-12-07 | 缺失日 | — | CN02 停机，09:29 未封存、未发信；不追补 | CN02 R2 产出目录、决议第 12 条 |
| 2026-12-08（历史样本） | 不计入新窗口；历史邮件不追评 | — | R4 正式日报保留作历史样本 | 正式 `sealed/2026-12-08` 与 `operator-mail/2026-12-08/` |
| 2026-12-09 | 待 Owner 判定 | 待 Owner 点名 | 计新窗口首日；负责人阅读意见（第 35、36 条）：部分可用。行业卡第 1、3 条同一车规芯片项目暂停，总判断重复计为利空；影响对象泛化且正文仍含内部流程词。 | SEALED c5a7d2a0…，PUBLICATION 842a2de0…，DRAFT 2138f596…，PACKAGE cdb6114b…，TRANSPORT-RECEIPT 7531aa57… |
| 2026-12-10 | 待 Owner 判定 | ① 美联储正式加息 25 个基点；② 会后官方点阵图。两项回答“这次决定了什么”与“未来路径信号是什么”，不等第三项 | 第 2 天；D29 按时封存、邮件服务已接收提交，实际收件待确认。加息结果在输入且已判断，正文漏列，计为五日验收已知漏项；官方点阵对应的 2027 年预测中值（再加息 50bp）已入稿，记解读与突出不足。CPI 在三版本初筛被滤；PPI 快讯 `5266811` 在 v2.6.13 初筛被滤，在 v2.6.14/15 完成判断后于选取时落选。正式包的观察清单已配置、无条目；影响对象仍有泛化。 | SEALED d2eafe24…，PUBLICATION 251788f4…，DRAFT 6eaad251…，PACKAGE 4944eae9…，TRANSPORT-RECEIPT 90778663… |
| 2026-12-11 | 待 Owner 判定 | 待 Owner 点名 | 第 3 天；D29 09:29:11 封存，09:29:12 邮件服务接收提交，HTTP 200 / `submitted_unverified`；实际收件待确认。负责人读稿：同一政策表述重复占固定卡与动态卡，十条下一观察点均含同一句套话。市场温度“资料不足”实测第 3 天，触发第 3 条多数天不可用；新日人工整稿对照另记。 | SEALED efe97888…，PUBLICATION 1b4f7e2e…，DRAFT 46bceaf9…，PACKAGE 3fabb385…，TRANSPORT-RECEIPT 1a4b48d5… |
| 2026-12-11（D44 隔离 dryrun，不计验收） | — | — | 非正式日报；正式 seal+无发送整稿：正例 READY、负例 UNAVAILABLE，独审功能 PASS `32f34361`；生产未接入，上线待 Owner | 正例成员 `de1d96ea…`、SEALED `7ba842cc…`、DRAFT `93f92484…`、PACKAGE `2704ef96…`；负例 DRAFT `7280e00e…` 规范化同 D29 `c1f244ba…`；manifest `e37cfcdb…`/`6ffd0a14…`；sender_invoked=false、无 TRANSPORT-RECEIPT |
| 2026-12-11（CN02 迁移清理，非日报事项） | — | — | 第 46 条文档收口：run1–run5 系统盘原树与 run1 同盘备份已按白名单清理，六个路径不存在；五入口继续指向 /data；回退口径改基于现存 /data 与可查回执；审批依据为 William 主协调会话明确清理指令 | POST-CLEANUP `3456521b…`（`/srv/quanthus/receipts/cn02-cleanup-20261211/POST-CLEANUP.json`） |
| 2026-12-14 | 待 09:35 核对及 Owner 一行判定 | 待 Owner 点名 | 第 4 天，逐板块更新 | 待正式生产回执 |
| 2026-12-15 | 待 09:35 核对及 Owner 一行判定 | 待 Owner 点名 | 第 5 天；收盘后按既定条件裁定 MVP | 待正式生产回执 |

- 12-09 传输（北京时间）：09:29:07 封存，09:29:08 邮件服务接收提交，HTTP 200 / submitted_unverified，delivery_at=null；实际收件待确认。正式邮件保留，不回写、不补发。
- 12-09 PM 简报：约 15:23 北京时间在本 PM 会话补交 09:35 简报。简报中对业务判定的归属及人名显示的误报以第 36 条更正为准。
- 12-10 09:35 PM 简报（北京时间，随本 PM 会话提交）：CN02 现行 `CODE-REVISION` 为 `5deb9bf655e793c762e8fdde4bf86da743a76487`；创建会话时留下的 R5 历史标签保留，封存前实时 control 与 PRE-RUN 均指 D29。正式 `sealed/2026-12-10` 于 09:29:10.394991 封存，PUBLICATION 为 `ON_TIME`，封存摘要与发布、邮件包及传输回执一致；09:29:11 Resend HTTP 200，`submitted_unverified`，一次提交，`delivery_at=null`。收件待 Owner 确认。正式邮件保留原样。
- 新闻与缺项：封存 25/25 窗口，空窗 0、缺窗/缺槽 0。封存前 CN02 正式供给逐窗回执和 worker 结果摘要匹配；CN01 对应 25 段均有并行持久记录。CN02 09:00 窗口归 12-11，非今日日报缺项。市场温度四项行情缺输入，按原规则显示“资料不足”。
- 第 38 条更正 09:35 简报：美联储宣布加息 25 个基点于北京时间 03:00:27 已收到，三个版本均已判断，D29 正文没有这项已发生结果。外部固定卡后两条是会前预期和未来路径预测；发布会开场进入总判断，机构评论进入动态主导卡。按“输入已到、已判断、正文未列”归因，具体落在哪个选择或呈现环节待查。国内 11 月 CPI、PPI 已在输入，三个版本均被初筛滤掉，归因在初筛。两项均来自负责人核见，独立于 Owner 点名、收件与可用性判定。D29 指定流程词清理在正式稿复核通过。
- 第 39 条 Owner 点名（12-10）：在 Owner 点名栏只登记上述两项。正式加息 25bp 已输入、已判断但正文未入卡，是五日业务验收的已知漏项；会后点阵所给 2027 年预测中值（对应再加息 50bp）在正式稿中已有，记解读与突出不足。两项对应同一场 FOMC、分别回答已作决定与未来路径。独审通过的 D38-R2 在人工样张中将两项并列，区分正式决定、官方条件性预测与机构评论；样张改善另记，Owner 对正式日报的可用性判定仍待回复。
- 第 38 条后续归因更正（依据 R1、R2 独审）：正式加息结果三版本均完成判断，漏在 BRIEF 选取；CPI `5266810` 三版本在初筛滤掉，PPI `5266811` 仅 v2.6.13 在初筛滤掉，v2.6.14/15 已判断为方向不明，分别排 BRIEF 第 149/186、139/186，最终未入正文。第 38 条原文和 09:35 简报按历史保留，当前归因以本条为准。
- 下一质量交付按第 38 条检查点执行：以同一封存的无发送完整 5+1 对读 D29，先看实际政策结果和国内价格数据是否得到与证据相称的呈现，再核对计数、影响对象、具体观察点及仍存漏项。第 36 条整版继续停线；撤销 09:35 简报的 12-11／12-14 上线预估，下一份整稿是质量验证交付，不预排生产日期。若按 12-10 调整，以另一未参与调整的交易日复核；D29 继续生产，已发日报不回写、不补发，生产切换仍须独审与 Owner 单独批准。
- 12-10 固定证据（CN02 正式目录）：`SEALED.json` SHA256 `d2eafe245a39da1cefcee703e3400527beba8814d861f46cc5b09d058ea9df51`；`PUBLICATION.json` `251788f46add4c17f678ecb61ccaedd105efb5974cb34ddf08af6668385621bc`；`operator-mail/2026-12-10` 下 `EMAIL-DRAFT.md` `6eaad2511ac5208b5f2ccfcf687901ccbdc43e3dd87b4e19eb555ccd0b8e2ba6`，`EMAIL-PACKAGE.json` `4944eae94fb6fac2af8944d4dc5c1c41373c3fb70bcbf96daa09da4e204a5c35`，`TRANSPORT-RECEIPT.json` `90778663d58b8b9011d08b68a77e3ab8a417ef3573868b292815d332609caa2e`。
- 12-11 09:35 PM 简报（本会话）：D29 `5deb9bf6`，09:29:11.461469 封存、`ON_TIME`，25/25 新闻窗口均 READY，2,322 条、无空窗或缺槽。09:29:12 邮件服务接受单次提交（HTTP 200、`submitted_unverified`、`delivery_at=null`）；收件与 Owner 判定分别待回。正式包观察清单已配置且无条目。负责人确认跨卡重复与 10/10 条观察点套话；市场温度以三份正式稿触发多数天不可用。已发原稿保留；W1 独立选编的首稿固定后才对读，相关结果另记。
- 12-11 简报补记（人工对照）：正式稿固定卡与动态卡重复引用同一政策；首稿选出 CPI 公布后的跨资产变化作为独立动态主题，并写出 12 个可具体跟踪的观察点。仍有一组观察项重复，且首稿误写观察清单状态、遗漏硬风险，并混用跨日时点与行情口径，独审整体 FAIL。该日人工样张保留，不继续返修或排上线；正式邮件、实际收件与 Owner 判定继续单列。
- 12-11 固定证据（CN02 正式目录）：`sealed/2026-12-11/SEALED.json` `efe97888913ea5fecfeac7de344b328e2f07f57264a25436eac053aed7f3e1fe`；`PUBLICATION.json` `1b4f7e2e95a6ca48fd0364305c0a5051d2464cca852313ab4505fa8cab0af97d`；`operator-mail/2026-12-11/EMAIL-DRAFT.md` `46bceaf97938f28e05c98b9f26c710eeb0f74b78f9e3ee895a204bd332c849d9`，`EMAIL-PACKAGE.json` `3fabb385f6aebac2d33bac0b64e745b5d60705fd44889be7f3efdeabb433907b`，`TRANSPORT-RECEIPT.json` `1a4b48d54f9481309a8ef3b56b55fb39e3e08c5768a6f6cc42ed318597a59674`。发布、邮件包和传输回执均绑定同一封存摘要。

12-08 09:35 生产复核（北京时间）：R4 `ddd935f9` 与代码标记、PRE-RUN、control 一致；正式 `SEALED.json` SHA256 `a412b6aa030a9a6753f92e29672b6514066d41b8bb6bf77eb5a8f585bc8df9e6`，4,541 个成员全部校验一致，25 个窗口含 2 个空窗口、0 个缺失；`PUBLICATION`、邮件包和传输回执绑定同一封存。邮件回执 `submitted_unverified`，查询服务端送达返回 HTTP 401，实际收件时间由 Owner 确认。R4 无发送再生正文与邮件包均与生产逐字节一致。R2 同封存对照有 2 个就绪固定视角、无总判断；其硬风险两条是三星调整功率半导体计划、俄燃料供给紧张，属普通利空。万科拟开会审议债券展期已在 R4/JUDGED 候选池，两版本评为三级，未命中固定视角、未在 R4/R5 正文入卡；其是否属于当日重大遗漏待 Owner 判定。R4 固定视角命中候选 94 条，10 条进入正文（含动态），84 条未展示；已记作排序/容量缺口，待 Owner 点名后逐项归因，不据此调参。

12-08 R5 放行准备：`b12df522`（tree `7502edef`；独立审计 PASS `5cc15a09`）用同一正式封存、R4 同一主题族及三版同一观察清单；独立 CLI 与发送器复用的传输前构建输出 2/2 逐字节一致，均未写传输回执。总判断点名三个视角事实及半导体风险，动态事件与固定卡无同一标题重复，已纠正 R4 的动态晋升理由；政治局同一会议的稳市扩内需、财政货币政策两条不同事实仍分列。证据根 `/srv/quanthus/work/p11-mvp-r4-cutover-20261208/acceptance-20261208.lLWJOt/`；R5 隔离激活检查通过，cron 入口文件与 R4 字节一致。若批准，12-09 08:30 前只换代码、`CODE-REVISION` 和 `PRE-RUN.json` 的提交/tree 绑定；若失败，原地恢复 R4 及其两份绑定，不补发。实际收件或 Owner 反馈如触发第 18 条回退判据，先处理该判据。

12-08 正文偏离（第 29 条）：R4 正文仍出现内部流程词，R5 同日影子也含同类措辞。不会改动已发邮件；R5 `b12df522` 审计与待批准范围不变，用语修复在下一固定版另审另报。

审计失败记录：R3 `0299fbb2` 四天样张和生产入口字节一致，聚焦测试 34/34 通过；审计独立再生通过。未决事项是五个案例反推词、禁用词断言被放宽、W2 脚本无生产引用、已知案例冒烟未满足、12-08 新日影子尚未运行。审计没有批准生产切换，未改 cron、未发信。

R4 状态：`ddd935f9` 已完成第 16 条环境判断和市场温度内容修复，独立审计 PASS、Owner 批准，12-08 04:16:40 已在 CN02 原地切换。09:29 正式封存和发信仍待核对。

第 17 条处置：`ddd935f9` 已完成第 16 条修正，PM 立即交审计席；审计席必须一次性回传本 PM，会话空闲不再作为等待理由。若今晚来不及形成审计与批准，12-08 用 R2 计第一天。

R4 审计 PASS 记录：案例反推词已删除并恢复七词禁用断言；生产入口直接调用 `route_promotion.repair_promotion_pool`，四天 route/promotion 摘要绑定 SEALED 的 FORECASTS；总判断给出偏暖、偏冷或分歧，市场温度缺合格行情时显示“资料不足”，读者语言和版式通过。非阻断观察是动态卡的“无高影响晋升候选”措辞与 repair 晋升候选不完全匹配，以及偏暖判定偏乐观，交 Owner 观察。后量子/MiniMax 冒烟仍未满足，按既定规则保留为如实结果。

第 18 条处置：R4 批准范围改回 12-08 直接发 R4、同封存 R2 无发送对照、09:35 复核、失败则 12-09 回退 R2。窗口首修为总判断点名依据、同一事项单位置合并和一句解释；P10 最低行情需求已登记为 #801。

第 19 条处置：Owner 批准 CN02 `/srv/quanthus/p11-daily` 原地代码切换 `e63291ca → ddd935f9`；已切换代码及 `CODE-REVISION`、`PRE-RUN.json` 绑定，cron 三行、滚动输入与 control 原样保留。回退点为 `e63291ca`，副本与回执见检查点。规范目录迁移、control 重建和布局问题不进入本次切换，随 CN01 迁移申请处理。原计划 R6 新日影子已被第 28 条解释层退场决定取代，行情独立候选另行审计与批准。

R5 交付记录：`docs/work-items/p11-mvp-r5-delivery.md`，固定头 `b12df522`，实现闭包 `bcdc1ea6`。未决项仍是全仓既有收集错误、12-08 SEALED 未到、只做完全规范化标题合并、跨重封哈希变化、后量子/MiniMax 冒烟和行情 CURRENT 缺失。

R5 审计 PASS：四项结构要求全部成立，无剩余阻断、无需窗口修复。未决项按审计记录保留：12-08 SEALED 未到、后量子/MiniMax 冒烟未满足、行情 CURRENT 缺失、全仓既有收集错误。下一步只做新日影子对照。

第 20 条处置：R5 的结构审计结论不变，但一句解释改列为模板句待模型解释；下一固定版本处理模型解释和美国 11 月就业数据不同说法合并。原审计席 systemError，送审前先核对，失效则另起审计席。

R6 审计 FAIL：CN02 `/srv/quanthus/work/p11-mvp-r3-structure-20261207/audit-r6-run/` 上，聚焦 57/57、sentiment 287/287，隔离 direct 入口同封存及缓存 8/8 字节一致；正式发信构建参数四日解释全为“暂缺”。同一份就业发布的两种说法已合一，但错误包含独立指标。全仓 `make check` 收集阶段 147 项错误；Mac 曾启动维护与编译、pytest 因缺依赖未跑，本机尝试未计入审计。12-08 新日影子、后量子/MiniMax 冒烟和行情接入仍待验收。

R6 返修 Worker 交付证据：`7d5b455e:docs/work-items/p11-mvp-r6-repair-delivery.md`。同封存同缓存的 12-04 样张中，notifier 无发送产出与 direct 字节一致，解释 7/10，未写传输回执；12-02/03/07 历史封存缺窗，仍按现有门禁拦截。Worker 在 CN02 报聚焦 61/61、sentiment 291/291，全仓 `make check` 仍有 147 项收集错误。候选交付时 12-08 新日输入未用于调参；待复审和正式封存影子。PM 本轮只读核对 Git 和节点，固定交付外层文档有两处 EOF 空行，记为文档格式观察。

维护记录：本次仅改治理决议与状态文档，按 `docs/maintenance/lessons.md` 固定基线、只读核对节点、保留原审计与部署证据的 Git 引用。未采用原 worktree 的未提交拼句修法。

交接核对：相对 `3a350474` 只有这两份文档变化，`git diff --check` 通过；CN02 经 GitHub API 核对 `cdd983dd` 两个文档 blob 一致。CN02 整树 HTTPS 拉取报 TLS 中断，限定时间重试和 GitHub 源码归档取件超时；本轮 `make check` 未执行。R3 代码按固定版本另行验收。

节点分工 PR 验证：OCI-US、Python 3.12.3、基底 `77970e16`、候选 `d76f2aa7`。差异与维护检查通过；聚焦合同两版均 48 通过，均复现 `P10-DATA-SUPPLY-006` 缺治理行；最小环境 `make check` 两版同 148 项依赖缺失的收集错误。补依赖后的额外全量对照未完成。证据在 OCI-US `/srv/quanthus/work/p11-mvp-node-placement-20261207/`。

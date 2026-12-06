# P11 舆情专家 MVP 项目状态

状态：`ACTIVE_2026-12-06`

基线：`codex/p11-mvp@fd4ebf88`（治理约定与 2026-12-06 现状梳理）

Owner 结论期限：2026-12-18（周五）

## 目标与验收口径

MVP 每个交易日 09:30 前送达一封中文日报，内容为四个固定视角和一个动态主导事件卡。四个固定视角是宏观与政策、市场温度与宽基、行业与产业链、外部市场与跨资产。动态卡没有合格候选时留空。硬风险与持仓/观察清单单列。每张卡回答发生了什么、影响哪里、为何重要、证据多可靠、接下来看什么。邮件不暴露事件哈希、英文枚举、模型概率，也不含交易建议。输入缺失标为 `UNAVAILABLE` 或 `PARTIAL`。

W1 固定版本上线后连续 5 个交易日收集 Owner 一行判定。判定值为可用、部分可用或不可用，并记录 Owner 点名漏掉的大事。5 天中至少 3 天为可用，且 Owner 点名的大事中没有“输入里有但未入卡”的事件，MVP 通过。12-02 后量子密码公告与 MiniMax M4 在隔离回放中进入对应卡片是必要冒烟条件。

## 当前基线

- 生产 CN02 遗留链路只读观察：`/srv/agentdock/quanthus-ops/p11-759-daily-eval`，代码版本 `a9fe30f`，每日 09:29 封存并发信。
- 2026-12-04 日报已被 Owner 否决，原因包括暴露内部字段且未形成 5+1。修复版本 `1a0aa86b` 已完成隔离开发，尚未部署或复评。
- 12-04 新浪输入中已有量子/加密、MiniMax、原油、汇率等条目，部分被过滤或路由到 `TELECOM_COMPUTE` 后未晋升。该事实是 W2 归因起点。
- DAG/Flash 对照器为 `scripts/p11_dag_flash_compare.py` 与 `scripts/p11_flash_screen.py`。真实窗口对照需要固定输入、DAG route ledger 和最终 SEALED 绑定。
- 隔离运行目录统一使用 CN02 的 `/srv/quanthus/work/p11-mvp-<任务>-<日期>/`，不触碰生产目录、cron 或 P10 生产根目录。
- 执行位置约束已更新：Mac 只做协调、阅读编辑、git 提交推送和 SSH 操作，不运行代码、测试、脚本、回放、数据处理或容器，也不保留节点数据副本。CN02 负责 P11 生产与真实输入。新作业、检出、输出、日志、回执和运行状态均使用 `/srv/quanthus/` 对应目录。首次生产部署纳入规范目录迁移，旧 `/srv/agentdock/quanthus-ops/p11-759-daily-eval` 只读保留并写入回退方案。

## 产品板块进度

产品是一整份日报，“5+1”是其中的固定视角与动态卡组合。板块清单来自原始设计，Owner 可增删。状态依据最近一份真实日报，当前 12-04 样本为基线。

| 板块 | 最近一份真实日报状态 | 最大缺口 | 对应任务 |
|---|---|---|---|
| 宏观与政策 | 有内容待改 | 结构需转为中文事实、影响、重要性、证据和观察点 | W1 |
| 市场温度与宽基 | 有内容待改 | 未稳定形成独立固定视角 | W1 |
| 行业与产业链 | 有内容待改 | 产业事件被错误路由或未晋升 | W1、W2 |
| 外部市场与跨资产 | 有内容待改 | 原油、汇率等条目路由和证据呈现不足 | W1、W2 |
| 动态主导事件 | 未实现 | 没有可读的主导事件卡和留空规则 | W1、W2 |
| 硬风险 | 缺数据 | 需要单列并在输入缺失时明确标注 | W1 |
| 持仓/观察清单个股卡 | 未实现 | 当前真实样本未形成独立板块 | W1 |

W1 首个交付必须先给出包含全部板块的完整真实日报样张，缺失板块明确标出。整份日报跑通前不精修单板块，也不深挖单一数据源。W2 先按板块回答缺内容或内容错误及原因，再展开到事件明细。每项任务必须对应表中板块缺口。一个工作日内未使任何板块前进的局部工作停止并在本文件记录原因、改路线或请求 Owner 决定。

## Current recovery checkpoint

- 时间：2026-12-07，里程碑 `M12-R3.2-W1-FIXED-AUDIT-IN_PROGRESS`。
- 已完成：读取治理约定、现状梳理和维护教训；确认 `codex/p11-mvp` 从 `fd4ebf88` 起步且工作区干净；建立本状态文档。
- 已完成：提交并推送本文件，创建 W1 与 W2 独立 Codex 会话，并将第 4 条变更通知发送给两个 Worker。W1 负责先交整份可读中文日报样张，再交 5+1 固定版本、部署包与回退方案。W2 负责先按板块归因，再按四类标签归因输入内漏报并给出最小修复清单。
- 决议第 4 条已追加到治理约定并推送为 `17e41072`。W1/W2 brief 已发送，下一轮工作须遵守 Mac 不执行、CN02 隔离和整份日报优先；PM 先接收完整样张，再按板块缺口验收归因。
- 决议第 5 条已追加到治理约定并推送为 `74b871a8`。审计席已提前创建并待命，会话 `01a24bd7-e851-71e0-8af1-88be7b3008cb`，worktree `/Users/william/.codex/worktrees/f731/Quanthus`，分支 `codex/p11-mvp-audit`，模型 `auto/glm-5.4 · max`。审计席只预读固定基线，收到 PM 发来的固定版本后才开始正式审计。
- W1 固定版本已交付：`codex/p11-mvp-w1@9bb4c8c3729634d2d228dcaab9dc9e23b09e80cf`，基于 `bbb92d25`，已推送并在 CN02 隔离检出同步。CN02 样张位于 `/srv/quanthus/work/p11-mvp-w1-20261206/run3/operator-mail/{2026-12-02,2026-12-03,2026-12-04,2026-12-07}/EMAIL-DRAFT.md`，回执为 `run3/SAMPLE-RECEIPT.json`，交付记录为 `docs/work-items/p11-mvp-w1-delivery.md`。
- W1 验证：聚焦测试 17/17 通过；sentiment 单测 246/247，唯一失败为既有 `test_isolation` 基线失败；四天失败条件自动核查全部通过。未满足项已登记：12-02 量子/加密和 MiniMax 输入内漏报，宏观与市场温度多数 `UNAVAILABLE`，持仓/观察清单正式来源未配置，来源等级未知较多。上述事项交由 W2 归因和后续按板块修复，不作为 W1 版本自行补丁。
- W2 固定归因已交付：CN02 隔离根目录 `/srv/quanthus/work/p11-mvp-w2-20261206/`，对照脚本 revision `3fa63dc6b0cead70ce0280ffad89d2ac63b79840`。420 条候选、FROZEN-INPUT、route ledger、SEALED 和 25 个 owner batch 已 SHA256 绑定。21 批 Flash 中 10 成功、11 失败；有效聚类 42 个，`ROUTED_LOW_VALUE=31`、`MATCHED_BUT_NOT_CARDED=11`、`MATCHED_AND_CARDED=0`、`NOT_IN_INPUT=0`，`LINK_EVIDENCE_MISSING=0`，反向 DAG-only 为 0。独立 Owner 点名事件清单未绑定，因此证伪条件暂不判定通过。当前结论是保留 DAG，先修路由/晋升链。
- W2 板块结论：宏观与政策 2 个有效聚类均低价值路由；行业与产业链 27 个有效聚类中 20 个低价值路由、7 个匹配未入卡；外部市场与跨资产 13 个有效聚类中 9 个低价值路由、4 个匹配未入卡；市场温度与宽基本窗口无可独立审计的有效 Flash 聚类，保持 `UNAVAILABLE`。报告为 `/srv/quanthus/work/p11-mvp-w2-20261206/ATTRIBUTION-REPORT.md`。最小修复方向是保留量子/后量子/加密、能源/原油、汇率/外汇和主要指数主题，补固定视角/动态主导事件晋升条件，把 `LINK_EVIDENCE_MISSING` 设为阻断状态，并在未参与本次筛选的新交易日复评。
- W1 审计结论：固定版本 `9bb4c8c3729634d2d228dcaab9dc9e23b09e80cf` 不通过。审计席在 CN02 `/srv/quanthus/work/p11-mvp-audit-20261206/` 独立再生四天样张，哈希与交付一致，聚焦测试 17/17 通过，代码范围合规。阻断项为：12-02 量子/密码与 MiniMax 输入内入卡为 0；12-07 样张为部分输入且缺少证据强度说明；READY 未翻译；BRIEF 的 grade 未透传导致证据等级未知；动态主导事件按 model_confidence 最大值排序并排除后量子密码公告。另有未决风险：部署方案仍使用 `/srv/agentdock/`，control 文件缺失会使发信中断，owner return 路径需确认。完整审计记录位于审计席分支 `codex/p11-mvp-audit@5a7ff1ab` 的 `docs/work-items/p11-mvp-audit-w1-9bb4c8c3.md`。
- W1 第二轮固定版本已交付：`codex/p11-mvp-w1@e63291ca3949c974584cecba50946b7891cc81c0`，CN02 检出 `/srv/quanthus/work/p11-mvp-w1-r2-20261206/code`。R2 修复 READY 中文化、grade 封存透传、动态卡固定晋升规则、输入窗口证据段、首次部署 `/srv/quanthus/p11-daily/` 与 control 缺失降级。CN02 聚焦测试 22/22，通过失败条件核查四天样张全部 PASS，sentiment 全量 251/252，唯一失败为既有 `test_isolation` 基线失败。样张根目录 `/srv/quanthus/work/p11-mvp-w1-r2-20261206/run1/`，回执为 `run1/SAMPLE-RECEIPT.json`。量子/MiniMax 冒烟仍未满足，宏观与市场温度多数 `UNAVAILABLE`，持仓/观察清单未配置，归 W2 或后续产品缺口。
- W1 R2 审计已通过部署前口径：审计绑定 commit `e63291ca3949c974584cecba50946b7891cc81c0`、tree `6a209e08be056e478b4e939af1585b44dbbfae52`、CN02 检出和四天样张哈希；审计席在 `/srv/quanthus/work/p11-mvp-audit-r2-20261206/` 独立再生，带 control 与不带 control 均逐字节一致，聚焦测试 24/24 通过。量子/MiniMax 冒烟仍阻断 MVP 验收，不阻断该固定版本的部署前审计。审计完整记录位于审计席分支 `codex/p11-mvp-audit@77dd4fff` 的 `docs/work-items/p11-mvp-audit-w1-r2-e63291ca.md`。
- 下一恢复动作：等待 09:29 seal 及首个正式邮件回执，收集 Owner 每个交易日一行判定。W2 继续补齐同一新交易日的 SEALED、最终卡片和独立 Owner point-event list，复评 DAG 证伪条件。任何 CN02 运行均由 Worker 或审计席在 `/srv/quanthus/` 隔离目录完成，PM 本机不运行代码或检查。

- R2 已获 Owner 批准并于 2026-12-07 00:01 Asia/Shanghai 切换到 CN02 `/srv/quanthus/p11-daily/`。部署版本为 `e63291ca3949c974584cecba50946b7891cc81c0`，cron 三行均显式设置 `QUANTHUS_759_DAILY_ROOT=/srv/quanthus/p11-daily`，旧 `/srv/agentdock/quanthus-ops/p11-759-daily-eval` 已递归设为只读。首次 rolling 因复制配置仍绑定旧 `PRE-RUN.json` 路径而失败，已在新目录修正 `REGISTRATION/PRE-RUN/sentinels` 迁移绑定，随后 rolling 成功并生成 12-07 `INPUTS.json` 与 `TITLES.json`。部署回执为 `/srv/quanthus/receipts/p11-mvp-r2-deployment-20261207.json`，SHA256 `32d37493622c315b5e501440d40aa122f721098d5aa1efda9b06872ea293bf43`。09:29 seal 保持 cron 调度，未手动触发。
- W2 R2 固定交付已收到：隔离修复 commit `882a647177d3f29d127250874c4cd7cab5346b00`，根目录 `/srv/quanthus/work/p11-mvp-w2-r2-20261206/`。冻结 replay 的行业、外部市场与宏观板块均出现晋升路径前进，42 个 Flash 聚类仍未重新计数。全量 420 条 ledger 的隔离修复计数为 `FILTERED_LOW_VALUE=130`、`JUDGED_NOT_CARDED=9`、`PROMOTED_DYNAMIC_EVENT=20`、`PROMOTED_FIXED_VIEW=115`、`RETAINED_EVENT_POOL=146`、`LINK_EVIDENCE_MISSING=0`。新交易日复跑仍阻塞，因为 12-07 缺 `SEALED.json`、`MATTERS.json`、`BRIEF-CARDS.json` 和独立 Owner point-event list，因此尚未重新评估 DAG 证伪条件。报告为 `/srv/quanthus/work/p11-mvp-w2-r2-20261206/R2-REPAIR-REPORT.md`，回执 SHA256 `81f0512ceef5bd3edc1f86e880f3bbfe439f37236f1391164a359ee0b3f66e5f`。
- 2026-12-07 日常验收预检：截至 00:54，cron 三行仍指向 `/srv/quanthus/p11-daily`，R2 revision 为 `e63291ca`，rolling 连续成功，12-07 `INPUTS.json` 与 `TITLES.json` 已更新。09:29 seal、邮件回执和 Owner 一行判定尚未产生，当前不计入 5 个交易日验收。
- 已建立 Codex heartbeat 自动化 `p11-mvp-daily-acceptance`，每日北京时间 09:35 发起当日验收、Owner 判定收集和具备绑定时的 W2 对照，并把阶段结论写回本文件。
- 决议第 6 条已原样追加并推送为 `3c770182`。R3 主线现在推进：把 W2 路由/晋升修复集成到 W1 R2，补硬风险与动态主导事件语义，完成 CN02 隔离验证、审计和 Owner 批准，目标 12-09 09:29 前上线。R2 每日判定继续收集，但只作为反馈，不计入 R3 的 5 日总验收。
- R3 目录申请必须给出 `/srv/quanthus/p11-daily/` 到规范 `code/`、`run/<service>/`、`logs/`、`receipts/`、`data/` 的映射，规范没有位置的事项先向 Owner 要决定。邮件 env `/srv/agentdock/.config/quanthus-p10/operational-mail.env` 登记为共享遗留例外，不由 P11 迁移。
- 第 6 条之后 PM 只做协调、阅读编辑和 Git 推送，不运行 Python、测试、脚本、回放或数据处理。第 4 条前遗留的 `scripts/__pycache__` 痕迹只作记录。
- Owner 已决定：持仓/观察清单沿用现有 `watchlist.v1.json`；市场温度与宽基视角接入现有数据产品。R3 需绑定现有数据产品的输入合同和证据路径，不新增 provider，P11 不自行采集。
- 现有数据产品核对结果：CN01 `/srv/quanthus/data/daily/current` 与 `/srv/quanthus/data/dwd/daily` 只有 README/chang.log；OCI-US 仅有历史 `/srv/quanthus/data/daily/2026-12-04/2026-12-04-full-20261205T0045Z/` 包和 manifest，没有当前指针。R3 不得把历史包冒充当日输入，市场温度与宽基在没有正式当前指针时必须显式 `UNAVAILABLE` 或记录真实阻塞。
- W2 R3 固定交付已收到。由于本地 `882a647177d3f29d127250874c4cd7cab5346b00` 不存在于 GitHub，远端通过 API 重建了同内容三文件树，分支 `codex/p11-mvp-w2-r3`，commit `4d697d3cada5235275374ad8ddc83cd2d6ad6244`，tree `34ace04e4e9ec26535be88c1a889ef413ca7ad0c`，父为 GitHub main `f27c8aebec7676a33a7cd087add8fa919704d6aa`。已明确记录 SHA 差异，W1 只能从该远端 ref 集成。
- W2 R3 CN02 证据根目录 `/srv/quanthus/work/p11-mvp-w2-r3-20261207/`，报告 SHA256 `34b3b117694dcb342251f0b15ee04d80a734faacb7539d28a3a0ea38fa66f8cc`，回执 SHA256 `2b158b7dfcbd58e552e540333686a9f3fccd66ba695f092d1633e0b8f569eff6`。12-07 仍只有 INPUTS/SESSION，缺 SEALED/MATTERS/BRIEF-CARDS 和独立 Owner point-event list，未运行新日 DAG/Flash 对照，11 个 Flash 失败批未补跑。该交付可供 R3 集成，不能作为新日证伪通过。
- 缺口解释：在 12-07 09:29 前，`SEALED/MATTERS/BRIEF-CARDS` 属于尚未到封存步骤的生产产物，不能提前合成；独立 Owner point-event list 是 Owner 对“当天最重要的 3 件事”的人工输入，不由生产链路自动生成。09:29 后若前三项仍缺失才登记为 seal 故障；Owner 清单则继续作为人工验收输入请求。
- W1 R3 固定交付已收到：`codex/p11-mvp-w1@016581f0bfff68461c4cb0e997bcf93f8bba47ad`，CN02 检出同步同哈希，测试复验 30/30。W2 集成依据是 GitHub `codex/p11-mvp-w2-r3@4d697d3cada5235275374ad8ddc83cd2d6ad6244`，tree `34ace04e`，经 cherry-pick 形成 `ee2d5c11`；本地 `882a6471` 未作为集成依据。
- R3 修复内容：硬风险收窄为六类主题族；动态主导事件按影响范围、预期外程度、持续性、证据质量排序；解释层去除模板句；规则版本化到 `topic-families.v1.json`；市场温度输入合同绑定 CN01 无数据、OCI-US 只有历史 manifest 无 CURRENT 的 `UNAVAILABLE` 事实；部署申请草案已给出规范 `code/releases+current`、`run/p11-daily`、`logs`、`receipts`、`data/news` 映射。
- R3 CN02 样张根目录 `/srv/quanthus/work/p11-mvp-w1-r3-20261207/run5/`，交付记录为 `docs/work-items/p11-mvp-w1-delivery-r3.md`，四天失败条件核查全部通过。sentiment 全量 251/252 的唯一失败仍为既有 shallow clone 基线问题。量子/MiniMax 仍在 entry 层 FILTERED/MISSING，市场温度保持 `UNAVAILABLE`，固定视角仍取简报 5 卡，均待后续判定。
- R3 审计结论：固定版本 `016581f0bfff68461c4cb0e997bcf93f8bba47ad` 不通过。版本/样张绑定、硬风险语义、四维排序实现、市场温度合同事实、持仓/观察清单和部署映射通过。阻断项为：动态卡仍写 R2 旧排序文案；解释层去标题后仍是少数模板句；`global_projection.py` 与 `operator_mail.py` fallback 内嵌 MiniMax/量子/加密/密码案例词；市场温度正文泄漏节点路径、manifest、CURRENT 和英文实现字段；样张依赖 `--market-evidence` 而生产 `resend_notifier.build()` 与 cron 未传入，样张与正式邮件不一致；W2 修复脚本未进入生产封存到渲染链路。审计记录位于审计席分支 `codex/p11-mvp-audit@7794cd27` 的 `docs/work-items/p11-mvp-audit-w1-r3-016581f0.md`。
- W1 R3.1 固定版本已交付：`codex/p11-mvp-w1@48044e8c3fcab16d724f081ff36c3cdadd689bd6`，tree `2a023b95af382dd034049ea22deae8a59c555180`，CN02 检出同步同哈希，focused tests 30/30。R3.1 已删除动态卡 R2 旧排序文案，解释层改为对象/范围/条件驱动，市场温度正文只保留读者语句，回执保留内部证据，回放与 operator_mail CLI 四天输出 BYTE_IDENTICAL。W2 远端 `4d697d3c`/集成 `ee2d5c11` 随版本交付，但其生产链路生效仍待 W2 新日对照。量子/MiniMax entry FILTERED/MISSING、解释层无锚点时的泛化兜底和市场温度 `UNAVAILABLE` 仍未解决。生产切换继续禁止。
- R3.1 审计结论：`48044e8c` 不通过。版本/样张绑定、动态旧文案删除、市场温度正文脱敏、回放与生产 CLI 字节一致均通过。阻断项为：数值锚点把年份、月份、型号、区间起点误当事实；观察条件与事件类型错配；同日同方向事件仍复用逐字相同 watch 兜底；`global_projection.py` fallback 仍含 MiniMax/量子/加密/密码案例词；W2 修复仍未进入生产封存→渲染链路。完整记录位于审计席分支 `codex/p11-mvp-audit@da0b7346` 的 `docs/work-items/p11-mvp-audit-w1-r31-48044e8c.md`。
- 生产现状核对：2026-12-07 02:47 CN02 cron 三行指向 `/srv/quanthus/p11-daily`，但 `CODE-REVISION`、Git HEAD/tree 和 `DEPLOYMENT-RECEIPT.json` 均为 R2 `e63291ca`/tree `6a209e08`。R3.1 没有切入生产，R2 保持此前 Owner 批准的运行状态；当前未执行新的生产切换。
- W1 R3.2 固定交付已收到：`codex/p11-mvp-w1@1d97a6baff75a2f7d0dfc9f954587a7e13c3671d`，tree `c0f0d777d6df35a5ca9ce66d0b31b85f9eb85bc7`，CN02 检出同哈希，focused tests 30/30。数值锚点过滤、观察条件类型化和无发言人/无数值兜底均已修复，市场温度脱敏和生产入口/回放 BYTE_IDENTICAL 保持通过。样张根目录 `/srv/quanthus/work/p11-mvp-w1-r3.2-20261207/run1/`，交付记录 `docs/work-items/p11-mvp-w1-delivery-r32.md`。量子/MiniMax 冒烟和 W2 生产链路接入仍阻断，生产继续运行 R2。

## R3.2 修复边界

- W1 修正数值锚点，只接受明确的事件级数值事实，排除年份、月份、型号、区间端点、G20 等实体编号；观察条件按事件类型和对象生成，禁止同日同方向事件逐字复用泛化 watch；完成无标题/无数值事件的内容化摘要兜底。
- W2 删除生产 fallback 中案例词，移除 `REQUIRED_TOPICS` 对后量子、post-quantum、加密、rsa 等已知案例反推依赖；把主题族规则接入封存到路由/晋升再到渲染的实际调用点，提交生产引用和测试证据。离线账本变换不计为接入完成。
- R3.2 证据门：固定版本先审计，再向 Owner 申请生产切换；新日对照继续只用生产封存输入，补齐 11 个 Flash 失败批后再评估 DAG 证伪。R2 生产保持不变。

## R3.1 修复边界

- W1 修复：移除动态卡 R2 旧文案，解释层改为事件对象/影响范围/观察条件驱动的具体句子，去掉标题后仍需跨事件保持可区分；市场温度正文只保留“当日无可用的市场行情与广度数据”等读者语句，路径和英文实现字段留在回执；让生产 `resend_notifier`、`cn02-cron.sh` 与隔离回放使用同一 `market_evidence` 合同，并在 CN02 重新生成样张。
- W2 修复：把路由/晋升规则从离线 `p11_route_promotion_repair.py` 接入封存→渲染实际链路，移除生产 fallback 中由已知案例反推的 MiniMax/量子/加密/密码词；规则只能来自版本化视角×主题族配置，缺配置时按显式空规则处理。W2 需说明 12-02/MiniMax 冒烟在新链路中的结果。
- R3.1 证据门：W2 先推 GitHub 固定 ref，W1 从远端集成；CN02 `/srv/quanthus/work/` 完成生产入口和隔离回放的一致性再生，聚焦测试和禁用字段扫描通过，审计席增加语义与生产入口一致性复核。新日对照仍只用生产封存输入，缺绑定时记录阻塞。
- 三问自检：不新增模块，只删除旧 fallback 和 R2 文案，复用现有渲染入口与版本化配置。新增 `market_evidence` 必须让回放和正式入口共用同一输入合同，并用字节级样张再生验证主路径不分叉。

## PM 日常验收与任务拆解

1. 每个交易日 09:29 后核对新路径 `sealed/<日期>/SEALED.json`、`PUBLICATION.json`、`BRIEF-CARDS.json` 和 `operator-mail/<日期>/TRANSPORT-RECEIPT.json`，绑定版本、输入窗口、封存时间和邮件状态。
2. 读取整份日报，按七个板块记录内容状态、缺失板块和 Owner 点名漏报。向 Owner 请求一行“可用 / 部分可用 / 不可用 + 漏掉的大事”，收到后写入每日判定表。
3. 5 日验收从部署后的第一封完整日报开始计数。第一封完整日报和 Owner 判定是第 1 天，随后每个交易日追加一天，累计到第 5 天后作总裁定。当前 12-07 尚未到 09:29，验收尚未开始。
4. W2 下一动作绑定同一新交易日：取得 `SEALED.json`、`MATTERS.json`、`BRIEF-CARDS.json` 和独立 Owner point-event list，使用既有冻结输入、route ledger、`scripts/p11_dag_flash_compare.py` 和 `scripts/p11_flash_screen.py` 重跑一次，重新评估 DAG 证伪条件。缺任一绑定时记录阻塞，不用候选数量替代。
5. 若 Owner 点名“输入里有但未入卡”，按板块先判定是路由、晋升、排序或呈现问题，再派一项最小修复。一个工作日内板块状态没有前进就停止该项并改路线。

验收不是五天后才开始。每日节奏是：封存后立即核对完整性和版本绑定；日报到达后立即做七板块检查；当天立即记录 Owner 判定并处理漏报归因；具备完整新日绑定后立即运行 W2 对照；当天形成可用、部分可用或不可用的阶段结论。五天只用于累计这些日结论，形成总裁定。

## R3 主线与验收切换

- R3 集成目标：W1 R2 固定代码加 W2 路由/晋升修复，规则按视角和主题族表达，不反推已知案例关键词。硬风险只保留退市、停牌、重整、重大监管、重大诉讼、违约；动态主导事件按影响范围、预期外程度、持续性、证据质量排序。
- R3 证据门：W2 远端 `4d697d3c` 已作为集成依据；CN02 只用生产封存输入做 12-07 新交易日影子对照；Flash 21 批中 11 批失败必须补跑后才用于 DAG 证伪；审计同时检查内容语义。W1 R3 固定版本已交审计席，等待复审。
- R3 目录申请：继续使用现有生产根作为临时承载时，申请必须同时给出规范目录映射和 Owner 待决位置，不得自行再开顶层目录。09:29 封存保持不动。
- 验收切换：R2 日报照常收 Owner 判定并标为反馈。R3 上线后的第一份完整日报才是第 1 个正式验收日，5 日期限仍为 12-18。每日额外收集“当天最重要的 3 件事（不论日报里有没有）”。
- 待 Owner 输入：持仓/观察清单沿用已有配置或提供新清单；市场温度与宽基选择接入现有数据产品或修改视角定义。两项决定不等待新交易日数据。

## R2 部署申请（已获 Owner 批准并完成）

- 变更版本：`e63291ca3949c974584cecba50946b7891cc81c0`，审计结论为部署前通过。
- 变更内容：中文状态与证据等级渲染、封存 TITLES 绑定、固定动态卡晋升排序、输入窗口证据段、规范部署路径和 control 缺失降级。
- 首次生效位置：`/srv/quanthus/p11-daily/`。现有 `/srv/agentdock/quanthus-ops/p11-759-daily-eval` 只读保留，用作回退与历史存证。
- 切换前核对：显式设置 `QUANTHUS_759_DAILY_ROOT=/srv/quanthus/p11-daily`；确认 cron 三行切换、邮件 env 仍从 `/srv/agentdock/.config/quanthus-p10/operational-mail.env` 读取、owner return 在 seal 时刻可读；执行幂等检查。
- 回退：停止新路径任务，恢复旧路径只读代码与原生产版本 `a9fe30f`，保留新路径回执和切换记录，回退后复核邮件与 seal 状态。
- 生效时间：Owner 批准后安排下一个可控 CN02 窗口，计划 12-09 起计五个交易日验收。
- 生产限制：本申请不包含 Owner 未批准的 cron、生产代码、正式邮件格式或目录切换动作。
- 第二轮已派发：W1 修展示、grade、动态卡排序、部分窗口说明、规范部署路径和 control 缺失策略；W2 修已归因板块路由/晋升并补新交易日与独立 Owner 点名绑定。两项均沿原会话一次性固定版本或真实阻塞交付，审计席待新固定版本后复审。

## 第二轮修复边界

W1 只修展示与运行边界，交付新的固定版本和 CN02 完整样张：将 `READY` 翻译为允许的中文状态；透传并呈现证据等级；修正动态主导事件排序依据，使后量子密码等高影响输入按晋升规则进入卡片；明确 12-07 部分窗口状态；把部署计划迁移目标改为 `/srv/quanthus/`，并为缺失 control 文件提供已验证的降级或明确失败策略。W1 不逐案修改量子或 MiniMax 阈值。

W2 只修已归因的路由与晋升板块缺口：保留量子/后量子/加密、能源/原油、汇率/外汇和主要指数主题，补固定视角与动态主导事件晋升条件，保持 `LINK_EVIDENCE_MISSING` 阻断；补齐未参与本次关键词筛选的新交易日和独立 Owner 点名事件清单后复评证伪条件。W2 不新增 provider、不申请付费 key、不改生产。

三问自检：现有结构加最小展示、路由和晋升修复即可覆盖审计阻断，无需新增模块。第二轮删除 READY、未知 grade 和错误排序等旧输出路径后再加必要透传。新增的部分窗口、control 缺失和 LINK_EVIDENCE_MISSING 状态必须有明确降级或阻断行为，并用 CN02 隔离样张与新交易日复核验证主路径不退化。
- 生产边界：Owner 批准前不修改 CN02 cron、生产代码版本、正式邮件格式与发送。12-07 09:29 旧代码日报照常运行，作为样本，不计为进度。
- 若中断：先读本节，再按最后一条未完成动作恢复。负责人决议只按治理约定原文追加并提交，执行会话不联系负责人会话。

## 每日判定记录

| 交易日 | Owner 判定 | Owner 点名漏掉的大事 | 归因/处理 | 证据位置 |
|---|---|---|---|---|
| 2026-12-07 | R2 反馈待 09:29 seal；R3 正式验收未开始 | 待 Owner 提供“当天最重要的 3 件事” | R2 rolling 正常；R3 主线尚待集成、审计和批准 | CN02 `/srv/quanthus/p11-daily/sealed/` 与 `operator-mail/` |
| 2026-12-08 | 待上线后收集 | 待 Owner 提供 | 待记录 W1 固定版本首日结果 | 待补 |
| 2026-12-09 | 待上线后收集 | 待 Owner 提供 | 待记录 | 待补 |
| 2026-12-10 | 待上线后收集 | 待 Owner 提供 | 待记录 | 待补 |
| 2026-12-11 | 待上线后收集 | 待 Owner 提供 | 待记录 | 待补 |
| 2026-12-12 | 待上线后收集 | 待 Owner 提供 | 待记录，按交易日实际运行情况更新 | 待补 |

## 红线自检

| 里程碑 | 范围与权限 | 归因与证伪 | 进度与存证 | 状态 |
|---|---|---|---|---|
| M0 状态与派发 | 仅改 P11 状态和治理约定决议记录，未触碰生产；Mac 不执行 | W1/W2 brief 绑定板块缺口、5+1 缺口和已归因漏报 | 状态文档作为唯一恢复记录 | 进行中 |
| W1 固定版本 | 仅限 P11 自有目录和 CN02 `/srv/quanthus/work/` 隔离目录 | R3.2 已修数值锚点、观察条件和内容兜底；W2 生效和冒烟仍未解决 | R3.2 固定 revision、run1 样张、字节级一致证据和 30/30 checks 已交 | 待 R3.2 审计复审 |
| W2 漏报归因 | 仅读输入和自有脚本/文档范围，先按板块归因 | R3 修复脚本未进入生产链路且 fallback 含案例词 | R3 远端 ref、报告和回执已交 | R3.2 待生产接入 |
| 审计席 | 只读固定版本与样张 | `48044e8c` 复审不通过；R3.2 已提交复审 | 审计结论绑定固定版本 | R3.2 审计中 |
| Owner 批准与上线 | R2 已获 Owner 批准并部署；R3.2 需新审计和 Owner 批准 | R3.1 内容语义和 W2 生产接入未通过 | R2 回执已留存；R3.2 申请待生成 | R3.2 待修复 |
| 5 个交易日验收 | 生产切换仍受 Owner 批准边界约束 | 每日收集 Owner 判定，按 3/5 与漏入卡条件裁定 | 每日记录留在本文件，结果至 2026-12-18 | 待上线后 |

## 任务交接索引

- W1：会话 `01a24bad-5758-7581-91c1-e820de73c611`，worktree `/Users/william/.codex/worktrees/5596/Quanthus`，分支 `codex/p11-mvp-w1`，模型 `devin/swe-2-1 · high`。已交付 R2 固定版本 `e63291ca3949c974584cecba50946b7891cc81c0`；R3 集成任务待派发。
- W2：会话 `01a24bae-058c-7e43-bacb-25aa91292c97`，worktree `/Users/william/.codex/worktrees/b68b/Quanthus`，分支 `codex/p11-mvp-w2`，模型 `auto/gpt-6.2-sol · high`。已交付 R2 路由/晋升修复 `882a6471`；R3 GitHub 集成、新日复评和 Flash 失败批补跑待派发；不接触生产切换。
- 审计席：已完成 `e63291ca` 独立复审并通过部署前口径，只审查 PM 发来的固定版本与样张，不读取 W1 会话或中间提交，不修改实现。

## 维护方法记录

本次为状态文档与派发协调任务，采用 `docs/maintenance/lessons.md` 的“先读原权威、按场景保留恢复记录、精确绑定基线”方法。实际动作是先读取治理约定和现状梳理，固定基线 `fd4ebf88`，把恢复点、交付边界和下一动作写入本文件。未运行远程重任务，额外成本为一次仓内文档核对。

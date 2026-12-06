# P11 MVP W1 第三轮（R3）交付证据与恢复记录（2026-12-07）

状态：DELIVERED-2026-12-07-R3
轮次：W1 R3 集成交付；接收者：PM；授权来源：PM R3 派发与负责人决议第 6 条
固定版本：codex/p11-mvp-w1 @ 交付消息中的提交哈希（本文件随该提交入库）

## R3 变更清单

1. W2 集成：远端 codex/p11-mvp-w2-r3 的 4d697d3cada5235275374ad8ddc83cd2d6ad6244
   （tree 34ace04e4e9ec26535be88c1a889ef413ca7ad0c）以 cherry-pick 集成为 ee2d5c11。
   注意：882a6471 不存在于 GitHub，不作为集成依据；W2 新日对照仍因缺
   SEALED/MATTERS/BRIEF-CARDS/Owner list 阻塞，不作为新日通过。
2. 硬风险收窄：只收退市、停牌、重整、重大监管、重大诉讼、违约类事项
   （版本化主题族 config/sentiment/topic-families.v1.json hard_risk_families），
   偏利空宏观条目不再进硬风险；无版本化配置时 fail closed 为空。
3. 动态主导事件排序改为四维：影响范围（全市场优先）、预期外程度（ordinal）、
   持续性（文档数）、证据质量（official/attributed），不按方向与时间排；
   宽基以 000300.SH/BROAD_MARKET 判定；test_dynamic_ranking_never_uses_direction_or_recency 锁定。
4. 解释层去模板："为何重要""接下来看什么"按事件标题与影响对象生成，
   同日不同事件文案不同（样张核查 uniq-why 全不同）；残留的结构性模板化列为后续缺口。
5. 路由规则版本化到 config/sentiment/topic-families.v1.json（视角×主题族），
   不含后量子密码/MiniMax 案例反推关键词（test_no_case_derived_keywords_in_topic_config 锁定）。
6. 市场温度输入合同 config/sentiment/market-data-input.v1.json：
   当日无现有数据产品时显式 UNAVAILABLE 并绑定中文探测证据（路径、manifest、缺失 CURRENT）。
7. 部署申请草案 docs/design/p11-mvp-deployment-application-r3.md：
   规范映射 code/releases+current、run/p11-daily、logs、receipts、data/news；
   规范无明确位置的两项标为 Owner 待决。

## 市场温度探测证据（2026-12-07，只读）

- CN01:/srv/quanthus/data/daily/current/ 与 /srv/quanthus/data/dwd/daily/ 仅有
  README.md/chang.log，无可消费数据。
- OCI-US:/srv/quanthus/data/daily/2026-12-04/2026-12-04-full-20261205T0045Z/
  历史包存在，manifest.json sha256 3daaf4a21a47d80afb8ce540318d968d04819f91d280d1fd1bd81c460d1ff95b，
  但 /srv/quanthus/data/daily 无 CURRENT 指针，不能作为当日输入。
- 证据文件：/srv/quanthus/work/p11-mvp-w1-r3-20261207/market-data-evidence.json，
  正文渲染只展示截断摘要（前 16 位），完整哈希留证据文件。

## 样张与验证（CN02，全部在 /srv/quanthus/work/p11-mvp-w1-r3-20261207/）

- 生成命令：cd /srv/quanthus/work/p11-mvp-w1-r3-20261207/code && PYTHONPATH=src python3
  scripts/p11_isolated_sample.py --code-root .../code --production
  /srv/agentdock/quanthus-ops/p11-759-daily-eval/sealed --control-dir .../control
  --work .../run5 --days 2026-12-02 2026-12-03 2026-12-04 2026-12-07 --watchlist .../watchlist.v1.json
- 草稿 SHA256（完整 64 位）：
  2026-12-02 8f3173ed8ef594e8c04ec416f91a55cdc5df01d77790a4453761421b4415c2b8
  2026-12-03 74e45e86bbd02bdfda5c3eb321760e27846fe94f820585ad0ca319cd10b852e2
  2026-12-04 48e913268c5829db4f63575dc0800ae639338f28745fd06c2205a721fd34dede
  2026-12-07 0f5d819b3c6b8a709f934dda07a2e1aa72fd1fe3400cc7dd43ae14a11fb8be57
- 失败条件逐日自动核查四天全部 PASS（含第三轮新增的硬风险语义、排序、去模板、
  主题族、市场证据各项）。
- 聚焦测试 30/30 通过（operator_mail、global_projection、resend_notifier、
  p11_route_promotion_repair）；sentiment 全量 251/252，
  唯一失败 test_isolation 为既有基线失败（shallow 隔离克隆缺主干外 manifest 历史）。
- 影子对照：12-04 生产实发旧邮件为事件哈希+英文枚举+裸概率格式
  （/srv/agentdock/.../operator-mail/2026-12-04/EMAIL-DRAFT.md），
  R3 同输入渲染为中文 5+1 全板块版式；12-07 生产封存 09:29 前尚未发生，
  新日对照需等封存后补做，不作为本轮通过依据。

## 未满足项与未决风险

1. 冒烟仍未满足：12-02 量子（9 条在输入）与 MiniMax 未入卡——在 entry 层
   FILTERED/MISSING，未进入 ordinal-3 判定；W2 修复作用在 DAG 路由账本层，
   与生产封存管线的 entry 过滤是两个环节，修复集成后的链路归因仍需 W2 的
   新日对照（当前阻塞）。W1 未逐案修补。
2. 市场温度 UNAVAILABLE 是事实状态非排版缺陷；是否修改视角定义由 Owner 决定。
3. 解释层仍有结构性模板骨架（句式固定、事件内容嵌入），完全内容化需要事件级
   摘要能力，列为 R3 后第一优先候选，等 Owner 对解释层的判定。
4. 固定视角仍只取简报 5 卡（未扩池）；宏观政策 12-04 已就绪但 12-02/03/07 仍
   多数 UNAVAILABLE，受输入与晋升覆盖约束。
5. 部署申请中两项 Owner 待决：code/current 软链接多服务归属规则、sealed work
   明细保留策略。

## 后续由 PM 接管的动作

1. 固定版本与 run5 样张交审计席复审（含内容语义核对）。
2. 12-07 09:29 生产封存后补新日影子对照，再请 Owner 批准部署
   （目标 12-09 09:29 前上线）。
3. W1 停止待命，不联系审计席或 Owner。

## 恢复动作

读本文件；分支 codex/p11-mvp-w1 固定于交付消息哈希；
CN02 /srv/quanthus/work/p11-mvp-w1-r3-20261207/ 保留全部证据（run5 样张、
market-data-evidence.json、logs、SAMPLE-RECEIPT）。


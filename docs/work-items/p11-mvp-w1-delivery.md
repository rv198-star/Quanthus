# P11 MVP W1 交付证据与恢复记录（2026-12-06）

状态：DELIVERED-2026-12-06
轮次：W1 第一轮交付；接收者：PM；授权来源：PM 首个 brief 与负责人决议第 3、4 条
目标版本：codex/p11-mvp-w1 分支固定提交（交付时 HEAD，见下）

## 交付物

1. 固定版本：分支 codex/p11-mvp-w1，基于主干 bbb92d25（含决议第 4 条）。
   最终提交哈希以本文件同一 commit 的 git 记录为准；交付消息中的哈希一致。
2. 中文 5+1 邮件渲染：config/sentiment/daily-eval/operator_mail.py（schema v2）、
   src/quanthus/sentiment/global_projection.py、config/sentiment/watchlist.v1.json、
   config/sentiment/daily-eval/resend_notifier.py 与 cn02-cron.sh 的 control/watchlist 传参。
3. 隔离回放驱动：scripts/p11_isolated_sample.py。
4. 运行前冻结的失败条件：docs/work-items/p11-mvp-w1-sample-failure-conditions.md。
5. 部署包与回退方案：docs/design/p11-mvp-deployment-plan.md。
6. 四天真实输入完整样张（CN02，未在 Mac 留存副本）：
   /srv/quanthus/work/p11-mvp-w1-20261206/run3/operator-mail/<日期>/EMAIL-DRAFT.md，
   日期为 2026-12-02、2026-12-03、2026-12-04、2026-12-07。

## 生成命令（CN02，可复现）

cd /srv/quanthus/work/p11-mvp-w1-20261206/code
PYTHONPATH=src python3 scripts/p11_isolated_sample.py \
  --code-root /srv/quanthus/work/p11-mvp-w1-20261206/code \
  --production /srv/agentdock/quanthus-ops/p11-759-daily-eval/sealed \
  --control-dir /srv/quanthus/work/p11-mvp-w1-20261206/control \
  --work /srv/quanthus/work/p11-mvp-w1-20261206/run3 \
  --days 2026-12-02 2026-12-03 2026-12-04 2026-12-07 \
  --watchlist /srv/quanthus/work/p11-mvp-w1-20261206/code/config/sentiment/watchlist.v1.json

12-02 与 12-07 生产未封存，驱动在隔离副本中确定性补封（复用既有 CARD.json，
无模型调用）；两日 publication 为 LATE 是重放时间戳的正常结果。
输入/输出路径、时间戳与逐文件 SHA256 见 run3/SAMPLE-RECEIPT.json。

## 验证结果（均在 CN02 固定提交上执行）

- 聚焦测试：test_operator_mail + test_global_projection + test_resend_notifier，17/17 通过。
- 全量 sentiment 单测：246/247 通过。唯一失败
  test_isolation.py::test_existing_release_rejects_sentiment_semantic_root
  属既有基线失败：隔离克隆缺少主干之外的 manifest 历史对象（2c1a5599 在其他分支），
  与本次改动无关；该测试在非 shallow 完整克隆中需要补全 manifest 历史。
- 失败条件核查（逐日自动检查）：四天全部 PASS——固定视角、动态卡槽、硬风险、
  持仓/观察板块齐全；无 64 位哈希、英文枚举、概率数值、交易建议；标题缺失 0。
- Mac 侧未运行任何代码、测试或数据处理；编辑与 git 对象收发在 Mac，
  计算执行全部在 CN02。Mac 上早期误留的 INPUTS 副本已彻底清除（无残留）。

## 未满足项与未决风险

1. 冒烟条件未满足：12-02 输入中量子相关事件 9 条（含 Anthropic 后量子、IBM 量子风险）
   全部未入卡（MATCHED_BUT_NOT_CARDED 或未过初筛），MiniMax 亦未入卡。
   这是路由/晋升层漏报，归 W2 归因清单，W1 未逐案修补阈值。
2. 宏观与政策、市场温度两视角在四天内多数 UNAVAILABLE：既有入卡事件几乎不涉及
   国内宏观政策与市场温度；这不是排版缺口，而是输入/晋升覆盖缺口，对应证伪条件 1
   的观察素材，交由 PM 按真实交易日验收裁定。
3. 视角归属是确定性关键词近似：半导体国际新闻归行业、美联储归外部市场的样例
   已验证；归属偏差需 W2/第二轮按归因修正，不改排版逐案应对。
4. 持仓/观察清单未配置正式来源，板块以未配置呈现；属 Owner 决策项。
5. 证据可靠性中"来源等级未知"普遍：BRIEF 卡片未携带 grade 字段，
   可在第二轮把 grade 透传入简报卡（小改动，归第二轮）。

## 后续由 PM 接管的动作

1. 按治理约定创建只读审计席，审查固定版本与 run3 样张。
2. 审计通过后向 Owner 提交部署申请（docs/design/p11-mvp-deployment-plan.md）。
3. Owner 批准后按部署包切换生产，12-09 起计 5 个交易日判定。
4. W2 归因结果决定第二轮（路由/晋升修复或 Pulse 渠道接入），W1 已停止待命。

## 恢复动作（若本会话中断）

读本文件与 p11-mvp.md 的 checkpoint；分支 codex/p11-mvp-w1 保持不动；
CN02 /srv/quanthus/work/p11-mvp-w1-20261206/ 保留全部证据；
等待 PM 新消息再继续，不主动联系负责人会话。


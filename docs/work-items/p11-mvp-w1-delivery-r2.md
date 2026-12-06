# P11 MVP W1 第二轮交付证据与恢复记录（2026-12-06，R2）

状态：DELIVERED-2026-12-06-R2
轮次：W1 第二轮修复交付；接收者：PM；授权来源：PM 第二轮派发（依据审计席对 9bb4c8c3 的不通过结论）
目标版本：codex/p11-mvp-w1 @ 交付消息中的最终提交哈希（本文件随该提交一并入库，
代码与测试证据在 157e08872d3dedc1fb767e7e060c71684d2e9b66 上验证，
两提交之间仅有本文档差异）

## 第二轮关闭的缺口

1. READY 不再出现在正文：就绪视角只显示中文"就绪"，UNAVAILABLE/PARTIAL 为唯一英文缺失标记。
2. 证据等级透传：TITLES.json 在输入准入时写入封存目录并纳入 SEALED members 绑定，
   渲染只依赖封存包内的 digest 校验副本；official/attributed 映射为"官方或一手披露"/
   "媒体署名快讯"，"来源等级未知"从正文消除（保留 UNGRADED 内部兜底）。
3. 动态主导事件改用 ordinal-3 高影响晋升池，固定晋升规则写定并测试：
   方向已判定优先、全市场影响优先、证据首见时间晚者优先、事件编号字典序兜底；
   不再读取 model_confidence/joint_probability。测试 test_dynamic_lead_uses_promotion_rule_not_model_confidence 锁定该语义。
4. 输入窗口证据单列：已准入/空窗口/缺失窗口段逐段列出，给出完整/部分/不足证据强度结论。
5. 部署计划改为首次生产部署直接使用 /srv/quanthus/p11-daily/，旧 /srv/agentdock 目录
   只读保留作回退；control 缺失时经 TITLES.json 正常降级、无 TITLES.json 时显式标
   "标题缺失"不静默编造；owner return 路径 seal 时刻可读性列入部署前验证。

## 生成命令（CN02，可复现）

cd /srv/quanthus/work/p11-mvp-w1-r2-20261206/code
PYTHONPATH=src python3 scripts/p11_isolated_sample.py \
  --code-root /srv/quanthus/work/p11-mvp-w1-r2-20261206/code \
  --production /srv/agentdock/quanthus-ops/p11-759-daily-eval/sealed \
  --control-dir /srv/quanthus/work/p11-mvp-w1-r2-20261206/control \
  --work /srv/quanthus/work/p11-mvp-w1-r2-20261206/run1 \
  --days 2026-12-02 2026-12-03 2026-12-04 2026-12-07 \
  --watchlist /srv/quanthus/work/p11-mvp-w1-r2-20261206/code/config/sentiment/watchlist.v1.json

样张与逐日 SHA256：/srv/quanthus/work/p11-mvp-w1-r2-20261206/run1/，
SAMPLE-RECEIPT.json 含输入/输出路径、时间戳、resealed 标记。草稿 SHA256 前 16 位：
12-02 ab8033c112f98a33、12-03 acce9d1c5b32725b、12-04 35fa88c31595166e、12-07 931036888a9e092d。

## 验证结果（CN02 固定提交 157e0887）

- 聚焦测试 22/22 通过（operator_mail、global_projection、resend_notifier）。
- sentiment 全量 251/252；唯一失败 test_isolation 仍为既有基线失败
  （隔离克隆缺主干外 manifest 历史对象，与本次改动无关）。
- 失败条件逐日自动核查四天全部 PASS：板块齐全、无 READY 英文状态、无来源等级未知、
  无英文枚举/哈希/交易建议、窗口证据段在位、标题缺失 0。
- 动态主导事件四天全部来自 high_impact_pool（ordinal-3 晋升池），
  12-02 为美债收益率突破 5%、12-03 为霍尔木兹油轮触雷、12-04 为 IDC 手机出货预期、
  12-07 为特朗普芯片产业政策表述，均按写定规则选出。

## 未满足项与未决风险

1. 量子/MiniMax 冒烟仍未满足：量子事件在 12-02 输入中存在但被 entry 层 FILTERED
   （ordinal 0/1）或 MISSING，未进入 ordinal-3 判定，任何展示层晋升规则都无法改变
   这一事实；归 W2 路由/晋升归因，W1 未逐案修补。
2. 宏观与政策、市场温度两视角仍多数 UNAVAILABLE（输入覆盖缺口）；持仓/观察清单
   未配置；视角归属仍为关键词近似——均为第一轮已记录项，性质未变。
3. ordinal-3 晋升池规模小（每日 5-10 条），若某日为空的边界已由 brief_fallback
   与空动态槽覆盖并测试；真实交易日上该路径尚未触发。
4. 固定视角仍只取简报 5 卡（未扩池），第二轮聚焦审计点名缺口，扩池归后续轮次评估。

## 后续由 PM 接管的动作

1. 将交付消息中的固定版本与 run1 样张交审计席复审。
2. 审计通过后按 docs/design/p11-mvp-deployment-plan.md（R2 版）向 Owner 申请部署。
3. W1 停止待命，不联系审计席或 Owner，等待 PM 新消息。

## 恢复动作

读本文件与 p11-mvp.md checkpoint；分支 codex/p11-mvp-w1 固定于交付消息中的提交；
CN02 /srv/quanthus/work/p11-mvp-w1-r2-20261206/ 保留全部证据。


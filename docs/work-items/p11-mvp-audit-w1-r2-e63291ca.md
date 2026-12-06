# P11 MVP 审计记录：W1 R2 固定版本 e63291ca

状态：`AUDITED_2026-12-06-R2`，结论：**通过（部署前审计口径），附三项未阻断的记录项**。
接收者：PM（会话 `01a24ba7-1e92-7570-bc7d-b26318d44ae9`）。本席未部署、未改 cron、未改生产、未联系 Owner。

## 被审对象与绑定

- commit：`e63291ca3949c974584cecba50946b7891cc81c0`（codex/p11-mvp-w1），tree `6a209e08be056e478b4e939af1585b44dbbfae52`。
- 可执行闭包验证提交 `157e0887` 是其直接父提交；`157e0887..e63291ca` 只增加
  `docs/work-items/p11-mvp-w1-delivery-r2.md`。相对 R1 `9bb4c8c3` 改动 8 个文件，全部在 P11 自有目录。
- 节点：CN02。隔离检出 `/srv/quanthus/work/p11-mvp-w1-r2-20261206/code` 的 HEAD 与 tree 等于被审值，工作树干净。
- 样张：`/srv/quanthus/work/p11-mvp-w1-r2-20261206/run1/operator-mail/<日期>/EMAIL-DRAFT.md`，
  日期 2026-12-02 / 03 / 04 / 07；回执 `run1/SAMPLE-RECEIPT.json`。
- 审计作业目录：`/srv/quanthus/work/p11-mvp-audit-r2-20261206/`（`audit_sample_checks.py`、`sample-checks.json`、
  `regenerate-check.json`、`regen/`、`regen-nocontrol/`）。Mac 未运行任何代码或测试。

样张 SHA256（EMAIL-DRAFT.md，与回执一致，并由本席独立再生后逐字节相同）：

| 日期 | SHA256 | SEALED.json |
|---|---|---|
| 2026-12-02 | `ab8033c112f98a334ccd44c2bd7734f971c0c2e6f34fa94b5f1f9cad8e7ce5de` | `efe9a043df70ee9af628c2ce5478acda520b160e0dfdf1332d02227ac2284b1a` |
| 2026-12-03 | `acce9d1c5b32725b3b07b0d3bad71f2d43825b61858a7b753fa236cb79e38f5c` | `4319661bfaa3e344477859e0fdc56d3b26c4119a35444a8f7eacbf5dfbe32832` |
| 2026-12-04 | `35fa88c31595166ead39787a8acd0a0b01e12caaa12f742ed3db7cd5f1225262` | `e14fabdc1e20669dd6cbef4b4f90a07ba93350e136f6f462c699983b347429b7` |
| 2026-12-07 | `931036888a9e092d40bd9e08dd57f631209c21a738827667f259e955407bd564` | `a31daf4affebb55823f01ac253318a5e6a6608cfd9cf1d5ca5297d8445351693` |

独立再生：用固定提交的 `operator_mail.build` 从 run1 封存副本再生四天草稿与包，带 `--control` 与
不带 `--control` 两种调用均与交付样张逐字节相同；封存副本未改动。

## 逐项复核结果

### 1. READY 消除、英文缺失标记唯一（通过）

四天正文英文枚举扫描只剩 `UNAVAILABLE`；`PARTIAL` 四天未触发（市场温度视角因无事件直接 UNAVAILABLE）。
板块行改为“状态：就绪”，摘要行同为中文。无 `READY`、无 `official/attributed/UNGRADED` 泄漏。

### 2. TITLES.json 与证据等级（通过，附一项边界记录）

- 已绑定日（12-02、12-07，隔离补封）：`SEALED.members[TITLES.json]` 与实际摘要一致；`FORECASTS.json` 也已纳入 members 并在渲染前校验。
- 本席对绑定型 TITLES 做篡改测试，`operator_mail.build` 抛 `TITLES_DIGEST_MISMATCH`，拒绝生效。
- 证据等级：四天所有入卡事件与动态卡的“证据多可靠”均为“媒体署名快讯”（owner return 行只有 `sina-7x24` 的
  `flash-news-fulltext`，没有 `grade` 字段，无 `announcement-extracted-markdown`，所以全部归为 attributed）。
  正文“来源等级未知”出现 0 次。R1 的“五问未答”已关闭。
- control 缺失降级：带 TITLES 时渲染不读取 control；无 TITLES 且无 control 时正常完成，`title_missing_count=5`，
  相应位置标“标题缺失”，不抛异常。R1 的“control 缺失中断发信”风险已关闭。
- 边界记录：12-03、12-04 是旧代码封存的历史包，其 `TITLES.json` 由回放脚本在封存后补写，不在 `SEALED.members` 内。
  `load_sealed_titles` 对无绑定的 TITLES 直接读取，本席篡改该文件会被接受。该路径只用于历史回放样张；
  新生产链路 `_live` 在准入时写 TITLES、`seal()` 在封存时把它纳入 members，故新封存包不受影响。

### 3. 动态主导事件固定晋升规则（通过）

- 池来源：`FORECASTS.json` 中 `state == JUDGED` 且 `ordinal == 3` 的行，三版本合并为 dynamic_pool。
- 排序 `rank_key` 只用：方向是否已判定、是否全市场影响、证据首见时间（倒序）、事件编号字典序。
  `global_projection.py` 已无 `_max_probability`，不读取 `model_confidence`/`joint_probability`。
- 四天动态卡 `promotion_source` 均为 `high_impact_pool`：12-02 美债 10 年收益率突破 5%；12-03 霍尔木兹油轮触雷；
  12-04 IDC 手机出货预期；12-07 特朗普芯片产业政策表述。`why_matters` 写明来自晋升池及规则。
- 晋升池规模：v2.6.13 为 1/2/4/3 条，v2.6.14 为 7/3/5/10 条，v2.6.15 为 7/3/5/10 条。

### 4. 输入窗口证据段与绑定（通过）

- 四天均渲染“输入窗口证据强度”行与缺失段明细。强度：12-02 部分（21/21 准入，4 段缺失）；12-03 部分（24/24，1 段）；
  12-04 完整（25/25，0 段）；12-07 部分（64/64，9 段，其中 3 段折叠为“另有 N 段”）。
- 已准入窗口、空窗口（四天均为 0）、缺失窗口段与 `SEALED.slots`/`missing_windows` 一致。
- 版本/样张/回执绑定：四天 12 个哈希与回执一致；`PUBLICATION.receipt_sha256`、`BRIEF/FORECASTS/TITLES`（绑定日）
  摘要链成立；证据时点均不晚于 `cutoff`。
- 12-07 样张仍是截至 12-06 22:00 输入的部分样张（本轮已由证据段如实标“部分”，R1 的“未说明”问题关闭）。

### 5. R2 部署计划（通过，附两项部署前须处理的细节）

- 计划改为首次生产部署直接使用 `/srv/quanthus/p11-daily/`，旧 `/srv/agentdock/quanthus-ops/p11-759-daily-eval`
  只读保留作回退；含切换步骤、回退、幂等说明、owner return seal 时刻可读性验证步骤。
- 现状核对（只读）：agentdock crontab 的三行仍指向旧目录；生产代码仍为 `a9fe30f`；`/srv/quanthus/p11-daily` 尚不存在。
- 细节 A：`cn02-cron.sh` 默认 `job_root` 仍是 `$HOME/quanthus-ops/p11-759-daily-eval`，并硬编码读取
  `/srv/agentdock/.config/quanthus-p10/operational-mail.env`。切换时须用 `QUANTHUS_759_DAILY_ROOT=/srv/quanthus/p11-daily`
  显式覆盖（计划已写“环境变量或行内路径”），邮件 env 仍从旧路径读取——与治理约定第 4 条“不在 /srv/agentdock 下新建路径”
  不冲突（只读取现有文件），但部署申请应写明这一读取依赖。
- 细节 B：`launch.py` 用 `git -C p10_code rev-parse HEAD` 校验 P10 代码版本，迁移 job_root 不影响它；owner return
  路径指向 P10 供应目录，计划已把它列入部署前验证。

### 6. 未决项及其是否阻断

| 未决项 | 现状 | 是否阻断当前固定版本 |
|---|---|---|
| 量子/MiniMax 冒烟 | 12-02 输入内量子相关 25 条、MiniMax 1 条，入卡 0；全部为 FILTERED 或 MISSING，未进入 ordinal-3 晋升池 | **阻断 MVP 验收通过**，但不阻断“部署前审计通过”：它是路由/晋升层缺口，归 W2；治理约定第 3 条把它列为必要冒烟条件，MVP 通过前必须关闭 |
| 宏观与市场温度多数 UNAVAILABLE | 宏观 3/4 天、市场温度 4/4 天 UNAVAILABLE | 不阻断固定版本；对应证伪条件 1，按真实交易日 Owner 判定裁定 |
| 持仓/观察清单未配置 | 四天均“未配置” | 不阻断固定版本；Owner 决策项 |
| 历史封存包 TITLES 未绑定 | 12-03/04 回放补写件不在 members | 不阻断；新封存包已绑定，仅历史回放路径 |
| 12-07 样张为部分输入 | 64/64 准入、9 段缺失，证据段已标“部分” | 不阻断；交付记录已如实说明 |
| 全量 sentiment 单测 | W1 自报 251/252，唯一失败为既有基线 test_isolation 用例；本席未复跑全量 | 不阻断；本席聚焦测试 24/24 通过 |

## 通过理由

R1 的五项不通过中，呈现层四项（`READY`、证据等级、control 缺失中断、12-07 未说明部分输入）与动态卡按模型概率
选取，均已在本固定版本关闭并经样张与独立再生验证。R1 的部署目录不符决议第 4 条一项已改为 `/srv/quanthus/p11-daily/`。
版本、样张、回执、封存链全部可绑定；聚焦测试 24/24 通过。

量子/MiniMax 冒烟仍未满足，它是 MVP 验收的必要条件，但属于 W2 的路由/晋升层范围，不影响本固定版本作为
“中文 5+1 日报渲染与封存绑定”的部署前审计通过；MVP 通过前必须关闭。


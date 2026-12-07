# P11 舆情日报 R3 部署申请草案（待审计与 Owner 批准）

状态：DRAFT-2026-12-07-R3-STRUCTURE，未执行任何生产变更。
依据：治理约定决议第 4、6、7、9、12 条；目录规范 docs/design/node-deployment-layout.md。
对应固定版本：codex/p11-mvp-r3-structure 交付提交（见交付消息）。

## 〇、R3 结构交付的兼容入口与 cron 差异

- 兼容入口保持不变：cron 仍调用 config/sentiment/daily-eval/cn02-cron.sh，封存后调用
  config/sentiment/daily-eval/resend_notifier.py；隔离样张仍用 scripts/p11_isolated_sample.py
  对同一封存输入调用同一 operator_mail.build()。R3 不改变这些入口名和参数结构。
- cron 逻辑差异只有版本绑定和布局映射：QUANTHUS_759_DAILY_ROOT 从 R2 的
  /srv/quanthus/p11-daily 迁移到规范映射后的运行状态根；--watchlist 仍指向代码检出内
  config/sentiment/watchlist.v1.json。不新增 cron 行、不改变 09:29 封存时点、不并行双跑。
- R2 回退：恢复现有 R2 cron 三行和 /srv/quanthus/p11-daily 的 e63291ca 代码检出；
  旧只读 /srv/agentdock/quanthus-ops/p11-759-daily-eval 保持历史存证。TRANSPORT-RECEIPT 幂等，
  回退当天不得重复发信。
- 规范目录映射沿用下表；其中 code/releases/p11-sentiment-<sha>/ 是本交付建议的服务名，
  最终多服务 current 归属和 sealed work 明细保留策略仍列 Owner 待决。

## 〇.一、12-08 新日影子对照失败条件（先于输入冻结写定）

唯一新日输入是 2026-12-08 09:29 生产正式 SEALED.json 及其 digest 绑定成员；
12-07 正式缺失，不追补、不替代。PM 在 09:35 核对封存后才协同运行影子，不基于新日结果调参。

1. 生产 09:29 未形成正式 SEALED.json/PUBLICATION.json/BRIEF-CARDS.json，或成员 digest
   任一不匹配：影子不判通过，记输入失败。
2. 影子命令必须使用固定交付提交、同一封存成员、同一 topic-families.v1.json 和
   watchlist.v1.json；改任一输入视为新试验，不是本对照。
3. 影子输出与生产入口无发送模式对同一封存输入的 EMAIL-DRAFT.md、EMAIL-PACKAGE.json
   不字节一致：结构门失败。
4. 输入中存在且模型已判 JUDGED、ordinal 2/3 的事件，若命中版本化主题族却未进入相应
   固定视角或动态候选：记 MATCHED_BUT_NOT_CARDED 缺口；只用版本化主题族归因，不按已知案例补词。
5. 12-02 后量子密码公告与 MiniMax M4 只做冒烟；未入卡如实记录输入、模型过滤、晋升或路由分桶，
   不逐案改阈值。
6. DAG/Flash 证伪不凭本影子单独裁定：需同一输入完整 Flash 对照及 Owner 独立三件事清单；
   旧批 21 批中 11 批失败未补齐前不作结论。

可复现影子命令（在 CN02，先设变量再执行；无发送模式，不写生产）：

    job=/srv/quanthus/work/p11-mvp-r3-structure-20261207
    day=2026-12-08
    python3 scripts/p11_isolated_sample.py \
      --code-root "$job/code" \
      --production /srv/quanthus/p11-daily/sealed \
      --control-dir /srv/quanthus/p11-daily/control \
      --work "$job/shadow-$day" \
      --days "$day" \
      --watchlist "$job/code/config/sentiment/watchlist.v1.json"

## 一、规范目录映射（替换 p11-daily 顶层目录方案）

决议第 6 条第 7 款指出 /srv/quanthus/p11-daily/ 不在规范结构内，要求给出规范映射。
下表为映射方案；规范没有对应位置的事项标 Owner 待决，不自行新开目录。

| 职责 | 规范位置 | 内容 |
|---|---|---|
| 代码与运行环境 | /srv/quanthus/code/releases/p11-sentiment-<sha>/ 加 /srv/quanthus/code/current 软链接 | GitHub 固定提交检出；current 指向机制为多服务共享，切换需登记 |
| 服务运行状态 | /srv/quanthus/run/p11-daily/locks/、/srv/quanthus/run/p11-daily/state/ | launcher 锁、control/*.json 会话状态、SESSION/INPUTS/SENTINELS 进行态 |
| 日志 | /srv/quanthus/logs/p11-daily/ | cron stdout/stderr、launcher 输出 |
| 回执 | /srv/quanthus/receipts/p11-daily/ | SEALED.json、PUBLICATION.json、TRANSPORT-RECEIPT.json、PRE-RUN/REGISTRATION 回执 |
| 产出数据 | /srv/quanthus/data/news/p11-daily/<date>/ | 封存证据包（FORECASTS/BRIEF-CARDS/MATTERS/TITLES/work）与 EMAIL-PACKAGE/DRAFT；news 是规范中最接近"新闻与舆情产物"的位置 |
| 节点配置 | /srv/quanthus/config/node/cn02/ | cron 行登记、版本绑定记录，chang.log 追加 |
| 密钥 | /srv/quanthus/config/secrets/（决策 API）；/srv/agentdock/.config 邮件凭证为共享遗留 | 邮件凭证属决议第 6 条登记的已知例外，不由 P11 迁移 |

Owner 待决事项（规范无明确位置）：
1. 代码检出粒度：规范 code/releases 按服务分目录是推断用法，规范原文未写多服务并存时
   current 软链接的归属规则（current 是全局一个还是每服务一个）；请 Owner 裁定。
2. work 目录内 sealed 证据包巨大（单日数千文件），是否要求封存完成后把 work/ 明细
   归档进 backups/news/ 而只留摘要进 data/news/；请 Owner 裁定保留策略。

## 二、切换步骤（批准后执行）

1. 按上表创建目录；git clone 固定提交到 code/releases/p11-sentiment-<sha>/。
2. 迁移运行配置：control 初始化为首个会话的空状态，不复制历史会话状态
   （历史 evidence 保留在旧目录只读）；REGISTRATION/PRE-RUN/SENTINELS 文件复制到
   run/p11-daily/state/ 并在 chang.log 登记。
3. 部署前验证：owner return 路径 seal 时刻可读性逐 slot 核对；cron 脚本 sh -n；
   用最近封存日生成样张与隔离样张 SHA256 对照。
4. cron 切换：旧行禁用、新行启用，时间不并行双跑；09:29 封存时点不变。
5. 旧目录 /srv/agentdock/quanthus-ops/p11-759-daily-eval 转只读，保留回退与存证。

## 三、回退方案

1. 恢复旧 cron 行；旧目录未改动，a9fe30f 原样可用。
2. TRANSPORT-RECEIPT 幂等，同日不重复发信。
3. 回退决策条件：Owner 判定不可用、发送失败两次以上、seal/渲染回归；
   回退后在 PM 会话报 Owner。

## 四、输入合同与边界

- 邮件渲染只依赖封存包内 digest 绑定的 TITLES.json/BRIEF/FORECASTS；
  control 缺失有已验证降级（标"标题缺失"，不编造）。
- 市场温度输入合同 config/sentiment/market-data-input.v1.json：当日无现有数据产品
  输入时显式 UNAVAILABLE 并绑定探测证据；不使用历史包冒充实时数据；
  不新增 provider，P11 不自行采集。
- 持仓/观察清单沿用 config/sentiment/watchlist.v1.json（Owner 已决定）。
- 决策 API 密钥读 config/secrets/vendor-keys.json；邮件凭证读共享遗留路径（已知例外）。


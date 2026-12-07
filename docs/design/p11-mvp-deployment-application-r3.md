# P11 舆情日报 R3 部署申请草案（待审计与 Owner 批准）

状态：DRAFT-2026-12-07，未执行任何生产变更。
依据：治理约定决议第 4、6 条；目录规范 docs/design/node-deployment-layout.md。
对应固定版本：codex/p11-mvp-w1 R3 提交（见交付消息）。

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


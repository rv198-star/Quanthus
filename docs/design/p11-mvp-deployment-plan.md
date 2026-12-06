# P11 MVP W1 部署包与回退方案（第二轮修订，待 Owner 批准）

状态：DRAFT-2026-12-06-R2，未执行任何生产变更。
对应固定版本：codex/p11-mvp-w1 第二轮修复后的提交哈希（见交付消息）。
依据：PM 第二轮派发——首次生产部署直接使用 /srv/quanthus/ 布局，
旧 /srv/agentdock/quanthus-ops/p11-759-daily-eval 只读保留作回退。

## 部署内容（全部为 Owner 批准后才能执行的生产变更）

1. 在 CN02 建立生产目录 /srv/quanthus/p11-daily/（job_root），结构沿用旧目录：
   code/（GitHub 固定提交检出）、control/、sealed/、operator-mail/、logs/、
   REGISTRATION.json、P10-INTERFACE.json、SENTINELS-PRIVATE.json、VALIDATION-PREREG 文件。
   以上配置类文件从旧目录复制，内容不变。
2. code/ 检出为 W1 固定提交（通过 GitHub 拉取，不用 rsync 分发）。
3. cron 切换：旧 cron 行改为指向 /srv/quanthus/p11-daily 的 cn02-cron.sh
   （QUANTHUS_759_DAILY_ROOT 环境变量或行内路径）。cron 时刻与频率不变。
   旧目录 cron 行先禁用再启用新行，期间不并行双跑。
4. 邮件格式为 operator-email.v2 中文 5+1；Resend 收件人、发件人、发送时点不变。
5. 旧 /srv/agentdock/quanthus-ops/p11-759-daily-eval 目录整体只读保留，
   不删除、不修改，作为回退副本与历史证据。

## control 文件与标题降级策略（已验证语义）

- TITLES.json 在输入准入时由 _live 写入封存目录并纳入 SEALED members 绑定；
  邮件渲染只依赖封存包内的 TITLES.json，control 文件缺失不影响标题解析。
- control 文件缺失且无 TITLES.json 时，渲染仍可完成：标题缺失的事件显式标
  "标题缺失"，板块照常占位，不静默编造标题。
- --control 仅作为迁移过渡期的兼容回退（digest 校验 owner return 后重建），
  新生产链路不依赖它。
- owner return 路径的 seal 时刻可读性：部署前验证步骤 2 覆盖；
  因 owner return 路径指向 P10 供应目录而非旧 job_root，迁移 job_root 不改变其可读性。

## 部署前验证（批准前完成，证据留在交付目录）

1. 17+ 项聚焦单元测试在 CN02 固定提交通过。
2. owner return 可读性核对：对最近 4 个交易日的 control 文件逐 slot 检查
   owner_path 存在且 sha256 匹配 owner_sha256（结果写入部署回执）。
3. 四个真实交易日隔离样张全板块完整，失败条件逐日 PASS。
4. cron 脚本 sh -n 语法检查通过；新 job_root 目录权限 700。

## 切换步骤（批准后执行）

1. 创建 /srv/quanthus/p11-daily/ 并复制配置类文件；git clone 固定提交到 code/。
2. 运行部署前验证 2-4，任一失败即停止，不切换。
3. 用 operator_mail.py 为最近封存日在新目录生成一份样张，与隔离样张 SHA256 对照一致。
4. 禁用旧 cron 行，启用新 cron 行，记录切换时间与操作回执。
5. 下一个自然交易日 09:29 seal 后自动生效；当日手动不发信。

## 回退方案

1. 恢复旧 cron 行（指向 /srv/agentdock/... 的 cn02-cron.sh），禁用新行。
   旧目录未改动，代码版本 a9fe30f 原样可用。
2. operator-mail 幂等：同日已发送的 TRANSPORT-RECEIPT 阻止重复发信。
3. 回退决策条件：Owner 判定不可用、发送失败两次以上、或 seal/渲染回归。
   回退动作不另需批准，但须在 PM 会话中报 Owner。
4. 新目录保留只读，便于事后对照。

## 边界声明

- 不授权：合并 main、Pulse 接入、收件人或 cron 时刻变更、持仓/观察清单正式配置。
- P10 owner return 供应路径与内容不变。
- 生产目录迁移由 PM 第二轮派发授权（先于 MVP 结论解冻此项），其余冻结事项不动。


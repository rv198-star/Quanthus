# P11 MVP W1 部署包与回退方案（草案，待 Owner 批准）

状态：DRAFT-2026-12-06，未执行任何生产变更。
对应固定版本：codex/p11-mvp-w1 分支，提交哈希见交付消息（交付时为 HEAD）。

## 部署内容（全部为 Owner 批准后才能执行的生产变更）

1. CN02 生产检出 /srv/agentdock/quanthus-ops/p11-759-daily-eval/code 从 a9fe30f
   切换到 W1 固定提交（通过 GitHub 拉取，不用 rsync 分发）。
2. cn02-cron.sh 同步为固定版本内容：seal 后调用 resend_notifier 时追加
   --control 指向当日 control 文件、--watchlist 指向仓库内 config/sentiment/watchlist.v1.json。
3. 邮件格式切换为 operator-email.v2 中文 5+1 草稿。
   Resend 收件人、发件人、发送时间（09:29 seal 后）不变。
4. 生产继续每日运行，12-09 起连续 5 个交易日收集 Owner 判定。

## 部署前验证（在批准前已由 W1 完成，结果见交付证据）

- 17 项聚焦单元测试在 CN02 固定提交上通过（operator_mail / global_projection /
  resend_notifier）。
- 四个真实交易日（12-02/03/04/07）隔离样张在 /srv/quanthus/work/p11-mvp-w1-20261206/
  生成，全板块完整，标题零缺失，不含哈希/英文枚举/概率/交易建议。
- 已知不满足项：12-02 量子/MiniMax 事件在输入中但未入卡（路由/晋升层漏报，归 W2 归因），
  冒烟条件未满足，如实记录。

## 切换步骤（批准后由 PM 或 Owner 指定会话执行）

1. git fetch 固定提交到生产检出；git checkout 固定哈希。
2. 验证 PRE-RUN 注册与 adapter 配置未被改动；核对 cron 脚本 diff 仅为上表内容。
3. 当日 seal 已过时，用 operator_mail.py 手动为最近封存日生成一份样张交 Owner 确认，
   不改变发送行为；确认后等待下一个自然交易日自动生效。
4. 记录切换回执：时间、提交哈希、操作人、验证输出。

## 回退方案

1. 生产检出 git checkout a9fe30f16887d66d9898e4a03dc2641eefa0e486，
   cn02-cron.sh 同步还原（git checkout 同提交即还原，因为脚本在仓库内）。
2. 回退后下一封日报恢复旧格式（12-04 被否决的旧格式，仅为可用性兜底）。
3. operator-mail/ 目录幂等：同日 TRANSPORT-RECEIPT 存在时重发跳过，
   回退不会重复发信。
4. 回退决策条件：Owner 判定新格式不可用、发送失败两次以上、或发现格式回归。
   回退动作本身不需要额外批准，但须在 PM 会话中报 Owner。

## 边界声明

- 本部署包不授权：合并 main、Pulse 接入、生产目录迁移、任何 cron 时间或收件人变更、
  持仓/观察清单正式配置（当前为空，板块以未配置呈现）。
- 数据供应方（P10 owner return）路径与内容不变；本版本只读取既有 owner 包中的标题字段。


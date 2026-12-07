# P11 MVP R6-REPAIR-D27 固定版本交付记录

状态：FIXED-2026-12-08；生产未切换。任务标记：P11/R6-REPAIR-D27。
交付对象：现 PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。R6 被审计分支头 51c81e2f 与实现 e828d4c4 保留不动，本修复在专用 P11 子分支。

## 固定版本

- 分支：codex/p11-mvp-r6-repair
- 起点：R6 固定头 51c81e2f8fa3b6b9c4d112e35d6cd2301d524c60，实现 e828d4c488d5c4820dbdac4804381eea3a1b01d9 / tree 60f1dc720262b280f06bf654fda1802a5dcf85a4。
- 实现闭包固定提交：bacbde6b1d03d1ae4b144d79e74ea5a2894df69f，tree aa617a38a889a2bc58eaab558f7910b34d013eeb。
- R6 回退保持 e828d4c488d5c4820dbdac4804381eea3a1b01d9；R5/R4/R3 回退边界不变。
- CN02 隔离目录：/srv/quanthus/work/p11-mvp-r6-repair-20261208/；精确检出 code/，工作树干净。Mac 未运行项目代码或生成 __pycache__。

## 两项阻断修复

### 1. 实际发信解释全暂缺

- resend_notifier.send() 现在和 operator_mail.build() 使用同一解释构建合同：默认 explanation_cache 为输出旁的 explanation-cache/<result_date>.json；
  notifier 默认按生产合同启用模型生成（可用 QUANTHUS_P11_EXPLANATION_LIVE=0 显式复现缓存），并支持显式 explanation_cache、explanation_live 和 no_send。
  no_send 只停止传输，不改变封存、排序、渲染、回执门禁或事实日报。
- operator_mail 与 notifier 共用同一总时间预算，默认 QUANTHUS_P11_EXPLANATION_TOTAL_SECONDS=90；每批调用只用剩余预算作为自己的 timeout。
  超时后剩余行显式写“暂缺”，事实日报继续生成。
- 缓存工件要求 schema quanthus.sentiment.explanation-cache.v1；损坏 JSON、schema 不符或 items 非法时记录 cache_error 并按空缓存退让，不阻止事实日报。
- 计时和预算写入 explanation_layer：elapsed_seconds、total_time_budget_seconds、deadline_exceeded、live_requested、cache_used、missing_count。

CN02 验证证据：

- 12-04 完整输入，resend_notifier --no-send --explanation-live off 使用同一 EXPLANATIONS.json 构建，与 operator_mail 直接入口 EMAIL-DRAFT.md / EMAIL-PACKAGE.json
  均字节一致；DRAFT SHA256 b874c60cf348bb5674976dfd00f5e00525ae3b0942209d999da67dbe93b26a5a，PACKAGE SHA256 dad3cc75002e2f45ff3c7d3af8e8e7fa79e583ef7e4bc2bd43c5c4b55b46b9ff。
  同一路径未写 TRANSPORT-RECEIPT.json，未调用邮件传输。
- 同一路径读取缓存后 7/10 行显示模型文本、3 行为首次实时生成时已校验失败的“暂缺”；说明正常输入经过同一 notifier 构建不会全“暂缺”。
  12-02、12-03、12-07 的历史封存本身带 missing_windows/missing_slots，notifier 按既有门禁写 not_sent_input_incomplete，不进入构建；该门禁语义未变。
- 12-04 live 探针（QUANTHUS_P11_EXPLANATION_TOTAL_SECONDS=75）：10/10 行模型生成，elapsed_seconds=58.85，deadline_exceeded=false，未传输。
- 12-04 deadline 探针（QUANTHUS_P11_EXPLANATION_TOTAL_SECONDS=1）：elapsed_seconds=1.392，deadline_exceeded=true，10/10 行“暂缺”，事实日报仍生成，未传输。
- 损坏缓存探针：cache_error=EXPLANATION_CACHE_CORRUPT:JSONDecodeError，10/10 行“暂缺”，事实日报仍生成。

### 2. 不同就业统计误并

- 宏观统计锚点收窄为“国家 + 年份状态 + 观察期 + 统计口径”。显式年份覆盖未明年份；月度与多个月平均分开；
  ADP 就业、非农就业、通胀、利率决议等作为不同统计口径处理。美国月度“就业”在上下文即非农/establishment 系列时归入非农就业，ADP 除外。
- 12-07 两条指定说法仍合并为一项，且动态主导不再出现在外部市场卡。实际样张就业事项 merged_event_count=3，成员只保留：
  美国11月非农负增长 不及预期；11月非农就业数据意外萎缩，美国国债价格飙升。；美国11月就业意外负增长 扰动下周美联储议息。
  “截至11月的六个月平均就业”成员已排除。
- 反例复跑：ADP/非农不同键；2025/2026 不同键；六个月均值/月度不同键；指定两说法同键。

## CN02 验证

- 精确检出：/srv/quanthus/work/p11-mvp-r6-repair-20261208/code，HEAD=bacbde6b1d03d1ae4b144d79e74ea5a2894df69f，tree=aa617a38a889a2bc58eaab558f7910b34d013eeb，工作树干净。
- Python 3.10.12；compileall 通过。
- maintenance_checks --base e828d4c488d5c4820dbdac4804381eea3a1b01d9 --run：0 个维护规则触发，通过。
- 聚焦回归：tests/unit/sentiment/test_global_projection.py、test_operator_mail.py、test_explanations.py、test_p11_route_promotion_repair.py、test_resend_notifier.py，61/61 通过。
- sentiment 套件：291/291 通过。
- 全仓 make check：CHECK_STATUS=2，pytest 收集中断，6 skipped、147 个非 P11 既有模块收集错误；日志 /srv/quanthus/work/p11-mvp-r6-repair-20261208/make-check.log。该结果与 P11 聚焦通过分开记录。
- 未读取、未调参 12-08 新交易日输入；12-08 正式封存只留作 PM/审计复核。

## 未决项

- 实时解释在 12-04 的完整冷生成实测为 58.85 秒，默认预算 90 秒可覆盖当次，但部署时仍需把 09:29 窗口预算、网关拥塞和缓存策略写入生产批准；
  超时/损坏/无输出只会影响解释行，不阻止事实日报。
- 历史 12-02/03/07 的 missing_windows/missing_slots 使 notifier 不发信且不构建；本版不改变该门禁。正式新日输入完整时才进入同一构建路径。
- 首次实时生成中个别模型文本未过保守校验，按合同写“暂缺”；失败文本不缓存，重跑可能变化。成功文本缓存后可字节级复现。
- 全仓收集错误按原状单列；本任务不清理非 P11 基线。
- 后量子/MiniMax 冒烟限制、市场温度 TDX 供给线、生产切换、cron、发信、P10、Astock、CURRENT 和 main 均未变。


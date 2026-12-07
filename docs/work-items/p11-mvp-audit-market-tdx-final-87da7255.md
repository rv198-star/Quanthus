# P11 最终共同闭包：解释独立复审 87da7255

状态：AUDITED_2026-12-08-FINAL-CLOSURE。结论：**FAIL，解释上线请示暂缓**。D28 的正式入口无模型网络 I/O、无解释写盘与逐行“暂缺”仍成立；共同闭包新增行情成员后，窗口外 artifact 与最终 SEALED 的绑定条件未成立。

接收者：PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。本席只审解释及其与行情的共同边界，不替代行情席结论。未读 12-08 新日输入，未运行真实 TDX 包再生或真实邮件传输，未改生产、cron、发信、P10、Astock、CURRENT、main。

## 固定对象与执行位置

- 最终共同闭包：codex/p11-market-tdx-integration-d28-final@87da72559519b404fb596e5fa7305bfe07479988，tree 91aa952b049ff66e0ca4e5e4ac05e305cdae9875。
- 固定解释上游：12c344e00c1186347407efca75443f2e15958d03，tree f795c8962324a9c7ac55367d9dbac545e5b77630；原解释审计 af5efcdb5d804e37b3e3d10256638cb39f8130f6 的四项条件为本轮检查基准。
- CN02 通过 GitHub 分支新检出 /srv/quanthus/work/p11-market-tdx-integration-d28-final-20261208，HEAD/tree 精确一致且工作树干净。复审证据隔离目录：/srv/quanthus/work/p11-mvp-audit-market-tdx-final-20261208.4sHteI。
- 生产 CODE-REVISION 仍为 e63291ca3949c974584cecba50946b7891cc81c0。Mac 只做静态查阅、Git 和报告提交；所有执行性检查在 CN02。

共同闭包相对解释上游修改 operator_mail、global_projection、daily_eval，增加行情工件与绑定模块及聚焦测试。explanations.py、p11_pregenerate_explanations.py、resend_notifier.py、cn02-cron.sh 与上游相同。外层固定提交已有的文档 EOF 空行只作格式观察。

## 原四项放行条件在共同闭包的结果

| 条件 | 结果 | 证据 |
|---|---|---|
| 窗口外预生成绑定结果日、schema/policy、事实键和最终 SEALED | **FAIL** | artifact 仅包含 schema、policy、model、generated_at、items；SEALED SHA 只在预生成打印回执，正式入口既不读回执也不比对 SHA。预生成脚本要求先有 SEALED，无法在最终 09:29 封存前生成绑定最终 SEALED 的工件。 |
| 09:29–09:30 正式链只读解释 artifact、零模型 I/O、零解释写盘；故障逐行退让 | PASS | 四天 direct、12-04 notifier 和异常行情复现中 model_io=false、cache_write=false；缺失、坏 UTF-8、schema/policy 不符和键不命中均保留事实稿。 |
| 真实传输与送达独立批准/验证 | 待后续 | 本席只运行 no-send，未获取送达证据。 |
| 保留回退与新日影子 | 待后续 | R5 bcdc1ea6 与 D28 上游引用仍在；12-08 正式封存未读取，本轮未做新日影子。 |

### 封存绑定阻断的可复现触发

最终闭包 daily_eval.seal() 在生成 FORECASTS 后引入行情工件，再把 MARKET-FACTS.json SHA 纳入 SEALED.members，并在末段写最终 sealed_at 与 SEALED.json。窗口外预生成脚本调用 operator_mail.build()，该函数要求 SEALED.json、PUBLICATION.json、BRIEF-CARDS.json 已存在；独立取历史封存副本移走 SEALED.json，预生成立即报 SEALED_MEMBER_MISSING:SEALED.json。脚本无法在最终封存之前生成绑定最终封存成员的 artifact。

反向验证：使用同一 12-04 解释 artifact 和旧回执，将隔离 SEALED 改成两个不同的新 SHA（一个加入合格合成行情成员，一个加入错日合成行情成员），重新绑定 PUBLICATION 摘要。两次正式 notifier 都接受 10/10 行解释，解释键和新闻排序与旧样本完全相同；新 SEALED SHA 均与预生成回执里的 e14fabdc1e20669dd6cbef4b4f90a07ba93350e136f6f462c699983b347429b7 不同。结果分别为 READY 和 MARKET_FACTS_MARKET_DATE_MISMATCH。事实键能防止单行解释套错，但不能替代整包 SEALED 绑定。

**最后一轮退场条件：** 给出可在 09:29 正式链之前完成、且与最终被发送 SEALED 严格同一的预生成/绑定路径；或把条件调整为明确可审的 PIT 前置事实快照版本，同时保留 09:30 送达余量。正式 notifier 必须验证被采纳 artifact 与当前 SEALED 的绑定身份，失败时仍按行“暂缺”发事实稿。修复应复用现有两个入口和 artifact，不新增隐式 cron/服务/凭证；用一次合格行情和一次降级行情的不同 SEALED 摘要反例重测，并重新做未发送的完整路径时限验证。未达此条件前不提交解释上线请示。

## 共同闭包仍成立的解释边界

1. 历史 12-02/03/04/07 四天隔离封存使用同一上游预生成 artifact，再经共同闭包 direct build：解释行分别 9、10、10、10，缺失行 1、0、0、0，model_io=false，cache_write=false；TIMING 约 0.009–0.012 秒，计时只覆盖解释读取与渲染段。历史包没有 MARKET-FACTS 成员，市场温度单独 UNAVAILABLE。
2. 12-04 完整历史输入在共同闭包的 notifier --no-send 和 operator direct build 中，EMAIL-DRAFT、EMAIL-PACKAGE 2/2 字节一致；草稿 SHA256 47d95abab4845348f10eea9f7c120fb0fd6b472ddd45af332635bd64afa71da5，package 81552085cb0f82a1d3962a3b78ac282e08beda42f7d83f6af854198d6d6197b2。没有 TRANSPORT-RECEIPT。
3. 完整历史输入中的解释故障退让：无 artifact、坏 UTF-8、错 schema、旧 policy 各 10/10 行“暂缺”；删除一个事实键后仅 1 行“暂缺”；各次事实字段不变，新闻、封存路由和草稿继续生成，正式解释网络和写缓存次数均为零。
4. 合成行情 READY、错日、摘要不符、缺成员/文件、坏 JSON、迟到、session 不符和缺计划 cutoff 共九条正式 no-send 调用：解释键、10/10 解释覆盖、新闻固定卡、动态卡、硬风险、原始 cards 和 route-promotion FORECASTS 绑定与基线相同。行情异常只改变市场温度与市场背景。探针使用合成数据，未运行真实 TDX 包。
5. 统计合并保守反例复跑：ADP/非农、住户/非农、单月/移动平均、六个月/单月、比较年/观察年、模糊就业/非农均分开；同指标同月正例合并。共同闭包没有改合并键实现。

## 检查结果与材料边界

CN02 Python 3.10.12，固定共同闭包。maintenance_checks --base 12c344e0 --run 通过、无触发项；compileall 通过；六个聚焦文件 86/86；sentiment 套件 316/316。全仓 make check 在 pytest 收集阶段为 CHECK_STATUS=2，147 个既有错误、6 skipped，单独保留；本席未把它写为通过。

证据根：/srv/quanthus/work/p11-mvp-audit-market-tdx-final-20261208.4sHteI/

- checks.log SHA256 f35d50b369edef79dcf85363b87f8ca3c18732126208188622bdbef1fa1c6384
- make-check.log SHA256 cfb8ce1a99e7c6c35ad62260a92b8682a35d75ff98a86e60a5e8551942d10d06
- integration-probe.log SHA256 8c15d3dbbfcb074c84b8e7f51659da0b475ba10ae0be91df430dc79a0f851606
- artifact-binding-probe.log SHA256 5525705c095713c2fe6ec5bc8a6f0a8fc16e4e6f061b8415cd670879137a5323
- final-employment.log SHA256 a44b3369909cb210d74533aa91ba2d26f18dc4aaa533ca88185e496f705e396c
- final-fallback-probe.log SHA256 d4a7b9497a09f2d111ab63c6c61ee34f3404df35bca42e09c33555f6f0d05a2c

真实 TDX 包在此固定版本上的再生未获授权；行情席的真实来源验收与本席解释判定分开处理。

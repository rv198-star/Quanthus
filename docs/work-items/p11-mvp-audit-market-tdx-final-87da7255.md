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

--- 行情独立复审（同固定闭包）---


2026-12-08，北京时间。**结论：FAIL，暂不提交行情生产接入的 Owner 批准包。** 原行情审计 `926db770` 的四项消费侧阻断在常规完整快照上已由正式无发送入口关闭：交易日与计划/实际截止、封存成员摘要、坏/缺/迟到/错日行情单卡降级、显式北京时间。继续审阅输入边界时，发现一项同等阻断：SHA 正确、JSON 可解析但字段类型损坏的行情成员会在投影渲染时抛异常，整份新闻草稿中止。封存层还重复运行一次 TDX 包生成，增加验收窗口耗时和同一作业两次读取状态不一致的机会。PM 应先修这两处，再以新的固定闭包复审。

## 固定对象与来源

- GitHub 固定头 `codex/p11-market-tdx-integration-d28-final@87da72559519b404fb596e5fa7305bfe07479988`，tree `91aa952b049ff66e0ca4e5e4ac05e305cdae9875`。共同上游 explanation-detach `7e21f0a29cc7df3b9d836030aec1d5dc8dc563bf`，其实现 `12c344e00c1186347407efca75443f2e15958d03`。首审 `750218df`、D27 复审 `926db770` 保留原结论。
- OCI-US 从 GitHub 精确检出于 `/srv/quanthus/work/p11-mvp-market-tdx-final-20261208/audit-final.dKms20/repo/`，HEAD/tree 与固定对象一致，工作树干净。检查和合成复现在同目录的其他隔离子目录。使用 SSH `BatchMode=yes`、`StrictHostKeyChecking=yes`；Mac 只做 Git、文档、只读与协调。
- CN01 原样只读回执 `/srv/quanthus/receipts/cn01-daily-collection/tdx-presence/20261207/`：`evidence.json` SHA256 `9b89559a37c0299963c9d8a293aa47a916344b14a69a4451059fa2868d3bd72b`，`tdx-package.zip` SHA256 `184b73882a582bec7460a5e7494fbe2538ecfd8cce23a3bdc2f36e345cdb5b8f`。首审已从真实包独立重算 5,225 行与五只宽基；本次未将原包传至 OCI-US/CN02，也未在 CN01 跑项目代码。新实现的真实包再生及实际节点读取权属于后续授权验收。

## 原四项阻断复核

本席独立调用固定版 `resend_notifier.send(..., no_send=True)`。它在传输之前执行正式 `operator_mail.build`，不读取邮件凭证、不投递、不产生传输回执。合成事实经同一 TDX-only 适配器或固定测试夹具产生，只用于合同与接入证伪。

| 项目 | 同一正式 no-send 入口结果 | 判定 |
| --- | --- | --- |
| 交易日与时钟 | `daily_eval` 从会话日历取 `previous_session`；封存回执记录该日、`cutoff` 和 `sealed_at`。绑定端校验回执与 `SESSION.json`，取两时点较早者；周末夹具以周五 12-04 入 12-07 日报成功，旧包、截止后包、晚封存但超过计划截止的包均只降级行情。 | PASS（合成） |
| TDX-only 与封存摘要 | 合成完整包走 `seal`→`SEALED.members[MARKET-FACTS.json]`→no-send 通知器，成员 SHA、读到的 SHA 与邮件包三个字段一致；来源只有 TDX。实际 `SESSION.json`、`BRIEF-CARDS.json` 也保持原封存摘要校验。 | PASS（合成） |
| 坏/缺/迟到/错日与新闻 | 错日、迟到、schema 错、无成员、无文件、文件与成员 SHA 不符、session 缺失、计划截止缺失，单次调用均生成草稿并把市场卡记 `UNAVAILABLE`；与合格行情稿比较，原始新闻 cards、其顺序、其他固定卡事件、动态卡、硬风险和观察清单一致。行情仅进市场温度与总判断背景，未造事件。 | PASS（已覆盖的输入形态）；字段类型反例 FAIL，见下 |
| 时区 | `2026-12-07T14:24:03+00:00` 显示为 `2026-12-07 22:24 北京时间`，机器时间字段仍保留原时区。 | PASS |

## 新阻断与有效性观察

1. **已绑定但结构损坏的行情 JSON 会中止整份日报。** `market_temperature_binding.py:88–104` 在读取同一成员字节并核对 SHA 后调用 `validate_facts_snapshot`；该函数 `market_temperature_facts.py:385–393` 假定 `breadth`、`turnover` 为对象、`broad_indexes` 为数组，异常捕获覆盖 `ValueError`，但未覆盖 `AttributeError/TypeError`。OCI-US 在固定版封存夹具上把这些字段改为数组或数字，并同步更新成员及发布摘要：同一次 no-send 调用抛异常，无草稿。进一步保持所有顶层类型正常，仅把宽基 `change_ratio` 或成交额 `amount_cny` 改为 `bad`，绑定仍判 READY，`global_projection.py:620–668` 的 `float()` 抛 `ValueError`，同样中止新闻稿。反例脚本 `repro-malformed-bound.py` 与 `repro-produced-malformed.py`。这满足“坏行情只影响行情”必须拦截的真实可解析输入形态，故阻断接入批准。修复应在绑定层校验全部将被展示和汇总的类型与数值，并把预期的输入异常转成行情 `UNAVAILABLE`，保留原新闻字段顺序；用同一 no-send 入口复测。
2. **封存时同一生成器调用两次。** `daily_eval.py:546–571` 先调用 `produce_sealed_market_member`，立即把 `market_member` 置空后再次调用；第二次返回值才进入 `files` 和 `SEALED.members`。OCI-US 空生成器计数及完整合成 TDX 包实测均为两次。受控反例中首次写出、第二次不可用时，磁盘仍留 `MARKET-FACTS.json` 而 SEALED 不声明；首次不可用、第二次返回不合格文件时，SEALED 又声明不合格成员。正式生成器第二次仍会重校验，消费侧会降级，因此这里的直接影响是重复全包解析、窗口成本和竞态；应删掉重复块，只执行一次，保留未合格时无成员的行为，并核对本次生成成员的 SHA。

上述反例并非声称正常 `produce_sealed_market_member` 会产出损坏值；它们检查封存成员作为消费输入时的隔离要求。原四项在常规合格快照上的 PASS 保留。固定版另有独立解释审计（审计分支同一路径的既有记录）提出的解释上线阻断，PM 应并列处理，勿以本行情结论代替。

## 检查与证据

OCI-US Python 3.12.3、pytest 9.2.0。精确固定版四组聚焦 72/72，完整 sentiment 316/316（浅克隆首次缺历史 Git 对象，补全对象后重跑通过），编译和 `maintenance_checks.py --base 12c344e00 --head 87da7255 --run` 退出 0，维护规则 selected/executed 为空。`make check` 在 pytest 收集阶段退出 2：149 项环境依赖错误、6 skipped；同解释上游 `12c344e00` 的错误文件清单逐项相同，未到 planning-check。Git diff 检查显示共同闭包新增解释交付文档尾空行，属于文档格式观察。

证据根：`/srv/quanthus/work/p11-mvp-market-tdx-final-20261208/audit-final.dKms20/`。

| 证据 | SHA256／结论 |
| --- | --- |
| `focused.log` | `debe9ebb8f85dcbd1266800ec1eb2bf75ae515ef59b4aeff48755b08cce007f7`；72/72 |
| `sentiment-full-history.log` | `9caa341d69972589d023bdda1ed8d2200ae8f8cf83312936bec7a64a60ffbeef`；316/316 |
| `compileall.log` / `maintenance.log` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` / `84063ff04c58e1e7df1f9501fc16e4c1b9354eae9b9314b3db7c52cdf3e7460c` |
| `full-after-history.log` / `upstream-full.log` | `cfe78bb2c6c768ac7b2365fe651955a0fc1a97e13df37313690d4556ad4f367d` / `241c08e8dfe419553eb20a9b500cfea430be7b830a5e4c5979b03c3aa19b08d5`；149 项收集错误清单相同 |
| `repro-formal.log` | `24ccb52cab43269646e76e057dd222ea74c31f2d4adf3d6dbe3147a3076900ba`；正常与已覆盖降级场景、新闻等价 |
| `repro-valid-seal-to-notifier-counted.log` | `7f58638ce949a86b184856813709033f1f2ba66ca29325223aaa305647ae1c8f`；合成完整包正式链、摘要与两次生成 |
| `repro-malformed-bound.log` / `repro-produced-malformed.log` | `c93b994aa709b43985683b3a2c08f0493f276d59f42b00488801d83e3805da1b` / `de969edbe39a3e406f8b8a97b903bca04f141a063f8904927e35766248bc469a`；结构与数值类型反例 |
| `repro-producer-calls.log` / `repro-double-read.log` | `b715270134fb1fc2ee609a8e87c518cb135e139ab21b352d3bf3ffe0f5282b95` / `4315c8a5ca97c4dfda089cc8a71821bfc198900e9c3a24f84c24d566d418eb17`；重复调用及不一致返回 |

PM 接手：把两项修复落到同一最小固定候选，保留 TDX-only、已有会话日历、单次绑定与新闻排序。复审必须对合格完整包、缺包、错日、迟到、坏摘要、**摘要正确但类型/数值错误**在同一正式 no-send 入口做正反例。真实 12-07 TDX 包在最终代码上的再生须另找已授权的同节点路径；现有合成证据不替代该项。生产接入、定时、跨节点传送、正式发信和日报切换仍须 Owner 批准；本席未执行。

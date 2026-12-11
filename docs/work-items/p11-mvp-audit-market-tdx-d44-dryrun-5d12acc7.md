# P11 MARKET-TDX-D44 独立审计

审计对象：`origin/codex/p11-market-tdx-d44-dryrun@5d12acc73cb5e41ee386fe16a2c86bba777cc628`，tree `a0f4d567c9fe2ad2255bb289f8535be45a94f00e`。

审计日期：2026-12-11。审计席：D32/D44 原行情独立审计席。

模型记录：宿主 turn_context 记录 `model=group/deepseek-v4.1-flash`、`reasoning_effort=xhigh`；本回合未切换。未读取网关内部底层模型回执，因此只记录宿主配置，不把系统身份文案当作实际路由证据。

## 结论

| 范围 | 结论 |
|---|---|
| 适配器工程（单次读字节、五指数固定身份、真实包计算、PIT 拒绝、仅降级行情） | PASS |
| 可上线集成/D44 正例端到端验收 | FAIL |
| 允许提交 Owner 生产批准包 | 不允许 |

本轮只做独立审计，没有修改实现、生产、定时任务、发信或跨节点传送。Mac 只做 Git、文档和协调；项目代码、测试、探针只在 CN02 隔离目录执行。

## 固定对象与证据绑定

GitHub 固定对象与 tree 已核对：最终提交只比父 `b4cb6ced77bbcbeb52ea11f57aa1f9ca3d2ef8ce`（tree `ba1cff6da76b518608e3ef67ff2f82fc3af628b7`）新增 `config/sentiment/market-temperature-minimum.v1.json`；D29 基底为 `5deb9bf655e793c762e8fdde4bf86da743a76487`。

CN02 原始证据根 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/` 的 `repo` 初始 HEAD 是 `b4cb6ced`，tree `ba1cff6d`，只有未跟踪的合同文件 `8ff350177dcc781f4ae6e086e927f4a197b1ffa0e306428cd7097c4fd000fc16`；仓库内没有最终提交对象 `5d12acc7`，初始 `d44-history.bundle` 也只列出 `b4cb6ced`。这说明原始测试和 drill 输出来自“父提交 + 未跟踪合同”，不是最终提交对象本身。

独立审计用 `git archive b4cb6ced` 加同一份合同重建，Git 计算出的 tree 为 `a0f4d567c9fe2ad2255bb289f8535be45a94f00e`，证明源码内容等价。重建树在 `/srv/quanthus/work/p11-mvp-market-tdx-d44-audit-20261211.YKy5Ge/clean`。这只解决源码等价，不追溯改变原始证据的绑定身份。

后续 14:24 的 `d44-v2.bundle` 和 14:26 的 `fixed-tree/repo` 是独立补救动作，已经包含 `5d12acc7` / `a0f4d567`；它们与 13:10-13:15 的原始现件分开记录，不作为原始固定候选的证据。

## 已通过的工程项

1. **同一次 read_bytes 同时供摘要和解析。** `market_temperature_facts.py` 的 `load_astock_tdx_records` 只调用一次 `document_path.read_bytes()`，同一 `document_bytes` 用于 SHA256 和 `json.loads`；包文件也只读一次用于大小/摘要。对应最终提交第 209-240 行。
2. **五只宽基身份固定。** 合同加载器要求 `sh.000001`、`sz.399001`、`sh.000300`、`sz.399006`、`sh.000688` 的精确集合；消费端 `validate_facts_snapshot` 同样要求恰好五个唯一 `security_id` 且集合相等，重复、换指数或任意五只都会被拒绝。对应合同加载第 94-113 行、消费校验第 464-492 行。
3. **真实 12-10 TDX 包数值独立复算。** 包 `tdx-package.zip` SHA256 `eeabcf6c2b4683fc9a135eebff400eaaadadcd951678570e072753e80a3ed372`，记录 `astock-package-records.json` SHA256 `5e7406c135c884d299ad4ddc998a5f7f80f5f9b929dca1b202de0e404eacaab5`，adapter 回执 SHA256 `c1067388cde575b2b73eec99cf211e84a4ec2c699997aafb30eaa1aece1a817d`。回执 `received_at=2026-12-11T05:06:05.832151+00:00`，即北京时间 `2026-12-11 13:06:05.832151`。
4. **真实包统计与五只宽基值。** 记录总数 53,374，priced 53,056；沪深在合同前缀内的股票行 5,226，priced 5,223；涨跌广度 4,361 涨 / 747 跌 / 115 平，三项之和等于 5,223；成交额 `1,666,065,741,661.13` CNY，成交量 105,234,087,760 股。五只宽基收盘和涨跌幅为：上证 3652.7078（+0.49%）、深成 10795.0992（+1.20%）、沪深300 4016.9479（+0.53%）、创业板 2339.3086（+1.52%）、科创50 1387.1364（+0.44%）。这些值由独立 Python 直接读取 records 复算，与 `MARKET-FACTS.json` 一致。
5. **真实包在 09:25 生产者处拒绝。** 用真实包直接调用 `build_facts` 且 `seal_at=2026-12-11T09:25:00+08:00`，得到 `TDX_PACKAGE_RECEIVED_AFTER_SEAL`，没有写出 member；`produce_sealed_market_member` 在同样条件下返回 `None`。证据：`clean/audit-real-0925.stderr`。
6. **09:26 边界消费端拒绝。** 用真实 records 复制一份 `received_at=09:26` 的合成件，装进保留基线新闻面的 SEALED；消费端返回 `UNAVAILABLE`，原因 `MARKET_FACTS_KNOWLEDGE_AFTER_SEAL`，有效截止 `2026-12-11T09:25:00+08:00`。同一正式 `operator_mail.build` 产出的草稿 SHA256 仍为 `46bceaf97938f28e05c98b9f26c710eeb0f74b78f9e3ee895a204bd332c849d9`，与 D29 正式稿逐字节一致。证据：`clean/probe-0926/`。
7. **坏/缺/迟到只降级行情。** 负例和 09:26 探针的 `cards`、`hard_risk_alerts`、`watchlist_sections`、`dynamic_lead_card` 与基线完全相同；行情卡单独变为 `UNAVAILABLE`。`load_bound_market_facts` 对缺 session、缺 member、摘要错、JSON 错、类型错、知识截止晚于有效截止都返回降级结果，不向通知构建抛异常。
8. **D29 无行情保真。** 基线 SEALED `efe97888913ea5fecfeac7de344b328e2f07f57264a25436eac053aed7f3e1fe` 在没有 MARKET-FACTS 的情况下，正式构建草稿 `46bcea…`、包 `3fabb385f6aebac2d33bac0b64e745b5d60705fd44889be7f3efdeabb433907b`，与生产 D29 一致。
9. **测试。** 在 `repo`（HEAD `b4cb6ced` + 未跟踪合同，代码等价最终 tree）用 CN02 Python 3.10.12 运行：两份聚焦测试 47 passed（facts 27 + operator 20）；`tests/unit/sentiment` 全量 314 passed。`compileall src config tests` 返回 0。干净 archive 的聚焦测试同样 47 passed，但全量出现 1 个环境性失败：`tests/unit/sentiment/test_isolation.py` 需要历史 manifest commit `2c1a5599…`，archive 没有 Git 历史，313 passed / 1 failed。该失败是证据树缺少历史对象，不是市场代码失败。

## 失败项与阻断

### B1. 固定候选没有“正式 seal 写入并绑定”的正例

原始 v3 不是 `daily_eval.seal` 的产物。把 v3 的 SEALED 与基线 SEALED 做字段级比较，只有以下变化：

- `cutoff`：`2026-12-11T09:30:00+08:00` → `2026-12-11T13:30:00+08:00`
- `decision_cutoff`：`2026-12-11T09:25:00+08:00` → `2026-12-11T13:30:00+08:00`
- `sealed_at`：`2026-12-11T09:29:11.461469+08:00` → `2026-12-11T13:45:00+08:00`
- `members` 新增 `MARKET-FACTS.json`，其余 5,340 个成员摘要不变。

v3 的 `PUBLICATION.json` 只有 161 字节，只有 `published_at`、`receipt_sha256`、`status`，没有 `schema`；正式 `daily_contract.publication()` 会写 `schema=quanthus.sentiment.daily-eval.publication.v1` 和 `status`（`daily_contract.py` 第 134-141 行）。基线 PUBLICATION 是 228 字节且带 schema；v1、v2、v3、负例和历史 replay 的 PUBLICATION 都不带 schema，说明这些 drill 回执是人工组装的，不是正式函数输出。

v3 的 `MARKET-FACTS.json` 的 `provenance.receipt_dir` 是 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/receipts/20261210`，不是版本化合同里的生产根。`generated_at=2026-12-11T05:15:37.792580+00:00`（北京 13:15:37.792），文件 mtime 依次为 MARKET-FACTS 13:15:37.911、SEALED 13:15:37.931、PUBLICATION 13:15:37.934、草稿 13:15:38.046；时间顺序与“先生成 member，再重组 SEALED/PUBLICATION，再走通知构建”一致。没有保留原始命令行或 runner。

因此 v3 只能证明“隔离环境下手动组装的 SEALED 能渲染 READY 行情卡”，不能证明正式 `daily_eval.seal` 能写入并绑定正例。

### B2. 正式日报入口缺 receipt-root 覆盖和可重跑命令

正式入口 `src/quanthus/sentiment/daily_eval.py` 的 `seal()` 在最终提交第 546-558 行直接调用 `produce_sealed_market_member`，传入 `seal_at=day.result 09:25` 和版本化合同路径；没有传 `receipt_root`。`market_temperature_facts.py` 第 523-551 行虽然支持 `receipt_root`，但正式入口没有暴露这个参数。

版本化合同第 6 行把 `tdx_receipt_root` 固定为 `/srv/quanthus/receipts/p11-tdx`；该目录在 CN02 上不存在。隔离 drill 使用的 `drill-market-contract.json` SHA256 `8f9192f9d7e9b93a84603dbe1cc5d1386b56c16621db838910a06646724b72be`，与最终合同 `8ff35017…` 的唯一字段差异就是 receipt root 指向工作 receipts。这个隔离合同没有进入最终提交，也没有被正式入口接受为参数。

真实 12-10 包在 13:06 到件，晚于正式 `decision_cutoff` 09:25。即使把包放进生产 receipt root，正式 seal 也会按第 553 行的 09:25 拒绝并省略 member；要让真实包成为正例，只能放宽 cutoff 或改合同根，而这两件事在 v3 中都是隔离手工完成的。当前缺的环节是：一个正式入口接受的显式隔离 receipt-root/cutoff 参数（或专门 drill 入口），以及“先写 MARKET-FACTS，再统一生成 SEALED/PUBLICATION”的可复跑命令。

最终提交没有 D44 runner、命令清单或交付脚本；`drill-results-3.json` 只是输出摘要，不能重跑。14:27 才出现的 `formal-seal/run-replay-20261209.py` 是后续补救脚本，不是固定候选的一部分。

### B3. 原始证据没有绑定最终提交

原始 `repo` HEAD 是 `b4cb6ced`，不是 `5d12acc7`；最终提交对象不在该仓库。原始 focused-operator 日志写 25 passed，而最终 `test_operator_mail.py` 只有 20 个测试，说明该日志至少不是最终测试文件的绑定结果。独立重跑得到 47 passed（27+20），全量 `repo` 得到 314 passed；这些新结果绑定的是 `b4cb6ced + 8ff35017 合同` 的等价源码，不是原始日志的追溯证明。

### B4. 正例包内的旧市场证据仍写 UNAVAILABLE

v3 的 `EMAIL-PACKAGE.json` 中 `market_data_input.conclusion` 仍是 D29 的旧结论：“CN02 当日没有治理后的现有市场数据产品……市场温度视角按合同渲染 UNAVAILABLE”。同一包里行情卡已经是 READY，这构成包内证据表述冲突。它是旧证据字段，不影响行情卡计算，但在 Owner 审阅整包时会直接造成误读，属于上线前必须收敛的残余项。

### B5. 启用合同的行为边界

`daily_eval.seal` 每次封存都会尝试行情生产，没有 feature flag；异常只省略 member。当前因为生产 receipt root 不存在而保持 inert/fail-closed，但一旦有人创建 `/srv/quanthus/receipts/p11-tdx`，市场成员就会在代码不变的情况下开始进入封存。这个行为边界需要在 Owner 批准时明确写下，不能靠“目录不存在”作为长期门禁。

## 负例与历史 replay 的准确口径

- `drill/negative-original-window-20261211/sealed/SEALED.json` 与基线 SEALED 字节相同（`efe978…`），没有 MARKET-FACTS；它的 PUBLICATION 是 168 字节、无 schema 的人工文件。该负例证明的是“缺 member 时消费端只降级行情”，不是生产者真的收到迟到包后拒绝。
- 生产者拒绝由独立的真实包 09:25 直调证据补足：`clean/audit-real-0925.stderr` 的 `TDX_PACKAGE_RECEIVED_AFTER_SEAL`。
- 09:26 探针是更强的消费边界证据：SEALED 里有 member，PUBLICATION 是 228 字节带 schema/status，消费端仍以 `MARKET_FACTS_KNOWLEDGE_AFTER_SEAL` 拒绝，草稿与 D29 逐字节一致。该 SEALED 是手工复制的隔离件，不是正式 seal 正例。
- 历史 replay 的 12-08 包是历史重放，不是 12-10 当前实包；其 PUBLICATION 也不带 schema，不能替代正式封存证据。

## 后续实跑，分开辨认

14:26 之后出现的 `fixed-tree/repo` 是 `5d12acc7` 的干净检出，tree `a0f4d567`，但没有进入 13:15 的原始固定证据。14:30 的 `formal-seal/replay-20261209` 是后续补救实跑：SEALED `aef9338685d40368f3ede0e4d08e9a9798abcd889cca36aadb5915fe4473c76b`，PUBLICATION `091cd175a552e8eace63dc64934799370af4345c6e14f1fd2ece82a1eeafd8df`，MARKET-FACTS `3ca84a3f3525f32704d4ae4ac7fbe455c41b9fbf7ab5bec9dd987fb714a89c60`，草稿 `019d236ac8efd924be33a5cbb323486099e79461985974fca1c450802f32baf4`，包 `210c87b893f27a3becc17d8fea6ff849b048c99ab01d7530384562d0290d3a7e`。其 `provenance.receipt_dir` 仍是工作 receipts，说明它使用了隔离 receipt root；它证明正式 seal 在合同根被正确指向时可以写入并绑定 member，但不是固定候选证据，也不是 12-10 真实迟到包的生产 09:25 正例。

## 生产与发信

生产文件未改：`/srv/quanthus/p11-daily/sealed/2026-12-11/SEALED.json` 仍是 `efe978…`，mtime `09:29:11`；正式 `operator-mail/2026-12-11/EMAIL-DRAFT.md` 仍是 `46bcea…`，`EMAIL-PACKAGE.json` 仍是 `3fabb385…`，mtime 均为 `09:29:11`。生产 `TRANSPORT-RECEIPT.json` 是当天 `09:29:12` 的既有提交回执（`delivery_status=submitted_unverified`），不是审计新增发送；本审计没有新增 submit、cron 变更或跨节点传送，生产文件仍是 09:29 的现件。`EMAIL-PACKAGE.json` 的 `send_enabled=true`、`transport=resend-or-manual-review` 是构建字段，不能当作“发送器有 no-send 门”的证据；本审计没有调用发送器。

## Owner 批准前的条件

1. 提供一个正式入口可复跑的正例和负例：正例必须是及时包或明确标注的隔离 drill 窗口；负例必须覆盖迟到、错日、缺文件、坏摘要和知识截止晚于有效截止。
2. 正式入口支持显式 receipt-root/cutoff 的隔离参数，或在合同中区分生产根和 drill 根；不得靠手改合同、手改 SEALED 或手工写 PUBLICATION。
3. PUBLICATION 必须由 `daily_contract.publication()` 生成，带 schema/status；所有 drill 回执保留同样结构。
4. 固定最终提交、tree、完整命令、输入 SHA、输出 SHA 和测试日志；修正 25/20 测试数不一致的旧日志。
5. 解决正例包内 `market_data_input` 仍写 UNAVAILABLE 的旧证据表述。
6. 明确生产 09:25 截止不可放宽；延迟封存只能降级行情，不能把 13:06 的包变成正例。
7. 生产接入、定时任务、跨节点传送和正式日报切换仍须 Owner 另批；本轮没有执行，也不构成 Owner 批准。

## 未跑项

- 没有重新采集包、没有跨节点传送、没有改生产/cron、没有发信、没有接生产。
- 没有在本轮重跑 12-07 真实包；D44 的真实包核对对象是 12-10 包，12-08 只作历史 replay。
- 没有替代 Owner 做上线、定时或产品切换决定。

## 证据索引

路径均相对于 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/`，另有标注的独立审计根。

| 证据 | SHA256 | 说明 |
|---|---|---|
| `repo/config/sentiment/market-temperature-minimum.v1.json` | `8ff350177dcc781f4ae6e086e927f4a197b1ffa0e306428cd7097c4fd000fc16` | 最终版本化合同，原始仓库为未跟踪文件 |
| `drill-market-contract.json` | `8f9192f9d7e9b93a84603dbe1cc5d1386b56c16621db838910a06646724b72be` | 仅 receipt root 不同的隔离合同 |
| `real-20261210/tdx-package.zip` | `eeabcf6c2b4683fc9a135eebff400eaaadadcd951678570e072753e80a3ed372` | 真实 12-10 TDX 包 |
| `real-20261210/astock-package-records.json` | `5e7406c135c884d299ad4ddc998a5f7f80f5f9b929dca1b202de0e404eacaab5` | 真实 records |
| `real-20261210/ADAPTER-RECEIPT.json` | `c1067388cde575b2b73eec99cf211e84a4ec2c699997aafb30eaa1aece1a817d` | 真实 adapter 回执 |
| `drill/baseline-d29-20261211/sealed/SEALED.json` | `efe97888913ea5fecfeac7de344b328e2f07f57264a25436eac053aed7f3e1fe` | D29 基线正式封存，无行情 |
| `drill/baseline-d29-20261211/out/EMAIL-DRAFT.md` | `46bceaf97938f28e05c98b9f26c710eeb0f74b78f9e3ee895a204bd332c849d9` | D29 正式草稿 |
| `drill/baseline-d29-20261211/out/EMAIL-PACKAGE.json` | `3fabb385f6aebac2d33bac0b64e745b5d60705fd44889be7f3efdeabb433907b` | D29 正式包 |
| `drill/negative-original-window-20261211/sealed/SEALED.json` | `efe97888913ea5fecfeac7de344b328e2f07f57264a25436eac053aed7f3e1fe` | 与基线相同的负例 SEALED |
| `drill/negative-original-window-20261211/sealed/PUBLICATION.json` | `5032f42b92e5901888ea17d9551960ae2f654e0e032a628db44a9ee89a36d52a` | 168 字节，无 schema，人工回执 |
| `drill/negative-original-window-20261211/out/EMAIL-DRAFT.md` | `46bceaf97938f28e05c98b9f26c710eeb0f74b78f9e3ee895a204bd332c849d9` | 与 D29 逐字节一致 |
| `drill/positive-drill-20261211-v3/sealed/SEALED.json` | `7cd1d01d79a45af3bbacc165850cb3128d9212e52b8f40bb86f56f1b2389cbbc` | v3 手工重组 SEALED |
| `drill/positive-drill-20261211-v3/sealed/PUBLICATION.json` | `7b679432491c8f521c7ae505b4e511f5368f8e7e7df434303f48b29108dc4671` | 161 字节，无 schema |
| `drill/positive-drill-20261211-v3/sealed/MARKET-FACTS.json` | `416949481093e5742351da43907254544a23ca765f31562fff6acf8e9614a0f3` | v3 行情成员，READY |
| `drill/positive-drill-20261211-v3/out/EMAIL-DRAFT.md` | `9763adc5412001e65176c4aab0659923bb08be975d5d2ebce395ce062fe4a2de` | v3 草稿 |
| `drill/positive-drill-20261211-v3/out/EMAIL-PACKAGE.json` | `a58a1bc48621fd20f8a11e0f1b474c67993c3aba69f6dae713b1bc65fbc2c94d` | v3 包 |
| `drill-results-3.json` | `449d2ca465344c30499b9ae624fc623fb8d1f334c445cc069e4d0e8f911a868c` | v3 输出摘要，不含命令 |
| `clean/audit-real-0925.stderr` | `8649c365c5b5ab7aa645ce26dbe6807976b656a4791584b39bcc44241c1e9c18` | 真实包 09:25 生产者拒绝 |
| `clean/audit-real-20261210.json` | `958d4f6ea4338dd8f02950cb194d1d34a861084126ca61d48424b201b16393fb` | 真实包 facts 输出 |
| `clean/probe-0926/sealed/SEALED.json` | `1986aaee7681fa496afdeb8af02b33f68d0830aef3c463aacebe00f8f8b3cb62` | 09:26 合成边界 SEALED |
| `clean/probe-0926/sealed/PUBLICATION.json` | `f0570983266e1d68cabbd2d05b38eabfc13d3de2cca4862db5d937864b3b9391` | 228 字节，有 schema |
| `clean/probe-0926/sealed/MARKET-FACTS.json` | `5ec65971e3bcd59e8a850ceb6c35551b1022ce6cc067d4b4d9bfb0289b0490e5` | 09:26 知识截止 |
| `clean/probe-0926/out/2026-12-11/EMAIL-DRAFT.md` | `46bceaf97938f28e05c98b9f26c710eeb0f74b78f9e3ee895a204bd332c849d9` | 与 D29 一致 |
| `clean/probe-0926/out/2026-12-11/EMAIL-PACKAGE.json` | `befe623b833304a162261a7c2a5a18fb682d667b81b60a2ade46ab90fa91c31c` | 09:26 探针包 |
| `formal-seal/replay-20261209/sealed/2026-12-09/SEALED.json` | `aef9338685d40368f3ede0e4d08e9a9798abcd889cca36aadb5915fe4473c76b` | 后续正式 seal 历史 replay，非固定候选 |
| `formal-seal/replay-20261209/sealed/2026-12-09/PUBLICATION.json` | `091cd175a552e8eace63dc64934799370af4345c6e14f1fd2ece82a1eeafd8df` | 后续正式回执，225 字节 |
| `formal-seal/replay-20261209/sealed/2026-12-09/MARKET-FACTS.json` | `3ca84a3f3525f32704d4ae4ac7fbe455c41b9fbf7ab5bec9dd987fb714a89c60` | 后续历史 replay 成员 |

独立审计根：`/srv/quanthus/work/p11-mvp-market-tdx-d44-audit-20261211.YKy5Ge/clean`。

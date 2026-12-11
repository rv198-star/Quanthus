# P11 MARKET-TDX-D44 最终复审（ea274105）

审计对象：`codex/p11-market-tdx-d44-dryrun@ea27410585dfe680c24197a832bc804767b4fa15`，tree `560b317cf8de51d398638263ce76932fc3213a23`。

审计日期：2026-12-11。审计席：D32/D44 原行情独立审计席。

模型记录：宿主 turn_context 记录 `model=group/deepseek-v4.1-flash`、`reasoning_effort=xhigh`；本回合未切换。未读取网关内部底层模型回执，因此只记录宿主配置，不把系统身份文案当作实际路由证据。

## 结论

| 范围 | 结论 |
|---|---|
| 适配器工程、正式 `daily_eval.seal`、`daily_contract.publication()` | PASS |
| 正例 12-09 历史 replay、09:25 PIT、行情卡与总判断背景 | PASS |
| 负例 12-11 原窗迟到、无成员、只降级行情 | PASS |
| 两侧 SEALED / PUBLICATION / MARKET-FACTS / EMAIL SHA 绑定 | PASS |
| `market_data_input` 顶层 READY 与 `history_probe` 分层 | PASS |
| 新闻面基线、no-send、生产未变 | PASS |
| focused / sentiment / compileall / maintenance | PASS |
| Owner 生产批准包 | **允许提交；生产接入、定时、跨节点、发信仍须 Owner 批准** |

**最终 verdict：PASS，无阻断。** 上一轮 `acb146bb` 的唯一包级阻断已关闭：正例顶层 `market_data_input` 现在写 READY/digest-bound consumed，旧静态探测只在 `history_probe`；负例无成员仍保持 UNAVAILABLE。

本轮只做独立审计，没有修改实现、生产、定时任务、发信或跨节点传送。Mac 只做 Git、文档和协调；项目代码、测试、探针只在 CN02 隔离目录执行。SSH 使用 `BatchMode=yes`、`StrictHostKeyChecking=yes`。

## 固定对象与唯一增量

- GitHub 分支头 `git ls-remote` 为 `ea27410585dfe680c24197a832bc804767b4fa15`。
- CN02 `fixed-tree/repo` HEAD 为 `ea274105`，tree 为 `560b317c`，`git status --porcelain` 为空。
- 相对 `acb146bb` 的唯一代码增量是 `config/sentiment/daily-eval/operator_mail.py` 的 26 行：`market_bound` 存在时生成 live `market_data_input`；READY 时写入绑定字段和 `history_probe`，UNAVAILABLE 时写入 live 降级结论。seal、runner、合同、binding 模块均未改。
- 版本化合同 SHA256 仍为 `8ff350177dcc781f4ae6e086e927f4a197b1ffa0e306428cd7097c4fd000fc16`。
- `drill/SUPERSEDED-BY-DRYRUN-MANIFESTS.txt` 仍在，旧 v3 不混入本轮 `dryrun/` 两例。

## 正例：12-09 历史 replay

证据根：`/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/dryrun/final-positive-replay-20261209/`。

| 对象 | SHA256 / 值 |
|---|---|
| SEALED | `7ba842cc4df3e06a7af00a02fc882b94b8a78a5428a89850e59bcb35b2e701e9` |
| PUBLICATION | `17062527ccb46c4db59e6622ef1612671b6c9198c5dc9daa4d28afa36a96f3ba` |
| MARKET-FACTS | `de1d96eaba51fd1ac913d29eb28664137b937fc9edc22f4db7fd075fb82801ff` |
| EMAIL-PACKAGE | `2704ef96e71733e9575dfa249ddeb1b31282c672dbe45f557707cfbd9f8c3e5b` |
| EMAIL-DRAFT.md | `93f92484ac3d8cdf0985de0793813c88d6a0bb4c6f813d577ae9b4b2b29f736d` |

- `PUBLICATION.receipt_sha256` 等于 SEALED SHA；`PUBLICATION.schema=quanthus.sentiment.daily-eval.publication.v1`；`EMAIL-PACKAGE.sealed_package_sha256`、`sealed_at`、`published_at`、`publication_status` 与 SEALED/PUBLICATION 全部一致。
- `SEALED.members["MARKET-FACTS.json"]`、实际 MARKET-FACTS SHA、`EMAIL-PACKAGE.market_facts_binding.member_sha256/actual_sha256/sealed_member_digest` 和 `market_data_input.member_sha256` 全部为 `de1d96ea…`。
- TDX 来源：market_date `2026-12-08`；`received_at=2026-12-08T18:59:39.946578+00:00`，即北京时间 `2026-12-09 02:59`，早于 09:25；raw SHA `b2e9f0785b27b344f469277ff1aa304979af90942163fea16e9503f6540adf6f`。
- 统计：股票行 5,225，priced 5,223；涨 4,882、跌 306、平 35（合计 5,223）；成交额 `1,557,138,509,913.65` CNY（约 15,571 亿元）。
- 五只宽基：上证 3,639.5948（+1.0824%）、深成 10,768.1753（+1.5939%）、沪深300 4,013.8429（+0.4941%）、创业板 2,335.8426（+1.5110%）、科创50 1,366.1623（+2.8452%）。
- `market_facts_binding.status=READY`，`effective_cutoff=2026-12-09T09:25:00+08:00`，`planned_cutoff=09:30`；`knowledge_cutoff` 02:59 小于有效截止。

### `market_data_input` 修复

正例顶层现为：

- `status=READY`、`reason=null`、`conclusion=READY: digest-bound TDX market facts consumed from the sealed member`；
- `market_date=2026-12-08`、`knowledge_cutoff=2026-12-08T18:59:39.946578+00:00`、`effective_cutoff=2026-12-09T09:25:00+08:00`；
- `source=tdx-daily-package`、`raw_sha256=b2e9f078…`、`member_sha256=de1d96ea…`、`sealed_member=MARKET-FACTS.json`、`endpoint=…/20261208.zip`；
- `history_probe` 嵌套旧静态探测：contract `quanthus.sentiment.market-data-input.v1`、sha256 `fdec913d…`、probed_at `2026-12-07T02:10:00+08:00`、旧 UNAVAILABLE 结论。

旧 UNAVAILABLE 不再位于顶层，不再与 READY 行情卡/摘要冲突。正例草稿行情段为“状态：就绪”，不含“资料不足/UNAVAILABLE”。

### PUBLICATION.status=LATE 的正确口径

`daily_contract.publication()` 比较实际封存时钟与 `day.opening`（09:30）。本 replay 在 `2026-12-11 15:37:02 +08:00` 执行，对 `2026-12-09 09:30` 必然写 `LATE`。这不是原包迟到，也不是当日按时生产；原窗资格由 02:59 < 09:25 决定。

## 负例：12-11 原窗迟到

证据根：`/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/dryrun/final-negative-original-window-20261211/`。

| 对象 | SHA256 / 值 |
|---|---|
| SEALED | `25e68cf74238730c0d0be8c330da76337806b6acc5b4b7d08dedddf344f03857` |
| PUBLICATION | `dddeb59948fe061068e46e3cf39ec12589fbc3548b730ef1d1ec63a1d8712d45` |
| MARKET-FACTS | 文件不存在；SEALED 无该成员 |
| EMAIL-PACKAGE | `7bce28af4d8b11b9ee8b068b2abc82dfe0f8e969334b1dca66a0087f20e0a248` |
| EMAIL-DRAFT.md | `7280e00e7de5c19acec087523e77842c8d89e7dd07d4940f0167748d21cbbf7f` |

- 真实 TDX：market_date `2026-12-10`，`received_at=2026-12-11T05:06:05.832151+00:00`，即北京时间 `2026-12-11 13:06`，晚于 `decision_cutoff=09:25`；raw SHA `eeabcf6c2b4683fc9a135eebff400eaaadadcd951678570e072753e80a3ed372`。
- `PUBLICATION.receipt_sha256` 等于 SEALED SHA；`status=LATE`，`published_at=2026-12-11T15:37:10.832924+08:00`。
- `EMAIL-PACKAGE` 没有 `market_facts_binding`；行情卡 `UNAVAILABLE`；顶层 `market_data_input` 保持旧静态 UNAVAILABLE 结论，符合“无成员负例保持 UNAVAILABLE”的约定。
- 负例 SEALED 的 5,340 个成员与生产 12-11 SEALED 的 5,340 个成员逐一相同、零差异；包只差 `sealed_at`、`published_at`、`sealed_package_sha256`、`publication_status` 和摘要中的延迟/按时文字；草稿只差“封存时间/发布时间”两行。

## 新闻面基线

- 正例 SEALED 有 4,572 个成员；独立 D29-only 基线有 4,571 个成员；共同成员 **0 差异**，唯一新增 `MARKET-FACTS.json`。
- 正例与 D29-only 基线的 `cards`、`dynamic_lead_card`、`hard_risk_alerts`、`watchlist_sections`、`missing_windows`、`slot_status`、`route_promotion_repair`、`counts` 全部相同。
- 正例草稿与 D29-only 基线只差行情段、整体判断中的行情就绪句和两行时间；新闻事件、方向、风险、观察点未改。
- 负例与生产 12-11 的新闻面完全一致；只降级行情卡。

## no-send 与生产

- 两例 manifest 均 `sender_invoked=false`、`transport_receipt_exists=false`；`dryrun/` 下 `TRANSPORT-RECEIPT.json` 计数为 0；runner 没有导入发送器。
- `send_enabled=true`、`transport=resend-or-manual-review` 是 schema 常量，不是发送动作。
- 生产代码仍 D29 `5deb9bf655e793c762e8fdde4bf86da743a76487`，PRE-RUN tree `6e19a8d1942f23ecf1f233b2648fc23dfd05eabf`；D44 未接入。
- 生产 12-11：SEALED `efe97888913ea5fecfeac7de344b328e2f07f57264a25436eac053aed7f3e1fe`，PUBLICATION `1b4f7e2e95a6ca48fd0364305c0a5051d2464cca852313ab4505fa8cab0af97d`，EMAIL-DRAFT `46bceaf97938f28e05c98b9f26c710eeb0f74b78f9e3ee895a204bd332c849d9`，EMAIL-PACKAGE `3fabb385f6aebac2d33bac0b64e745b5d60705fd44889be7f3efdeabb433907b`；TRANSPORT 仍是 09:29:12 的既有 `submitted_unverified`（`1a4b48d5…`）。
- 生产 12-09：SEALED `c5a7d2a0137125c520cadc5def0f1f339175ba890833f97b3f0c8d163b37e592`，PUBLICATION `842a2de0fb18744945882516c37efddfefa25e204c13ab6ffcdf5e59e8c5f93e`，EMAIL-DRAFT `2138f596f6543671cfce30b3dc4f130ffacceb80759dd7c26e2a55d098bae20c`，EMAIL-PACKAGE `cdb6114b54d2f58514741fe87b420a7e9f784d55900ea573300f1627ec7eb9d4`。
- 生产 receipt root `/srv/quanthus/receipts/p11-tdx` 仍不存在，生产环境未设置 `P11_TDX_RECEIPT_ROOT`。

## 测试与编译

CN02 新隔离克隆：`/srv/quanthus/work/p11-mvp-market-tdx-d44-audit-20261211.YKy5Ge/v6-test-ea274105`，HEAD `ea274105`，tree `560b317c`，Python 3.10.12 / pytest 6.2.5。

| 检查 | 结果 |
|---|---|
| 聚焦 facts+operator | 47 passed（0.49s） |
| `tests/unit/sentiment` | 314 passed（3.34s） |
| `compileall src config tests scripts` | 返回 0 |
| `maintenance_checks.py --base 5deb9bf6 --run` | 选中 10 路径，`selected=[]`、`executed=[]`、`effect_status=observing`，返回 0 |

本轮按最终门只跑 focused、sentiment、compileall、maintenance；未重跑全仓。上一轮全仓基线仍有 147 个 collection errors（系统 Python 缺 `duckdb`/`pyarrow`），不是本轮 D44 改动失败。

## 非阻断注意项

- `P11_TDX_RECEIPT_ROOT` 覆盖仍没有调用者/场景校验；生产 unit 必须确保不继承，建议后续限制为 dry-run runner。
- 新增 26 行 `market_data_input` 分支没有独立单元测试，当前由正例和负例两套正式 case 覆盖。
- 负例无成员时保持旧静态 UNAVAILABLE 块，符合本轮约定；若要显示 live 迟到原因，属于后续增强。
- 生产接入、定时任务、跨节点传送和正式日报切换仍须 Owner 批准；本轮没有执行。

## 证据索引

路径均相对 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/`。

| 证据 | SHA256 / 说明 |
|---|---|
| `fixed-tree/repo` | HEAD `ea274105`，tree `560b317c`，工作区干净 |
| `config/sentiment/market-temperature-minimum.v1.json` | `8ff350177dcc781f4ae6e086e927f4a197b1ffa0e306428cd7097c4fd000fc16` |
| `dryrun/final-positive-replay-20261209/sealed/2026-12-09/SEALED.json` | `7ba842cc4df3e06a7af00a02fc882b94b8a78a5428a89850e59bcb35b2e701e9` |
| `dryrun/final-positive-replay-20261209/sealed/2026-12-09/PUBLICATION.json` | `17062527ccb46c4db59e6622ef1612671b6c9198c5dc9daa4d28afa36a96f3ba` |
| `dryrun/final-positive-replay-20261209/sealed/2026-12-09/MARKET-FACTS.json` | `de1d96eaba51fd1ac913d29eb28664137b937fc9edc22f4db7fd075fb82801ff` |
| `dryrun/final-positive-replay-20261209/out/EMAIL-PACKAGE.json` | `2704ef96e71733e9575dfa249ddeb1b31282c672dbe45f557707cfbd9f8c3e5b` |
| `dryrun/final-positive-replay-20261209/out/EMAIL-DRAFT.md` | `93f92484ac3d8cdf0985de0793813c88d6a0bb4c6f813d577ae9b4b2b29f736d` |
| `dryrun/final-negative-original-window-20261211/sealed/2026-12-11/SEALED.json` | `25e68cf74238730c0d0be8c330da76337806b6acc5b4b7d08dedddf344f03857` |
| `dryrun/final-negative-original-window-20261211/sealed/2026-12-11/PUBLICATION.json` | `dddeb59948fe061068e46e3cf39ec12589fbc3548b730ef1d1ec63a1d8712d45` |
| `dryrun/final-negative-original-window-20261211/out/EMAIL-PACKAGE.json` | `7bce28af4d8b11b9ee8b068b2abc82dfe0f8e969334b1dca66a0087f20e0a248` |
| `dryrun/final-negative-original-window-20261211/out/EMAIL-DRAFT.md` | `7280e00e7de5c19acec087523e77842c8d89e7dd07d4940f0167748d21cbbf7f` |
| 审计根 `v5-d29-only/positive-20261209-d29-only/out/EMAIL-PACKAGE.json` | `cc58b2af68c0d3de79fa87bdd1a58be3c914bd062bb0b4d02bc51c04663b5336` |
| 审计根 `v5-d29-only/positive-20261209-d29-only/out/EMAIL-DRAFT.md` | `6fe6a7f226f6777b8bc88c729a405004729d6935bcb1d879189b3d9f0cdbd2ef` |

独立审计根：`/srv/quanthus/work/p11-mvp-market-tdx-d44-audit-20261211.YKy5Ge/`。

## 路径更正轻量复核回执（2026-12-11 16:26 +08:00）

PM 要求暂停把原 PASS 包作为最终证据，等待执行席修正两份最终 `DRYRUN-MANIFEST.json` 的 `candidate.repo`。本席只复核路径元数据及既有输出是否保持，不改实现、生产或证据。

复核结论：**通过，PASS 证据包恢复可作为最终证据**。两份修正后的 manifest SHA256 与执行席声明完全一致：

| case | manifest SHA256 | candidate.repo | card_status |
|---|---|---|---|
| `final-positive-replay-20261209` | `e37cfcdb7231ca033666e153f8093d1d2f269c6f74cd6977f16b319a8f31edf2` | `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/fixed-tree/repo` | `READY` |
| `final-negative-original-window-20261211` | `6ffd0a14ff3a2e80df920bb681bc9905699f16a0ab40564ad6876f6a079b7d4f` | `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/fixed-tree/repo` | `UNAVAILABLE` |

逐项核对：

- `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/fixed-tree/repo` 存在；HEAD 仍为 `ea27410585dfe680c24197a832bc804767b4fa15`，tree 仍为 `560b317cf8de51d398638263ce76932fc3213a23`。
- 正例重算文件 SHA：SEALED `7ba842cc…`、PUBLICATION `17062527…`、MARKET-FACTS `de1d96ea…`、EMAIL-PACKAGE `2704ef96…`、EMAIL-DRAFT `93f92484…`，与本报告原表一致。
- 负例重算文件 SHA：SEALED `25e68cf7…`、PUBLICATION `dddeb599…`、EMAIL-PACKAGE `7bce28af…`、EMAIL-DRAFT `7280e00e…`，与本报告原表一致；MARKET-FACTS 仍不存在。
- 正例 `EMAIL-PACKAGE.market_data_input.status=READY`，结论为 `READY: digest-bound TDX market facts consumed from the sealed member`，`sealed_member=MARKET-FACTS.json`，`member_sha256=de1d96ea…`。
- 负例 manifest 的 `build_output.card_status=UNAVAILABLE`；负例包继续使用原静态 UNAVAILABLE 结论。
- 两例 `no_send_evidence.sender_invoked=false`、`transport_receipt_exists=false`；两个 case 目录内 `TRANSPORT-RECEIPT.json` 计数均为 0。

本轮复核未改代码、未改生产、未重新执行 seal/build，也没有遇到 429 限流。除上述 candidate.repo 元数据修正外，原 PASS 报告的证据、测试和结论不需要改变。

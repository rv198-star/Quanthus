# P11 MARKET-TDX-D44 v5 独立复审（acb146bb）

审计对象：`codex/p11-market-tdx-d44-dryrun@acb146bbd00a744ca157aa980973f0329aa5fa8e`，tree `e532d3ac65c6f9d023a069261f40547e2ebc3576`。固定 bundle：`/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/d44-v5.bundle`。

审计日期：2026-12-11。审计席：D32/D44 原行情独立审计席。

模型记录：宿主 turn_context 记录 `model=group/deepseek-v4.1-flash`、`reasoning_effort=xhigh`；本回合未切换。未读取网关内部底层模型回执，因此只记录宿主配置，不把系统身份文案当作实际路由证据。

## 结论

| 范围 | 结论 |
|---|---|
| 适配器工程（TDX 单源、单次读字节、五指数固定身份、真实包计算、09:25 PIT、负例只降级行情） | PASS |
| 正式 `daily_eval.seal` 与 `daily_contract.publication()` 端到端正例 | PASS |
| 负例：原窗迟到、无成员、新闻正文与 D29 一致 | PASS |
| 两侧 SEALED / PUBLICATION / MARKET-FACTS / EMAIL SHA 绑定 | PASS |
| no-send 证据（未调用发送器、无 TRANSPORT-RECEIPT） | PASS |
| 正例 `EMAIL-PACKAGE` 的包内证据一致性 | **FAIL** |
| Owner 生产批准包 | **不允许**（一项包级阻断） |

总体 verdict：**FAIL**。失败只来自正例 `EMAIL-PACKAGE.json` 中旧的 `market_data_input.conclusion` 仍声明市场温度 `UNAVAILABLE`，与同一包的 `market_facts_binding=READY`、READY 行情卡和“市场温度与宽基就绪”摘要直接冲突。行情链路本身、正式封存、PIT、负例和新闻面均通过。

本轮只做独立审计，没有修改实现、生产、定时任务、发信或跨节点传送。Mac 只做 Git、文档和协调；项目代码、测试、探针只在 CN02 隔离目录执行。SSH 使用 `BatchMode=yes`、`StrictHostKeyChecking=yes`。

## 固定对象与可复现性

- GitHub 分支头 `git ls-remote` 为 `acb146bbd00a744ca157aa980973f0329aa5fa8e`。
- `d44-v5.bundle` 经 `git bundle verify` 通过，包含 `refs/heads/codex/p11-market-tdx-d44-dryrun` 的上述头；bundle 需要前置 `0229663c1fc28fecbae75547e4d03d9ccd45f2d3`，固定检出已具备。
- CN02 `fixed-tree/repo` 的 HEAD 为 `acb146bb`，tree 为 `e532d3ac`，`git status --porcelain` 为空。
- 版本化合同 `config/sentiment/market-temperature-minimum.v1.json` SHA256 为 `8ff350177dcc781f4ae6e086e927f4a197b1ffa0e306428cd7097c4fd000fc16`。
- v5 相对 `5d12acc7` 只增加 `scripts/p11_market_tdx_dryrun.py` 和 `market_temperature_facts.py` 的 `P11_TDX_RECEIPT_ROOT` 显式覆盖；没有把旧 v3 手组逻辑带入正式入口。
- `drill/SUPERSEDED-BY-DRYRUN-MANIFESTS.txt` 存在，0 字节，mtime `2026-12-11 14:57:00 +0800`，位于 `drill/` 父目录，覆盖 `positive-drill-20261211-v3` 等旧 drill；最终证据只在 `dryrun/` 两个 case 中。

## 正例：12-09 历史 replay

证据根：`/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/dryrun/final-positive-replay-20261209/`。

| 对象 | SHA256 / 值 |
|---|---|
| 生产输入 SEALED（strip 前） | `c5a7d2a0137125c520cadc5def0f1f339175ba890833f97b3f0c8d163b37e592` |
| SEALED | `b64dd829e650912432319b6807a29e8f2aca24b911f20a33a8ad9ec64b5ffd7a` |
| PUBLICATION | `7cdaa6f384c759e1fdaf8dd9dc2df0c9a8986def9c0c8499cc3bbbf26418ef43` |
| MARKET-FACTS | `13a5060a6d88b547d72af4245e0a258e339f6459fc694430ece6f8f3182fb98e` |
| EMAIL-PACKAGE | `74bda1a64b24b73cc8defd2c4a63fec43ef342213111329f05960f0bb2dd475e` |
| EMAIL-DRAFT.md | `13795722af0620b60d396b96fdbabafb3fd300d1d1c215be1c13a5e8af74c694` |

- `PUBLICATION.receipt_sha256` 等于 SEALED SHA；`PUBLICATION.schema=quanthus.sentiment.daily-eval.publication.v1`，由 `daily_contract.publication()` 生成，不是手工回执。
- `SEALED.members["MARKET-FACTS.json"]` 等于实际 MARKET-FACTS SHA；`EMAIL-PACKAGE.sealed_package_sha256` 等于 SEALED SHA；`market_facts_binding` 的 `member_sha256`、`actual_sha256`、`sealed_member_digest` 三者均为 `13a5060a…`。
- TDX 来源：market_date `2026-12-08`；adapter `received_at=2026-12-08T18:59:39.946578+00:00`，即北京时间 `2026-12-09 02:59`，早于 09:25；raw SHA `b2e9f0785b27b344f469277ff1aa304979af90942163fea16e9503f6540adf6f`，records SHA `5cf22fb43b6e1c7b8e58916c61fbfe110518765efea4950e1974930b9e4e3cad`。
- 统计：合同内股票行 5,225，priced 5,223；涨 4,882、跌 306、平 35（合计 5,223）；成交额 `1,557,138,509,913.65` CNY（约 15,571 亿元）。
- 五只宽基：上证 `sh.000001` 3,639.5948（+1.0824%）、深成 `sz.399001` 10,768.1753（+1.5939%）、沪深300 `sh.000300` 4,013.8429（+0.4941%）、创业板 `sz.399006` 2,335.8426（+1.5110%）、科创50 `sh.000688` 1,366.1623（+2.8452%）。
- `market_facts_binding.status=READY`，`effective_cutoff=2026-12-09T09:25:00+08:00`，`planned_cutoff=2026-12-09T09:30:00+08:00`；`knowledge_cutoff` 02:59 小于有效截止。

### PUBLICATION.status=LATE 的正确口径

`daily_contract.publication()` 比较实际封存时钟与 `day.opening`（09:30）。本 replay 在 `2026-12-11 14:56:11 +08:00` 执行，因此对 `2026-12-09 09:30` 必然写 `LATE`。这不表示 12-09 原始包迟到：原始包在 12-09 02:59 到件，早于 09:25，原窗资格成立。正例是历史 replay，不是当日按时生产；`PUBLICATION.status` 不能替代 `decision_cutoff` + `knowledge_cutoff` 的原窗判断。

## 负例：12-11 原窗迟到

证据根：`/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/dryrun/final-negative-original-window-20261211/`。

| 对象 | SHA256 / 值 |
|---|---|
| 生产输入 SEALED（strip 前） | `efe97888913ea5fecfeac7de344b328e2f07f57264a25436eac053aed7f3e1fe` |
| SEALED | `c35dacbcb1a19f5608a97e37f42ae835498113f7309372c8e2dfa16b70a17f9c` |
| PUBLICATION | `af65181868d734d45f12d1b8764a52119132bd5813f784a4958fd1523795ec59` |
| MARKET-FACTS | 文件不存在；SEALED 无该成员 |
| EMAIL-PACKAGE | `6cfe7a48875cc46cb320b68ca7ca397616bb3fe5c5929a1a4fa644fd6c8f3792` |
| EMAIL-DRAFT.md | `67834f2e863dcafa80e8a14726a69881db0a18bc97d45f8dca754876c10ae977` |

- 真实 TDX：market_date `2026-12-10`，`received_at=2026-12-11T05:06:05.832151+00:00`，即北京时间 `2026-12-11 13:06`，晚于 `decision_cutoff=09:25`；raw SHA `eeabcf6c2b4683fc9a135eebff400eaaadadcd951678570e072753e80a3ed372`，records SHA `5e7406c135c884d299ad4ddc998a5f7f80f5f9b929dca1b202de0e404eacaab5`。
- `PUBLICATION.receipt_sha256` 等于 SEALED SHA；`PUBLICATION.status=LATE`，`published_at=2026-12-11T14:56:37.365542+08:00`。这既是 replay 时钟晚于 09:30 的结果，也与真实包 13:06 晚于 09:25 一致；决定性门是知识截止，不是 replay 时钟。
- `EMAIL-PACKAGE` 没有 `market_facts_binding`；行情卡 `UNAVAILABLE`，摘要为“资料不足…本视角不形成市场温度判断”。
- 负例 SEALED 的 5,340 个成员与生产 `2026-12-11` SEALED 的 5,340 个成员逐一相同，零差异；只差 `sealed_at` 等信封字段，且没有 MARKET-FACTS。
- 负例 `EMAIL-PACKAGE` 与生产 12-11 D29 包只差 `sealed_at`、`published_at`、`sealed_package_sha256`、`publication_status`（LATE vs ON_TIME）和摘要中的“延迟封存/按时封存”；`cards`、`global_projection`、风险、watchlist、缺项、slot_status、route_promotion_repair 全部相同。负例草稿与生产 12-11 草稿只差“封存时间/发布时间”两行。

## D29 新闻面保真

为隔离 D44 的唯一增量，本席在 CN02 审计隔离目录用同一 `acb146bb` 代码、同一 12-09 输入、空 receipt root 重跑了一次 D29-only 基线：`/srv/quanthus/work/p11-mvp-market-tdx-d44-audit-20261211.YKy5Ge/v5-d29-only/positive-20261209-d29-only/`。

- D29-only 基线 SEALED 有 4,571 个成员；正例 SEALED 有 4,572 个成员。两者共同成员 **0 差异**，唯一新增是 `MARKET-FACTS.json`。
- 正例与 D29-only 基线的 `cards`、`dynamic_lead_card`、`hard_risk_alerts`、`watchlist_sections`、`missing_windows`、`slot_status`、`route_promotion_repair`、`counts` 全部相同。
- 两者包级差异只在 `global_projection`（行情卡和 overall 的行情字段）、`market_facts_binding`、`sealed_at`/`published_at`/`sealed_package_sha256` 和摘要；正文差异只在行情段、输入完整性一句和时间两行。
- 这证明 D44 对 12-09 新闻面的影响是“新增一个已绑定行情成员并改变行情卡”，没有改动新闻事件、风险、watchlist 或路由修复结果。

## no-send 证据

- runner 没有导入或调用 resend 发送器；源码只出现 `pre-transport` 注释和 manifest 字段。
- 两个 `DRYRUN-MANIFEST.json` 都记录 `sender_invoked=false`、`transport_receipt_exists=false`；`dryrun/` 下 `TRANSPORT-RECEIPT.json` 计数为 0。
- `EMAIL-PACKAGE.send_enabled=true`、`transport=resend-or-manual-review` 是 schema 常量；正式 notifier 发送的是 `EMAIL-DRAFT.md` 文本，本审计没有调用发送器，也没有新增发送回执。
- 生产 12-11 的 `TRANSPORT-RECEIPT.json` 仍是 `2026-12-11 09:29:12` 的既有 `submitted_unverified`，SHA256 `1a4b48d54f9481309a8ef3b56b55fb39e3e08c5768a6f6cc42ed318597a59674`；不是本轮新增。

## 生产未变

- 生产代码修订仍为 `5deb9bf655e793c762e8fdde4bf86da743a76487`（D29），`PRE-RUN.json` 的 `code_revision` 也是该值；D44 没有进入生产。
- 生产 12-11：SEALED `efe97888913ea5fecfeac7de344b328e2f07f57264a25436eac053aed7f3e1fe`，mtime `09:29:11`；EMAIL-DRAFT `46bceaf97938f28e05c98b9f26c710eeb0f74b78f9e3ee895a204bd332c849d9`；EMAIL-PACKAGE `3fabb385f6aebac2d33bac0b64e745b5d60705fd44889be7f3efdeabb433907b`；均保持 09:29 的现件。
- 生产 12-09：SEALED `c5a7d2a0137125c520cadc5def0f1f339175ba890833f97b3f0c8d163b37e592`，PUBLICATION `842a2de0fb18744945882516c37efddfefa25e204c13ab6ffcdf5e59e8c5f93e`，EMAIL-DRAFT `2138f596f6543671cfce30b3dc4f130ffacceb80759dd7c26e2a55d098bae20c`，EMAIL-PACKAGE `cdb6114b54d2f58514741fe87b420a7e9f784d55900ea573300f1627ec7eb9d4`；均保持 09:29:07 的现件。
- 观察到生产在 15:05-15:15 仍在写 `sealed/2026-12-14/` 的滚动工作区和 `control/2026-12-14.json`；该 lane 的 `runtime_revision` 是 D29 `5deb9bf6`，属于既有生产滚动流程，不是 D44 dryrun 或本审计写入。12-11/12-09 的验收现件未变。
- 生产 receipt root `/srv/quanthus/receipts/p11-tdx` 当前不存在；生产 shell 未设置 `P11_TDX_RECEIPT_ROOT`。

## 测试与编译

CN02 固定版本独立克隆：`/srv/quanthus/work/p11-mvp-market-tdx-d44-audit-20261211.YKy5Ge/v5-test-acb146bb`，HEAD `acb146bb`，tree `e532d3ac`，Python 3.10.12 / pytest 6.2.5。

| 检查 | 结果 |
|---|---|
| `PYTHONPATH=src pytest -q tests/unit/sentiment/test_market_temperature_facts.py tests/unit/sentiment/test_operator_mail.py` | 47 passed（0.42s） |
| `PYTHONPATH=src pytest -q tests/unit/sentiment` | 314 passed（3.05s） |
| `PYTHONPATH=src python3 -m compileall -q src config tests scripts` | 返回 0 |
| `maintenance_checks.py --base 5deb9bf6 --run` | 选中 10 个路径，`selected=[]`、`executed=[]`、`effect_status=observing`，返回 0 |
| 全仓 `pytest -q` | 6 skipped、147 collection errors；首个错误为系统 Python 缺 `duckdb`/`pyarrow`（如 `tests/test_base_build_audit.py`），属既有环境基线，不是 D44 代码失败 |

runner 和 `P11_TDX_RECEIPT_ROOT` 覆盖没有独立单元测试；其验证来自上述两个实际 case 和 manifest。

## 阻断与上线条件

### B1（阻断 Owner 整包批准）：正例包内旧 UNAVAILABLE 结论仍存在

正例 `EMAIL-PACKAGE.json` SHA `74bda1a64b24b73cc8defd2c4a63fec43ef342213111329f05960f0bb2dd475e` 的 `market_data_input` 仍来自 `config/sentiment/market-data-input.v1.json`（SHA `fdec913d96f07ed42665cf5f2e94115d0aa94e8a3a7d33e622cdc0368828b4ae`，probed_at `2026-12-07T02:10:00+08:00`），其 `conclusion` 写“CN02 当日没有治理后的现有市场数据产品…市场温度视角按合同渲染 UNAVAILABLE 并绑定本证据”。同一包却同时有：

- `market_facts_binding.status=READY`，`sealed_member_digest=13a5060a…`；
- 行情卡 `READY`，`overall_assessment.status=READY`；
- 摘要“市场温度与宽基就绪”；
- 正例草稿行情段“状态：就绪”，且不含“资料不足/UNAVAILABLE”。

该字段不是行情卡或正文的渲染输入，正式 notifier 发送的是 `EMAIL-DRAFT.md` 文本；但 `EMAIL-PACKAGE.json` 是 Owner/operator 的正式证据包，包内对同一市场状态给出相反结论，属于包级一致性缺陷。它是 D29 遗留字段（D29-only 基线的包 `cc58b2af68c0d3de79fa87bdd1a58be3c914bd062bb0b4d02bc51c04663b5336` 也有相同块），D44 没有把它收敛；现在 READY 行情使冲突直接可见。

结论：**阻断“整包 PASS / Owner 直接批准”**，不阻断行情卡和正文的技术正确性。最小处置是由 Worker 在 READY 时移除/条件化旧 `market_data_input`，或更新静态探测结论并明确它是旧证据；也可由 Owner 书面豁免该遗留字段，但审计不代替该决定。

### 非阻断条件

- `P11_TDX_RECEIPT_ROOT` 覆盖没有调用者/场景校验，任何进程设置它都会覆盖合同生产根。当前生产未设置、生产代码仍是 D29、生产 receipt root 不存在；D44 启用前必须由生产 unit 明确不继承该变量，最好把覆盖限制在 dry-run runner。
- runner 没有独立单元测试；当前证据是两个实际 case 的 manifest。
- `drill/SUPERSEDED-BY-DRYRUN-MANIFESTS.txt` 是目录级空标记，不是逐目录清单；它已覆盖 v3 所在父目录，最终证据未混入 v3。

## 未跑项

- 没有重新采集 TDX、没有跨节点传送原包、没有改生产/cron、没有发信、没有接生产。
- 没有在 v5 上重跑 09:26 合成边界；12-11 真实 13:06 迟到负例已覆盖更晚的知识截止拒绝。
- 没有用 v5 重跑 CN01 12-07 原始包；本轮正例使用既有 12-08 包，12-07 不是本轮 D44 对象。
- 全仓测试未在完整依赖环境执行；系统 Python 缺 `duckdb`/`pyarrow`，只完成了 sentiment 聚焦和全量。

## Owner 批准前的条件

1. 处理 B1：READY 时不再输出旧 UNAVAILABLE `market_data_input.conclusion`，或由 Owner 明确豁免并记录该字段为历史探测。
2. 生产接入时确保 `P11_TDX_RECEIPT_ROOT` 不被继承；明确生产 receipt root 的创建/回退/停用条件。
3. 保留 09:25 为不可放宽的正式最晚到件门；replay 的 `PUBLICATION.status=LATE` 只能解释为回放时钟晚于历史时钟，不能报成当日按时生产。
4. 生产接入、定时任务、跨节点传送和正式日报切换仍须 Owner 另批；本轮没有执行，也不构成 Owner 批准。

## 证据索引

路径均相对 `/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/`，另标注审计根。

| 证据 | SHA256 / 说明 |
|---|---|
| `d44-v5.bundle` | bundle verify okay；头 `acb146bb…`，需前置 `0229663c…` |
| `fixed-tree/repo` | HEAD `acb146bb`，tree `e532d3ac`，工作区干净 |
| `config/sentiment/market-temperature-minimum.v1.json` | `8ff350177dcc781f4ae6e086e927f4a197b1ffa0e306428cd7097c4fd000fc16` |
| `dryrun/final-positive-replay-20261209/sealed/2026-12-09/SEALED.json` | `b64dd829e650912432319b6807a29e8f2aca24b911f20a33a8ad9ec64b5ffd7a` |
| `dryrun/final-positive-replay-20261209/sealed/2026-12-09/PUBLICATION.json` | `7cdaa6f384c759e1fdaf8dd9dc2df0c9a8986def9c0c8499cc3bbbf26418ef43` |
| `dryrun/final-positive-replay-20261209/sealed/2026-12-09/MARKET-FACTS.json` | `13a5060a6d88b547d72af4245e0a258e339f6459fc694430ece6f8f3182fb98e` |
| `dryrun/final-positive-replay-20261209/out/EMAIL-PACKAGE.json` | `74bda1a64b24b73cc8defd2c4a63fec43ef342213111329f05960f0bb2dd475e` |
| `dryrun/final-positive-replay-20261209/out/EMAIL-DRAFT.md` | `13795722af0620b60d396b96fdbabafb3fd300d1d1c215be1c13a5e8af74c694` |
| `dryrun/final-negative-original-window-20261211/sealed/2026-12-11/SEALED.json` | `c35dacbcb1a19f5608a97e37f42ae835498113f7309372c8e2dfa16b70a17f9c` |
| `dryrun/final-negative-original-window-20261211/sealed/2026-12-11/PUBLICATION.json` | `af65181868d734d45f12d1b8764a52119132bd5813f784a4958fd1523795ec59` |
| `dryrun/final-negative-original-window-20261211/out/EMAIL-PACKAGE.json` | `6cfe7a48875cc46cb320b68ca7ca397616bb3fe5c5929a1a4fa644fd6c8f3792` |
| `dryrun/final-negative-original-window-20261211/out/EMAIL-DRAFT.md` | `67834f2e863dcafa80e8a14726a69881db0a18bc97d45f8dca754876c10ae977` |
| `receipts/20261208/tdx-package.zip` | `b2e9f0785b27b344f469277ff1aa304979af90942163fea16e9503f6540adf6f` |
| `receipts/20261208/astock-package-records.json` | `5cf22fb43b6e1c7b8e58916c61fbfe110518765efea4950e1974930b9e4e3cad` |
| `receipts/20261210/tdx-package.zip` | `eeabcf6c2b4683fc9a135eebff400eaaadadcd951678570e072753e80a3ed372` |
| `receipts/20261210/astock-package-records.json` | `5e7406c135c884d299ad4ddc998a5f7f80f5f9b929dca1b202de0e404eacaab5` |
| 审计根 `v5-d29-only/positive-20261209-d29-only/out/EMAIL-PACKAGE.json` | `cc58b2af68c0d3de79fa87bdd1a58be3c914bd062bb0b4d02bc51c04663b5336` |
| 审计根 `v5-d29-only/positive-20261209-d29-only/out/EMAIL-DRAFT.md` | `6fe6a7f226f6777b8bc88c729a405004729d6935bcb1d879189b3d9f0cdbd2ef` |

独立审计根：`/srv/quanthus/work/p11-mvp-market-tdx-d44-audit-20261211.YKy5Ge/`。

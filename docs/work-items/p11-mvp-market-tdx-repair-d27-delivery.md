# P11/MARKET-TDX-REPAIR-D27 返修固定交付

返修分支：`codex/p11-market-tdx-repair-d27`。实现与验证闭包：commit `227161b85dd6ab89a00387ebf5c891bac15115cb`，tree `2d643212810e51896a9916a4eef87de8f4717137`。基底为 `codex/p11-market-minimum-001@f7e3ed90b9cbb554fdf086be14228d8cc8a7fc38`；旧固定提交保留。本文档提交只新增交付说明，不改变上述实现闭包的验证证据。

## 第 27 条执行边界

- 验收期只使用同一最近完整交易日的现成、合格 TDX 日包。合同 `config/sentiment/market-temperature-minimum.v1.json` 的 `source_priority` 只有 `tdx-daily-package`。
- Daily READY、Daily+TDX 拼包、Astock 单取、5M、新闻推导行情在本候选不可达：适配器删除 Daily loader 和拼包逻辑；合同若混入第二来源会以 `TDX_ONLY_SOURCE_CONTRACT_REQUIRED` 拒绝。
- 缺包、覆盖不足、摘要错误、日期错、接收时点缺失或晚于封存都 fail-closed。消费侧隔离样张把这些失败降级为市场温度“资料不足”，新闻事件与其他板块照常。
- 未改 Astock/P10/CURRENT/TDX 调度/新闻/生产/发信/main；未新增定时任务或跨节点传送；未补采、未回补。

## 真实 TDX 绑定复核

CN01 只读核对原包，未复制、未运行：

- `/srv/quanthus/receipts/cn01-daily-collection/tdx-presence/20261207/evidence.json`，711,052 bytes，SHA256 `9b89559a37c0299963c9d8a293aa47a916344b14a69a4451059fa2868d3bd72b`。
- `/srv/quanthus/receipts/cn01-daily-collection/tdx-presence/20261207/tdx-package.zip`，2,769,136 bytes，SHA256 `184b73882a582bec7460a5e7494fbe2538ecfd8cce23a3bdc2f36e345cdb5b8f`。
- 回执字段：`market_date=2026-12-07`、`received_at=2026-12-07T14:24:03.337834+00:00`、`record_count=53315`、`priced_count=52997`、`status=SUCCESS`、endpoint `https://www.tdx.com.cn/products/data/data/g4day/20261207.zip`。
- 原审计已独立重算该包：上涨 1,534、下跌 3,554、平盘 134，成交额 1,573,883,654,225.70 元，五只宽基齐全。因跨节点步骤尚无授权，本轮未把 CN01 原包搬到 OCI-US/CN02，也未在 CN01 执行项目代码；“真实包在新返修代码上再生”列为未跑项，真实数值仅作为已有原包与独立复核证据引用。
- CN01 同日 Daily 事件仍为 `ASTOCK_DAILY_CUTOFF / failed / execution_authorized=false`，仅作背景，不进入候选路径。

## 工程验证（OCI-US）

目录：`/srv/quanthus/work/p11-mvp-market-tdx-20261208/`。GitHub 固定版本检出 `227161b85dd6ab89a00387ebf5c891bac15115cb` / tree `2d643212810e51896a9916a4eef87de8f4717137`；Python 3.12.3；隔离 venv pytest 9.2.0。

- `PYTHONPATH=src python -m pytest -q tests/unit/sentiment/test_market_temperature_facts.py tests/unit/sentiment/test_global_projection.py tests/unit/sentiment/test_operator_mail.py`：14/14 通过。
- `compileall`（适配器、投影、正式邮件入口、影子脚本、三组测试）：通过。
- `python scripts/maintenance_checks.py --base f7e3ed90b9cbb554fdf086be14228d8cc8a7fc38 --head 227161b85dd6ab89a00387ebf5c891bac15115cb --run`：paths 8 项，selected/executed 为空，`effect_status=observing`。
- `make check PYTHON=/srv/quanthus/work/p11-mvp-market-tdx-20261208/venv/bin/python MAINTENANCE_BASE=f7e3ed90b9cbb554fdf086be14228d8cc8a7fc38`：实际运行，退出 2；doctor 与 compileall 通过，pytest 收集阶段出现既有依赖基线错误 149 项，6 skipped，未到项目测试断言。日志 `make-check-final.log`，SHA256 `bfae6a56ee0d2b8556f3d20af7456eb0dd1ef30c49dd7e33aabadf16aa84b949`。该结果不作为代码通过，也不掩盖为本轮新增失败。
- CN02 GitHub 全量克隆超时/停滞，改用 OCI-US；CN02 未形成验证闭包，按未跑项记录。没有使用 bundle/scp 传代码。

## 封存→卡片/总判断隔离样张

脚本：`scripts/p11_market_tdx_shadow.py`。它用合成封存输入调用正式 `config/sentiment/daily-eval/operator_mail.py` 构建入口；行情快照由同一 TDX-only 适配器从受控合成包生成。正向包包含 5,600 条合同内股票行与五只宽基，仅证明接入路径，不作为市场事实。

OCI-US 输出目录：`/srv/quanthus/work/p11-mvp-market-tdx-20261208/shadow-synthetic-full/`；结果 `shadow-synthetic-full.log` SHA256 `7f80ed4c6a8a4e3074f7838bb87b2cbd6e2a3b0d1d9ee1da087144075218c9bc`。

- 正向样张 `with-market/EMAIL-DRAFT.md`：2,258 bytes，SHA256 `0ce9a57ba8c20399ece6ccd8a46f9927246b48d54bc15e5ebe70c660fd202d6d`。市场温度 `READY`，卡面标明 TDX 日包、2026-12-07 收盘、整包实际收到时间、成交额、上涨/下跌/平盘和五只宽基收盘涨跌；总判断背景引用同一事实。新闻标题仍出现。
- 迟到/坏快照：`MARKET_FACTS_KNOWLEDGE_AFTER_SEAL` 拒绝，随后无行情构建 `without-market/EMAIL-DRAFT.md`：1,741 bytes，SHA256 `6869a609fcede8433fe53efc19f83245e554942709caa986d23b08651e5fe50e`。市场温度 `UNAVAILABLE`，新闻 cards 仍为 1，证明行情失败只影响依赖它的内容。
- 样张证据 SHA：`MARKET-FACTS.json` `0388d2ff9ddb27a500834ccf524a95e66b2edfdd879f981b60a9d2f35157bb16`；`with-market/EMAIL-PACKAGE.json` `93311479b868090a81c217d6c30f4d8ec41f176a2422e6b69710c4ba158b7e54`。

## 拒绝条件

- 非 `quanthus.sentiment.market-temperature-facts.v1`、非 TDX 单源、市场日缺失/不匹配。
- TDX evidence 非 SUCCESS、zip 缺失、zip bytes/SHA 与 evidence 不一致、块错位、块数不一致、重复/越界、记录数或 priced 数不符。
- 覆盖低于 5,000 条沪深合同内股票行，或五只宽基中少于四只有效。
- `received_at`/`knowledge_cutoff` 缺失、无时区、晚于封存时间。
- 合同混入 Daily、Astock 单取或任何第二来源路径。

## 未跑/未决

- 未在 CN01 执行项目代码，未把 CN01 原包跨节点复制；真实包再生待 PM 明确同节点或跨节点授权路径。
- 未接入 R6：本候选只证明独立回放接入点，不把已审计 FAIL 的 R6 合并逻辑带回。R6 返修固定后，PM 需核对集成闭包。
- 未新增生产定时任务、跨节点传送或正式日报切换；这些都保留给 Owner 批准。

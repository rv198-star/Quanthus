# P11 MVP 独立审计：MARKET-MINIMUM-001

2026-12-08 · 结论 **FAIL，暂缓提交 Owner 上线批准包**。2026-12-07 的 TDX 单包通过：CN01 原包独立重算与交付一致，固定实现重跑的快照逐字节一致。组合路径有一项 PIT 错误，主备选择有一项回退错误。修复与复审前，市场温度卡维持“资料不足”。

## 固定对象

- 依据：[治理约定第 23–25 条](../design/p11-governance-charter.md)、[#801](https://github.com/rv198-star/Quanthus/issues/801)。工单仍开放，行情最低事实已改由 P11 承接。
- 实现分支 `codex/p11-market-minimum-001`；commit `1df751bf737c6fb6a756eac7c608aae9dff26515`，tree `537c88901764e7ac03a0a4f61f67d1a7287042c5`。CN01、CN02 均核对到该 commit/tree。
- 交付文档头 `f7e3ed90b9cbb554fdf086be14228d8cc8a7fc38`，tree `59def418c41c1c0422b202cb9e849c55de93b82d`，在实现上只新增 `docs/work-items/p11-mvp-market-minimum-001-delivery.md`。实现基底为 `eebab7f25bf9e9ee3633a87dce06426ead968bf7`，实现差异只有 P11 自有的合同、适配器、测试三条路径。

## 第 23–25 条核对

| 审计点 | 结论 | 依据 |
| --- | --- | --- |
| 最低事实与背景用途 | PASS（适配器范围） | 沪深 A 股收盘涨跌广度、成交额、至多五只宽基收盘及涨跌；成交量等是同包附带字段。适配器输出独立行情快照，未写入事件流。正式卡片和总判断如何消费，留给接入验证。 |
| 已有来源优先与读写边界 | PASS（范围）／FAIL（主备行为） | 配置按 Daily READY 1d → TDX 日包；Daily 仅汇总 1d，5M 成员只参与包校验。适配器无网络采集，仅写指定输出；没有 Astock、CN01 Daily、P10、CURRENT、定时或报告入口改动。整包少数缺项才可用现有 Astock 接口、最多五只；此版本未实现该支路，12-07 的五只均来自 TDX。 |
| 最近完整交易日与 PIT | PASS（12-07 TDX 样本）／FAIL（组合） | 12-07 日包收盘后收到，在次日 09:29 封存前已有快照；市场日与知识时间分开。适配器接收调用方给定的交易日，正式接入须用交易日历选择封存前最近完整交易日，并据封存时钟拒绝迟到快照。混合来源时间缺陷见下。 |
| CN02 工程验证 | 聚焦检查 PASS；全仓检查未通过 | 精确闭包聚焦测试 6/6、目标编译成功、维护规则选取成功；全仓运行在 pytest 收集阶段中止，详见日志。 |

## 阻断项与复审条件

1. **PIT：组合快照把后到指数标成较早可知。** `market_temperature_facts.py:389` 仅写入 `source.received_at`；`:474–480` 从同日 TDX 补指数时仍沿用 Daily 的时间，且输出的指数来源字段不含独立可用时钟。CN02 在固定实现上用同日合成包复现：Daily `2026-12-07T16:10:00+08:00`、TDX `2026-12-07T22:24:03+08:00`，组合输出却把 `knowledge_cutoff` 写成 16:10。若使用这个时间筛选历史快照，16:10 至 22:24 的判断会看到尚未收到的指数。复审应覆盖两个来源分别晚到的顺序，按所用来源中最晚的已验证可用时间定整份快照的截止点，保存分源时钟；缺失或无效的时钟应拒绝。
2. **回退：Daily 能通过文件校验却未达覆盖要求时，跳过了合格 TDX。** `:419–442` 在 Daily loader 成功后直接选中它，`:346–350` 才检查股票行数；`:466–468` 只处理宽基不足，其他资格失败会直接抛出。CN02 合成验证：Daily 的 READY、manifest 和成员校验通过，但覆盖 1 行、阈值 2 行（正式合同为 5,000）；同日 TDX 单独提供时成功，两者同时提供却以 `STOCK_ROW_COUNT_BELOW_CONTRACT` 退出。应在选择来源时完成与所用事实对应的资格检查，保留失败理由；复审覆盖“Daily 合格则优先”“Daily 覆盖不足但 TDX 合格则整包回退”“两个都不合格则资料不足”。

CN02 可复跑脚本和日志位于下述审计目录的 `repro-pit-fallback.py` / `repro-pit-fallback.log`，SHA256 分别为 `fa6dd23b559a5fa9a31e24d947381a7fd4368d60ae9df5521fc1b1bd6e4a7293` / `d9d807ba766c7d875cd4419a8df5e39c52ce2dc8b4739ddabf15c073e1620c0f`。冻结的六条测试中，混合来源测试只断言来源和宽基数量，未覆盖两项失败条件。

## CN01 真实包复核

使用 `/srv/quanthus/work/p11-mvp-market-minimum-001-20261207/` 中现存文件。隔离副本的 `input-tdx-20261207/evidence.json` 与 `tdx-package.zip` 和原有 CN01 `/srv/quanthus/receipts/cn01-daily-collection/tdx-presence/20261207/` 内容一致。未重新获取数据。

| 证据（相对隔离目录） | SHA256 |
| --- | --- |
| `input-tdx-20261207/evidence.json` | `9b89559a37c0299963c9d8a293aa47a916344b14a69a4451059fa2868d3bd72b` |
| `input-tdx-20261207/tdx-package.zip`（2,769,136 bytes） | `184b73882a582bec7460a5e7494fbe2538ecfd8cce23a3bdc2f36e345cdb5b8f` |
| `isolated-output/MARKET-FACTS-20261207-tdx.json`（3,792 bytes） | `0edc2124916a825daa0d06f610eb1132c48ad4a52abc2fef90bad008e3bfce1d` |

独立使用标准库读取 ZIP，按 `.cod` 的代码与序号定位 `.md1`，检查标识与序号无重复，从原始字段重算。沪深北原包共 53,315 条，按固定合同代码段取沪深股票 5,225 行（排除北交所），5,222 行有可比价：**涨 1,534 / 跌 3,554 / 平 134**。成交额 **1,573,883,654,225.70 元**，成交量 103,469,335,896 股。指数收盘、昨收、涨跌比率、成交额和成交量逐项与快照匹配：

| 宽基 | 代码 | 收盘 | 昨收 | 涨跌 |
| --- | --- | ---: | ---: | ---: |
| 上证指数 | sh.000001 | 3600.6209 | 3618.6890 | −0.4993% |
| 深证成指 | sz.399001 | 10599.2380 | 10701.0591 | −0.9515% |
| 沪深300 | sh.000300 | 3994.1096 | 4005.7912 | −0.2916% |
| 创业板指 | sz.399006 | 2301.0727 | 2354.0882 | −2.2521% |
| 科创50 | sh.000688 | 1328.3672 | 1361.0836 | −2.4037% |

来源为 [TDX 官方 12-07 日包](https://www.tdx.com.cn/products/data/data/g4day/20261207.zip)，回执 HTTP 200。北京时间 12-07 22:24:03.337834 收到整包，亦为快照 `knowledge_cutoff`；23:31:13.212795 生成。按原 `generated_at` 在内存用固定实现再生，快照 3,792 bytes 和 SHA256 均一致。CN01 同日 scheduled Daily 事件为 `ASTOCK_DAILY_CUTOFF / failed / execution_authorized=false`；真实验收限定于该 TDX 单包，Daily+TDX 的真实同日组合待验收。

## CN02 检查与交付边界

CN02 Python 3.10.12，审计目录 `/srv/quanthus/work/p11-mvp-market-minimum-001-20261207/audit-verify.M4UE0y/`，其中 `repo/` 为同节点独立检出的固定实现。Mac 只做文档、Git 与协调；节点身份预核使用 NexusDock，最终证据核对、复现和留档使用 `BatchMode=yes`、`StrictHostKeyChecking=yes` 的既有 SSH 路径。未修改交付证据、Astock、P10、CURRENT、生产任务或日报，未跨节点传送行情快照。

| 检查 | 结果 | 审计目录日志及 SHA256 |
| --- | --- | --- |
| `PYTHONPATH=src python3 -m pytest -q tests/unit/sentiment/test_market_temperature_facts.py` | 6/6，退出 0 | `focused.log` · `a4ce3c4d2d126cf54794b588fe0568dcf174b80e68913316f73e0da7b9f1c64b` |
| `PYTHONPATH=src python3 -m compileall -q`（两处目标 Python 文件） | 退出 0 | `compileall.log` · `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `python3 scripts/maintenance_checks.py --base <实现基底> --head <实现提交> --run` | 检出三条差异路径；选中和执行均为 0；`observing`，退出 0 | `maintenance.log` · `1e9ab49e6186979a44a533df9c1315806d488c2b2f48b0fb0ca43d5135bb81f2` |
| `make check PYTHON=python3 MAINTENANCE_BASE=<实现基底>` | 退出 2；收集阶段 147 项导入错误（缺 `duckdb` 26、`pyarrow` 120、`test_decision_api` 1），6 跳过；未到 planning-check | `make-check.log` · `c7cbf7fb1b7543812f72941b8a64a048c5d02d1ed6cca751095ab6961ffbb987` |

由 PM 组织修复并提交新的固定闭包，再审 PIT、主备切换、同日组合和消费者输出。接入证据须覆盖封存前按期快照、缺包或迟到只影响市场温度卡、卡面标实际来源，并让市场事实只作为背景。若仍无合格同日组合证据，批准材料须写清实际启用路径及未覆盖项。生产接入、P11 定时任务、CN01→CN02 传送与正式日报切换分别列入 PM 给 Owner 的批准范围。

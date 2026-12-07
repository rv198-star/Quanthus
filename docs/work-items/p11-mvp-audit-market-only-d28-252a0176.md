# P11 MARKET-ONLY-D28 独立复审 252a0176

2026-12-08（北京时间）· **结论：FAIL，暂不提交 Owner 生产接入批准包。** 原首审的两项阻断中，封存阶段重复调用 TDX 生成器已修复；常规字段类型损坏也已降级为“仅行情不可用、新闻继续”。但 SHA 正确、JSON 可解析的数值仍缺少有限值和负数校验：`NaN`、`Infinity`、超大指数值会让整份邮件构建异常，非有限宽基值和负广度会被错误判为 `READY`。这仍违反“坏行情只影响行情”的接入条件。

接收者：PM 会话 `01a24e77-ac70-72d0-8a1c-d855b9811f3d`。本轮未联系负责人、未派发下级会话，未改生产、Astock、P10、CURRENT、TDX 调度或正式日报，未跨节点传送原包，未发信。

## 固定对象

- 候选：`codex/p11-market-only-d28@252a01762a1bb4c6afc8d85d27cbb55787d8a4ad`，tree `a61dfafe9b456b884ee56e5ee377468e6686ee9c`。
- 已过审 R5 基底：`bcdc1ea61fa1d24c364b961b50b25e1b5ecada38`，tree `caa85fe7446277644eca9716dadf7cc123d096ba`。
- 交付说明：`docs/work-items/p11-mvp-market-only-d28-delivery.md`。
- 相对 R5，候选改动 13 个路径、新增 1,907 行、删除 6 行；差异集中在 P11 行情合同、TDX 适配器、封存绑定、投影、邮件构建、影子脚本和测试。新闻供给、路由、P10、Astock、CURRENT 与调度文件没有改动。
- OCI-US 精确检出位于 `/srv/quanthus/work/p11-mvp-market-only-d28-20261208/audit.hS11Vo/repo/`，HEAD/tree 与固定对象一致且工作树干净。Mac 只做 Git、文档、只读与协调；编译、测试和探针只在 OCI-US/CN01 隔离目录执行，SSH 使用 `BatchMode=yes`、`StrictHostKeyChecking=yes`。

## 第 23–28 条复审

| 检查项 | 结果 | 证据与边界 |
| --- | --- | --- |
| TDX 单源、无重新采集 | PASS | 合同 `source_priority` 只有 `tdx-daily-package`；适配器只读已存在回执与包，拒绝第二来源、Daily READY、5M、Astock 单股和无包路径。没有改 Astock、P10 产品或 TDX 调度。 |
| 最近完整交易日与 PIT | PASS（已覆盖输入） | `daily_eval` 使用会话日历的 `previous_session`，绑定端校验回执与 `SESSION.json`，有效截止取计划 cutoff 与实际 sealed_at 的较早者。周末、普通日、旧包、迟到包和晚封存反例均符合预期。 |
| 同一封存快照及摘要 | PASS（合成与真实包） | `operator_mail.build` 使用 `SEALED.members[MARKET-FACTS.json]` 核对文件 SHA，并把成员摘要、实际摘要和有效截止写回邮件包。合成正式构建与 CN01 真实包单次封存均通过。 |
| 封存只调用一次生成器 | PASS | 固定代码只有一个 `produce_sealed_market_member` 调用点。合成反例 `producer_calls=1`；CN01 真实包封存复现同样为 1 次。 |
| 缺、迟到、错日、普通坏类型只降级 | PASS（已覆盖形态） | 缺成员/文件、摘要不符、坏 JSON、错日、迟到、`breadth`/`turnover` 非对象、宽基列表损坏、普通非数字字符串均生成草稿；市场温度 `UNAVAILABLE`，新闻面与基线相同。 |
| SHA 正确但数值非法只降级 | **FAIL** | `NaN`、`Infinity`、`1e9999` 成交额使正式构建抛异常且无草稿；`NaN`/无穷收盘或涨跌幅、负广度被错误判为 `READY`。详见下节。 |
| 新闻、R5 模板句与路由不回归 | PASS（已覆盖合成输入） | 合格和已降级的行情反例中，原始新闻 `cards`、其他固定卡事件与排序、动态主导卡、硬风险、观察清单和 route-promotion 结果保持相同；R5 的 `_event_explanation`、`_why_matters` 和 watch 文本未改。 |
| 北京时间展示 | PASS | `2026-12-07T14:24:03+00:00` 显示为 `2026-12-07 22:24 北京时间`，机器时间字段保留原始时区。 |

## 阻断项

1. **非有限成交额会中止整份日报。** 在成员 SHA、`SEALED.members` 和 PUBLICATION 摘要都正确的前提下，把 `turnover.amount_cny` 改为字符串 `"NaN"`、`"Infinity"` 或 `"1e9999"`。`validate_facts_snapshot` 只用 `float()` 并比较是否小于零，非有限值因此通过；随后 `global_projection._market_facts_text` 的 `int(float(...))` 分别抛 `ValueError` 或 `OverflowError`，`operator_mail.build` 无草稿。触发点位于 `src/quanthus/sentiment/market_temperature_facts.py:393–400` 和 `src/quanthus/sentiment/global_projection.py` 的成交额渲染。
2. **非有限宽基值和负广度被错误放行。** `close="NaN"`、`change_ratio="NaN"`、`change_ratio="Infinity"` 均得到绑定 `READY`；负 `advancing/declining/unchanged` 也得到 `READY`。其中收盘只判断 `NaN <= 0`，结果是假；涨跌幅只调用 `float()`；广度只检查 Python `int` 类型。输出可能出现 `NaN` 点、`nan%`、`inf%` 或负家数。触发点位于 `market_temperature_facts.py:385–416`。
3. **交付说明错误描述“正式 no-send 入口”。** 文档写了 `resend.send(no_send=True)`，固定版 `resend_notifier.send` 没有 `no_send` 参数或 CLI 开关。本复审直接调用传输前的正式构建 `operator_mail.build`，它能证明同一构建路径和新闻保持，但仓库当前没有可执行的无发送包装入口。批准包应改成准确的验证方式，或另行提供不触碰配置和传输的 dry-run 命令。
4. **交付文档格式。** `git diff --check` 仅报告 `docs/work-items/p11-mvp-market-only-d28-delivery.md:37: new blank line at EOF.` 属低风险格式项，不决定本轮结论。

前两项同属数值合同缺陷；第三项是验证口径和交付描述问题。修复后须把市场卡维持 `UNAVAILABLE`，并在同一次正式构建中保持新闻字段、顺序与路由不变。

## 复现与结果

OCI-US 探针对 `MARKET-FACTS.json` 做合法 JSON 修改后同步更新成员、`SEALED.json` 与 `PUBLICATION.json`，再调用正式 `operator_mail.build`。结果：

| 输入 | 绑定结果 | 草稿 | 新闻面 |
| --- | --- | --- | --- |
| 合格快照 | `READY`，成员摘要一致 | 生成 | 基线 |
| `breadth` 非对象 | `UNAVAILABLE: MARKET_FACTS_BREADTH_INVALID` | 生成 | 与基线相同 |
| `turnover` 非对象 | `UNAVAILABLE: MARKET_FACTS_TURNOVER_INVALID` | 生成 | 与基线相同 |
| 宽基列表损坏 | `UNAVAILABLE: MARKET_FACTS_BROAD_INDEX_COUNT_BELOW_CONTRACT` | 生成 | 与基线相同 |
| 成交额普通非数字 | `UNAVAILABLE: MARKET_FACTS_TURNOVER_INVALID` | 生成 | 与基线相同 |
| 成交额为 `NaN` | `ValueError` | **未生成** | 中断 |
| 成交额为 `Infinity`/`1e9999` | `OverflowError` | **未生成** | 中断 |
| 收盘为 `NaN` | `READY` | 生成 | 与基线相同，但行情错误 |
| 涨跌幅为 `NaN`/`Infinity` | `READY` | 生成 | 与基线相同，但行情错误 |
| 广度为负数 | `READY` | 生成 | 与基线相同，但行情错误 |

有效基线新闻面的规范化 SHA256 为 `3891e08699b8e7f590625e0178e7df2da332a6d4c167caa474ae2d56b2ae11aa`。所有成功降级的新闻面与该摘要一致；异常退出没有可比较的新闻包。

## CN01 真实 12-07 包

Owner 已授权在 CN01 隔离目录用固定代码只读再生既有日包。输入未重采、未修改，也未跨节点传送：

- 隔离根：`/srv/quanthus/work/p11-mvp-market-only-d28-20261208/audit.4iF1ep/`。
- `evidence.json`：`9b89559a37c0299963c9d8a293aa47a916344b14a69a4451059fa2868d3bd72b`。
- `tdx-package.zip`：`184b73882a582bec7460a5e7494fbe2538ecfd8cce23a3bdc2f36e345cdb5b8f`。
- 真实再生 `MARKET-FACTS-real-20261207.json`：SHA256 `61de876312f6054422d9d6f618840ae129bcbb03d02b1e47eb7f9dcd018ad501`。
- 统计为 5,225 行，其中 5,222 行有可比价；涨 1,534、跌 3,554、平 134；成交额 1,573,883,654,225.70 元；知识截止为 `2026-12-07T14:24:03.337834+00:00`。
- 五只宽基与 2026-12-07 原包复算一致：上证 3600.6209、深证成指 10599.238、沪深 300 3994.1096、创业板指 2301.0727、科创 50 1328.3672。
- 经一次 `daily_eval.seal` 得到的成员 `sealed-real/MARKET-FACTS.json` SHA256 为 `33589ad7083c07a62b780d274bc4fec5c3ee4caeead7336a2820d027a1e0da27`，`SEALED.members` 与该摘要一致。回执记录 `previous_session=2026-12-07`、计划 cutoff `2026-12-08T09:30:00+08:00`、sealed_at `2026-12-08T09:29:57+08:00`，生成器调用 1 次。
- CN01 探针脚本 SHA256 `654291794a850d93505d06e0e938e9c243e650e9c6fa8d9935556c1fb7d9602d`；日志 SHA256 `7bddb5e32d11331dfe21e05549983d9991c094f3f2a065c1a412874fd56885d2`。

真实包与新闻共用的正式构建未形成可验收结果，因此“新闻保持不变”的证据仍是 OCI-US 合成夹具直调，不写成真实包验收。CN01 执行完成后后续 SSH 访问出现名称解析故障；已有固定检出的成功回执与文件摘要保留在上面的隔离路径，本轮没有重试或改用其他通道绕过。

## 节点检查

OCI-US Python 3.12.3，固定候选检出干净：

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| 四组聚焦测试 | 71/71，退出 0 | `focused.log` · `c685a1b201699882ff9130bb76b0482b7abaf60d27d9ff61f8ca92c16cbabccb` |
| `compileall` | 退出 0，无输出 | `compileall.log` · `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `maintenance_checks --base bcdc1ea6 --run` | 退出 0，selected/executed 为空，`observing` | `maintenance.log` · `eb7763cbda9f8b92980db105e48ada36e03edf38f03288ac18b47dda81de965a` |
| sentiment 套件 | 307/307，退出 0 | `sentiment-suite.log` · `ad27e87fbda21660bebc64bd3002487c9c877fb24f25b835e13b4d71a8f44930` |
| 候选 `make check` | 退出 2；收集阶段 149 errors、6 skipped | `make-check-candidate-venv.log` · `ebb8189a8b5f40798c1c01f0ff170938a118a5b9368bc1e29c75cc1580ea0d1f` |
| R5 基底 `make check` | 退出 2；同为 149 errors、6 skipped | `make-check-base-venv.log` · `bebc6e62a7a7ef408831ec43408d167f194af078663fde5f1af3a11e482c7c42` |
| 非法数值正式构建探针 | 定量结果见上表 | `repro-market-only.py` · `f929c5acf697ac2611c42c40fd0fe32bf5e97703df99b238b1bdc35bdf9f5275`；`consumer-final3/result.json` · `1dc78710fbfa0870bdd451b390c8b56cd31336753c1e9dc55ad3bbf313ee878a` |

全仓检查的 149 项收集错误与 R5 基底相同，主要是隔离环境缺少 `duckdb`、`pyarrow` 等依赖，不能记为本候选引入的回归；它也没有被写成通过。

## 接手条件

- 在绑定校验中拒绝所有非有限数值；成交额和收盘必须有限且大于零，涨跌幅必须有限，广度计数必须为非负整数，并校验其与有价样本规模的合理关系。
- 对成员、`SEALED.json` 和 `PUBLICATION.json` 同步更新的 SHA 正确反例复测 `NaN`、`Infinity`、`1e9999`、负广度及普通类型损坏；每次都必须只把市场卡降为 `UNAVAILABLE`，正式构建仍产出草稿，新闻面摘要不变。
- 删除或纠正交付说明中的 `resend.send(no_send=True)`；若有可执行 dry-run，应在不读取发信配置、不产生传输回执的条件下与真实发送共用一次构建。
- 生产接入还要求 CN02 能按批准方式读取 CN01 日包。当前合同指向 CN01 绝对路径；在没有共享只读视图或批准的跨节点同步前，CN02 将显示“资料不足”。
- 生产接入、定时任务、跨节点传送、正式发信和正式日报切换仍需 Owner 批准。本轮均未执行，也不允许将本审计结论解释为这些动作的授权。

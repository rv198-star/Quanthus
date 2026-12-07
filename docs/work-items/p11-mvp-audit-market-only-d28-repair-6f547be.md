# P11 MARKET-ONLY-D28 返修复审 6f547be5

2026-12-08（北京时间）· **结论：FAIL，暂不提交 Owner 生产接入批准包。** `6f547be5` 已关闭 `252a0176` 中的 `NaN`、`Infinity`、负广度和明显超大值失败路径：同一正式构建会把市场卡降为 `UNAVAILABLE`、正常生成新闻草稿，新闻面摘要保持不变。返修仍未把广度计数与同一快照的 `stock_universe` 建立关系，也不拒绝布尔型指数值；因此域内假数、负 `priced_rows` 和错误字段类型仍会被当成 `READY`。

接收者：PM 会话 `01a24e77-ac70-72d0-8a1c-d855b9811f3d`。本轮只审固定返修，不改生产、Astock、P10、CURRENT、TDX 调度或正式日报；不跨节点传送原包，不发信，不派发下级会话。

## 固定对象与差异

- 返修：`codex/p11-market-only-d28@6f547be50c5de67e06d7b5f6dace98f315acc3e7`，tree `fce6da03a965bdcccd610406463fefd52e32a4ef`。
- 父候选：`252a01762a1bb4c6afc8d85d27cbb55787d8a4ad`。
- 固定差异仅 `src/quanthus/sentiment/market_temperature_facts.py` 和 `tests/unit/sentiment/test_operator_mail.py`，共新增 67 行、删除 5 行；TDX 读取、封存、PIT、摘要绑定、新闻、路由和投影代码没有变化。
- OCI-US 新隔离检出：`/srv/quanthus/work/p11-mvp-market-only-d28-repair-20261208/audit.6F547be/repo/`，HEAD/tree 精确一致且工作树干净。
- `git diff --check` 对 `252a0176..6f547be5` 无错误。固定头中的交付说明尚未包含 Worker 后续的 no-send 文档纠正，因此本审计只以传输前的 `operator_mail.build` 为准确口径。

## 原阻断复核

| 输入（SHA 与发布摘要同步更新） | `6f547be5` 结果 | 草稿 | 新闻面 |
| --- | --- | --- | --- |
| `amount_cny="NaN"` | `UNAVAILABLE: MARKET_FACTS_TURNOVER_INVALID` | 生成 | 与基线相同 |
| `amount_cny="Infinity"` | `UNAVAILABLE: MARKET_FACTS_TURNOVER_INVALID` | 生成 | 与基线相同 |
| `amount_cny="1e9999"` | `UNAVAILABLE: MARKET_FACTS_TURNOVER_INVALID` | 生成 | 与基线相同 |
| `close="NaN"` | `UNAVAILABLE: MARKET_FACTS_BROAD_INDEX_INVALID` | 生成 | 与基线相同 |
| `change_ratio="NaN"` / `"Infinity"` | `UNAVAILABLE: MARKET_FACTS_BROAD_INDEX_INVALID` | 生成 | 与基线相同 |
| 负广度 | `UNAVAILABLE: MARKET_FACTS_BREADTH_INVALID` | 生成 | 与基线相同 |
| 成交额超过 `1e14` | `UNAVAILABLE: MARKET_FACTS_TURNOVER_INVALID` | 生成 | 与基线相同 |
| 收盘超过 `1e9`、涨跌幅超过 ±0.5 | `UNAVAILABLE: MARKET_FACTS_BROAD_INDEX_INVALID` | 生成 | 与基线相同 |

上述每次均走同一传输前正式 `operator_mail.build`；有效基线新闻面的规范化 SHA256 为 `3891e08699b8e7f590625e0178e7df2da332a6d4c167caa474ae2d56b2ae11aa`，所有成功降级案例的新闻面均与该摘要相同。原阻断中的“非法数值会中断整份日报”已退场。

封存生成器仍只有一次调用，探针 `producer_calls=1`。`252a0176` 父候选已通过的 TDX 单源、`previous_session`/有效 cutoff、成员摘要、北京时间展示和已覆盖新闻保持，在本返修的两文件差异下没有回归路径。

## 剩余阻断

1. **广度三项没有和 `priced_rows` 对账。** 真实快照中三项之和等于 `stock_universe.priced_rows`。在固定返修上构造 `priced_rows=5222`、但三项合计 5288 的 SHA 正确快照，绑定仍为 `READY` 并生成错误行情；把 `priced_rows` 改为 `-1` 也仍是 `READY`。`validate_facts_snapshot` 没有校验 `stock_universe`，也没有检查：
   - `advancing + declining + unchanged == priced_rows`；
   - `rows >= priced_rows >= 0`；
   - 两项上下界与实际股票范围相容。
2. **域内“大值”仍可绕过单项上限。** 把 `advancing` 改为 `999999`，保留 `priced_rows=5222`，绑定仍为 `READY`。当前只把每个广度分量限制在 `0..1_000_000`，没有与 5,225 行股票全集和 5,222 有价行对账，因而可用看似合法但总量矛盾的数生成市场卡。
3. **指数数值仍接受错误 JSON 类型。** `close=true`、`change_ratio=false` 经 `float()` 分别变成 `1.0`、`0.0`，绑定判为 `READY`。生产者合同和真实快照使用字符串；消费校验应明确拒绝布尔值和其他不符合 schema 的标量类型，再做有限值检查。

这些案例都由正式构建成功产出草稿且新闻面保持不变，说明“降级隔离层”有效；问题在于错误行情仍被允许进入 `READY`。对 Owner 批准而言，这不满足“SHA 正确但字段类型/数值坏只降级行情”的完整合同。

## 真实 12-07 包边界

- `252a0176` 已在 CN01 隔离目录成功读取并再生真实包：5,225 行、5,222 有价、涨跌平 1,534/3,554/134、成交额 1,573,883,654,225.70；五只宽基和知识截止与世界标准复算一致。
- `6f547be5` 的新增 sanity 上限均高于该真实包的 1,573,883,654,225.70 元成交额、最大约 10,599 点收盘、约 2.4% 日变动和 5,225 行覆盖率。使用这些真实值构造的固定返修 `READY` 正例通过，说明上限本身不会挡住该样本。
- 在 `6f547be5` 上从原包再次生成未完成。CN01 的既有别名当前名称解析失败；Tailscale 设备可见，但直接 SSH 使用现有主机校验与凭据被拒。没有关闭主机校验、改用其他未授权通道或传送原包。该次真实包重跑保持未决，上述正例只证明“真实数值不会被 sanity 上限误挡”，不替代 6f 的原包读取验收。

## 检查与证据

OCI-US Python 3.12.3：

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| 四组聚焦测试 | 73/73，退出 0 | `focused.log` · `ecfce5133d313357b49e31dab60b16616a27c284349cde276b440d9e528e8885` |
| sentiment 套件 | 309/309，退出 0 | `sentiment-suite.log` · `9ef5af8768e6c0b85f36a8498e810558340a7e8fdedaf09e82b30a14062479e5` |
| `compileall` | 退出 0，无输出 | `compileall.log` · `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `maintenance_checks --base 252a0176 --head 6f547be5 --run` | 退出 0，selected/executed 为空，`observing` | `maintenance.log` · `f2a158ef396a89cbb5b9c3d003c166f469cf09b9e2c12afcc64b246f28a9e004` |
| 原阻断正式构建探针 | 全部成功降级，新闻相同，生产者 1 次 | `repro-market-only.log` · `6c76363f58abc79d4d6c87c91ae80d96c4a80caa6686f952763e05fbb63a9f99`；`consumer-repro2/result.json` · `0fcf48590b0476fe2dfcc0465a5a322ac780d9e8b813c1aee188deb7a29f28ee` |
| 广度关系与类型探针 | 3 项阻断均复现，所有草稿新闻摘要相同 | `relation-probe.py` · `87cae53ec0cffd8ab618590c76585a62edbe20e890d4fc06407d4f5a62079aa7`；`relation-probe.log` · `27ebeba852bc437dc3d549144156dfa34ca672a21b4b0e52306e745b138ffbc8`；`relation-output/result.json` · `5ed8dab5d489d10284c7a6900a85356c0fb4c332317625fb740c4cb9b9b97adf` |
| `make check` | 退出 2；收集阶段 149 errors、6 skipped | `make-check.log` · `e1028ddadb35b770164923c18ea51a403e1903dcfdfe3716470f6215b9256737` |

证据根：`/srv/quanthus/work/p11-mvp-market-only-d28-repair-20261208/audit.6F547be/`。

全仓 149 项收集错误与 R5 基底及父候选相同，来自隔离环境缺少 `duckdb`、`pyarrow` 等依赖，不是本次两文件返修引入的失败；本结论没有把它写成通过。

## 放行条件

- 要求 `stock_universe` 为对象，`rows`、`priced_rows` 为非负整数，且 `0 <= priced_rows <= rows`；要求 `advancing + declining + unchanged == priced_rows`。
- 对 `close`、`change_ratio` 先校验 schema 允许的字符串类型并拒绝布尔值，再执行有限值和业务范围检查。
- 添加 SHA 正确、正式 `operator_mail.build` 的同入口反例：求和矛盾、`priced_rows` 为负/超 rows、域内超大广度、布尔指数值。市场卡必须 `UNAVAILABLE`，草稿必须生成，新闻面摘要必须保持 `3891e086…`。
- 由新固定头在可访问的 CN01 隔离目录完成一次真实 12-07 原包再生与摘要绑定；真实包、新闻直调和无发送验证的边界分别记录。
- Worker 后续文档纠正应使用传输前 `operator_mail.build` 这一准确口径，并进入新的固定 SHA。
- 生产接入、定时任务、跨节点传送、正式发信和正式日报切换仍需 Owner 批准。本轮均未执行。

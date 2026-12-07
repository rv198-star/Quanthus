# P11/MARKET-MINIMUM-001 行情最低事实交付

固定交付：`codex/p11-market-minimum-001` 最新头；实现闭包为 `1df751bf737c6fb6a756eac7c608aae9dff26515`，tree `537c88901764e7ac03a0a4f61f67d1a7287042c5`。本文档闭包在最终提交中记录，基底为 `origin/codex/p11-mvp@eebab7f2`。

## 范围与边界

- 只覆盖市场温度卡最低事实：沪深主要宽基收盘/涨跌、全市场成交额、涨跌广度。
- 全市场统计优先读正常 Astock Daily 已验证 READY 的前一交易日 1d 日K；指数最多五只。Daily 不含指数时，可用同一交易日 TDX 日包补齐指数。TDX 日包也可作为整包备用来源。两个来源都无验证包时 fail-closed，P11 不补采、不修采集。
- 不改 Astock 仓库、CN01 Astock Daily、P10 产品、CURRENT 指针、生产 cron、正式邮件或跨节点传送。新增定时任务和 CN01→CN02 传送仍须 Owner 批准。
- 适配器只使用 Python 标准库；TDX 二进制块格式沿用 Astock 0.9.12 已验证 `.cod/.md1` 语义，仅在 P11 自有代码内做只读适配。

## 交付文件

- `config/sentiment/market-temperature-minimum.v1.json`：版本化最低输入合同，冻结主备顺序、五只宽基、沪深股票代码段、单位、完整性阈值和 PIT 规则。
- `src/quanthus/sentiment/market_temperature_facts.py`：只读适配器和 CLI。校验 Daily READY、manifest/member SHA、TDX evidence 与 zip SHA；输出 `quanthus.sentiment.market-temperature-facts.v1`。
- `tests/unit/sentiment/test_market_temperature_facts.py`：六条聚焦合同测试。

## 真实证据

CN01 隔离目录：`/srv/quanthus/work/p11-mvp-market-minimum-001-20261207/`。节点代码检出均为实现闭包 revision/tree。

### 2026-12-07 TDX 整包快照

生成命令（CN01，Python 3.10.12，`PYTHONPATH=$repo/src`）：

```sh
python3 -m quanthus.sentiment.market_temperature_facts \
  --contract "$repo/config/sentiment/market-temperature-minimum.v1.json" \
  --market-date 2026-12-07 \
  --tdx-receipt "$base/input-tdx-20261207" \
  --output "$base/isolated-output/MARKET-FACTS-20261207-tdx.json"
```

输出：`/srv/quanthus/work/p11-mvp-market-minimum-001-20261207/isolated-output/MARKET-FACTS-20261207-tdx.json`，SHA256 `0edc2124916a825daa0d06f610eb1132c48ad4a52abc2fef90bad008e3bfce1d`，3,792 bytes。

- 来源：TDX 官方日包 `https://www.tdx.com.cn/products/data/data/g4day/20261207.zip`；HTTP 200；zip SHA256 `184b73882a582bec7460a5e7494fbe2538ecfd8cce23a3bdc2f36e345cdb5b8f`；实际收到时间 `2026-12-07T14:24:03.337834+00:00`。
- 市场日：`2026-12-07`；knowledge_cutoff 同实际收到时间，不回填历史可见时间。
- 覆盖：沪深股票口径 5,225 行，priced 5,222 行；北交所明确排除。
- 涨跌广度：上涨 1,534、下跌 3,554、平盘 134。
- 成交额：1,573,883,654,225.70 元；成交量 103,469,335,896 股。
- 宽基：上证指数 3600.6209（-0.4993%）、深证成指 10599.238（-0.9515%）、沪深300 3994.1096（-0.2916%）、创业板指 2301.0727（-2.2521%）、科创50 1328.3672（-2.4037%）。

### Daily/TDX 可用性缺口

- CN01 标准发布根 `/srv/quanthus/data/daily/releases/` 当前无 READY 包，`/srv/quanthus/data/daily/current/CURRENT.json` 不存在。
- 2026-12-07 scheduled Daily 在 21:00 截止失败，事件 `/srv/quanthus/receipts/cn01-daily-collection/events/daily-2026-12-07-cn01-astock.json`：`ASTOCK_DAILY_CUTOFF`、`status=failed`、`execution_authorized=false`。22:28 后观察到手动 dated service 正在运行，但本任务未介入，也未把未完成工作目录当作输入。
- 2026-12-04 的旧布局包 `/srv/agentdock/astock-daily/runs/2026-12-04-full-20261205T0045Z/package` 的 READY 与 manifest SHA `3daaf4a21a47d80afb8ce540318d968d04819f91d280d1fd1bd81c460d1ff95b` 一致，83 个成员 SHA 全部匹配；summary：10,448 SUCCESS、2 EMPTY、0 failed、总 10,450 请求。它只含股票、不含指数，因此不能单独满足市场温度卡；同日没有 TDX receipt，Daily+TDX 指数组合尚无真实同日验收证据。

## 验证

- CN02 `/srv/quanthus/work/p11-mvp-market-minimum-001-20261207/repo`，revision/tree 同上：`PYTHONPATH=src python3 -m pytest -q tests/unit/sentiment/test_market_temperature_facts.py`，6/6 通过。
- CN02 同目录：`python3 scripts/maintenance_checks.py --base eebab7f25bf9e9ee3633a87dce06426ead968bf7 --head 1df751bf737c6fb6a756eac7c608aae9dff26515 --run`，返回 `maintenance.check-selection.v1`，paths 三项，selected/executed 为空，effect_status `observing`。
- CN02 同目录：`PYTHONPATH=src python3 -m compileall -q src/quanthus/sentiment/market_temperature_facts.py tests/unit/sentiment/test_market_temperature_facts.py`，通过。
- 本机未运行项目代码；本机只做 git、文档和 SSH 传输。GitHub 直连在 CN02 不稳定，固定版本通过本地生成的 git bundle 传到 CN02/CN01，节点均核对精确 revision/tree。

## 未决与 Owner 批准边界

- 12-08 起 TDX 定时任务 16:23 取包；若 Daily 无 READY，TDX 已可单独提供本轮三项最低事实。若未来以 Daily 为主，指数部分仍需同一交易日 TDX 或最多五只现有 Astock 行情接口补取；后者尚未实现，因为本日 TDX 已覆盖五只指数，未触发零星补取路径。
- 上线需要 PM/Owner 批准的最小生产方案：在 CN01 成包后生成 P11 自有 `MARKET-FACTS.json`，再经批准的只读跨节点传送或共享读取路径供 CN02 封存；当前未创建定时任务、未改 cron、未改正式日报、未改 Astock Daily。
- 若 Daily 和 TDX 当日都没有验证包，市场温度卡继续显示“资料不足”；不用新闻填槽，不使用 5M，不做历史回补。

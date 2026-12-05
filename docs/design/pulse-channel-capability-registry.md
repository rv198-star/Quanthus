# Pulse 渠道能力清单

**Design status:** approved for the Pulse shadow package

**Delivery gate:** open for isolated use, production activation requires a separate P10 decision

**Owner:** P10 data line

Pulse 读取共享的 `/srv/quanthus/config/secrets/vendor-keys.json`。本清单维护字段、限额、延迟、用途和已知缺口，provider adapter 与 `src/quanthus/pulse.py` 保持同一记录契约。

| Provider | Pulse 用途 | 主要接口与字段 | 频率/延迟 | 当前状态与缺口 |
| --- | --- | --- | --- | --- |
| Finnhub | 全球新闻、数字资产新闻、SPY 行情背景 | `news?category=general` 与 `news?category=crypto` 的 `headline/summary/url/datetime/source`；`quote` 的 `c/d/dp/h/l/o/pc/t` | 共享 API 额度；请求间隔由配置固定为至少 8 秒 | 新闻发布时间来自 Unix `datetime`，收件时钟单独记录。页面 enrichment 只对关键词候选做有界补取 |
| Alpha Vantage | EUR/USD 即时与日线、WTI 现货日频参考 | `CURRENCY_EXCHANGE_RATE`；`FX_DAILY`；`WTI` 的 `date/value` | 请求间隔由配置固定为至少 8 秒。日线和 WTI 可能滞后 | CN02 r5 三接口 HTTP 200。`"."` 保留为 `NULL`，不转成零值。WTI 现货不计作 `CL.FUT` 期货覆盖 |
| FRED | 日频宏观背景 | `DGS10`、`VIXCLS`、`DCOILWTICO` CSV | 日频，发布滞后按来源保留 | 可读时纳入宏观背景，不能作为盘中数据。观测日和收件时间分开保存 |
| Official web/PDF | NSA/ONCD/CISA 联合公告、行业响应和 MiniMax 官方发布 | White House 联合声明 HTML/PDF、Anthropic 联合声明、MiniMax IR/Blog 页面 | 无凭证，按配置顺序串行读取 | White House 联合声明、Anthropic 和 MiniMax 页面已在 CN02 返回 200。NSA/CISA 独立页面返回 403，联合声明保留 White House 官方 PDF 原件 |
| TickFlow | A 股和美股科技股日线背景 | `1d` klines 的 OHLCV | 免费层日线，VIX、FX、原油代理可能空结果 | A 股和美股科技股可作背景或 proxy。空结果输出具名 `UNAVAILABLE` |
| yfinance | 可选日线快照 | AAPL、NVDA、MSFT、EURUSD、VIX、CL、SPX 代理 | 受第三方依赖和上游策略影响 | 可选补充。安装或上游失败不拖垮其他 provider |
| GDELT 2.0 | 已弃用 | DOC `artlist` JSON | 直连和代理均持续 HTTP 429 | 2026-12-05 起从 Pulse 配置移除，不再作为候选或验收来源 |
| MarketWatch RSS | 旧全球新闻回退 | RSS `title/description/link/pubDate` | 依赖 feed 稳定性 | 已淘汰，不进入 Pulse 配置 |
| astock snapshot | P10 已有快照补充 | 版本化 JSON 记录 | 由 P10 另行生成 | 可选输入，不是 Pulse 运行依赖 |

## Finnhub rolling-snapshot handling

Finnhub category responses are rolling snapshots. Pulse applies the declared P10
`(window_start, window_end]` window locally using `source_published_at`; it never
uses `received_at` as an event clock. Out-of-window rows are written to
`REJECTED-OUT-OF-WINDOW.jsonl` with `BEFORE_WINDOW` or `AFTER_WINDOW` and remain
bound to the provider raw-response hash. Missing provider publication clocks stay
visible with `event_time_status=MISSING` for a separate review.

News deduplication prefers `finnhub + article_id`, then canonical URL, then a
title/body hash. A retained row carries `raw_response_shas` for every snapshot
that repeated it. Duplicate rows are preserved in `DUPLICATES.jsonl` with
`duplicate_of`; coverage reports count retained event identities rather than raw
article rows.

Page enrichment is bounded and optional. Each attempted page records
`page_status`, `source_page_raw_response_sha`, `source_page_content_sha256`,
`source_page_content_completeness`, and the page receipt clock. A 429, empty body,
or metadata-only page remains a named source condition.

## 记录边界

每条记录保留 `source_first_seen_at`、`source_published_at`、`received_at`、`knowledge_cutoff`、`source_scope`、`as_of`、`instrument_type` 和 `raw_response_sha`。`source_published_at` 缺失时保持 `null`，不会用收件时间替代。期货、指数、现货和 proxy 保持各自 `instrument_type`。

每次运行产生 `RECORDS.jsonl`、`RUN-MANIFEST.json`、`RESULT.json` 和 `raw/`。运行结果写入 `/srv/quanthus/work/<job-id>/`，服务日志和回执写入 `/srv/quanthus/logs/pulse/` 与 `/srv/quanthus/receipts/pulse/`。`production_mutation` 固定为 `false`，生产激活需要单独的代码、timer、CURRENT 和数据发布验收。

## 凭证边界

Pulse 配置只声明 provider endpoint、字段和限额，不保存 token。adapter 通过共享 secrets registry 读取 provider key，日志、URL、manifest 和回执均对 `token`、`apikey` 参数做脱敏。

数字资产分类与事件簇规则见 [Pulse event taxonomy](pulse-event-taxonomy.md)。Finnhub 页面 enrichment 和 Official web/PDF provider 保留 `source_page_title`、`source_page_description`、`source_page_raw_response_sha`、`source_identity` 和页面状态，支持把官方公告、行业报道和价格反应放进同一事件簇。

CN02 首次官方源取证根为 `/srv/quanthus/work/pulse-official-coverage-20261205`，`SOURCE-MATRIX.json` SHA256 为 `2a4866624a31007f2f21c174979294e8094d72bbfad899f13cf569e881d424df`，`OFFICIAL-COVERAGE.json` SHA256 为 `00bd52112c9f06b997445f4ad1e227302a043099e1765cbaed84558a5763168f`。White House HTML、联合声明 PDF、Anthropic 官方联合声明和 MiniMax 官方页面均已保存原件摘要。

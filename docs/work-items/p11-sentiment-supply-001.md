# Pulse | P11-SENTIMENT-SUPPLY-001 舆情供数模块

状态：`PULSE_PHASE_2_IMPLEMENTED / SHADOW_ONLY`

## 分阶段交付

| 阶段 | 交付 | 当前状态 |
| --- | --- | --- |
| 第一阶段 | 独立采集程序、统一记录契约、CLI、原始响应和可复核结果包 | 已完成 |
| 第二阶段 | Docker 镜像、HTTP API、服务健康检查、API/CLI 共用的请求与回执契约 | 已完成，保持 SHADOW_ONLY |

Pulse 的 CLI 和 HTTP API 都调用同一套 provider 函数与记录契约。Docker 封装、健康检查和路径规范已经固定，生产入口、timer、CURRENT 和邮件仍需独立授权后启用。

## 目标

在现有 P10 新闻包和 P11 V3 dry-run 基础上，建立独立的舆情供数程序。模块负责新闻与外围市场数据采集、统一输入记录和隔离回放。事件路由、事件簇、全局卡片和日报解释继续由 P11 消费侧负责。

## 来源边界

- GDELT 2.0 已弃用。CN02 直连和代理均持续 HTTP 429，2026-12-05 起从 Pulse 配置移除，不再投入重试，也不再列为候选或验收来源。
- Finnhub `news?category=general` 负责全球聚合财经/科技新闻，顶替已淘汰的 MarketWatch RSS 角色；其 `forex` 分类新闻量过薄（实测仅 1 条/次），不作为独立外汇新闻来源。
- FRED 负责日频宏观背景，例如 10 年期国债、VIX 收盘和原油参考序列。
- Alpha Vantage 负责外汇即时汇率（`CURRENCY_EXCHANGE_RATE`）、外汇日线（`FX_DAILY`）和 WTI 现货日频参考（`WTI`）。它可补充 EURUSD 背景，但 WTI 现货不计作 `CL.FUT` 期货覆盖。`FX_DAILY` 滞后约 1 天、`WTI` 滞后约 1-3 天，节假日空值（原始返回"."）解析为 NULL，不当作当日数据或零值使用。
- Finnhub `quote` 负责美股实时报价（如 SPY），作为市场数据槛位的补充来源。`as_of` 取供应商 `t` 的观测时间，`received_at` 单独记录系统收件时间。
- Finnhub 新闻接口是滚动快照，Pulse 在本地按 `(window_start, window_end]` 过滤 `source_published_at`，窗口外条目写入 `REJECTED-OUT-OF-WINDOW.jsonl`，不把 `received_at` 当作事件时间。`article_id` 优先去重，canonical URL 和标题/正文哈希作为回退；重复条目写入 `DUPLICATES.jsonl`，保留全部批次 raw SHA。
- 页面 enrichment 只对有限候选执行，记录 `page_status`、页面响应 SHA、正文完整性和实际收件钟。覆盖率按独立事件和可审计正文语义计算，不按滚动快照的原始行数计算。
- yfinance 负责美股、汇率、指数和商品期货的日线快照；CN02 隔离 venv 安装因 PyPI 包哈希不一致失败，继续保留为候选，恢复后与 Alpha Vantage、Finnhub 并存，不互相替代。
- TickFlow 日线作为无 Python 三方依赖的市场背景回退，A 股和美股科技股标记为背景或 proxy，VIX、汇率和原油期货空结果保留为不可用。
- astock 不是此模块的运行依赖。P10 已经生成的 astock 快照可通过 `astock_snapshot` 作为可选补充输入。
- Official web/PDF provider 负责低时效的一手政策与产品发布补充，当前纳入 White House 的 ONCD/NSA/CISA 联合声明、Anthropic 联合声明和 MiniMax 官方发布页。页面和 PDF 原件只读保存，记录 `source_identity`、`source_published_at`、`source_page_raw_response_sha` 和 `document_url`。

模块不把这些来源合并进 astock。Pulse 的 Finnhub 与 Alpha Vantage adapter 只接入本模块自身的 provider 函数和记录契约，不跨越两个模块的代码与部署单元边界。

## 输入与回放

目录遵循 [Quanthus 部署目录规范 v0.1](../operations/quanthus-deployment-layout-v1.md)。
在 CN02 从固定版本的仓库根目录运行，`--output` 使用本次获分配的隔离目录
`/srv/quanthus/work/<job-id>/`。`data/news/` 用于正式新闻产品，既有影子回放证据仍按下文原路径核查。

```bash
pulse-cli run \
  --config /srv/quanthus/config/pipelines/pulse.v1.json \
  --job-id 20261204T161500Z-pulse-fb646cac \
  --since 20261204000000 --until 20261204160000
```

开发环境也可以使用 `python -m quanthus.pulse` 调用同一入口。HTTP API 提供 `GET /health`、`GET /ready` 和 `POST /v1/runs`。

输出 `RECORDS.jsonl`、原始响应、`RUN-MANIFEST.json` 和 `RESULT.json`。每条记录保留 `knowledge_cutoff`、`received_at`、来源范围、`as_of`、来源哈希和来源状态。GDELT 的 `seendate` 保留为发现时间，不当作原媒体发布时间。

Pulse 的可用定义是：一次运行能够输出结构稳定、来源可追溯、允许部分来源失败的记录包，供 P11 dry-run 或后续事件路由消费。它不要求所有行情源每次都有数据。

正式运行按 [Pulse channel registry](../design/pulse-channel-capability-registry.md)、[Pulse event taxonomy](../design/pulse-event-taxonomy.md)、[Pulse API contract](../design/pulse-api-contract.md) 和 `/srv/quanthus/` 目录契约执行。配置位于 `config/pipelines/pulse.v1.json`，密钥只从 `/srv/quanthus/config/secrets/vendor-keys.json` 读取；作业输出位于 `work/<job-id>/`，服务状态、日志和回执分别位于 `run/pulse/`、`logs/pulse/` 和 `receipts/pulse/`。

## 最小验收

1. 用固定响应替身运行 FRED 与 Official web/PDF 解析，记录数和字段稳定。
2. yfinance 未安装时只产生来源级 `OPTIONAL_DEPENDENCY_UNAVAILABLE`，不拖垮新闻和 FRED。
3. astock 快照可选加载并保留其原始哈希。
4. 运行结果写入独立目录，`production_mutation=false`。
5. 通过本地定向测试、仓库维护检查和 CN02 影子回放后，才提交独立的生产接入申请。

第二阶段启动前需要冻结第一阶段的记录 schema、错误状态和幂等请求身份。Docker API 的路径、端口、认证和 timer 属于第二阶段单独评审内容。

## CN02 第一阶段真实影子回放

窗口：2026-12-01 00:00 至 2026-12-04 00:00（CN02）

证据根：`/srv/agentdock/quanthus-ops/p10-sentiment-supply-owner/daily-eval/diagnostic/p11-sentiment-supply-phase1-20261201-04-r4`

结果清单：`RESULT.json`，记录数 38，`production_mutation=false`。`RECORDS.jsonl` SHA256 为 `2ce31203b6cdd11e09513702ebd3a936e64e7f7fd55a4cd85ca85f2e7a0e4d9f`。

| 来源 | 结果 | 覆盖 |
| --- | --- | --- |
| FRED | 5 条 | DGS10、VIXCLS、DCOILWTICO，按日期窗口解析 |
| MarketWatch RSS | 10 条 | 全球金融与科技聚合新闻 |
| TickFlow | 20 条可用日线 | 600000.SH、AAPL.US、NVDA.US、MSFT.US |
| TickFlow 空结果 | 3 条显式不可用 | VIX.US、EURUSD.FX、CL.FUT |
| GDELT | DEPRECATED | 从配置和验收矩阵移除，不再重试 |
| yfinance | 依赖不可用 | CN02 隔离 venv 安装因 PyPI 包哈希不一致失败 |

第一阶段数据提供能力达到可用影子标准。全球新闻有 Finnhub 聚合，宏观背景有 FRED，A 股与美股科技股有日线背景，官方政策和产品发布由 Official web/PDF provider 补充，缺失来源逐项带状态和原始响应哈希。yfinance 仍是可选来源。

### 来源边界调整 — 2026-12-05（Owner 决定）

基于上表 CN02 影子回放结果（MarketWatch 可用但后续判断不再采用、GDELT 限流未恢复、yfinance 安装失败）和对 Finnhub、Alpha Vantage 的连通性实测，Owner 确认以下调整：

- 淘汰 MarketWatch RSS，不再作为来源。
- 新增 Finnhub（`news?category=general` 归新闻槛位，`quote` 归市场数据槛位）。
- 新增 Alpha Vantage（`CURRENCY_EXCHANGE_RATE`、`FX_DAILY`、`WTI` 归市场数据槛位），用于补充 EURUSD 背景和 WTI 现货参考；`CL.FUT` 仍单独记为缺口。
- GDELT 2.0 已弃用并从配置移除。yfinance 保留为可选来源。
- 本次 Finnhub、Alpha Vantage 连通性测试在隔离沙盒环境下进行，只读、间隔 8 秒以上，未写入任何生产路径。CN02 第一阶段完整隔离影子回放已于 2026-12-05 完成验收（r5）：Finnhub news?category=general 100 条、quote（SPY）1 条，Alpha Vantage CURRENCY_EXCHANGE_RATE/FX_DAILY/WTI 三接口均 200；结果根 /srv/agentdock/quanthus-ops/p10-sentiment-supply-owner/daily-eval/diagnostic/p11-vendor-shadow-finnhub-alpha-20261205-r5，RESULT.json SHA256 ecb5cc7830d35e1a135312556805ba8db363d846dd486fa7d26cbcf8ac7c5818；凭证已写入受管 vendor-keys.json 并推送 Gitea（commit 9bbce36af6f8f4d0a0111e8b826084ecbed87497）。上一轮 401 系 Finnhub key 少传末尾字符所致，已作废并留存失败证据。
- 本次调整不合并进 astock，不修改生产 `forward_news_capture`、timer、CURRENT、正式去重或邮件入口。

### 2026-12-06 coverage-first CN02 delivery

- Pulse fixed revision `3fa63dc6b0cead70ce0280ffad89d2ac63b79840` adds local Finnhub `(start,end]` admission, rolling-snapshot deduplication, and page status evidence. Focused Pulse tests pass 10/10. The change is isolated to the Pulse package and does not modify P10 news capture or #759 production paths.
- Coverage package `/srv/quanthus/work/pulse-coverage-20261205-r2-3fa63dc6/RESULT-COVERAGE.json` SHA256 `21ef1308ede9ff14059753433843e9cf9169dff7e00cfc70c46ad0923eaa8b21` binds the 2026-12-05 00:00–2026-12-06 00:00 BJT P10 window. It contains 25 complete owner returns, 835 unique Sina rows and 89 Pulse rows. The Pulse fetch completed after the P10 end clock, so the package is marked `late_replay`; the event matrix is a named candidate set for P11 semantic review rather than an article-count coverage claim.
- Market package `/srv/quanthus/work/pulse-market-contract-20261206-r1/MARKET-CONTRACT-RESULT.json` SHA256 `2bfd5384415ea3505c39a2f5d1bb88d80077a5a158712fbca0bc343e8e16b21f` records direct CN02 probes with proxies cleared. EIA RWTC returned one WTI Cushing spot row for 2026-12-01, FRED DCOILWTICO returned the same spot date, EIA RCLC1 returned zero rows in 2026-12-01..05, and Massive's documented contract/aggregate endpoints returned 401 without a key. `CL.FUT` remains `UNAVAILABLE` with an undisclosed proxy identity, and WTI spot is not substituted for it.
- DAG vs DeepSeek 4.1 Flash remains paused until P11 accepts a timely coverage package and selects a new valid comparison window. The existing comparator and DeepSeek Chat Completions canary evidence remain retained.
- The 2026-12-06 03:00–04:00 BJT window passed runtime timing and isolation checks but admitted zero current-window Finnhub news. Fixed White House, Anthropic and MiniMax pages are now explicitly `BACKGROUND` and excluded from event coverage. A wider same-cutoff diagnostic window (20:00 BJT–04:00 BJT) found 19 `CURRENT_WINDOW` Finnhub news rows, 4 background official pages and 27 market-background rows, but the fetch arrived at 20:21:01Z and is retained as `LATE_REPLAY_CURRENT_NEWS_FOUND`.
- CNBC Top/Technology RSS is a separate shadow discovery candidate. It does not replace Sina 7x24, Finnhub general/crypto and page enrichment, Official web/PDF, FRED, Alpha Vantage, TickFlow or yfinance. The 24-hour acceptance package reports those lines independently with the four event-eligibility states, clocks, raw SHAs, failures and permissions. RSS article counts are never used as the total Pulse coverage number.

### 2026-12-06 coverage-first repair

P11 requested capability-first validation before any DAG/DeepSeek comparison. The
Pulse repair keeps the existing provider chain and adds only local window admission,
stable Finnhub deduplication, and page-status evidence. GDELT and MarketWatch stay
retired. EIA/FRED WTI records are classified as spot references, while `CL.FUT`
remains a separate futures identity and cannot be filled by a spot or anonymous
continuous proxy. CN02 shadow evidence belongs under `/srv/quanthus/work/<job-id>/`
with `production_mutation=false`; formal timer, CURRENT, cards, sealed outputs and
mail remain untouched.
### 官方源补充 — 2026-12-05

- CN02 读取 `/srv/quanthus/work/pulse-official-coverage-20261205`。White House 联合声明 HTML 和 PDF 返回 200，Anthropic 官方联合声明返回 200，MiniMax Investor Relations 和官方 Blog 返回 200。
- `SOURCE-MATRIX.json` SHA256 为 `2a4866624a31007f2f21c174979294e8094d72bbfad899f13cf569e881d424df`，`OFFICIAL-COVERAGE.json` SHA256 为 `00bd52112c9f06b997445f4ad1e227302a043099e1765cbaed84558a5763168f`。
- White House PDF 明确列出 ONCD、NSA、CISA，日期为 2026-12-02，并保留“当前没有即时且大范围威胁”和加速后量子密码迁移两层事实。
- Anthropic 页面当前列出九个主体，原验收目标写作八家。记录实际主体集合，不强行截断。NSA/CISA 独立页面的 403 状态保留在来源矩阵，联合声明使用 White House 官方 PDF 作为可读主件。

### DAG 与 DeepSeek 4.1 Flash 对照工程 — 2026-12-05

比较器和冻结输入骨架已启动，见 [P11 DAG/Flash comparison](../design/p11-dag-flash-comparison.md)。比较器现要求把 SEALED/INPUTS/MATTERS/BRIEF-CARDS、批次 SHA 和实际决策截点写进冻结 binding，按实际簇成员和卡片成员计数，单列链路缺证，展开逐批 Flash 回执时跳过失败批次。B 路入口固定为 `scripts/p11_flash_screen.py` 的 Chat Completions 影子作业，不参与生产 Decisions 路由。真实窗口仍需 P11 提供最终绑定、DAG route ledger、簇/卡片文件和 Flash 响应后运行。

## 退出条件

连续影子回放能够稳定产生 Finnhub 聚合新闻、Official web/PDF、FRED 和至少一个市场来源（TickFlow、Alpha Vantage、Finnhub quote 或 yfinance）的可读记录，且量子密码、AI 产业、MiniMax 和外围市场事件能进入 P11 输入包后，才提交生产入口接入申请。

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

- GDELT 2.0 负责全球新闻发现，当前仍受限流（CN02 影子回放记录为 HTTP 429），未正式启用，继续保留为候选。
- Finnhub `news?category=general` 负责全球聚合财经/科技新闻，顶替已淘汰的 MarketWatch RSS 角色；其 `forex` 分类新闻量过薄（实测仅 1 条/次），不作为独立外汇新闻来源。
- FRED 负责日频宏观背景，例如 10 年期国债、VIX 收盘和原油参考序列。
- Alpha Vantage 负责外汇即时汇率（`CURRENCY_EXCHANGE_RATE`）、外汇日线（`FX_DAILY`）和原油日频参考（`WTI`），补齐当前 yfinance 缺失的 EURUSD.FX 和 CL.FUT 槛位。`FX_DAILY` 滞后约 1 天、`WTI` 滞后约 1-3 天，节假日空值（原始返回"."）解析为 NULL，不当作当日数据或零值使用。
- Finnhub `quote` 负责美股实时报价（如 SPY），作为市场数据槛位的补充来源。
- yfinance 负责美股、汇率、指数和商品期货的日线快照；CN02 隔离 venv 安装因 PyPI 包哈希不一致失败，继续保留为候选，恢复后与 Alpha Vantage、Finnhub 并存，不互相替代。
- TickFlow 日线作为无 Python 三方依赖的市场背景回退，A 股和美股科技股标记为背景或 proxy，VIX、汇率和原油期货空结果保留为不可用。
- astock 不是此模块的运行依赖。P10 已经生成的 astock 快照可通过 `astock_snapshot` 作为可选补充输入。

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

1. 用固定响应替身运行 GDELT 与 FRED 解析，记录数和字段稳定。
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
| GDELT | HTTP 429 | 保留限流状态，不伪造新闻记录 |
| yfinance | 依赖不可用 | CN02 隔离 venv 安装因 PyPI 包哈希不一致失败 |

第一阶段数据提供能力达到可用影子标准。全球新闻有 RSS 聚合回退，宏观背景有 FRED，A 股与美股科技股有日线背景，缺失来源逐项带状态和原始响应哈希。GDELT 和 yfinance 仍是待恢复来源，恢复后可以直接写入同一记录契约。

### 来源边界调整 — 2026-12-05（Owner 决定）

基于上表 CN02 影子回放结果（MarketWatch 可用但后续判断不再采用、GDELT 限流未恢复、yfinance 安装失败）和对 Finnhub、Alpha Vantage 的连通性实测，Owner 确认以下调整：

- 淘汰 MarketWatch RSS，不再作为来源。
- 新增 Finnhub（`news?category=general` 归新闻槛位，`quote` 归市场数据槛位）。
- 新增 Alpha Vantage（`CURRENCY_EXCHANGE_RATE`、`FX_DAILY`、`WTI` 归市场数据槛位），用于补齐 EURUSD.FX、CL.FUT 缺口。
- GDELT 2.0 和 yfinance 保留为候选，不因本次调整删除。
- 本次 Finnhub、Alpha Vantage 连通性测试在隔离沙盒环境下进行，只读、间隔 8 秒以上，未写入任何生产路径。CN02 第一阶段完整隔离影子回放已于 2026-12-05 完成验收（r5）：Finnhub news?category=general 100 条、quote（SPY）1 条，Alpha Vantage CURRENCY_EXCHANGE_RATE/FX_DAILY/WTI 三接口均 200；结果根 /srv/agentdock/quanthus-ops/p10-sentiment-supply-owner/daily-eval/diagnostic/p11-vendor-shadow-finnhub-alpha-20261205-r5，RESULT.json SHA256 ecb5cc7830d35e1a135312556805ba8db363d846dd486fa7d26cbcf8ac7c5818；凭证已写入受管 vendor-keys.json 并推送 Gitea（commit 9bbce36af6f8f4d0a0111e8b826084ecbed87497）。上一轮 401 系 Finnhub key 少传末尾字符所致，已作废并留存失败证据。
- 本次调整不合并进 astock，不修改生产 `forward_news_capture`、timer、CURRENT、正式去重或邮件入口。
### GDELT 429 处置 — 2026-12-05（补充决定，紧接上一条来源边界调整）

- CN02 实测：代理出口和直连出口，两种方式分别发起生产配置里的两条 query（量子/密码学、AI/科技），间隔 8 秒以上重试，均持续返回 HTTP 429。
- Owner 决定：短期内放弃 GDELT 2.0 接入尝试，不再继续重试（代理或直连均不再排期）。
- 重新启用前置条件：下次考虑重新启用 GDELT 前，必须先取得社区或官方对本次限流性质的结论（临时限流／出口信誉问题，还是已整体转为收费服务），再决定是否值得继续投入接入工作。该结论由 P10 舆情供数 Owner 负责核实后回传。
- 本次调整不影响已确认的 Finnhub / Alpha Vantage 接入方向，也不改变 GDELT 在"来源边界"中保留为候选、不删除的既有记录。

## 退出条件

连续影子回放能够稳定产生 GDELT 或 Finnhub 聚合新闻、FRED 和至少一个市场来源（TickFlow、Alpha Vantage、Finnhub quote 或 yfinance）的可读记录，且量子密码、AI 产业和外围市场事件能进入 P11 输入包后，才提交生产入口接入申请。

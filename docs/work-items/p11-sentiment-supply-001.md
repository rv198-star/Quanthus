# P11-SENTIMENT-SUPPLY-001 独立舆情供数模块

状态：`PHASE_1_DATA_PROVIDER_MVP / SHADOW_ONLY`

## 分阶段交付

| 阶段 | 交付 | 当前状态 |
| --- | --- | --- |
| 第一阶段 | 独立采集程序、统一记录契约、CLI、原始响应和可复核结果包 | 当前实施中 |
| 第二阶段 | Docker 镜像、HTTP API、服务健康检查、API/CLI 共用的请求与回执契约 | 第一阶段影子回放通过后启动 |

第一阶段的 CLI 就是数据提供入口。它直接生成 P11 可消费的记录包，暂不引入 HTTP 服务、容器编排或新的常驻进程。第二阶段只封装已经稳定的采集与记录逻辑，API 和 CLI 共用同一套 provider 函数，避免维护两条采集链路。

## 目标

在现有 P10 新闻包和 P11 V3 dry-run 基础上，建立独立的舆情供数程序。模块负责新闻与外围市场数据采集、统一输入记录和隔离回放。事件路由、事件簇、全局卡片和日报解释继续由 P11 消费侧负责。

## 来源边界

- GDELT 2.0 负责全球新闻发现。
- FRED 负责日频宏观背景，例如 10 年期国债、VIX 收盘和原油参考序列。
- yfinance 负责美股、汇率、指数和商品期货的日线快照，依赖缺失时按来源标记不可用。
- MarketWatch RSS 作为全球聚合新闻回退入口。
- TickFlow 日线作为无 Python 三方依赖的市场背景回退，A 股和美股科技股标记为背景或 proxy，VIX、汇率和原油期货空结果保留为不可用。
- astock 不是此模块的运行依赖。P10 已经生成的 astock 快照可通过 `astock_snapshot` 作为可选补充输入。

模块不把这些来源合并进 astock，也不修改当前生产 `forward_news_capture`、timer、CURRENT、正式去重或邮件入口。

## 输入与回放

```bash
quanthus-p11-sentiment-supply \
  --config config/pipelines/p11-sentiment-supply.v1.json \
  --output /srv/agentdock/quanthus-ops/p10-sentiment-supply-owner/daily-eval/diagnostic/p11-sentiment-supply-shadow \
  --since 20261204000000 --until 20261204160000
```

开发环境也可以使用 `python -m quanthus.p11_sentiment_supply` 调用同一入口。

输出 `RECORDS.jsonl`、原始响应、`RUN-MANIFEST.json` 和 `RESULT.json`。每条记录保留 `knowledge_cutoff`、`received_at`、来源范围、`as_of`、来源哈希和来源状态。GDELT 的 `seendate` 保留为发现时间，不当作原媒体发布时间。

第一阶段的可用定义是：一次运行能够输出结构稳定、来源可追溯、允许部分来源失败的记录包，供 P11 dry-run 或后续事件路由消费。它不要求所有行情源每次都有数据。

## 最小验收

1. 用固定响应替身运行 GDELT 与 FRED 解析，记录数和字段稳定。
2. yfinance 未安装时只产生来源级 `OPTIONAL_DEPENDENCY_UNAVAILABLE`，不拖垮新闻和 FRED。
3. astock 快照可选加载并保留其原始哈希。
4. 运行结果写入独立目录，`production_mutation=false`。
5. 通过本地定向测试和仓库维护检查后，再由 P10 在 CN02 做真实影子回放。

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

## 退出条件

连续影子回放能够稳定产生 GDELT 或 RSS 聚合新闻、FRED 和至少一个市场来源的可读记录，且量子密码、AI 产业和外围市场事件能进入 P11 输入包后，才提交生产入口接入申请。

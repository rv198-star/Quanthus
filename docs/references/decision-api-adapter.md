# Decision API 适配器参考（issue #755）

* 状态：已交付研究资产（P11 v2 专案线 G0/G1 前工程准备，离线契约零外呼）
* 当前外围契约：单一 canonical OpenAI Decisions API GA schema；供应商、failover、wire model 和计费路由是契约背后的可替换实现
* 当前供应商连接面：单一 Magpie HTTPS endpoint + 单一本地 bearer 环境变量；无 OpenAI 直连、无 OpenRouter/SystemOne alpha、无 loopback proxy、无第二套 key
* 代码：`src/quanthus/decision_api/`（types / backends / providers / replay / channel_registry）
* 测试：`tests/unit/test_decision_api.py`、`tests/unit/test_decision_providers.py`、`tests/unit/test_decision_transport.py`、`tests/unit/test_decision_smoke.py`、`tests/unit/test_decision_six_channels.py`（全部离线；传输层测试只打本地环回模拟服务器）
* 授权在线烟测：`scripts/decision_api_smoke.py`（单批次 3 问，一次调用；只允许 Magpie HTTPS 主机）

## 1. 对外稳定契约

外围消费线不面向某个供应商 URL 编程，而面向 canonical Python 契约编程：

```python
backend.decide(request, deadline=None) -> DecisionResponse
```

* `DecisionRequest`：`model`、`input`、`questions`。`input` 是文本或消息数组；`questions` 为 1–400 个命名或可命名的 `PredicateQuestion / ChoiceQuestion / ScoreQuestion`。
* `DecisionResponse`：按问题顺序返回 `PredicateAnswer / ChoiceAnswer / ScoreAnswer / DecisionRefusal`；附 `model`、`usage`、链模式下的 `attempts`。
* `DecisionDeadline.after(seconds)`：消费侧预算窗口的单调时钟绝对截止；同一截止可跨批次、跨 failover 复用。
* 错误：`DecisionTransportError`、`DecisionTimeoutError`、`DecisionLateAnswerError`、`DecisionHttpError`、`DecisionSchemaError`、`DecisionProviderExhaustedError`；确定性 HTTP 与 schema 错误 fail-closed。
* 审计：usage 四态（metered / zero / unknown / certain-zero detail）、逐次 attempts、not_dispatched 零成本证明、canonical digest 与 sealed replay。
* 隐私红线：适配器不检查也不添加账户数据；消费侧在构造 input 前必须剔除持仓数量、资金与委托详情。

`request.model` 属于请求证据和 replay digest 的一部分，但链在每次实际派发时用供应商 wire model 覆盖它。外围不应把 `request.model` 当作供应商选择 API；供应商选择属于版本化链配置和消费侧治理。

## 2. 当前供应商链

当前正式链是 `config/decision-providers-three-model.v2.json`，schema 为 `quanthus.decision-providers.v2`。所有条目共享：

* `base_url=https://gw.72live.com`
* `endpoint_path=/v1/decisions`
* `api_key_env=QUANTHUS_DECISION_KEY_MAGPIE`

链顺序：

1. `gemini-decision/gemini-decision-1`（主用 Gemini）
2. `gpt-6-luna`（主用 OpenAI/GPT Luna）
3. `typesafe/jev-latest`（主用 Jev，浮动别名，当前回传 `jev-1.14.0`）
4. `opencode-go/gemini-decision-1`（OpenCode Go 订阅备用 Gemini）
5. `opencode-go/gpt-6-luna-decision`（OpenCode Go 订阅备用 GPT Luna）
6. `opencode-go/jev-1.14`（OpenCode Go 订阅备用 Jev）

`openai-ga` 与 `opencode-go-ga` 是同一 GA wire 协议下的计费路由标记，不是两套协议。`config/decision-channel-registry.v1.json` 以 `(gateway_id, dialect, wire_model)` 固定通道身份，并记录 billing_route、expected_response_model、shared_failure_domain、证据 fixture 与状态。

两份单模型 v2 配置保留用于固定模型精度：`config/decision-providers-primary-gemini.v2.json` 只包含主用 Gemini，`config/decision-providers-review-openai.v2.json` 只包含 Magpie 内的 GPT Luna wire model；二者都不含直连 endpoint、proxy 或独立 OpenAI key。

## 3. 协议事实：OpenAI GA /v1/decisions

当前唯一支持的 wire schema 是 OpenAI Decisions API GA：

* 请求顶层：`model`、`input`、`questions` 列表。
* 问题原语：`predicate`、`choice`、`score`。
* 响应顶层：`answers` 列表、`model`、可选 `usage`。
* usage 形态：`input_tokens`、`output_tokens`、`total_tokens`、`input_tokens_details.cached_tokens`、可选 `cost`。

2026-12-01 的六通道公开无敏感输入 smoke 均实测 200，fixture 位于 `artifacts/p11-decision-adapter-755/six-channel-smoke-20261201/`。Jev 在 Magpie `/v1/decisions` 上也按同一 GA schema 工作；`typesafe/jev-latest` 只是 wire model 名，响应回传真实版本 `jev-1.14.0`。

## 4. failover、deadline 与审计语义

* failover 只覆盖传输错误、timeout 和 HTTP `{408,409,425,429,500,502,503,504}`；400/401/403/404、其他确定性状态和 schema 错误立即 fail-closed。
* 每次逻辑 `decide()` 交出一份独立 attempts 元组：成功在 `response.attempts`，错误在 `error.attempts`；并发批次不会互相覆盖账本。
* 未派发供应商记录 `not_dispatched` 与 zero-cost detail，作为零成本正向证明。
* usage 缺席、空对象或不完整都是 unknown，按最坏情形预留；wire_not_reached 或 never_dispatched 才是 certain zero。
* 链共享 absolute deadline；迟于截止完成的应答作为 `late_answer` 拒收，保留已解析 usage 作为计费证据。

## 5. 离线 replay 与 smoke

`RecordingBackend` 只在授权在线窗口记录原始 wire 响应；`ReplayBackend` 按 canonical request SHA256 离线命中，任何 input、问题、模型或方言偏差都是 `DECISION_REPLAY_MISS`。回放不重演供应商选择，而复现该逻辑请求的既判答案。

`scripts/decision_api_smoke.py` 是仅有的在线 smoke 入口。它要求显式环境变量凭据，无本地配置回退；bearer 只准发往 `gw.72live.com` 或 `gw.mindthus.com` 的 HTTPS endpoint。链模式逐条检查 enabled provider URL。

## 6. 退役路径与密钥治理

以下路径已经从代码、配置和 smoke guard 中移除，只作为历史证据保留：

* OpenAI 直连 `api.openai.com` 与 `QUANTHUS_DECISION_KEY_OPENAI`。
* OpenRouter `openrouter.ai`、`QUANTHUS_DECISION_KEY_OPENROUTER`、alpha dialect 与 `/api/alpha/decisions`。
* Magpie `/v1/systemone` alpha dialect。
* loopback HTTP CONNECT proxy / `proxy_url` 字段与 CN02 `127.0.0.1:10800` 运行依赖。
* 旧 `config/decision-providers.v1.json` / `config/decision-providers.v2.json` 文件。

历史上这些路径曾有真实实测证据：OpenAI 直连在 2026-11-27 以 `gpt-6-luna` 实测 200；`/v1/systemone` alpha 翻译层也曾实测 200；loopback proxy 曾为 CN02 直连 OpenAI 的受控方案。当前决策是把外围契约和本地运行面收敛到单一 OpenAI GA schema、单一 Magpie endpoint 和单一 bearer env。若未来重新启用 OpenAI 直连，协议层面不需要修改 adapter，但必须作为新的版本化供应商配置、密钥部署和独立 smoke 证据重新评审。

Gitea key 仓库不在本仓库工作树内。仓库侧已经不存在直连 endpoint/key 配置；密钥仓库中的旧直连 key 副本仍需在密钥治理侧删除或轮换。

## 7. 多模态边界

* 文本与结构化 JSON 是当前主路径；`input_json` 已在 GA 路径实测可用。
* 图像能力是逐模型能力：Gemini Decision 类路由实测可接受 `input_image`，Jev 拒绝图像。
* PDF 没有通用 file/document 通道；消费侧应先文本化或栅格化，再按文本/JSON/图像输入。
* 不实现音频、视频、box 视觉定位或供应商私有 assets 映射。

## 8. #759 恢复边界

适配层提供正确 wire model、有界 failover、attempts/usage/replay 证据和单 endpoint/key 运行面。12-02 已发生窗口的 400/404 是否作废、能否补跑、是否允许跨模型替代、何时切换运行配置，仍归 P11 Owner/预登记决定；本文档不构成恢复授权。未修改生产定时器、CN02 production、#759 结果、舆情 DAG、推荐/交易链。

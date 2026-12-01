# Decision API 六通道三模型包装交付报告（2026-12-01）

## 结论

已交付一个纯 Magpie、可离线验证的六通道/三模型适配包装。消费面按 Gemini > OpenAI/GPT Luna > Jev 组织；OpenCode Go 三条通道作为同一 Magpie 故障域下的独立 wire/计费路由保留，普通 opencode-go chat 模型没有被冒充为 Decision API。默认历史链 `config/decision-providers.v1.json` / `v2.json` 与两份单 provider 配置未改变。

## 已实现

* `opencode-go-ga` provider type：协议构造复用 canonical OpenAI Decisions GA，但在 provider/attempt 层明确区分 OpenCode Go 路由，避免把它误写成 `/v1/decisions` 以外的假想协议。
* `src/quanthus/decision_api/channel_registry.py`：严格加载 `(gateway_id, dialect, wire_model)` 唯一身份、状态、证据、billing_route、shared_failure_domain、floating alias 和 blocker 的版本化 registry。
* `config/decision-channel-registry.v1.json`：六通道证据登记。
* `config/decision-providers-three-model.v2.json`：opt-in 纯 Magpie 三模型链，跨模型主干优先、同模型备份置后。
* attempts 审计补充 `response_model`；wire model、response model 和 billing route 不再混用。
* `tests/unit/test_decision_six_channels.py`：12 项离线合同测试。

## 通道状态

| 通道 | 状态 | 调用方法 | 证据 |
| --- | --- | --- | --- |
| opencode-go-gemini-decision-1 | qualified | Magpie `/v1/decisions` + `opencode-go/gemini-decision-1` | smoke 200 1.932s, fixture `81c79ea0…fcaf` |
| magpie-gpt-6-luna-decision | qualified | Magpie `/v1/decisions` + `gpt-6-luna-decision` | smoke 200 1.074s, fixture `ef0916e9…cb5c` |
| magpie-jev-latest | qualified | Magpie `/v1/decisions` + `typesafe/jev-latest` | smoke 200 0.748s, 回传 `jev-1.14.0`, fixture `1be7478f…f0f6` |
| magpie-gemini-decision-1 | degraded | Magpie `/v1/decisions` + `google/gemini-decision-1` | 30s 预算 smoke 200 8.712s, fixture `2d648c92…ba3e`; 12s 预算两次 timeout |
| opencode-go-gpt-6-luna-decision | qualified | Magpie `/v1/decisions` + `opencode-go/gpt-6-luna-decision` | smoke 200 1.587s, fixture `095e3b72…5297` |
| opencode-go-jev-1-14 | qualified | Magpie `/v1/decisions` + `opencode-go/jev-1.14` | smoke 200 0.849s, fixture `d4078092…7151` |

## 已排除/未资格化

* `typesafe/jev-1.14`：canonical 路径 400，不是合法 wire model。
* `opencode-go/jev-latest`：400，`jev-latest` 不是 OpenCode Go 模型。
* `gpt-6-luna`、`auto/gpt-6-luna`、`g-openai/gpt-6-luna`：普通会话模型，`/v1/decisions` 400，不能用于 Decision API。
* OpenAI 直连 `api.openai.com`：历史配置兼容保留，但本次恢复链按 Owner 约束不走直连，也不依赖 CN02 proxy。

## 验证

* 定向测试：`tests/unit/test_decision_six_channels.py` + `test_decision_api.py` + `test_decision_providers.py` + `test_decision_smoke.py` + `test_decision_transport.py`，204 passed。
* ruff：变更文件 `ruff check` 与 `ruff format --check` 通过；整仓 `ruff check .` 候选与精确 base 均为 278 个既有错误，数量一致。
* mypy：`PYTHONPATH=src .venv/bin/python -m mypy src/quanthus/decision_api`，6 个源文件无问题。
* maintenance：`scripts/maintenance_checks.py --base e9e46e138bff2322cf79a2123fdc9dd2368d5a12 --run` exit 0，无触发规则。
* make check：用主仓库既有 Python 3.10.16 环境运行完成，结果为 9078 passed / 819 failed / 41 skipped / 6 errors（4m58s）。失败主体是 macOS 无 `/proc`、平台依赖和既有 P10/P11 数据/发布测试；其中 `test_p11_registered_release_boundary` 的 8 failed/6 errors 与 Decision API 语义闭包漂移有关。精确 base `e9e46e13` 在真实 worktree 中同组测试同样为 8 failed / 15 passed / 6 errors，漂移列表已包含 Decision API，因此该组属于继承的未闭合 release 绑定问题；本候选额外新增了 registry/chain/test 三个语义面文件，不改变 release 绑定状态。
* 第一次轻量 `.venv` 的 make check 在 pytest collection 阶段因缺 `pyarrow/duckdb` 报 148 个 import error；该结果只记录为本机环境依赖不完整，不作为代码失败。

## #759 恢复事实边界

12-02 输入窗中单 Gemini、max_attempts=1 的链路会把确定性 400/404 直接终止；新链能解决的是“正确模型名 + 有界 failover + 可审计 attempts”。它不能追溯改写已发生窗口的资格。恢复前应把本报告中的 wire model/回传 model/fixture 证据交给 P11 Owner，由 Owner 按舆情预登记决定：历史 400/404 是否作废、能否补跑、是否允许跨模型替代以及何时切换运行配置。

## 外部评审

Gemini Web（Neon，任务模式）评审结论为有条件通过；已采纳的修正包括跨模型主干优先、wire/response/billing 三层审计键、OpenCode Go 不是独立故障域、registry 状态简化为 qualified/degraded/unqualified，以及未来 group/auto 时单一 failover 所有权。

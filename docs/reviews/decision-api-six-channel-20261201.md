# Decision API 六通道三模型包装交付报告（2026-12-01）

## 结论

已交付一个纯 Magpie、可离线验证的六通道/三模型适配包装。消费面按 Gemini > OpenAI/GPT Luna > Jev 组织；三方独立 API key 经 Magpie System One 转换后是主用通道，OpenCode Go 订阅三条通道是同一三模型的备用。普通 opencode-go chat 模型没有被冒充为 Decision API。2026-12-02 增补清理后，仓库内不再保留 OpenAI 直连、OpenRouter/SystemOne alpha、loopback proxy 或第二套 key env；历史 `config/decision-providers.v1.json` / `v2.json` 已删除，单模型配置也已改为纯 Magpie wire model。

## 已实现

* `opencode-go-ga` provider type：协议构造复用 canonical OpenAI Decisions GA，但在 provider/attempt 层明确区分 OpenCode Go 路由，避免把它误写成 `/v1/decisions` 以外的假想协议。
* `src/quanthus/decision_api/channel_registry.py`：严格加载 `(gateway_id, dialect, wire_model)` 唯一身份、状态、证据、billing_route、shared_failure_domain、floating alias 和 blocker 的版本化 registry。
* `config/decision-channel-registry.v1.json`：六通道证据登记。
* `config/decision-providers-three-model.v2.json`：opt-in 纯 Magpie 三模型链，跨模型主干优先、同模型备份置后。
* attempts 审计补充 `response_model`；wire model、response model 和 billing route 不再混用。
* `tests/unit/test_decision_six_channels.py`：12 项离线合同测试。

## 通道状态

| 通道 | 角色 | 状态 | 调用方法 | 证据 |
| --- | --- | --- | --- | --- |
| gemini-decision-gemini-decision-1 | 主用 Gemini | qualified | Magpie `/v1/decisions` + `gemini-decision/gemini-decision-1` | smoke 200 1.648s, fixture `a4120d23…203c` |
| magpie-gpt-6-luna | 主用 OpenAI/GPT Luna | qualified | Magpie `/v1/decisions` + `gpt-6-luna` | smoke 200 2.383s, fixture `38fcb6cd…40ac` |
| magpie-jev-latest | 主用 Jev | qualified | Magpie `/v1/decisions` + `typesafe/jev-latest` | smoke 200 0.773s, 回传 `jev-1.14.0`, fixture `75cd3def…9459` |
| opencode-go-gemini-decision-1 | 备用 Gemini | qualified | Magpie `/v1/decisions` + `opencode-go/gemini-decision-1` | smoke 200 1.932s, fixture `81c79ea0…fcaf` |
| opencode-go-gpt-6-luna-decision | 备用 GPT Luna | qualified | Magpie `/v1/decisions` + `opencode-go/gpt-6-luna-decision` | smoke 200 1.587s, fixture `095e3b72…5297` |
| opencode-go-jev-1-14 | 备用 Jev | qualified | Magpie `/v1/decisions` + `opencode-go/jev-1.14` | smoke 200 0.849s, fixture `d4078092…7151` |

## 已排除/未资格化

* `typesafe/jev-1.14`：canonical 路径 400，不是合法 wire model。
* `opencode-go/jev-latest`：400，`jev-latest` 不是 OpenCode Go 模型。
* `openai/gpt-6-luna`：OpenAI provider namespace 在 Magpie 中关闭，404；独立 key 的有效入口是裸 `gpt-6-luna` 经 System One 转换。
* `chatgpt/gpt-6-luna`、`g-openai/gpt-6-luna`、`auto/gpt-6-luna`：普通会话模型，`/v1/decisions` 400，不能用于 Decision API。
* 裸 `gemini-decision-1`：命名歧义/未登记；主用 Gemini 必须写 `gemini-decision/gemini-decision-1`，旧 canonical 可写 `google/gemini-decision-1`，备用写 `opencode-go/gemini-decision-1`。
* OpenAI 直连 `api.openai.com`：已从仓库配置、smoke 白名单和本地恢复链移除；理论上同一 GA schema 可替换 base_url 复用，但重新启用必须另走版本化配置、密钥部署和独立 smoke 评审。

## 验证

* 定向测试：`tests/unit/test_decision_six_channels.py` + `test_decision_api.py` + `test_decision_providers.py` + `test_decision_smoke.py` + `test_decision_transport.py`，204 passed。
* 2026-12-02 清理后定向测试：同一测试组在删除 alpha/proxy/直连残留后的合同集为 173 passed；数量下降来自退役通道专属合同删除，核心 GA、链、传输、usage、replay、六通道测试均保留。
* ruff：变更文件 `ruff check` 与 `ruff format --check` 通过；整仓 `ruff check .` 候选与精确 base 均为 278 个既有错误，数量一致。
* mypy：`PYTHONPATH=src .venv/bin/python -m mypy src/quanthus/decision_api`，6 个源文件无问题。
* maintenance：任务基线 `scripts/maintenance_checks.py --base e9e46e138bff2322cf79a2123fdc9dd2368d5a12 --run` exit 0，无触发规则；`make check` 内嵌 maintenance 使用 merge-base `fe7da56be5309b1ee2bedb2ae7cfbc80b731368b`，同样 exit 0，无触发规则。
* make check：修正提交后的干净工作树用主仓库 Python 3.10.16 运行完成，结果为 9078 passed / 819 failed / 41 skipped / 6 errors（4m57s），前置 maintenance、doctor、compile 已通过。失败主体是 macOS 无 `/proc`、平台依赖和既有 P10/P11 数据/发布测试。`pytest` lastfailed 缓存中 `tests/unit/test_decision*` 数量为 0；`test_p11_registered_release_boundary` 为 14 个失败/错误节点（8 failed + 6 errors），漂移清单指向 release manifest 仍钉在旧代码快照而本分支新增 Decision API src/config/tests 语义面。该 release 绑定状态不能由本适配器任务自行改写，需要 P11 release 绑定授权另行处理。
* 2026-12-02 清理提交后的干净工作树 make check（主仓库 Python 3.10.16）：9047 passed / 819 failed / 41 skipped / 6 errors（4m56s），前置 maintenance、doctor、compile 已通过。通过数比上一轮少 31 是因为退役 alpha/proxy 合同测试被删除；失败与错误数不变。`pytest` lastfailed 缓存中 `tests/unit/test_decision*` 数量仍为 0；`test_p11_registered_release_boundary` 仍为同一组 14 个 release 快照漂移节点。
* 第一次轻量 `.venv` 的 make check 在 pytest collection 阶段因缺 `pyarrow/duckdb` 报 148 个 import error；该结果只记录为本机环境依赖不完整，不作为代码失败。正式结果采用主仓库 Python 3.10.16。

## #759 恢复事实边界

12-02 输入窗中单 Gemini、max_attempts=1 的链路会把确定性 400/404 直接终止；新链能解决的是“正确模型名 + 有界 failover + 可审计 attempts”。它不能追溯改写已发生窗口的资格。恢复前应把本报告中的 wire model/回传 model/fixture 证据交给 P11 Owner，由 Owner 按舆情预登记决定：历史 400/404 是否作废、能否补跑、是否允许跨模型替代以及何时切换运行配置。

## 单 endpoint/key 收敛与清理结果

本次六通道恢复链已经收敛为唯一本地连接形态：`https://gw.72live.com/v1/decisions` + `QUANTHUS_DECISION_KEY_MAGPIE`。本地不新增 OpenAI、Gemini、Jev 或 OpenCode Go 直连 key，也不新增 CN02 proxy 依赖；三把独立上游 key 与 OpenCode Go 订阅 key 只作为 Magpie/System One 内部计费身份存在。2026-12-02 增补清理已在仓库内完成：OpenRouter/SystemOne alpha dialect、loopback proxy、`proxy_url` provider 字段、OpenAI 直连白名单、`QUANTHUS_DECISION_KEY_OPENAI/OPENROUTER` 引用、旧 `decision-providers.v1/v2` 配置均从 src/config/scripts/tests 删除；`decision-providers-review-openai.v2.json` 已改成 Magpie `gpt-6-luna` 单模型配置，定向测试更新为 173 passed。Gitea key 仓库、节点 shell 环境或既有运行实例中的旧直连 key 副本不属于本工作树，仍需密钥治理侧删除或轮换；本仓库不再引用它们。

## 外部评审

Gemini Web（Neon，任务模式）评审结论为有条件通过；已采纳的修正包括跨模型主干优先、wire/response/billing 三层审计键、OpenCode Go 不是独立故障域、registry 状态简化为 qualified/degraded/unqualified，以及未来 group/auto 时单一 failover 所有权。2026-12-02 后续按 Owner 更正补齐：Gemini/OpenAI/Jev 独立 API key 是主用通道，OpenCode Go 订阅是备用；原交付中把 OpenCode Go Gemini 放在首位的顺序已被本文档和配置修正。

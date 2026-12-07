# P11 MVP 独立复审：MARKET-TDX-REPAIR-D27

2026-12-08（北京时间）· **适配器工程：限定 PASS；上线集成：FAIL，暂缓提交 Owner 上线批准包。** 第 27 条要求退场的两条 Daily 路径已删除。TDX 单包在指定交易日及封存时点下通过合成复现；原样传给邮件构建时，旧包会被采纳、无效输入会中断整份稿、UTC 时区会在正文丢失。正式封存和通知器尚未接入行情快照。生产维持既有“资料不足”口径。

## 审计对象

- [治理约定第 27 条](https://github.com/rv198-star/Quanthus/blob/d671daaadefcf8a0018cc3302520461d1d3f8249/docs/design/p11-governance-charter.md)、[#801](https://github.com/rv198-star/Quanthus/issues/801)（开放）、[原独立审计](p11-mvp-audit-market-minimum-001.md)（`750218df`）。第 27 条把 Daily 主备和混用移出 MVP 验收窗口。
- `codex/p11-market-tdx-repair-d27` GitHub 固定头 `941eb88a4d88e40f435b0b65cf2a01e3b36cf69e`，tree `b4cb5566bdd0f9526d93c84dafa42736f5cc7c11`。其上层差异仅新增 [交付说明](https://github.com/rv198-star/Quanthus/blob/941eb88a4d88e40f435b0b65cf2a01e3b36cf69e/docs/work-items/p11-mvp-market-tdx-repair-d27-delivery.md)。
- 实现 `227161b85dd6ab89a00387ebf5c891bac15115cb`，tree `2d643212810e51896a9916a4eef87de8f4717137`；基线 `f7e3ed90b9cbb554fdf086be14228d8cc8a7fc38`。差异只涉及 P11 行情合同、适配器、投影、邮件构建、影子脚本和三组测试。新闻供给与归并、Astock、P10、CURRENT、封存和调度入口没有差异；旧 R6 归并不在本次范围。

## 适配器工程

- **原两项失败路径退场。** 合同只允许 `tdx-daily-package`，传入第二来源会被拒绝。Daily READY 读取、Daily 广度配 TDX 指数、Daily 覆盖不足时回退 TDX 均已从实现移除；无 Astock 单取、5M 或新闻推导。单一行情包同时提供广度、成交额和宽基，`knowledge_cutoff` 取该包回执的 `received_at`。这是按第 27 条删除相关路径，原双源版本的 FAIL 保留。
- **限定通过。** OCI-US 用 5,000 条股票和五只宽基的独立构造合成包验证；有 `seal_at` 时拒绝迟到和缺时间，有效包正常产出，4,999 行在正式合同门槛下退出。固定测试另覆盖摘要篡改、错日、无包和混入第二来源。适配器依赖调用方提供已确认的交易日；`build_facts` 和 CLI 可省略 `seal_at`，此时实测能产出空 `knowledge_cutoff`。因此独立产出入口的无条件 PIT 校验未通过，正式接入须强制传入已绑定的日期与封存边界，并覆盖漏传的反例。
- **真实材料边界。** CN01 只读复核 `/srv/quanthus/receipts/cn01-daily-collection/tdx-presence/20261207/`：`evidence.json` SHA256 `9b89559a37c0299963c9d8a293aa47a916344b14a69a4451059fa2868d3bd72b`，`tdx-package.zip` SHA256 `184b73882a582bec7460a5e7494fbe2538ecfd8cce23a3bdc2f36e345cdb5b8f`；回执 12-07 22:24:03.337834 收包。首审快照 SHA256 `0edc2124916a825daa0d06f610eb1132c48ad4a52abc2fef90bad008e3bfce1d` 仍一致。12-07 的 5,225 行、涨 1,534 / 跌 3,554 / 平 134、成交额及指数沿用首审原包证据；新闭包没有已授权的同节点真实包再生路径，本轮新运行均为合成证据。

## 消费侧证伪

| 审计点 | 在真实 `operator_mail.build` 入口的独立合成结果 | 判定 |
| --- | --- | --- |
| 背景证据的位置 | 合格包在市场温度卡和总判断背景显示；行情卡事件列表为空，原新闻卡、动态主导事件和事件计数与无行情稿一致。完全省略可选入参时，行情显示“资料不足”，新闻稿正常生成。 | PASS（直调） |
| 最近完整交易日 | 日常样本 12-08（期望 12-07，传 12-04）、周末后 12-07（期望 12-04，传 12-03）、节后 10-08（合成日历期望 09-30，传 09-29）均显示 READY；节前最后一日 09-30 输入也显示 READY。显式传入期望日的校验函数能区分。 | FAIL |
| 迟到、错误或缺文件 | 传入晚于 `sealed_at` 的快照、错误 schema、错来源、坏日期、损坏 JSON 或不存在的路径，分别抛异常，均无 `EMAIL-DRAFT.md`。交付样张是脚本先试构建，捕获 `ValueError`，随后再次不带行情调用；真实构建不会自动降级。 | FAIL |
| 读者时区 | 输入 `2026-12-07T14:24:03.337834+00:00`，正文两处均写“整包实际收到 2026-12-07 14:24”，无时区；北京时间应为 22:24，或明示 14:24 UTC。机器字段保留时区。 | FAIL |
| 封存摘要与真实调用链 | 直调能把读到的文件 SHA 写入邮件包。合成封存回执即使声明了某个行情 SHA，传入不匹配的行情文件仍显示 READY，邮件包改记该文件 SHA。正式封存不写行情成员；通知器以 `build(sealed, package_dir)` 调用，没有行情入参。 | FAIL |

静态定位：`launch.py:185–225` 按已批准会话日历选择 `previous_session`，`daily_eval.py:555–583,633–641` 把它写入封存回执并绑定新闻成员。已有会话字段足以区分周末和节假日；`operator_mail.py:139–151` 核对简报摘要，只把 `result_date` 与实际 `sealed_at` 传给投影，`global_projection.py:62–66` 未传 `expected_market_date`，并截断时区。行情 SHA 在 `operator_mail.py:174–183` 事后计算，未与封存摘要比对。当前固定代码的 `cn02-cron.sh:26–46` 与 `resend_notifier.py:106–142,263–268` 只传封存路径、结果日和输出路径。知识时间上界实际在传了 `seal_at` 的适配器及邮件投影生效；处理无行情或晚封存时，仍需在未来固定接入版本中核对采用的封存边界。未调用发信入口或生产任务。

## 节点复跑与接手

OCI-US 新隔离目录 `/srv/quanthus/work/p11-mvp-market-tdx-20261208/audit-d27.ritn7j/`，从 GitHub 获取并核对固定提交、tree；原交付目录和文件保持只读。Python 3.12.3，沿用现有隔离 venv 的 pytest 9.2.0。SSH 使用 `BatchMode=yes`、`StrictHostKeyChecking=yes`，Mac 只做文档、Git、只读核对与协调。

| 验证 | 结果、目录内日志及 SHA256 |
| --- | --- |
| 适配器、投影、邮件三组聚焦测试 | 14/14，退出 0；`focused.log` · `11a0f69837185ee278d256b8cc0a6414fc89900bb1aa664a30ee3a8498b6f847` |
| 变更的七份 Python 文件 `compileall` | 退出 0；`compileall.log` · `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `maintenance_checks.py --base <基线> --head <实现> --run` | 8 条变更路径，selected/executed 为空，`observing`，退出 0；`maintenance.log` · `bb7b713425a865fd20ed4feb4ee511c6173d1da2652626a712f8982801191a73` |
| 实现与基线分别 `make check` | 都退出 2，doctor/编译完成；pytest 均为同一组 149 项收集错误、6 skipped（`pyarrow` 120、`duckdb` 26、`requests` 2、`test_decision_api` 1），未到 planning-check。实现 `make-implementation.log` · `9b38c9ed6f67a792e3896f9f4d5df483836e872ad2c0573722ad6786bcbf8e38`；基线 `make-baseline.log` · `0c84d034a6c1e812e8de10f3821cc7b0dbd53021a14cdb86c710b07efb875434`。 |
| 独立合成正反例 | `repro-consumer.py` · `8fc11843a5d5ee1a1daf632e2b4671cba7efca1e3c2d6c0553d0db3a815fe209`；`repro-consumer.log` · `3db7a1b897eaf4b5f420792c797482f08048299af9e00ddaeb57cfe18ae6aef2`；草稿在 `repro-output/results/`。 |

**PM 接手条件：** 保留 TDX 单源，复用封存日历给出的 `previous_session` 和明确的封存时间，绑定行情快照与其摘要后交给实际通知链。用一次构建同时验证：合格行情入卡且新闻不变；旧、迟到、坏、缺及摘要不符时仅降级行情；正文使用北京时间或显式 UTC。之后在 PM 确认的授权路径上对真实包及最终集成的固定闭包做无发送验收。生产接入、新定时任务、跨节点传送、正式日报切换与发信仍须 Owner 批准；本次未执行这些动作。

# P11/MARKET-TDX-INTEGRATION-D28 非共享增量与共同入口绑定规范

状态：非共享部分固定候选。只涉及 P11 行情适配器、行情配置、聚焦测试和独立验证辅助；不写正式入口 `launch.py`、`daily_eval.py`、`resend_notifier.py`、`operator_mail.py`、`global_projection.py`。

## 非共享交付文件

- `config/sentiment/market-temperature-minimum.v1.json`：TDX 单源合同，明确 formal session calendar 的 `previous_session` 与显式 `sealed_at` 是消费边界；禁止用 result_date 固定减日或晚封存放宽。
- `src/quanthus/sentiment/market_temperature_facts.py`：TDX 单包读取/生成/快照校验。`build_facts` 强制要求 `seal_at`；`validate_facts_snapshot` 可校验 expected market date 与成员摘要；`display_instant` 输出显式北京时间。
- `src/quanthus/sentiment/market_temperature_binding.py`：共同入口可直接复用的只读绑定函数 `load_bound_market_facts`。一次调用内合格则返回快照；缺成员、缺文件、坏 JSON、摘要缺/不符、错日、覆盖不足、迟到或 schema/来源错误时只返回 `UNAVAILABLE` 与原因，不抛断新闻链路。正式 session 缺 `previous_session` 或 receipt/session 不一致仍 fail-closed。
- `scripts/p11_market_tdx_shadow.py`：独立样张/验证辅助，模拟同一正式无发送调用内的绑定与降级，不用手工二次构建冒充自动降级；覆盖日常旧包、周末、UTC→北京时间、缺摘要、摘要差、迟到、坏/缺文件。
- `tests/unit/sentiment/test_market_temperature_facts.py`：聚焦覆盖 TDX 二进制、覆盖下限、错日、迟到、第二来源不可达、session previous_session、摘要绑定和北京时间显示。

## 共同入口需改动清单（待 PM 释放写位后执行）

1. `src/quanthus/sentiment/daily_eval.py` 封存段：若已有合格行情工件，按同一读取内容原子写入 `MARKET-FACTS.json` 并把该文件 SHA256 加入 `SEALED.json.members`；没有合格工件则不写成员，不以旧包/错日/迟到补槽。工件生成必须使用 `SESSION.json.previous_session` 和最终 `sealed_at` 明确边界。
2. `config/sentiment/daily-eval/resend_notifier.py` 与实际无发送通知构建入口：读取 `SEALED.json`、`SESSION.json`，调用 `load_bound_market_facts(sealed_dir, sealed_receipt, session)`，把返回结果交给投影。不得重新选择日期，不得用 result_date 推算。
3. `src/quanthus/sentiment/global_projection.py`：只消费绑定结果。READY 时市场温度卡写 TDX 来源、交易日、主要宽基收盘涨跌、成交额、涨跌广度和显式北京时间；UNAVAILABLE 时写“资料不足”及原因，新闻排序和事件流不变。总判断只把真实涨跌/广度当背景，不创建事件，不填波动代理。
4. `config/sentiment/daily-eval/operator_mail.py` 若仍是实际渲染承载：与通知器共用同一个绑定调用和同一读取内容；不能试构建失败后手工二次构建。邮件包记录成员摘要、实际摘要、降级原因。
5. `config/sentiment/daily-eval/launch.py` 只在既有会话日历已经给出 `previous_session` 时传递/保留该字段；不改日历推导逻辑，不新增采集、定时任务或跨节点传送。

## 审计反例必须通过同一正式无发送入口

- 日常旧包：例如周一期望 12-07 时传 12-04，必须只降级市场温度。
- 周末/节后：必须用 session calendar 的 `previous_session`；不能用 result_date 减一天。
- 时区：`2026-12-07T14:24:03+00:00` 在正文显示为 `2026-12-07 22:24 北京时间`，或明确写 UTC。
- 缺成员、缺文件、坏 JSON、缺摘要、摘要差、迟到：同一次调用内只降级市场温度，新闻正常。
- 合格包：入市场温度卡并供总判断作背景，不入事件、不改变新闻排序。

## 当前未做

- 未写共同正式入口；等待 PM 给准确上游提交和写位。
- 未在 CN01 执行项目代码，未搬运真实 TDX 包；真实包在新版本再生仍为待验。
- 未改生产、cron、发信、P10、Astock、CURRENT、main、跨节点传送；未新采、未回补。

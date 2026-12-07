# P11/MARKET-TDX-INTEGRATION-D28 非共享增量与共同入口绑定规范

状态：非共享部分固定候选。只涉及 P11 行情适配器、行情配置、聚焦测试和独立验证辅助；不写正式入口 `launch.py`、`daily_eval.py`、`resend_notifier.py`、`operator_mail.py`、`global_projection.py`。

## 绑定语义修正（PM 回件后收拢）

- `load_bound_market_facts` 对一切失败模式只降级行情、永不抛出：缺/错/未绑定 session、缺 sealed_at 或缺计划截止 cutoff、缺成员、缺文件、坏 JSON、摘要缺/不符、错日、覆盖不足、迟到、schema/来源错误，全部返回 UNAVAILABLE 与单一原因，新闻链路不受影响。
- 有效知识截止取 min(计划截止 receipt.cutoff, 实际封存 receipt.sealed_at)：晚封存不能放宽 PIT。回执缺 cutoff 时 fail-closed（PLANNED_CUTOFF_MISSING），不以实际封存代替计划截止。
- 成员文件一次读取相同字节，同时计算 SHA256 并解析 JSON，消除摘要与解析分读的不一致窗口。
- 校验顺序：错日（MARKET_FACTS_MARKET_DATE_MISMATCH）先于迟到（MARKET_FACTS_KNOWLEDGE_AFTER_SEAL），因此截止前有效收到时间的错日包单独命中错日原因。
- 样张与测试的合成证据边界：周五包为合成 fixture（沿用真实数值改日期），错日/晚封存/周末场景均明确标注；news_preserved 对比多卡新闻序列不变；真实 TDX 包在此固定实现再生仍待验。

## 非共享交付文件

- `config/sentiment/market-temperature-minimum.v1.json`：TDX 单源合同，明确 formal session calendar 的 `previous_session` 与显式 `sealed_at` 是消费边界；禁止用 result_date 固定减日或晚封存放宽。
- `src/quanthus/sentiment/market_temperature_facts.py`：TDX 单包读取/生成/快照校验。`build_facts` 强制要求 `seal_at`；`validate_facts_snapshot` 可校验 expected market date 与成员摘要；`display_instant` 输出显式北京时间。
- `src/quanthus/sentiment/market_temperature_binding.py`：共同入口可直接复用的只读绑定函数 `load_bound_market_facts`。一次调用内合格则返回快照；缺成员、缺文件、坏 JSON、摘要缺/不符、错日、覆盖不足、迟到或 schema/来源错误时只返回 `UNAVAILABLE` 与原因，不抛断新闻链路。正式 session 缺 `previous_session` 或 receipt/session 不一致仍 fail-closed。
- `scripts/p11_market_tdx_shadow.py`：独立样张/验证辅助，模拟同一正式无发送调用内的绑定与降级，不用手工二次构建冒充自动降级；覆盖日常旧包、周末、UTC→北京时间、缺摘要、摘要差、迟到、坏/缺文件。
- `tests/unit/sentiment/test_market_temperature_facts.py`：聚焦覆盖 TDX 二进制、覆盖下限、错日、迟到、第二来源不可达、session previous_session、摘要绑定和北京时间显示。

## 共同入口需改动清单（待 PM 释放写位后执行）

集成时序要点（预读入口后固定）：封存时 `receipt.cutoff = day.opening`（result 日 09:30 北京时间）为计划截止，`sealed_at` 为实际封存。工件生产用计划截止做 `build_facts(seal_at=...)` 的上界即可——真实整包在前一交易日傍晚到达，远早于两个截止；消费侧绑定层再按 min(计划, 实际) 收紧，晚封存永不放宽。`MARKET-FACTS.json` 必须在计算 members 摘要前原子写入并加入 files 清单，否则摘要不覆盖行情成员。消费侧 `operator_mail.build` 读取 `SEALED.json` 与 `SESSION.json` 后单次调用 `load_bound_market_facts`，把结果传入 `build_global_projection`；`global_projection` 仅在拿到 READY 快照时替换市场温度卡内容，否则保持"资料不足"，新闻排序与事件卡不动。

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

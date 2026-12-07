# P11/MARKET-ONLY-D28 R5 基底行情单线移植交付说明

状态：候选固定，等待行情席复审。

## 移植基线与边界

- 基底：已过审 R5 实现 bcdc1ea61fa1d24c364b961b50b25e1b5ecada38（tree caa85fe7446277644eca9716dadf7cc123d096ba）。87da7255 仅作有证据的移植来源，不作为基线。
- 未带入：src/quanthus/sentiment/explanations.py、scripts/p11_pregenerate_explanations.py、解释缓存读写、模型调用、R6 统计合并。R5 模板句在四张卡/动态卡原样保留（_event_explanation / _why_matters / watch 未改）。
- 新闻、路由与排序保持 R5 不变；范围锁定 #801 TDX 单源最低事实。

## R5→候选差异清单

1. config/sentiment/market-temperature-minimum.v1.json（新）：TDX 单源合同，含 tdx_receipt_root=/srv/quanthus/receipts/cn01-daily-collection/tdx-presence。
2. src/quanthus/sentiment/market_temperature_facts.py（新）：TDX 二进制读取、compute_facts、validate_facts_snapshot（类型硬校验：breadth 必须真 int、turnover amount 必须为可解析非负数字符串、指数 close/change_ratio/name 类型校验）、produce_sealed_market_member 封存成员生产。
3. src/quanthus/sentiment/market_temperature_binding.py（新）：load_bound_market_facts 单次绑定调用；一切失败模式只降级不抛出，包括类型损坏（TypeError/AttributeError/KeyError 兜底）；有效截止取 min(计划截止 receipt.cutoff, 实际 sealed_at)。
4. src/quanthus/sentiment/daily_eval.py（改一处）：封存段单次调用 produce_sealed_market_member（已确认只出现一次，87da7255 的重复插入未带入），合格则原子写 MARKET-FACTS.json 并加入 members 摘要计算清单。
5. config/sentiment/daily-eval/operator_mail.py（改）：build() 单次调用 load_bound_market_facts，SESSION.json 需 members 摘要一致才被信任；market_facts_binding 元数据入邮件包；不重新选日期、不用 result_date 推算、无二次构建。
6. config/sentiment/daily-eval/resend_notifier.py（未改）：no_send 与实际发送共用同一 build()，天然共用一次绑定调用。
7. src/quanthus/sentiment/global_projection.py（改）：市场温度卡 READY 渲染 TDX 五只宽基/广度/成交额/北京时间，UNAVAILABLE 写资料不足+原因；总判断只在 READY 时附加真实市场背景；不创建事件、不填波动代理；未传 market_binding 时行为与 R5 完全一致。
8. scripts/p11_market_tdx_shadow.py（新）：独立验证辅助，非生产路径。
9. tests：test_market_temperature_facts.py（新）、test_global_projection.py/test_operator_mail.py/test_resend_notifier.py 追加行情用例。
10. docs/work-items/p11-mvp-market-tdx-integration-d28-binding.md（移植自 D28）：绑定规范与时序要点。

## 类型损坏高优先级反例

SHA 与 SEALED.members 一致但内部字段类型损坏时（breadth 字符串化、turnover 为数字而非字符串、指数 close 非数字、broad_indexes 非列表、breadth 非 dict），validate_facts_snapshot 逐一 fail-closed，绑定层另有 TypeError/AttributeError/KeyError 兜底；同一次 resend.send(no_send=True) / operator_mail.build 中市场温度降级 UNAVAILABLE，邮件草稿正常产出，新闻不中断。

## CN02 正式链读取 CN01 TDX 包的方式（记录，未执行）

TDX 包由 CN01 既有定时任务（交易日 16:23）写入 /srv/quanthus/receipts/cn01-daily-collection/tdx-presence/YYYYMMDD/{tdx-package.zip,evidence.json}。合同 tdx_receipt_root 指向该绝对路径：若 CN02 正式链与 CN01 共享同一文件视图，daily_eval 即可只读读取；否则需要一次经 Owner 批准的跨节点传送或只读同步授权。本候选不自行开通任何跨节点传送或定时任务；路径不存在的节点自动降级为不写成员，市场温度显示资料不足。

## 未决

- 真实 TDX 包在本候选上再生未授权未执行；READY 证据为与首审同值的合成 fixture（五只宽基数值来自审计核验的 20261207 真实包）。
- daily_eval 完整 seal 端到端未跑，成员生产由单元测试覆盖。
- 生产/cron/发信/P10/Astock/CURRENT/main/跨节点传送全部未动。


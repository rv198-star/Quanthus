# P11 MVP R4 完整日报固定版本交付记录

状态：FIXED-2026-12-07，含负责人第 16 条窗口修复；生产未切换。任务标记：P11/R4-STRUCTURE。
交付对象：现 PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。R3 固定头保留供独立审计和回退，不被本版修改。

## 固定版本

- 分支：codex/p11-mvp-r4-structure
- 起点：codex/p11-mvp-r3-structure@0299fbb2a393ba9772a48837d1801f17fe2c0c54。
- 窗口修复实现闭包固定提交为 40dcff4065914fce7103ea9ece19a3cc27d0b1f0，tree 5d2ed65520f94dcdbfb44600b2d7e3a23717abbe。
- 审计对象以 PM 转交的分支头为准；本交付记录在其后追加，src/、config/、scripts/、tests/ 闭包与 40dcff40 保持一致。
- R3 回退版本保持 codex/p11-mvp-r3-structure@0299fbb2a393ba9772a48837d1801f17fe2c0c54 及其实现闭包 b70008db98bdc07e1f671a1c1a647b3456879247。

## 本版改动

1. global_projection schema 升级到 quanthus.sentiment.global-projection.v6。
2. 新增 deterministic overall_assessment：只使用固定视角状态、动态主导事件、硬风险和标题缺失等封存事实，输出一句中文总判断；缺失输入显式按“部分输入”读取，不补成方向判断。
3. render_markdown 把“系统性硬风险”置于固定视角之前；无触发时明确占位。
4. 固定视角事件和动态主导事件新增 explanation_sentence，每卡一句解释；事实字段 why_matters 保留为已审计对象驱动句，不改变 R3 结构。
5. 晋升池、主题族路由、watchlist 折叠、市场温度合同、封存 digest 绑定和隔离/正式入口一致性链沿用 R3，不新增 provider、采集、发送模式或生产入口。
6. 按 R3 独立审计 FAIL 重规划的新调用路径：topic-families.v1.json 删除后量子/量子计算/量子信息/抗量子/密码迁移等案例反推词并恢复禁用断言；
   W2 repair 不再只作为冻结账本离线脚本存在。正式 operator_mail.build() 直接调用 quanthus.sentiment.route_promotion.repair_promotion_pool()，
   对 SEALED digest 绑定的 FORECASTS.json 晋升池执行版本化 repair，并把 policy_version、candidate_count、route_counts、sealed_member_sha256 写入 EMAIL-PACKAGE.json。
   scripts/p11_route_promotion_repair.py 仅为同一模块的离线兼容包装，不是生产调用点。

## 负责人第 16 条窗口修复（已赶上今晚固定版）

窗口修复在 R4 审计前完成，不延后 R4 审计或 12-08 批准判断；按第 15 条属于窗口内修复，不重置验收计数。

1. 总判断不再复述动态主导事件标题。overall_assessment 只聚合固定视角卡已经入卡事件的偏利好、偏利空、多空冲突事实，
   给出今日市场环境偏暖、偏冷或分歧；固定视角没有足够方向事实时明确“资料不足”。单列“最该盯的风险”：硬风险优先，
   其次固定视角内偏利空事实，再次多空分歧事实，最后输入缺口；动态标题不作为总判断输入。
2. 市场温度与宽基清空新闻标题路由族，沪指、成交额、A股、指数、两融等新闻词不再把任何新闻填入该卡。
   当前没有治理后的沪深主要宽基、成交额、涨跌广度、波动代理输入，四日样张均显式呈现“资料不足”，缺项固定列为
   沪深主要宽基指数、成交额、涨跌广度、波动代理；美国 ISM 等海外新闻不得填槽。
3. “清单外行业”替换为读者语言“其他行业（未映射到既有行业清单）”。
4. 结构不扩张：保留四个固定视角、动态主导、硬风险、持仓/观察清单、输入合同、封存 digest 绑定、route/promotion repair、
   生产 R2 回退边界；未新增 provider、采集、付费 key、发送模式、生产入口或测试面之外的新框架。

## 窗口修复后 CN02 精确版本验证（40dcff40）

- 精确检出：/srv/quanthus/work/p11-mvp-r3-structure-20261207/final-code，HEAD=40dcff4065914fce7103ea9ece19a3cc27d0b1f0，
  tree=5d2ed65520f94dcdbfb44600b2d7e3a23717abbe，工作区干净。
- Python 3.10.12；compileall 通过。
- maintenance_checks --base bbb92d25422bab5591211783785f14962e562a57 --run：0 个维护规则触发，通过。
- 聚焦回归：tests/unit/sentiment/test_global_projection.py、test_operator_mail.py、test_p11_route_promotion_repair.py、
  test_resend_notifier.py，44/44 通过。
- sentiment 套件：274/274 通过。
- 四天隔离样张与正式入口无发送再生：EMAIL-DRAFT.md、EMAIL-PACKAGE.json 每天逐字节一致。
- 日志：/srv/quanthus/work/p11-mvp-r3-structure-20261207/validation.log 与 sample-validation.log。

窗口修复后样张 SHA256（实现提交 40dcff40）：

EMAIL-DRAFT.md：

| 日期 | SHA256 | 封存状态 |
|---|---|---|
| 2026-12-02 | 44b43a4b0cf135a49d1475b5b778286f681983e8ef54b04c73678822a492049a | LATE，隔离重封 |
| 2026-12-03 | b9ac0518c59641fd403e45b8830a7094d6a89f76e9d1ee1346b1a13f4cbefdc6 | ON_TIME |
| 2026-12-04 | 242777d71f78bc80ab6351a6ed0e16246d5eebb70ec7ca629ba6a11c6b07dd2a | ON_TIME |
| 2026-12-07 | 7390242a5a8fb4788a523613aab5d0fb23eff539ae46e26687317a37a9b33018 | LATE，隔离重封 |

EMAIL-PACKAGE.json 依次为：af4f363efbd57f9b89b0dbb5b378713f9a81c4963faec489f713cf5052b9ab35、
5da43cd6b3cc96ae5613ecd8137474021c3580d1af74d37665d6312f1be69da2、
e888d1915071950cb95517e0c864e102136f6570f93ebd48f5fa2ba7828acb67、
06c076b98df299b90e990c6856404952568a5f7c1e1e206ca702027db56f4a36。

窗口修复后四日总判断环境结果：2026-12-02 分歧，2026-12-03 偏暖，2026-12-04 分歧，2026-12-07 偏暖；
每日均列出固定视角事实计数、最该盯的风险和部分输入边界。12-02 与 12-07 因原生产为 LATE，在隔离内按当前时钟重封，
两次独立重封的封存时间不同会导致跨运行哈希变化；本次内部字节一致性是在同一份重封输入上比较隔离回放与直接入口。

## CN02 验证

- 运行目录：/srv/quanthus/work/p11-mvp-r3-structure-20261207/（沿用 R3 隔离作业根；生产未变）。
- Python 3.10.12。compileall 通过。
- maintenance_checks --base bbb92d25422bab5591211783785f14962e562a57 --run：0 个维护规则触发，通过。
- 窗口修复前聚焦回归 41/41、sentiment 套件 271/271；窗口修复后精确版本结果以上一节 44/44、274/274 为准。
- 四天隔离样张与正式入口无发送再生：EMAIL-DRAFT.md、EMAIL-PACKAGE.json 每天逐字节一致。

## 样张 SHA256（固定实现提交 3b5bced5）

EMAIL-DRAFT.md：

| 日期 | SHA256 | 封存状态 |
|---|---|---|
| 2026-12-02 | c58fa64b185ca68c4e973e57aa02156e9a770500bfe287108ff02dbee79d03b4 | LATE，隔离重封 |
| 2026-12-03 | 981a0e105b93c882fb28c65adfeafe30efb83589283d52d6884a63f37f2d1ca3 | ON_TIME |
| 2026-12-04 | 1e8ee239ccda514942ff2d5da70146d639e60cf41ba1071c3494526be59c0d8e | ON_TIME |
| 2026-12-07 | 722518b8a195004090e6be705cf684e611504f02dd3200785d4caa752b72f94d | LATE，隔离重封 |

EMAIL-PACKAGE.json 依次为：dbd331ce71e0eb8e0ed5c67ff751e849c93f423d21794bdd49c326587f2533dd、
b2b70b25eca555ff62adaf5245bcd568ab35f377ae326ea79ee72e4a76c32ea7、
2753b62ee0afea7e6e4e3840deae91f447dfbd7fe579b0c12a4a41d7e38c5f30、
b74fb001e24891dacbd76fb2f536c43cb37690c52f25dfaa5fcce3d8c00d9676。

12-04 PACKAGE 的 route_promotion_repair 摘要：policy_version=p11-route-promotion-repair.v2，
candidate_count=175，route_counts 为 IN_POOL_NOT_PROMOTED=108、PROMOTED_DYNAMIC_EVENT=45、PROMOTED_FIXED_VIEW=22；
sealed_member=FORECASTS.json，sealed_member_sha256=a88bdd1d611c8c839cb327df1cfc7368c9a6beba5315bbe5a925df468ff515af。

## 审计边界与剩余限制

- 审计只需比较本版与 R3 固定头的差异、同输入四天样张、聚焦/套件结果和生产回退边界；R3 已通过的结构项不应重做。
- 冒烟限制不变：后量子/MiniMax 在四天样张中仍未入卡，归模型入口材料性过滤和影响对象/排序限制，不补案例词、不逐案调阈值。
- 市场温度仍无治理后的当日 CURRENT 产品，窗口修复后固定显式 UNAVAILABLE/资料不足并列四项缺项，不再接受新闻标题填槽。
- 生产仍运行 R2 e63291ca，cron、发信、外部服务、采集输入、P10 数据和 main 均未变。
- 完整 make check 结果：不能写成通过。系统 Python 初次缺 duckdb/pyarrow；补齐依赖闭包后，Makefile 原样运行仍因
  tests/unit/test_decision_providers.py 的既有跨测试模块导入在 pytest 8.4.2 下收集失败。用 PYTHONPATH=src:tests/unit
  手动等价执行可越过该收集问题并进入全仓 pytest，但截至交付冻结时执行仍在进行，14%-25% 进度段已出现大量非 P11 既有失败；
  本交付不等候或清理全仓基线。该状态按 AGENTS 与本次 R4 已通过的范围验证分开列示。日志：
  /srv/quanthus/work/p11-mvp-r3-structure-20261207/r4-make-check-final.log、r4-make-check-pathfix.log、full-test-manual.log。

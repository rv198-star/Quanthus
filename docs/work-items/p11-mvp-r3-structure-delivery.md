# P11 MVP R3 结构收尾交付记录

状态：FIXED-2026-12-07；生产未切换。任务标记：P11/R3-STRUCTURE。
交付对象：现 PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。审计席只审本文件绑定的最终固定提交。

## 固定版本

- 分支：codex/p11-mvp-r3-structure
- 基底合并：origin/codex/p11-mvp@2d347b3333d152b426d72adddf005680e0e24821 + codex/p11-mvp-w1@1d97a6baff75a2f7d0dfc9f954587a7e13c3671d。
- W2 起点材料：codex/p11-mvp-w2-r3@4d697d3cada5235275374ad8ddc83cd2d6ad6244；ee2d5c11 已确认为 R3.2 祖先，未重复引入。
- 固定交付对象：GitHub 分支 codex/p11-mvp-r3-structure 的最终头；本记录首次冻结时为
  add0756acb1d5ab43ef14b12564a510907aa37b9，tree fb3c0c1710deaf8792369545ce9f2190c6bbe1e4。
  若 PM 审计前本记录只做事实更正而再次追加，审计对象以 PM 转交的分支头为准，不另开实现提交。
- 代码/配置/测试验证闭包 commit：b70008db98bdc07e1f671a1c1a647b3456879247，tree b68fb6b431cce2efcc5a23e5b37a57b1f93ce942。
- 闭包一致性：交付头相对 b70008db 只新增/更新本交付记录 docs/work-items/p11-mvp-r3-structure-delivery.md；
  src/、config/、scripts/、tests/ 可执行与测试闭包逐字节一致，因此按本地验收规则复用 b70008db 的 CN02 验证结果。
- CN02 检出：/srv/quanthus/work/p11-mvp-r3-structure-20261207/final-code，验证时 HEAD 为 b70008db、tree 为 b68fb6b431cce2efcc5a23e5b37a57b1f93ce942，工作树干净。

## 结构改动

1. 正式渲染入口 config/sentiment/daily-eval/operator_mail.py 从封存绑定的 FORECASTS.json 构建晋升池：
   state=JUDGED 且 ordinal 为 2 或 3 的事件跨三版本按 matter 合并，固定视角不再只从 BRIEF-CARDS.json 五卡分配。
2. 固定视角按 config/sentiment/topic-families.v1.json 的版本化主题族从各自晋升候选取内容；
   无相关配置时显式不路由，不以案例词救结果。global_projection.py 删除内嵌 MiniMax、量子、加密、密码等案例反推回落表。
3. 动态主导事件优先取未进入固定卡的晋升候选；若高影响候选已全部进入固定卡，则仍按同一四维规则在全量晋升池中取主导。
   排序只使用影响范围、预期外程度、持续性、证据质量的确定性代理，不按方向或证据时间。
4. 删除数值锚点拼句和类型化观察条件；锚点为空时回落到已审计通过的对象驱动通用句。解释层模型化、新总判断、系统性硬风险置顶不在本轮范围。
5. watchlist 配置文件存在但清单为空时，持仓/观察清单板块显示“无重大变化”，不再误显示未配置；样张与生产入口共用 config/sentiment/watchlist.v1.json。
6. 市场温度只记录 astock 0.9.11 已部署能力边界；CN02 当前无治理后的当日宽基/成交额/涨跌家数产品或指针，仍按合同显式 UNAVAILABLE，不补采、不开数据源。

## 运行边界

- Mac 本机未运行测试、回放、数据处理或容器；只做读写、git、协调和 SSH。
- CN02 隔离作业根：/srv/quanthus/work/p11-mvp-r3-structure-20261207/。
- 生产 cron、生产代码、正式发信、付费 key、新 provider、系统服务、共享文件、P10 修复、main 合并均未变更。

## 已执行验证（CN02，Python 3.10.12）

- maintenance_checks：命令 PYTHONPATH=src python3 scripts/maintenance_checks.py --base bbb92d25422bab5591211783785f14962e562a57 --run；
  结果 0 个维护规则触发，MAINTENANCE_STATUS:0。make check 内按 origin/main merge-base fe7da56be5309b1ee2bedb2ae7cfbc80b731368b 同样 0 个触发。
- compileall：PYTHONPATH=src python3 -m compileall -q src tests，COMPILE_STATUS:0。
- 聚焦回归：tests/unit/sentiment/test_global_projection.py、test_operator_mail.py、test_p11_route_promotion_repair.py、test_resend_notifier.py，34/34 通过。
- sentiment 套件：tests/unit/sentiment，264/264 通过。
- make check：第一次系统 Python 到全量 pytest 时缺 duckdb/pyarrow；随后用清华镜像成功建立 .venv 依赖闭包
  （pytest 8.4.2、duckdb 1.5.6、pyarrow 23.0.1 等），并真实执行 make check 到全仓测试收集阶段。
  结果为未完成：tests/unit/test_decision_providers.py 因跨测试模块 test_decision_api 导入失败，
  tests/unit/test_minute_bounded_recovery.py 与 test_minute_terminal_checkpoint.py 因 requests 未安装，
  共 3 个收集错误中断，未进入全仓测试执行。该未完成项不能写成通过；它是全仓环境/基线收集问题，
  与本次 P11 已完成的范围检查分开列示。日志在 /srv/quanthus/work/p11-mvp-r3-structure-20261207/validation.log、
  make-check-final.log、pip-install-tsinghua.log。
- 最终头直接复验：checkout 7f2f111f5ba147a57b613f84b9bf8c28bacd80d6，tree edaa9a354305691058f0dbae08dea1479b3f840c；
  相对 b70008db 在 src/、config/、scripts/、tests/ 下零文件差异。compileall 通过，聚焦回归 34/34 通过。

## 样张与入口一致性

命令使用固定检出 final-code，输入为 CN02 生产 /srv/quanthus/p11-daily/sealed 与 control；隔离目录 run1，直接无发送再生目录 direct-out。
四天隔离样张均成功，title_missing_count=0；每天 EMAIL-DRAFT.md 与 EMAIL-PACKAGE.json 和正式入口再生逐字节一致（BYTE_CMP 全部为 0）。

EMAIL-DRAFT.md SHA256：

| 日期 | SHA256 | 封存状态 |
|---|---|---|
| 2026-12-02 | 90f682aa422fa7dcba04b90bff1dde16c18255eafb0da5ca593eb692df1f5522 | LATE，隔离重封 |
| 2026-12-03 | 946c462624282995aafd87552ba6a46104a13a08e77078e5035e719db11620e0 | ON_TIME |
| 2026-12-04 | 03faf9d22aedf95e758d155cacc41aafe9bf4094e7b37e0615661c96a2aa9559 | ON_TIME |
| 2026-12-07 | c17045410ef321fd22418117ef4922d9e63a625964bf86394584bbb22b0a7d93 | LATE，隔离重封 |

EMAIL-PACKAGE.json SHA256 依次为：8a0eba3ff4f74f47bc6de6885160c0970fc4a113944d434744d4e3fdde12a8d8、
3c20f7ac05b96ec4e8483c828348d2365b1a697720387698220a6df0d693967d、
e115e7eefd84d425b62ebe8414420499d2e02c186f4884151fbb1bbbdae5716f、
9889d7362971557557bf89696cac704de2458042c794959a2eb0f7a04f0fadfa。

## 冒烟与剩余风险（真实结果）

- 12-02 后量子/MiniMax 冒烟未通过：四天样张正文和 PACKAGE 中均未出现后量子、量子密码、抗量子、MiniMax、M4。
  真实原因是多数量子/加密/MiniMax 快讯在模型入口层被判低材料性或 FILTERED；12-04 唯一可见的 ordinal=2“美政府呼吁升级加密系统”
  其影响对象为全市场且证据/持续性排序未进入行业前三。按授权不补案例词、不逐案调阈值，此缺口如实保留。
- 行业/外部市场已有结构性进展：行业与产业链、外部市场与跨资产四天均能从 ordinal 2/3 晋升池出卡；
  原油、贵金属、汇率、美股指数类事件进入外部市场卡。
- 市场温度与宽基：astock 0.9.11 已部署能力登记显示存在潜在计算原料，但 CN02 没有治理后的当日产品或 CURRENT 指针；
  本版仍显式 UNAVAILABLE/PARTIAL，不将能力探测或历史包当作实时输入。
- 持仓/观察清单：样张与生产入口共用 watchlist.v1.json；当前配置为空清单，板块显示“无重大变化”。
- 解释层措辞冻结：数值锚点拼句已删除，观察条件回落到对象驱动通用句；解释层模型化、总判断、硬风险置顶未纳入本轮。

## 下一固定版本接点（按第 14 条预留，不改变 R3 固定头）

下一固定版本从本分支头切出，不从旧 W1/W2 分支重做。R3 已验证的晋升池、主题族路由、watchlist 折叠、
市场温度合同和样张/正式入口字节一致链继续作为基线；下一版只允许在下列接点增加行为，不反向改写这些基线语义。

1. 总判断输入合同：build_global_projection 已持有 fixed_global_cards、dynamic_lead_card、hard_risk_alerts、
   输入窗口证据和市场温度状态。下一版在 projection 中新增 deterministic overall_assessment：
   汇总今日主导事件、受影响范围、市场温度可用性和硬风险存在性，形成一句读者可判断市场环境的中文结论。
   输入缺失时显式写 PARTIAL/UNAVAILABLE，不引入交易建议，不把缺失数据解释成方向。
2. 系统性硬风险置顶：render_markdown 把硬风险 section 移到固定视角之前；无触发时写“未发现需置顶的系统性硬风险”。
   硬风险识别仍只使用 topic-families.v1.json 的退市、停牌、重整、重大监管、重大诉讼、违约族，不扩大到普通宏观利空。
3. 每卡一句解释：现有 why_matters 对象驱动通用句作为事实字段不变；下一版在每卡事实和影响范围后新增一句
   explanation_sentence，解释该卡为何重要，来源只限已封存事实、方向、影响对象、证据等级和输入缺口。
   解释句不能用未入卡外部知识，不输出模型概率或枚举；schema 从 global-projection.v5 升级到下一版本号。
4. 测试与审计边界：必须新增总判断、硬风险置顶、一句解释的合同测试；R3 的晋升池、案例词清除、watchlist、
   字节一致测试原样保留并继续通过。审计只需比较下一固定版本与 R3 固定头的差异和四天同输入样张，
   不重开 R3 已通过的结构审计；若同一输入字节一致链断裂，则下一版不通过。
5. 输入合同：不新增 provider、不新增采集、不改变封存/发信时点和决策链。市场温度仍按现有治理数据产品合同；
   若没有合格 CURRENT 输入，只在总判断中按已知限制说明，不用临时探测结果替代正式数据。
6. 时间与验收：目标 12-11 09:29 前完成审计和 Owner 批准后上线，最迟 12-14 09:29；窗口内修复不重置五日计数。

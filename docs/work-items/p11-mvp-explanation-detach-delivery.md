# P11 MVP EXPLANATION-DETACH-D28 固定版本交付记录

状态：FIXED-2026-12-08；生产未切换。任务标记：P11/EXPLANATION-DETACH-D28。
交付对象：现 PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。R6 两轮 51c81e2f/7d5b455e 只作证据保留；本候选不覆盖历史。

## 固定版本

- 分支：codex/p11-mvp-explanation-detach
- 干净基线：已过结构审计 R5 实现 bcdc1ea61fa1d24c364b961b50b25e1b5ecada38 / tree caa85fe7446277644eca9716dadf7cc123d096ba。
- 实现闭包固定提交：12c344e00c1186347407efca75443f2e15958d03，tree f795c8962324a9c7ac55367d9dbac545e5b77630。
- 可退回位置：若复审失败或逾期，退回 R5 模板句实现 bcdc1ea61fa1d24c364b961b50b25e1b5ecada38；R4/R3 边界不变。
- CN02 隔离目录：/srv/quanthus/work/p11-mvp-explanation-detach-20261208/；精确检出 code/，工作树干净。Mac 未运行项目代码或生成 __pycache__。
- 未并行创建第二套正式入口；行情/TDX 未集成，未读取或调参 12-08 新交易日输入。

## D28 实现口径

1. 正式 operator_mail/resend_notifier 构建链零模型 I/O、零解释写盘。build() 只读取窗口外预生成的
   explanation-cache artifact；文件不存在、坏读、schema/policy 不匹配或事实键不命中时相应行直接写“暂缺”，事实稿继续写出。
   正式路径没有模型网络调用路径，也不写解释缓存。explanation_layer 显式记录 model_io=false、cache_write=false；
   阶段耗时写入 TIMING.json，不进入 EMAIL-PACKAGE.json 身份。
2. 生成移到窗口外独立脚本 scripts/p11_pregenerate_explanations.py。脚本用既有 magpie key 和 deepseek-v4.1-flash
   生成严格 JSON，逐行校验后写 quanthus.sentiment.explanation-cache.v1 artifact，工件绑定 policy_version=p11-explanation-detach.v1
   和 canonical fact keys；真实传输未运行。生产预生成/调度只作为请示步骤，本版不增设 cron、服务、provider、权限、凭证或后台机制。
3. resend_notifier 增加显式 explanation-cache 与 no-send 验证入口；no_send 只停止传输，不改封存、排序、渲染、新闻门禁或事实稿。
   12-04 完整输入上 notifier 与 operator 直接入口消费同一工件，EMAIL-DRAFT/PACKAGE 均字节一致。
4. 统计合并收窄：只在没有歧义的同一指标和同一观察期时超出精确规范化合并。删除美国泛称“就业”默认归非农的映射；
   显式区分住户调查、ADP、非农、移动平均/多月均值、比较年与实际观察年。判断不了就拆开。
   “非农”属于美国统计系列这一事实保留为系列识别，不是案例标题扩词；无“非农”字样的模糊“就业”不再并入非农。

## CN02 精确版本验证（12c344e0）

- compileall 通过；maintenance_checks --base bcdc1ea61fa1d24c364b961b50b25e1b5ecada38 --run：0 个维护规则触发，通过。
- 聚焦回归：tests/unit/sentiment/test_global_projection.py、test_operator_mail.py、test_explanations.py、test_p11_route_promotion_repair.py、test_resend_notifier.py，61/61 通过。
- sentiment 套件：291/291 通过。
- 全仓 make check：CHECK_STATUS=2，pytest 收集中断，6 skipped、147 个非 P11 既有模块收集错误；日志 /srv/quanthus/work/p11-mvp-explanation-detach-20261208/make-check.log，已与聚焦通过分开记录。

## 正式路径故障与时间证据

- 完全无缓存：在形式上将 QUANTHUS_DECISION_KEY_MAGPIE 置为无效且网关指向 127.0.0.1:9 后构建，事实稿仍生成；
  10/10 行“暂缺”，explanation_model_io=false、explanation_cache_write=false，解释阶段 TIMING elapsed 约 0.011 秒；无解释工件写出。
- 受控坏缓存（非法 UTF-8）：cache_error=EXPLANATION_CACHE_CORRUPT:UnicodeDecodeError，事实稿仍生成，10/10 行“暂缺”，解释阶段约 0.009 秒。
- 陈旧/错版本工件：policy_version 被改为 stale-policy 后 cache_error=EXPLANATION_CACHE_POLICY_MISMATCH，10/10 行“暂缺”，任何内容不被采纳。
- 事实键不命中等同于未命中，不强行匹配；本版不改变 canonical fact key 的内容绑定。
- 合格 artifact：12-04 notifier 与 operator 直接入口字节一致；EMAIL-DRAFT sha256 c62d66ea4b307a6c754be7b26c204869a8ca6a49d9edadbfa1745e4b1d0155c5，
  EMAIL-PACKAGE sha256 85c2cc87d967087af713a2a2f19614ae39f7c342a9e3e769caa364fa0d484ce7；notifier 无 TRANSPORT-RECEIPT，未调用真实传输。
- 四天正式样张解释阶段 TIMING elapsed 为 0.010–0.015 秒；该耗时只覆盖窗口内读工件和渲染，不包含窗口外预生成，真实邮件传输未跑。
- 窗口外预生成实测：12-02 35.273 秒、12-03 25.302 秒、12-04 46.039 秒、12-07 28.619 秒；这些是独立流程耗时，不进入 09:29–09:30 正式链。

## 四天样张（正式无发送路径消费窗口外 artifact）

EMAIL-DRAFT.md SHA256：12-02 6c2d80a41aae7e8c5306bd3324a7d06471aff2a18fa5b54b7c91a451870570d0；
12-03 06e3da054e2c6a0b886599dd27866d004c30ef69259b73e93100a01fa57ffa8b；
12-04 c62d66ea4b307a6c754be7b26c204869a8ca6a49d9edadbfa1745e4b1d0155c5；
12-07 98527803a8a869b97dea8f0005e2698223f082a836a704ddcf977c3f17713cf0。
四天与 operator 直接入口 EMAIL-DRAFT.md / EMAIL-PACKAGE.json 均字节一致（8/8）。
模型解释覆盖：12-02 9/9、12-03 10/10、12-04 9/10、12-07 9/10；其余行按合同为“暂缺”。四天正文没有统一模板句。

## 统计反例与 12-07 结果

- 反例复跑：ADP/非农分开；住户调查/非农分开；月度与三个月移动平均分开；六个月平均与月度分开；比较年（2025）与实际观察年（2026）分开；
  显式同指标同月的非农负增长与非农数据萎缩仍合并。
- 12-07：模糊一条“美国11月就业意外负增长 扰动下周美联储议息”按保守规则单独列出，在外部市场卡中保留；
  “11月非农就业数据意外萎缩，美国国债价格飙升。”为动态主导，merged_event_count=3，成员为
  30cda588…、5240aca1…、5417f679…；六个月平均就业成员 f236e3cb… 已排除。指定两说法不再共用同一合并键的事实如实记录：动态主导保留两条非农变体，
  模糊“就业”条按要求拆开。
- 日本央行“据悉”快讯合并保留（merged_event_count=2）；WTI/纽约期金等数字递进快讯仍按数字归一合并。

## 未决项与请示草案边界

- 12-04/12-07 artifact 在合并元数据修正前生成，各有 1 行因模型文本保守校验未过而保持“暂缺”；失败文本不缓存。若 PM/审计要求更高覆盖率，
  可在窗口外重跑同一预生成脚本生成新工件，不需要改正式路径。
- 生产预生成请示草案建议（未执行）：在 09:20 前或滚动输入到位后，由运维批准的一次性窗口外任务运行 scripts/p11_pregenerate_explanations.py，
  输出 /srv/quanthus/p11-daily/operator-mail/explanation-cache/<result_date>.json；正式 09:29 链只读该 artifact。若 artifact 未就绪，日报照常发事实/暂缺。
  是否添加 cron/调度需 Owner 另行批准。
- 12-08 正式输入未读取、未调参；新日影子留待 PM/审计复核。
- 后量子/MiniMax 冒烟限制、市场温度 TDX 线、生产切换、cron、发信、P10、Astock、CURRENT 和 main 均未变。


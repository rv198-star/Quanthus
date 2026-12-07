# P11 MVP EXPLANATION-DETACH-D28 独立复审：7e21f0a

状态：AUDITED_2026-12-08-D28，结论：PASS WITH RELEASE CONDITIONS。允许提交 Owner 上线请示，批准范围必须包含窗口外预生成、artifact 绑定和无 artifact 退让条件。

接收者：PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。本席未运行真实邮件传输，未改生产、cron、P10、Astock、CURRENT 或 main，也未读取 12-08 新日输入。

## 固定对象与基底

- 固定候选：codex/p11-mvp-explanation-detach@7e21f0a29cc7df3b9d836030aec1d5dc8dc563bf，tree 501125df2eb34f8b6c56974e53c5087255718279。
- 实现闭包：12c344e00c1186347407efca75443f2e15958d03，tree f795c8962324a9c7ac55367d9dbac545e5b77630。
- R5 实现基底：bcdc1ea61fa1d24c364b961b50b25e1b5ecada38，tree caa85fe7446277644eca9716dadf7cc123d096ba。R6/REPAIR-D27 仅作失败证据保留。
- CN02 固定代码：/srv/quanthus/work/p11-mvp-explanation-detach-20261208/code。复审隔离根：/srv/quanthus/work/p11-mvp-audit-explanation-detach-20261208.KnebsM。
- 生产当前 CODE-REVISION=e63291ca3949c974584cecba50946b7891cc81c0。未读取 12-08 新日输入。

D28 相对 R5 的闭包包含正式渲染拆离、窗口外预生成脚本、缓存策略、测试和保守宏观口径。cn02-cron.sh 没有被修改，未新增 cron、service、provider、后台进程或凭证。

## 判定

D28 的正式 operator_mail、resend_notifier 路径不再访问模型网络，也不写解释 artifact。正式窗口只读预生成 artifact。缓存缺失、坏读、schema/policy 不符或事实键不命中时，每行写“暂缺”，事实稿继续生成。合格 artifact 被 notifier 和 direct build 消费时，EMAIL-DRAFT 与 EMAIL-PACKAGE 一致。

统计合并按指标和观察期收窄。ADP/非农、住户/非农、月度/移动平均、六个月/月度、比较年/观察年均分开。12-07 模糊“就业意外”按决议保留独立位置，非农三成员单独合并。

**总判定：PASS WITH RELEASE CONDITIONS。**

## 正式入口与无发送复现

- resend_notifier.send() 调用 operator_mail.build() 时只读取 explanation_cache。
- operator_mail.build() 记录 model_io=false、cache_write=false，并写 TIMING.json。TIMING 只记录窗口内读 artifact 与渲染耗时。
- 正式路径不调用 chat_json_completion()，不读模型 key，不写解释缓存。窗口外模型调用只存在于 scripts/p11_pregenerate_explanations.py。
- --no-send 只绕过邮件配置和传输，仍执行封存门禁、事实构建、排序、渲染和 TIMING 写入。四天无发送复现没有 TRANSPORT-RECEIPT.json。

12-04 完整历史封存包使用固定代码和隔离输出复现，模型环境设为无效地址 127.0.0.1:9，正式路径仍完成事实稿。

| 场景 | 结果 |
|---|---|
| 无 artifact、无网络可用性 | 10/10 行“暂缺”，事实字段保持，约 0.014 秒完成 |
| 合格 artifact | 9/10 行模型解释，1 行既有校验失败后保持“暂缺”，model_io=false |
| stale policy_version | EXPLANATION_CACHE_POLICY_MISMATCH，10/10 行“暂缺”，事实稿生成 |
| 非法 UTF-8 artifact | EXPLANATION_CACHE_CORRUPT:UnicodeDecodeError，10/10 行“暂缺”，事实稿生成 |
| 事实键删除 | 缺失行增加为 2，事实稿生成 |
| 缓存写入 | 正式路径 cache_write=false，没有写失败阻断面 |

合格 artifact 与 direct build 的 EMAIL-DRAFT、EMAIL-PACKAGE 字节一致。TIMING 的 elapsed 字段随执行变化，不进入 package 身份。

### 传输与新闻门禁

- 12-02、12-07 的 PUBLICATION 为 LATE，notifier 返回 PUBLICATION_NOT_ON_TIME。
- 12-03 有输入窗口缺口，返回 INPUT_WINDOW_INCOMPLETE，只写 not_sent_input_incomplete 回执，attempts 为 0、message_id 为空。
- 12-04 ON_TIME 包使用 --no-send 构建成功，没有运行真实传输。
- 真实邮件传输未运行，传输时延、服务端响应和送达回执留给 Owner 的独立批准与后续验证。

## 四天窗口外 artifact 和正式样张

使用同一固定实现、同一历史封存包和既有 Magpie key，在窗口外运行预生成脚本。预生成不调用 cron 或服务。

| 日期 | 预生成秒数 | 行数 | 写入 | 缺失 |
|---|---:|---:|---:|---:|
| 2026-12-02 | 24.422 | 9 | 8 | 1 |
| 2026-12-03 | 36.520 | 10 | 10 | 0 |
| 2026-12-04 | 37.861 | 10 | 10 | 0 |
| 2026-12-07 | 32.679 | 10 | 10 | 0 |

正式 direct build 四天均记录 model_io=false、cache_write=false，对应缺失行分别为 1、0、0、0。窗口内渲染 TIMING 为约 0.009–0.011 秒，不包含窗口外预生成。

四天 artifact receipt 都写入 artifact_schema=quanthus.sentiment.explanation-cache.v1 和 policy_version=p11-explanation-detach.v1。首次四天预生成调用的远程包装在 120 秒等待上未返回最终文本，后续只读检查确认四份 receipt、artifact 和 direct 输出均已完整生成。该工具等待情况不改变节点上的命令结果。

## 统计合并复核

12-07 固定历史包复跑结果如下。

- 动态主导为“11月非农就业数据意外萎缩，美国国债价格飙升。”，merged_event_count=3。
- 动态成员为 30cda5880095b1996fd1caced10c637dc30917c78db9ec73526adc82dce30227、5240aca1fac232f859e157d96d3d0de85a730ae41152f97b4b505eedeb0143ae 和 5417f6797bce224ca4a4450e253898ee79e4e82e081e27d1fce2e1026f5dc8dd。
- 模糊标题“美国11月就业意外负增长 扰动下周美联储议息”单独留在外部市场固定卡，merged_event_count=1。
- 六个月平均就业标题不进入非农动态组。
- 同事项顺序打乱 8 次，固定卡、动态卡和总判断保持稳定。

| 反例 | 结果 |
|---|---|
| ADP / 非农 | 分开 |
| 住户调查 / 非农 | 分开 |
| 月度 / 三个月移动平均 | 分开 |
| 六个月均值 / 月度 | 分开 |
| 比较年 / 实际观察年 | 分开 |
| 同指标同月 | 合并 |
| 同指标同年不同说法 | 合并 |

实现没有新增案例标题词、泛相似度或逐案阈值。

## R5 回退与历史边界

R5 模板句实现仍可由 bcdc1ea6 直接回退。D28 的正式路径在无 artifact 时返回逐行“暂缺”，不把 R5 模板句带入新的正式路径。R6/REPAIR-D27 失败提交不被覆盖。

12-08 正式输入未读取、未调参、未用于样张。生产仍 R2，cron 和发送环境未改。

## 检查结果

所有执行性检查均来自 CN02 隔离目录。

| 检查 | 结果 |
|---|---|
| maintenance_checks --base bcdc1ea6 --run | 通过，0 个触发项 |
| compileall | 通过 |
| 聚焦回归五个文件 | 61/61 通过 |
| tests/unit/sentiment | 291/291 通过 |
| 四天窗口外预生成 | 4/4 receipt 完成 |
| 四天正式 direct artifact 消费 | 4/4 完成，model I/O 和 cache write 均为 false |
| 全仓 make check | CHECK_STATUS=2，147 个 collection errors，6 skipped，主要为 122 个 pyarrow、30 个 duckdb 错误 |

全仓日志为 /srv/quanthus/work/p11-mvp-audit-explanation-detach-20261208.KnebsM/make-check-exact.log，SHA256 14ff56b01e3f27ad4ac232f8856dcdeba7966249fa35fcaf69919f18a7e1de56。该基线问题与 P11 聚焦通过分开记录。

文档格式观察：git diff --check 报告三个新增文件 EOF 空行，分别为 scripts/p11_pregenerate_explanations.py:113、src/quanthus/sentiment/explanations.py:377 和 docs/work-items/p11-mvp-explanation-detach-delivery.md:77。不影响运行判定。

## 上线放行条件

1. Owner 请示必须把窗口外预生成作为显式前置步骤，写清 artifact 路径、结果日、SEALED 摘要、policy/schema、事实键覆盖数和生成回执。不能把预生成脚本隐式注册成 cron、service 或后台任务。
2. 09:29–09:30 正式链只读 artifact。artifact 不存在、过期、坏读、policy/schema 不符或键未命中时，发事实稿并逐行“暂缺”；不能在正式链尝试模型网络调用。
3. 真实邮件传输仍需独立批准和单独验证。此次审计只覆盖 no-send 和新闻门禁，未声称送达成功。
4. 上线前保留 R5 bcdc1ea6 回退点，并完成 12-08 正式封存的新日影子对照。市场温度、P10、Astock、CURRENT 继续按现有边界处理。

## 证据路径

CN02 根目录：/srv/quanthus/work/p11-mvp-audit-explanation-detach-20261208.KnebsM/

- checks.log SHA256 7bf09d134cc0047d171a0ddcb44a4f574d8e5a11c11d5b6609e6782b2d50e373
- employment-probe.log SHA256 a839b4c8169a41a46159f65b6048ea09c0aa9ea41989d76b93501f27de96ce6c
- 四天 pregen receipts 位于 pregen-four/
- 四天 direct outputs 位于 direct-four/
- 故障输出位于 formal/

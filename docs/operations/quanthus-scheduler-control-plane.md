# Quanthus 调度控制面与执行权威边界

状态：候选架构，未冻结，未授权迁移。Gemini Web 新会话 `4bd4b4887b7b80a92` 已用新账号完成 `Neon/High` 独立复审，结论为 `CONDITIONALLY_READY`。Astra 6.2/Max 独立审计结论为 `REVISE`。Prefect 3.9.5 的正式定位是**按 task kind 分域的批处理执行编排面**，B 类恢复是第一批接入范围，当前没有接管 Quanthus 生产触发权。

## 结论

当前的正确方向是按任务类型分域，而不是把整套 Quanthus 任务搬进 Prefect。

- A 类硬截止生产、C 类常驻服务、D 类钻测、E 类 OCI-US Base 阶段继续使用现有入口和 Owner 边界。
- ADR 0012 已登记的 Platform Kernel PostgreSQL Job/Run 继续拥有其 replay/event 任务的队列和 Worker 事实。
- 只有明确登记为 `prefect` 的任务，才由 Prefect 提供 Work Pool、Worker、平台运行历史、平台重试和 UI。B 类恢复是首批接入对象，其他任务按各自迁移门逐项接入。Prefect 不是全项目唯一运行时，也不持有业务状态权威。
- Quanthus 保留业务准入、PIT/cutoff、业务幂等、原子发布、补全台账、业务回执和告警投影。
- 自研核心里的通用 queue、Worker lease、heartbeat、resource chooser 和平台 retry 暂停扩展，保留现有实现，等替代能力逐项验收后再决定冻结范围。
- 第一阶段交付是只读 Global Operations View。它汇聚各执行权威的计划、运行、失败、补数、资源和冲突事实，不创建 run、不持有队列、不发触发器，也不提供改计划和调并发操作。

Gemini Web `Neon/High` 复核确认，Prefect 的正式名称应使用“按 task kind 分域的批处理执行编排面”。整体分域逻辑成立，但以下风险在契约和验收关闭前按 P0/P1 处理：`dispatch_intent` 变成第二队列、Prefect Deployment/Automation 或 UI 形成第二触发源、平台重试与业务补跑叠加、旧 scheduler core 的 resource chooser 与 Work Pool 双重选路、准入通过后排队跨保护窗、资源日历只看静态窗口而漏掉 A/D/E 在途拖尾。复核要求把 Outbox 限定为投递/幂等/对账状态机，使用确定性 `idempotency_key` 和 `dispatch_ttl`，验证 `UNKNOWN → RECONCILED` 先查后建不重复执行，Worker 启动时二次核验准入与资源水位，原子发布用双代际 CAS，并证明 B 类路径不调用旧资源选择器。

## 三问自检

1. 能简则简：每个任务只登记一个 `execution_authority`，已有 Platform Kernel 任务不再套一层 Prefect。
2. 先删后加：先清理无 Owner 的临时触发入口和重复 watcher，再评估 Prefect，不用新平台掩盖旧入口。
3. 新增代价：Prefect、PostgreSQL 和适配器会增加一个控制面。退出条件是单一触发源、五个合资格窗口逐项对账通过且维护成本不超过个人项目上限。失败时回到现有 systemd/cron 加业务台账。

## 权威分域表

下表是候选架构的必填登记。表中的“当前”描述现状，“候选”描述通过验收后才可采用的方向。

| task kind | 当前 execution authority | 当前 queue/Worker authority | 当前 trigger source | business receipt owner | Prefect 候选边界 |
| --- | --- | --- | --- | --- | --- |
| `p10.daily`、`p12.daily`、`p11.759.seal` | `systemd_cron` | 对应本地 service/entrypoint | 已有 timer/cron | P10（现行席 `01a2364f-cd56-71d3-8b47-6c5d343479b0`）、P12、P11 | 只读观察和预期产出登记 |
| `p10.recovery`、`p10.late_backfill` | `systemd_cron` 或 `manual_owner`，按每次 run sheet 固定 | 现有 wrapper 或单次 scope | 现行 P10 Owner 与调度 lease | P10（现行席 `01a2364f-cd56-71d3-8b47-6c5d343479b0`） | 通过独立验收后，单个 task kind 才能选择 Prefect |
| `p11.759.recovery_overlay` | `manual_owner` 或既有 P11 入口 | P11 入口 | P11 Owner 批准的 recovery 事件 | P11 | 候选 B 类，不能改写 SEALED/PUBLICATION |
| ADR 0012 `replay` Job | `platform_kernel_pg` | PostgreSQL Job/Run、Replay Worker、claim generation | Platform Kernel admission | Platform Kernel 业务 Owner | Prefect 排除，除非先做 ADR 版本化迁移 |
| ADR 0012 `event` Job | `platform_kernel_pg` | PostgreSQL Job/Run、Event Worker、独立 lease generation | Platform Kernel admission | Platform Kernel 业务 Owner | Prefect 排除，除非先做 ADR 版本化迁移 |
| `forward_news`、`p6.replay`、`p12.watcher`、cleanup | `systemd_cron` | 本地服务或容器运行面 | 本地 service/cron | 所属业务线 | 只读健康和周期产出观察 |
| B4、P12 smoke、10-14 survey | `manual_owner` | 独立 scope 和单次 go-clock | Owner 指令 | 发起业务 Owner | 永不进入 Prefect 生产队列 |
| Base 2.6 F4、release-set、ODS、audit/seal | `manual_owner` | OCI-US 本地阶段运行面、`BUILD.lock` | Base Owner 批准 | Base Owner | 只读登记阶段回执，不自动启动 |
| `#541`、因子探索 | 当前 `BLOCKED_INPUT` 或 `manual_owner` | 输入闭包准备后再定 | 研究 Owner 批准 | P11 研究 Owner | 完整输入后才评估低优先级 Prefect |

同一行不能同时拥有两个活动 queue、Worker 或 trigger source。`execution_authority`、`queue_authority`、`worker_authority`、`trigger_source` 和 `business_receipt_owner` 在任务首次准入时写入不可变登记。改变其中任一项必须有版本化迁移记录和回滚门。

迁移状态分为两类。A 类硬截止生产是“暂缓迁移”，只有通过硬截止抖动、控制面故障降级和应急切回验收后，才逐个评估是否接入 Prefect。C 类常驻、D 类纯手工钻测、E 类 Base 2.6 控制面和 ADR 0012 核心 replay/event 属于终态非 Prefect 豁免。ADR 0012 外围批任务需要单独登记，不能从核心 Job/Run 继承迁移结论。

## 各层负责什么

| 层 | 负责内容 | 不负责内容 |
| --- | --- | --- |
| Prefect，限明确分配的任务 | Work Pool/Queue、Worker 拉取、平台运行历史、平台级重试、逻辑并发和 UI | PIT、业务准入、正式封存、迟到语义、业务成功；不接管未登记 task kind |
| Platform Kernel PostgreSQL Job/Run | ADR 0012 已登记 Job 的队列、claim generation、Worker lease、恢复和运行历史 | 未经 ADR 修订把 Job 转交 Prefect |
| Quanthus 适配层和业务台账 | 预期产出、输入闭包、PIT/cutoff、业务幂等、补全、迟到、告警、业务回执和平台对账 | 第二套通用队列、第二套 Worker、第二套节点选择和平台重试循环 |
| systemd/cgroup | timer、常驻服务、进程组、MemoryMax、CPUQuota、KillMode | 跨节点任务图和业务补全台账 |
| 业务 Owner | 数据准入、窗口、版本、封存、正式发布和用途 | 平台队列和 Worker 运行历史 |

现有 `src/quanthus/scheduler/core.py` 的 Worker claim generation、heartbeat、失联对账和 stale-writer fence 仍是当前实现事实。文档中的 `business_admission_epoch` 不得覆盖或改名这些字段。

## 提交与对账合同

台账写入和 Prefect API 创建 run 是两个提交动作，不能用一个 `trigger_id` 假设它们天然原子。候选适配器必须先写 durable outbox 的 `dispatch_intent`，再提交平台。`dispatch_intent` 只是事务性投递和对账状态机，不承载积压排序、优先级、并发限流、资源背压或延迟调度轮；被纳管 task kind 的排队、背压和逻辑槽位只由 Prefect Work Pool/Queue 负责。每个 intent 必须有有限的 `dispatch_ttl`，超过期限未对账就关闭并回到业务层重新评估。

`dispatch_intent` 至少包含：

- `intent_id`、`submission_key`、确定性的 `idempotency_key`、`trigger_id`、`retrigger_event_id`、`cause_run_id`。
- `execution_authority`、`business_admission_epoch`、`input_manifest_sha256`、代码/配置 revision、PIT 和 cutoff 合同、`output_identity`。
- `state`、`platform_run_ref`、`dispatch_ttl`、`created_at`、`submitted_at`、`ack_at`、`reconciled_at`、`failure_code`。

提交状态固定为 `READY`、`SUBMITTING`、`SUBMITTED`、`UNKNOWN`、`CANCEL_REQUESTED`、`RECONCILED`。适配器在以下边界都必须能恢复：请求前进程被杀、服务端已接受但响应前被杀、run id 回写前被杀、Worker claim 前被杀。重试先按确定性的 `idempotency_key` 查询和对账，确认没有已接受 run 后才能重新提交。没有已登记 intent 的手工 Prefect run 不计入 Quanthus 任务。`UNKNOWN` 超过 `dispatch_ttl` 时仍先查单，只有确认不存在平台 run 才能写入 `RECONCILED`。

被分配给 Prefect 的 task kind 不启用 Prefect Deployment schedule、Automation 或绕过适配层的 UI 手动重跑。Worker 入口必须反向核验已签发的 `dispatch_intent`、`business_admission_epoch`、输入闭包、PIT/cutoff 和 `output_identity`。`UNKNOWN` 或 `CANCEL_REQUESTED` 期间只允许只读查单和对账，禁止自动重派；只有确认平台 run 已终态，或确认未创建成功并写入 `RECONCILED`，才能结束当前准入代际或启动新代际。

Worker 启动和原子发布都必须做 fail-closed 栅栏校验。缺少 `dispatch_intent_id`、业务代际不等于当前活动代际、输入闭包或输出身份不匹配时，任务拒绝启动，发布拒绝写入，并记录具名原因。`business_admission_epoch` 的自动对账超时和人工接管路径必须在 task kind 合同中固定。投递前的准入检查通过后，Worker 启动任务的第一步还要重新核对 `admission_ttl`、保护窗、PIT/hard cutoff、实时磁盘 floor 和当前占用锁。排队期间条件失效时，任务只允许以 `RETRY_WAIT` 或 `BLOCKED` 收口，不能产生业务副作用。

原子发布必须同时携带 `business_admission_epoch` 和 `platform_attempt_generation`，以单调 CAS 拒绝旧代际晚到写入。该校验适用于正式结果和迟到 recovery overlay。

## 重试、PIT 与迟到

每个 task kind 使用一张版本化 retry matrix。矩阵至少包含 failure class、attempt owner、最大次数、墙钟预算、PIT/cutoff 行为、输出副作用和停止码。

| failure class | 允许的重试层 | 处理 |
| --- | --- | --- |
| Worker 启动失败、控制面断连、进程被杀 | 所选执行权威的单一平台层 | 先确认清理和锁释放，再按 task kind 预算重试。仅限无业务副作用、未超过 `admission_ttl` 的瞬态基础设施错误，清理未确认时进入 `BLOCKED` |
| 业务入口的 408/429/5xx、transport timeout | 业务入口已有 bounded retry | Prefect 不再包一层相同重试。预算耗尽进入 `RETRY_WAIT` 或 `BLOCKED` |
| 400/404、schema、身份、PIT、策略或配置确定性错误 | 不自动重试 | 保留原始错误和输入身份，进入 `BLOCKED`，修复后用新版本重跑 |
| hard cutoff 已过 | 不向后滚动 cutoff | 正式产出保持缺失或封存，另写 `COMPLETE_LATE` recovery overlay |

每次补跑重新核对原 input manifest、code/config identity、`knowledge_cutoff`、`hard_cutoff` 和 completion deadline。平台自动重试不能把已过期的业务窗口变成新的正式窗口，且单个 `dispatch_intent` 的平台重试总耗时不得越过 `admission_ttl`、保护窗或硬截止。

同一个 Prefect run 未进入终态前，Quanthus 不得重派同一业务键。`UNKNOWN` 或 `CANCEL_REQUESTED` 必须先完成平台查单和对账，不能直接重提交。Prefect 的 `retries` 只允许覆盖 retry matrix 指定的瞬态基础设施错误，业务失败、PIT/cutoff、取消、确定性校验错误和清理未确认均设为零平台重试，由 Quanthus 台账按业务合同收口。hard cutoff 一到，平台重试和业务补跑都必须停止正式产出派发。

## 状态与代际

平台状态和业务状态分开保存。Prefect 的 `Scheduled/Pending/Running/Completed/Failed/Crashed` 与 Platform Kernel 的 `queued/running/succeeded/failed/canceled` 都是执行状态。业务产出义务只能取 `COMPLETE_ON_TIME`、`COMPLETE_LATE`、`RETRY_WAIT`、`BLOCKED` 或经批准的 `WAIVED`。一次执行的 `CANCELLED` 不关闭产出义务。

以下字段保持正交：`readiness_status`、`delivery_status`、`cutoff_eligibility`、业务原因码、平台运行引用和业务回执引用。`BLOCKED_INPUT`、`BLOCKED_PIT`、`PROCESS_CLEANUP_UNCONFIRMED` 等原因必须保留，不能压缩为无原因的 `BLOCKED`。

代际拆成两组：

- `business_admission_epoch`：业务准入、回退和补跑代际，由 Quanthus 台账绑定。
- `platform_attempt_generation`：Worker claim、heartbeat、失联恢复和 stale lease fence，由 Prefect 或 Platform Kernel 运行面绑定。

旧代码里的 `lease_epoch` 当前属于 Worker claim generation。迁移前不得把它静默改成业务字段。

旧 scheduler core 的通用 queue、Worker lease、heartbeat 和 resource chooser 在 Prefect 替代能力通过前冻结新需求，不删除现有代码。退场门必须量化记录队列延迟、Worker 失联探测与恢复时长、资源类隔离达标率和隐式旧入口扫描结果。

## 资源和排程

全局运行视图先于任何迁移或计划调整交付。它通过只读投影展示 `task_registry`、`obligation_ledger`、`execution_attempt`、`resource_window_calendar` 和 `host_resource_snapshot`，把 timer/cron、systemd、手工 lease、Platform Kernel 和已登记 Prefect task kind 放进同一时间轴。视图停机不影响各执行权威，平台状态与业务状态分列，`SUCCEEDED` 但缺少业务 receipt 必须标记为 `RECEIPT_MISSING`。

五类投影通过 `task_id → obligation_id → attempt_id` 串联，再分别挂接 `platform_run_ref`、`dispatch_intent_id`、`receipt_id`、`resource_snapshot_id`、`lock_id` 和 `alert_id`。联接必须核对输入 manifest、代码/配置 revision、输出身份和幂等键，不能按名称或时间猜测归属。视图默认一项业务义务一行，展开查看多次 attempt 及其平台、资源、锁和告警观察记录。原权威不可读时显示 `UNVERIFIED` 和最后观察时钟，断链显示 `RECEIPT_MISSING` 或 `RECONCILIATION_REQUIRED`，不把旧快照提升为当前事实。

M0.1 还需冻结字段级权威源和身份形态。A 类触发态来自 timer/cron、完成态来自业务 receipt，C 类运行态来自 systemd/cgroup，D 类来自 Owner 的 go-clock/lease，E 类只登记 Base Owner 的窗口和阶段回执，ADR 0012 来自 PostgreSQL Job/Run。A/B 使用 business obligation，C 使用 service continuity，D/E 使用 window 或 attempt identity。回执观察使用独立的 `receipt_status=PENDING/PRESENT/MISSING/INVALID`，不改变业务 completion 状态。

投影的 freshness 记录 `source_observed_at`、`ingested_at`、`freshness_lag_sec` 和 `collector_status`。候选默认水位为 60 秒内 FRESH，超过 60 秒 STALE，超过 180 秒或采集失败 UNVERIFIED。资源冲突拆成计划窗口重叠、实际主机/cgroup 水位越阈值、显式锁争用三类，分别展示原因和 Owner。采集账号、节点读取账号和 Prefect 查询凭据均需在权限层只读，页面后端没有触发或写台账接口。

固定 `node × resource_class` 到一个 Prefect Work Pool。Prefect 负责逻辑槽位和并发，适配器负责版本化业务 admission/preflight，检查生产基线、磁盘 floor、保护窗、Owner 窗口和静态 resource class。systemd/cgroup 负责硬 MemoryMax、CPUQuota、KillMode 和进程组。适配器不得再动态挑节点，B 类路径也不得调用旧 scheduler core 的 resource chooser。

Resource Calendar 只登记 A/C/D/E 的静态窗口、资源预算和实时水位，不维护任务队列，不发触发器，不抢占 A/C。它为 B 类准入提供只读输入。实时水位至少包含 A 类关键作业的完成回执/在途锁，以及 D/E 手工任务的占用 lease。B 类只能单向退让，不能反向调度这些任务。业务准入和 Worker 启动都要读同一份日历快照。

`node × resource_class` 必须对应可核验的物理节点、cgroup 或配额边界。A 类硬截止任务与 B 类 Prefect Worker 不共享无保护槽位；现有 scheduler core、Platform Kernel 和 Prefect 不得分别向同一资源池选路。无法证明唯一配额仲裁时，B 类保持现有入口。

每次运行回执记录同一份 resource contract、快照时间、实际 cgroup、峰值、锁和释放结果。CN02 的 17:30–22:30、05:30–09:30 保护窗沿既有业务合同执行。当前不新增服务、不改 timer/cron/CURRENT、不开放外部端口。保护窗前的缓冲期要停止新的 B 类派发，对允许中断的在途 B 任务发 `CANCEL_REQUESTED` 并完成对账。

## 迁移硬门

1. M0 清单按 task kind 写出唯一 queue、Worker、trigger source、Owner 和未知项处理，且补齐 Platform Kernel replay/event 边界。
2. M1 隔离部署使用固定 Prefect、PostgreSQL、adapter 和配置 SHA，PostgreSQL 非 SQLite，控制面和 Worker 在独立 cgroup、回环端口，具备数据库备份/恢复回执。
3. M2 只选一个 B 类真实任务，完成四个 submit crash window、Submitting/Running 强杀、stale generation、重复触发、manifest conflict、业务锁、不可变输出、回执绑定、迟到结果和 cleanup failure 验收。
4. M3 采用单一路径真实执行加只读 observer。observer 不创建 flow run、不写产品。五个合资格窗口覆盖失败、迟到、取消、BLOCKED_INPUT 和回退，并量化旧 core 的退场指标。
5. M4 切换前冻结业务 admission，撤销旧 schedule/automation，取消或 tombstone Prefect Scheduled/Pending/retry runs，停止 Worker poll，核对 UNKNOWN submissions、子进程、cgroup、端口、业务锁和回执归零，再启用新 trigger。A 类另需完成 Prefect 控制面故障的熔断、硬截止告警和应急切回演练。回滚执行反向清账。

M0–M4 另设不可跳过的零路径侵入门：A/C/D/E 与 ADR 0012 的 trigger、queue、Worker、CURRENT/PIT 和正式发布路径必须保持零变更，且 B 类切换或回滚前所有 in-flight `dispatch_intent` 必须进入可查询的终态或 `RECONCILED`。任一项无法逐项核对，里程碑保持未通过。

通过这些硬门前，Prefect 只是候选平台，Quanthus 自研核心不删、不改成第二个事实源，生产触发权不变。

# Quanthus 调度迁移计划（2026-12-03 候选修订）

## 结论

当前不做“全项目一次性迁入 Prefect”。生产触发权和现有运行面先保持不变，计划先用 B 类恢复任务验证 Prefect 作为调度控制面基础平台的可行性，再按任务类型逐项扩展。

- `systemd/cron + 业务回执 + Quanthus 业务台账` 是当前运行基线。
- Prefect 3.9.5 的正式定位是面向已登记 task kind 的受限批处理执行编排面，负责准入放行后的排队、逻辑并发、Worker 派发、白名单基础设施重试和运行态观测。B 类恢复任务是第一批接入范围。它尚未取得全项目生产触发权，也不是全项目唯一运行时。
- ADR 0012 的 Platform Kernel PostgreSQL Job/Run 继续独立拥有已登记 replay/event Job。它们不能被本计划隐式迁入 Prefect。
- 现有 Quanthus scheduler core 的通用 queue、Worker lease、heartbeat 和 resource chooser 暂停扩展但保留运行代码。替代能力逐项验收前，不删除、不改名、不宣称已由 Prefect 接管。
- P10 late_backfill 的当前 scope failure、Docker 孤儿和一次 lease 内 retrigger 属于业务运行事故证据，不构成 Prefect 接入证据。

本文件是候选计划，不构成部署、生产切换、定时器修改或第二张 lease 的授权。

## 目标和停止条件

目标是先把需要排队、观察和平台重试的 B 类恢复任务接到 Prefect 这一候选控制面，再按同一权威分域为其他合资格任务建立迁移批次，同时保留 Quanthus 的业务事实。Quanthus 必须继续掌握输入闭包、PIT/cutoff、业务幂等、原子发布、补全台账、迟到结果和业务回执。

第一交付顺序调整为先建立只读 Global Operations View，再讨论任何执行迁移。用户必须先能看到待跑、在跑、失败、频繁失败、重跑/补数、资源占用、并行重叠和资源冲突。该视图复用各执行权威的只读接口，不拥有队列、触发器、重试或计划修改权。

出现以下任一情况，停止 Prefect 路线并回到现有本地运行面：

- 无法证明一个 task kind 只有一个 trigger source、queue、Worker 和业务回执 Owner。
- 台账提交与平台 run 创建之间出现无法对账的 `UNKNOWN`。
- Worker 强杀、控制面重启或清理失败后出现双写、孤儿或缺少业务回执。
- 保护窗、磁盘、MemoryMax 或硬 cutoff 受影响。
- 五个合资格窗口的维护成本超过个人项目上限，或业务 Owner 无法持续提供固定输入闭包。

当前交付判断固定为“设计覆盖，实施未闭合”：页面规格、五类只读投影、稳定 ID 关联、权威分域和后续 B 类控制接缝已经写入候选方案。采集器、持久投影、只读页面、CN02/OCI-US 现场接线、Platform Kernel 实例映射和 M0.1 验收尚未完成。任何一项未完成时，不能把文档状态写成全局调度控制台已上线。

## 任务分类和权威分域

| 类别 | 任务 | 当前触发/运行面 | 候选处理 | 迁移结论 |
| --- | --- | --- | --- | --- |
| A 硬截止生产 | P10 日采集/复采、P12 日更、#759 seal | 原生 systemd/cron 与业务入口 | 只读登记预期产出、正式回执和缺口 | 不迁触发权 |
| B 恢复/补全 | P10 recovery、late_backfill、#759 recovery overlay | 每个 run sheet 固定为 systemd/cron 或 manual_owner | 先核查是否已有 Platform Kernel 合同。没有既有权威且通过 M2 后，单个 task kind 才可选择 Prefect | 首批候选，逐项定 authority |
| C 常驻/滚动 | forward-news、#759 rolling、P12 watcher、P6 replay、cleanup | 本地 service、cron 或容器运行面 | systemd 保活，周期产出单独登记预期槽位 | 不迁生命周期 |
| D 钻测/验收 | B4、P12 smoke、10-14 survey | Owner 手工单次发射、独立 scope | 只做 drill/test，独立 root、go-clock 和资源 contract | 永不进入 Prefect 生产队列 |
| E Base 2.6 | F4、release-set、ODS archive、audit/seal | OCI-US Base Owner 批准后的本地阶段运行面 | 外层只读登记阶段回执、容量和 HOLD | 不迁启动权 |
| F 研究/预计算 | #541、因子探索 | 输入闭包和用途门通过后再定 | 低优先级资源池候选，#541 输入缺失期间保持 BLOCKED_INPUT | 后续评估 |
| G 节点辅助 | 维护、探针、同步 | 节点运维体系 | 只登记观察结果 | 排除 |

每项登记必须有 `execution_authority`、`queue_authority`、`worker_authority`、`trigger_source`、`business_receipt_owner`、`output_identity` 和 `resource_class`。同一业务键在其他 authority 存在待跑、在途或有效重试时，适配器拒绝提交。

A 类是暂缓迁移项，只有通过硬截止抖动、控制面故障降级和应急切回验收后，才逐个评估接入 Prefect。C 类常驻、D 类纯手工钻测、E 类 Base 2.6 控制面和 ADR 0012 核心 replay/event 是终态非 Prefect 豁免。ADR 0012 外围批任务另行登记，不从核心 Job/Run 继承迁移结论。

## 先补三份合同

### 1. authority-scope

把 CN02、OCI-US、Platform Kernel、Prefect、systemd/cron、手工 D 类和外部 automation 逐项列出。未知项单列 Owner、读口、解除条件和截止时间。现有 inventory 是草案，OCI-US 直接 SSH 未核实项不能写成已完成基线。

### 2. dispatch_intent 提交和对账

在创建平台 run 前，原子写入 durable outbox。记录 `intent_id`、`submission_key`、确定性的 `idempotency_key`、`trigger_id`、`cause_run_id`、`retrigger_event_id`、`business_admission_epoch`、输入 manifest、代码/配置 revision、PIT/cutoff、output identity、资源 contract 和有限的 `dispatch_ttl`。Outbox 只负责投递意图、幂等和对账，不负责积压排序、优先级、并发限流、资源背压或延迟调度轮；这些能力只由已登记 task kind 的 Prefect Work Pool/Queue 承担。超过 `dispatch_ttl` 仍未对账的 intent 关闭并回到业务层重新评估。

状态为 `READY → SUBMITTING → SUBMITTED/UNKNOWN → RECONCILED`，取消使用 `CANCEL_REQUESTED`。控制端在请求前、平台接受后响应前、run id 回写前和 Worker claim 前被杀时，恢复动作先按确定性的 `idempotency_key` 查询原平台，再决定补偿。未完成对账前禁止向另一 authority 重派。确认不存在已接受 run 后才能重新提交，不能以超时直接判定未创建。

Prefect deployment schedule、Automation 和绕过适配层的 UI 手动重跑默认关闭。Worker 启动前必须核验 `dispatch_intent`、`business_admission_epoch`、输入闭包、PIT/cutoff 和 `output_identity`。`UNKNOWN`、`CANCEL_REQUESTED` 只能走只读查单和对账，不能自动重派，直至平台 run 已终态或确认未创建成功并落盘 `RECONCILED`。

Worker 启动和原子发布均采用 fail-closed 栅栏。缺少 `dispatch_intent_id`、业务代际不是当前活动代际、输入闭包或输出身份不匹配时，拒绝启动或拒绝发布，并固定原因码。`UNKNOWN` 的自动对账超时和人工接管路径写入 task kind 合同。投递前通过准入后，Worker 启动的第一步还要复核 `admission_ttl`、保护窗、PIT/hard cutoff、实时磁盘 floor 和占用锁。排队期间条件失效时以 `RETRY_WAIT` 或 `BLOCKED` 收口，不产生业务副作用。正式结果和 recovery overlay 的原子发布都要用 `(business_admission_epoch, platform_attempt_generation)` 做单调 CAS。

### 3. retry matrix 和状态映射

按 task kind 写清入口重试、业务内部重试、平台重试各自的 failure class、最大次数、墙钟预算、PIT/cutoff 和副作用。入口已有 408/429/5xx/timeout bounded retry 的任务，Prefect 不再包相同重试。Prefect 只允许无业务副作用、未超过 `admission_ttl` 的瞬态基础设施错误重试。400/404、schema、身份、PIT、策略、保护窗、磁盘 floor、cleanup failure 和配置错误不自动重试。清理未确认时进入 `BLOCKED`。hard cutoff 后只生成迟到 overlay，不把 cutoff 向后滚动。

同一 Prefect run 未终态前，Quanthus 禁止重派同一业务键。`UNKNOWN` 或 `CANCEL_REQUESTED` 必须先查单和对账，不能直接重新提交。Prefect 平台重试仅覆盖矩阵明列的瞬态基础设施错误，业务、PIT/cutoff、取消、确定性校验和清理未确认均为 `retries=0`，由业务台账收口；hard cutoff 后不允许平台重试把正式派发窗口向后滚动。

平台执行状态、业务 completion、`readiness_status`、`delivery_status`、`cutoff_eligibility` 和原因码分开保存。业务产出义务只能落到 `COMPLETE_ON_TIME`、`COMPLETE_LATE`、`RETRY_WAIT`、`BLOCKED` 或批准的 `WAIVED`。一次执行的 `CANCELLED` 不关闭产出义务。

业务 `business_admission_epoch` 与平台 `platform_attempt_generation` 分开。现有 core 的 `lease_epoch` 是 Worker claim generation，不能被文档迁移成业务准入字段。

## 里程碑和硬门

### M0：现场清单和唯一权威

交付 CN02、OCI-US 的 timer、cron、OnFailure、手工入口、Prefect deployment、Platform Kernel queue/Worker、容器入口、Owner、资源、停止条件和预期产出槽位。

硬门：每个 task kind 都能查到唯一 queue、Worker、trigger source 和业务回执 Owner。未知项有具名处置。B 类的 Outbox 不得被当作第二队列，旧 scheduler core 的 resource chooser 不得参与 B 类选路。生产 timer、cron、CURRENT、外部端口和 Base `BUILD.lock` 不变。

当前状态：清单文件已形成候选稿，但 Platform Kernel 任务映射、部分容器生命周期和 OCI-US 现场仍需补证，因此 M0 尚未关闭。

### M0.1：全局运行可见性

交付只读 `task_registry`、`obligation_ledger`、`execution_attempt`、`resource_window_calendar` 和 `host_resource_snapshot` 的投影，以及“现在与今天”“时间轴与并行”“失败与频繁失败”“重跑与补数”“资源与冲突”五个固定视图。展示必须分列平台状态和业务状态，平台成功但无业务回执标记 `RECEIPT_MISSING`。

五类投影必须用稳定身份串联：`task_id → obligation_id → attempt_id`，再关联 `platform_run_ref`、`dispatch_intent_id`、`receipt_id`、`resource_snapshot_id`、`lock_id` 和 `alert_id`。每次关联同时核对输入 manifest、代码/配置 revision、output identity 和 idempotency key。视图按 obligation 一行、按 attempt 展开，支持从“任务待跑/在跑/失败/补数”下钻到原始运行、业务回执、资源和告警证据。缺 receipt、摘要或来源不可读时分别显示 `RECEIPT_MISSING`、`RECONCILIATION_REQUIRED` 或 `UNVERIFIED`，不以平台成功或时间相近代替业务完成。

M0.1 必须另外交付字段级权威源映射、`identity_shape` 和回执观察规则。A/B 使用 business obligation，C 使用 service continuity，D/E 使用 window 或 attempt identity。回执在原子落盘宽限期内保持 `receipt_status=PENDING`，之后才判定 `MISSING`。每个采集源记录 observed/ingested 时钟和 freshness，候选默认 60 秒为 FRESH、180 秒后或采集失败为 UNVERIFIED。资源冲突分别计算计划窗口、实际水位和显式锁三层。数据库、节点和 Prefect 采集凭据采用只读权限，页面后端没有触发、改计划或写 `dispatch_intent` 的接口。

硬门：只读账号无法创建 run、写 `dispatch_intent`、修改 timer/cron 或调整并发；关闭视图 24 小时不影响任何执行权威；计划和业务状态与原生入口/业务台账逐项对账；窗口、资源红线、互斥组和预算超卖注入均能在一个刷新周期内显示；采集开销低于登记红线。

M0.1 完成还要求：

- A、B、C、D、E 和 ADR 0012 各抽一个样本，字段与其权威源逐项一致。
- 注入平台退出码为 0 但回执延迟、来源不可读、输入/输出 SHA 不一致三种情形，分别得到 `PENDING`、`UNVERIFIED` 和 `RECONCILIATION_REQUIRED`。
- 正常运行的投影端到端延迟 P95 不超过 60 秒，采集器停止后一个周期内出现 `STALE`，超过硬阈值进入 `UNVERIFIED`。
- 分别验证计划窗口重叠、主机水位越阈值、显式锁争用，低负载时间重叠不误报为资源冲突。
- 连续运行一个完整业务日切周期，采集账号、节点账号和页面后端均无法写入业务表、`dispatch_intent`、CURRENT 或 timer/cron。

### M0.5：合同和回退演练

交付 authority-scope、dispatch_intent、retry matrix、状态转换矩阵、告警幂等键、依赖 manifest 快照、跨日累计预算和锁代际。用替身注入四个 submit crash window、重复 trigger、manifest conflict、PIT 越界和 cleanup failure。

硬门：所有 `UNKNOWN` 可在原平台查询收敛，不能出现第二个活动 trigger source。必须通过请求前/平台接受后响应前/run id 回写前/Worker claim 前四个崩溃边界、确定性 `idempotency_key` 先查后建、`dispatch_ttl` 到期、排队跨窗二次准入、平台/业务重试正交、双代际 CAS 和 cleanup failure 注入。

硬门另包括 Prefect schedule、Automation 和绕过适配层的 UI 重跑均已关闭，B 类 Worker 入口缺少有效 `dispatch_intent_id` 时 fail-closed，且 A/C/D/E 和 ADR 0012 路径零侵入。

### M1：隔离控制面

只在 CN02 隔离根部署固定版本的 Prefect、PostgreSQL 和 adapter。使用 `User=agentdock`、明确 `WorkingDirectory`、`PREFECT_HOME/PREFECT_API_URL`、独立 cgroup、回环端口和固定镜像/配置 SHA。PostgreSQL 必须有 backup/restore receipt，不能使用 SQLite。

硬门：不接生产 timer、cron 或 Platform Kernel Job。控制面重启后状态可读，Worker 强杀后业务锁、回执和产物状态可对账。

### M2：一个 B 类真实任务

从固定输入闭包、独立 root、明确业务窗口和一次性 lease 的 B 类任务中选择一个。当前 P10 late_backfill 事故只作为失败和清理验收样本，不把它的 retrigger 当作 Prefect 证据，也不签第二张 lease。

硬门至少覆盖：

- submission 前后四个崩溃边界和 `UNKNOWN` 对账。
- Submitting/Running 强杀、stale generation 和孤儿清理。
- 重复 trigger、单写锁、不可变 output、manifest conflict。
- 失败注入、告警送达、迟到结果、BLOCKED_INPUT 和 cleanup failure。
- Prefect 终态与业务 receipt、产物 SHA、锁和资源回落逐项一致。
- 同一 run 未终态期间无 Quanthus 重派，业务/PIT/cutoff/取消错误没有 Prefect 平台重试。
- 任务启动和原子发布均拒绝缺失或过期的 `dispatch_intent_id`、`business_admission_epoch`、输入闭包和输出身份；故障注入必须证明 `SUBMITTING → UNKNOWN → RECONCILED` 不重复执行。

### M3：五个合资格窗口的单路径观察

每个窗口只允许一个真实执行路径。若由 Prefect 执行，旧入口只读观察并禁止发射。observer 不创建 flow run、不写产品、不拥有重试权。记录固定样本分母、run/attempt/receipt/resource/alert 全链。

硬门：无双派发、无静默缺口、无过期 PIT、无回执缺失，覆盖失败、迟到、取消、BLOCKED_INPUT 和回退，维护成本在个人项目上限内。旧 scheduler core 的队列延迟、Worker 失联恢复、资源类隔离和隐式旧入口扫描达到预先登记的退场指标。

### M4：单一 B 类触发源切换

切换前写 `cutover_epoch`，冻结业务 admission，停用旧 trigger source，撤销 Prefect schedule/API automation，取消或 tombstone Scheduled/Pending/retry runs，停止 Worker poll，核对 UNKNOWN submissions、子进程、cgroup、端口、业务锁和回执归零，再启用新入口。A、C、D、E 和 Platform Kernel 的触发权保持原状。

A 类硬截止任务在单独迁移前，还要完成 Prefect Server/元数据库故障的熔断检测、硬截止告警、应急旁路切回和单权威复核。未完成时 A 类继续使用原生入口。

### M5：后续批次

只有 M4 对一个 B 类 task kind 通过后，才分别评估 #759 recovery overlay 和 F 类研究。真实 ETL、Base 2.6 阶段和 A 类生产触发另立合同，不从 B 类证据外推。

## 资源日历和时序

- Prefect Work Pool 固定 `node × resource_class`，不做动态节点选择。
- 每个 `node × resource_class` 必须有可核验的物理节点、cgroup 或配额边界。B 类 Worker 不与 A 类硬截止任务共享无保护槽位；无法证明唯一配额仲裁时，B 类留在现有入口。
- 适配器只做业务 admission/preflight，检查生产基线、MemoryMax、CPU、磁盘 floor、保护窗和 Owner 窗口，不调用旧 scheduler core 的 resource chooser。
- Resource Calendar 只登记 A/C/D/E 的静态窗口、资源预算和实时水位，不维护任务队列、不发触发器、不抢占 A/C。它只作为 B 类准入和 Worker-start 的只读输入。
- 实时水位至少包含 A 类关键作业的完成回执/在途锁，以及 D/E 手工任务启动前登记的占用 lease。B 类命中保护窗、磁盘 floor 或资源红线时单向退让。
- systemd/cgroup 负责实际进程组和硬上限。
- CN02 17:30–22:30、05:30–09:30 保护窗沿现有业务合同执行。
- 保护窗前的缓冲期停止新的 B 类派发，对允许中断的在途 B 任务发 `CANCEL_REQUESTED` 并完成对账。
- OCI-US 单重写入批次、16 GiB free-floor、`BUILD.lock` 和 Base Owner 批准不由外层改写。

旧 scheduler core 的通用 queue、Worker lease、heartbeat 和 resource chooser 在替代能力通过前冻结新需求。退场要求具备量化的队列延迟、失联恢复时长、资源隔离达标率和隐式旧入口扫描结果。

## 回滚顺序

1. 冻结新业务 admission，暂停 Prefect deployment/work pool 新派发和平台重试。
2. 撤销 schedule，tombstone Scheduled/Pending/retry runs，停止 Worker poll。
3. 等待在途 Worker/任务退出，核对子进程、cgroup、端口和业务锁归零。
4. 对账 `UNKNOWN` submissions、业务回执、产物 SHA、CURRENT 和 PIT，未闭环单元写 `RETRY_WAIT` 或 `BLOCKED`。
5. 仅恢复已清账的原生 systemd/cron 入口，确认节点只有一个活动 trigger source。

以下任一情况触发强制回滚：绕过适配层的 Run 被执行，重复发布或 CAS 冲突穿透，`UNKNOWN` 超时未清账，B 类侵入 A 类保护窗或触发磁盘 floor/OOM，或实际重试次数突破矩阵封顶。回滚必须先冻结适配层新派发，再暂停并排空 Prefect，完成所有 `UNKNOWN/CANCEL_REQUESTED` 对账归零，最后恢复旧入口。

## 时间预算

| 阶段 | 预计时间 | 约束 |
| --- | --- | --- |
| M0/M0.5 | 1–2 个工作日 | 取决于 CN02/OCI-US 现场补证和 Platform Kernel 映射 |
| M1 | 2–3 个工作日 | 只做隔离部署、数据库恢复和接缝验收 |
| M2 | 2–4 个可用窗口 | 只跑一个 B 类任务，受业务窗口和输入闭包限制 |
| M3 | 5 个合资格窗口 | 不与旧入口双跑 |
| M4 | 1 个批准窗口 | 只切一个 B 类 task kind |
| M5 | 按任务另排 | 不把 B 类结论外推到 A/E/F |

以上是排程预算，不是完成承诺。实际执行以现场资源、业务窗口和正式 lease 为准。

## 临时调度指挥

- 调度 Owner 负责统一任务清单、authority、资源总账、lease、go-clock、dispatch_intent 和四栏督办。
- 业务 Owner 提供输入闭包、业务窗口、版本和验收门，并确认业务回执。
- 业务线回传事实，不能替代调度 Owner 签发 lease。没有有效业务准入和 lease 的 run、准备件或手工命令不算已派发。
- 生产 timer、cron、CURRENT、外部端口、正式发布和 Docker 生产配置沿现有批准边界处理。

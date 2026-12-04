# Quanthus 调度任务管理候选清单（2026-12-03）

状态为候选基线，未授权执行、部署或切换。本文把三份调度候选稿收敛成一个人可以维护的任务行、资源日历、临时任务和两小时督办格式。

## 适用边界

- A 类 P10/P12/#759 硬截止继续使用原生 timer/cron。
- C 类常驻任务继续使用 systemd/cgroup。
- D 类 B4、Smoke、Survey 继续由 Owner 手工发射，使用独立 root 和 go-clock。
- E 类 Base 2.6 低频阶段只登记全局资源和时间，不进入自动执行队列。
- ADR 0012 的 replay/event 继续由 PostgreSQL Job/Run 和 Worker 持有运行事实。
- Prefect 3.9.5 只作为明确登记的 B 类 recovery/late_backfill 执行编排候选面。它尚未取得生产触发权。
- Quanthus 适配层继续拥有业务准入、PIT/cutoff、业务幂等、补全台账、迟到 overlay、业务回执和 durable `dispatch_intent` 对账。
- 通用 scheduler core 的 queue、lease、heartbeat 和 resource chooser 暂停扩展。本文的字段是登记和验收合同，不构成新增平台实现。

三问自检已经收敛到一行任务和一张资源日历。旧入口能解决的工作继续由旧入口负责。无 Owner 的临时入口先登记为缺口。新增字段的代价是少量台账维护，退出条件是一个 task kind 只有一个活动 trigger、queue、Worker 和业务回执 Owner，且五个合资格窗口可以逐项对账。

## 全局运行视图：先可见，再调整

全局运行视图是 M0 的第一交付。它把各执行权威的只读事实投影到一个页面或周期报表，先回答“现在有什么、谁在跑、谁失败、谁在补、资源是否冲突”，不提供启动、重跑、暂停、改计划或调并发操作。

视图只复用现有 timer/cron、systemd/cgroup、业务 receipt、Prefect（若已登记）、Platform Kernel 和手工 lease 的只读接口。最小投影由五类记录组成：

- `task_registry`：任务静态目录，记录稳定的 `task_id`、`task_kind`、类别、Owner、入口、执行权威、资源类、预期窗口和冲突组。
- `obligation_ledger`：业务履约目录，一行对应一个交易日、周期或分区，记录业务状态、是否补数、最近回执和下一门。
- `execution_attempt`：真实运行目录，一行对应一次进程、容器、Prefect run、Platform Kernel run 或手工 lease，记录平台状态、开始/结束钟、宿主、cgroup、失败类别和代际。
- `resource_window_calendar`：静态保护窗、常驻基线和已批准的 D/E lease。
- `host_resource_snapshot`：短 TTL 的内存、CPU、磁盘、IO、活动 attempt 和冲突快照。

页面固定五块，避免把信息继续分散到各线回报：

1. **现在与今天**：待跑、在跑、未闭环失败/阻断、补数积压和当前冲突。
2. **时间轴与并行图**：timer/cron 计划、保护窗、实际运行区间和 D/E lease 的重叠。
3. **失败与频繁失败**：当前未闭环失败和近 7 天/10 次义务的失败率、连续失败、重试后成功率。
4. **重跑与补数**：`RETRY_WAIT`、`COMPLETE_LATE`、`is_rerun`、`is_backfill`、业务代际和下一门。
5. **资源与冲突**：常驻基线、增量占用、持锁者和窗口冲突、资源红线、互斥组冲突、预算超卖。

平台状态和业务状态必须分列。平台 `SUCCEEDED` 但没有合法业务回执时标为 `RECEIPT_MISSING`。正常保护窗退让不计入失败率。运行冲突只按可计算事实标记：窗口/在途锁重叠、内存/CPU/IO/磁盘红线、同互斥组或目录锁重叠、宿主资源预算超卖。

自动采集运行态、回执、资源水位、锁和冲突标记。Owner 确认任务归属、业务 cutoff、冲突组、资源基线、D/E 预期窗口、豁免和正式发布资格。视图停机不影响任何任务，采集器和页面使用只读权限，刷新周期目标为 60 秒以内。

这是只读投影，不增加第二队列或调度器。新增代价是采集脚本和少量快照存储，退出条件是关闭视图 24 小时不影响业务、计划与业务状态逐项对账、故障注入能标出 `RECEIPT_MISSING` 和四类资源冲突，采集开销低于登记红线。

## 视图与底层事实的关联合同

视图可以和底层任务数据、运行元数据、业务回执和资源记录串起来。连接靠稳定身份和明确来源，不靠任务名称、最近时间或日志文本猜测。五类投影仍是只读关联视图，不新增一套执行数据库。`business_receipt`、`resource_observation`、`lock_observation` 和 `alert_receipt` 是原有回执或观察记录的引用/展开，不是新的调度权威。

```text
task_registry.task_id
        │
        ├── obligation_ledger.obligation_id
        │        │
        │        └── execution_attempt.attempt_id
        │                 │
        │                 ├── platform_run_ref / dispatch_intent_id
        │                 ├── business_receipt.receipt_id
        │                 ├── resource_observation.resource_snapshot_id
        │                 ├── lock_observation.lock_id
        │                 └── alert_receipt.alert_id
        │
        └── resource_window_calendar.resource_contract_id
```

关联字段和事实来源固定如下：

| 关联对象 | 关键身份 | 事实来源 | 视图展示 |
| --- | --- | --- | --- |
| 任务定义 | `task_id`、`task_kind`、登记版本 | Owner 确认的任务清单 | 任务是什么、归谁、由谁触发 |
| 业务义务 | `obligation_id`、`output_identity`、`business_date`/`result_date` | 业务合同、预期产出登记、业务台账 | 这次应该产出什么、截止何时、是否补数 |
| 执行尝试 | `attempt_id`、`platform_run_ref`、`dispatch_intent_id` | systemd/cron、Prefect（仅已登记 B）、Platform Kernel、D 类 lease 回执 | 实际何时跑、在哪个节点、平台状态是什么 |
| 业务结果 | `receipt_id`、`input_manifest_sha256`、`output_sha256` | 业务 receipt、manifest、SEALED/PUBLICATION 或 recovery overlay | 业务是否完成、准点/迟到、结果和输入是否对应 |
| 资源与锁 | `resource_snapshot_id`、`resource_contract_id`、`lock_id`、`cgroup_path` | systemd/cgroup、节点只读探针、锁回执 | 资源用了多少、与谁重叠、是否清场 |
| 告警 | `alert_id`、`rule_id`、`attempt_id`/`obligation_id` | webhook、邮件或告警 receipt | 谁在何时收到什么告警 |

一条业务义务可以有多次执行尝试，但只能有一个当前业务结论。补跑沿用同一个 `obligation_id`，使用新的 `attempt_id` 和经批准的 `business_admission_epoch`。同一次尝试的 Worker claim、heartbeat 和 stale-writer fence 使用独立的 `platform_attempt_generation`。`lease_epoch` 保持运行面原义，不在视图里与业务代际混用。

视图的联接顺序是 `task_id → obligation_id → attempt_id → receipt/resource/alert`。每一级都要同时核对 `input_manifest_sha256`、`code_revision`、`config_revision`、`output_identity` 和 `idempotency_key`。只有显式身份、路径回执和摘要都匹配时才算已关联。缺少任一环节时保留原始记录，显示 `UNLINKED`、`RECEIPT_MISSING` 或 `RECONCILIATION_REQUIRED`，并指向责任 Owner，不把时间相近的另一条运行拼进来。

页面默认按业务义务显示一行，展开后查看该义务的全部 attempts。这样同一个任务不会因为重试、容器、Worker 和多条告警被重复计数。平台成功只更新 `platform_status`，业务 receipt 才更新 `business_outcome`；没有合法 receipt 的运行显示 `RECEIPT_MISSING`。资源快照和告警是该 attempt 的观察记录，不能反向改写业务结论。

每条投影还带 `source_ref`、`source_revision`、`observed_at`、`source_updated_at`、`freshness` 和 `collection_status`。采集器无法读到原权威时显示 `UNVERIFIED` 和最后一次观察时间，保留缺口 Owner，不用旧值冒充当前状态。视图只读查询这些字段，关闭或刷新失败不会影响原任务。

### 权威源、身份形态和回执观察

每个投影字段只指定一个事实源，其他来源只用于交叉核验：

| 任务域 | 触发/运行事实 | 业务完成事实 | 合法身份形态 |
| --- | --- | --- | --- |
| A 硬截止生产 | 原生 timer/cron 与 service | 业务 receipt、SEALED/PUBLICATION | `business_obligation`，按 `hash(task_id, business_date, schedule_slot, output_identity)` 生成稳定义务键 |
| B 恢复/补全 | 已登记的单次入口或 Prefect（接入后） | recovery receipt/overlay 和补全台账 | `business_obligation`，沿用原 `obligation_id`，每次补跑新增 `attempt_id` |
| C 常驻服务 | systemd/cgroup | 心跳、健康和服务回执 | `service_continuity`，按 service identity 和观察区间展示，不强行生成日切产出 |
| D 手工钻测 | Owner 发射记录、go-clock、lease | drill receipt | `window_only` 或 `attempt_only`，以 `lease_id`/`attempt_id` 为展示键 |
| E Base 2.6 | Base Owner START/END receipt、`BUILD.lock` | 阶段 receipt 和 Owner seal | `window_only` 或阶段义务，不能从外层观察推算执行成功 |
| ADR 0012 | PostgreSQL Job/Run、Replay/Event Worker | Platform Kernel 业务 receipt | 由其现有 Job/Run identity 决定，不转接 Prefect |

`identity_shape` 是投影字段，不新增执行状态。只有 `business_obligation` 必须有 `obligation_id`。`service_continuity`、`window_only` 和 `attempt_only` 允许业务义务为空，页面按 service、window 或 attempt 展示，避免把合法的常驻或钻测记录误报为缺少业务回执。

回执观察单独记录 `receipt_status`，取 `PENDING`、`PRESENT`、`MISSING`、`INVALID`。执行刚结束而业务回执仍在原子落盘宽限期内时显示 `PENDING`，宽限期后才转为 `MISSING`。它不改变 `business_outcome` 的五值合同，也不把 `PENDING` 当作完成。

每个来源还记录 `source_observed_at`、`ingested_at`、`freshness_lag_sec`、`collector_status` 和 `freshness_policy_id`。候选默认策略是延迟不超过 60 秒为 `FRESH`，超过 60 秒为 `STALE`，超过 180 秒或采集失败为 `UNVERIFIED`。不同业务线如需不同阈值，必须登记版本化策略和责任 Owner。页面顶栏显示最慢关键源的水位，所有时间存 UTC，同时保留业务日切时区。

资源冲突分成三个可独立判定的事实：

1. **计划窗口冲突**：`resource_window_calendar` 中保护窗或预算区间重叠。
2. **实际水位冲突**：`host_resource_snapshot` 中 CPU、内存、IO 或磁盘越过任务合同阈值。
3. **显式互斥冲突**：同一 `lock_id`、目录锁、`BUILD.lock` 或业务单写锁被占用。

低负载并行只产生时间重叠记录，不自动标成资源冲突。页面同时展示三类事实和责任 Owner。

只读护栏必须落在权限层：采集数据库账号只授 `READ ONLY` 并设置查询超时，节点账号只能读取 timer/cron、systemd/cgroup、回执和 CURRENT，Prefect 凭据只授查询权限。页面后端不暴露触发、改计划、写 `dispatch_intent` 或调整并发的接口。投影可复用现有 PostgreSQL 的独立只读 schema，不建立第二个执行平台。

### 具体例子：P10 2026-12-02 late_backfill

已记录的 R4 可以在一个详情页中展开成以下链路：

```text
task_id              = p10.late_backfill
obligation_id        = p10-late-backfill:2026-12-02
attempt_id           = p10-late-backfill-20261202-r4
platform_run_ref     = p10-late-backfill-20261202-r4.scope
idempotency_key      = p10-late-backfill-20261202-f43d4a41-4d78038f
input_manifest       = c01369e7...（固定输入闭包）
resource_contract    = MemoryMax=4G, CPUQuota=200%
business_receipt     = r4-final-receipt.json
business_outcome     = COMPLETE_LATE
cleanup               = scope inactive, container=0, chain.lock released
```

用户在“重跑与补数”视图看到的是一个 2026-12-02 义务和一次 R4 尝试。展开后可以同时看到原始 4,446 条 receipt、R4 补齐的 779 条、最终 manifest/receipt 摘要、资源峰值和清场证据。若只看到 Prefect `Completed` 或 systemd `exit 0`，但找不到 `r4-final-receipt.json` 和相同输入闭包，页面显示 `RECEIPT_MISSING`，不会把它算成完成。

## 一行任务模型

一行代表一个业务产出义务和它的唯一执行权威，不代表一个进程或一个容器。重复执行使用同一个 `obligation_id`，并通过新的 `platform_attempt_generation` 或经批准的业务 `business_admission_epoch` 留痕。

| 字段组 | 必填字段 | 维护规则 |
| --- | --- | --- |
| 身份 | `task_id`、`identity_shape`、`obligation_id`、`task_kind`、`output_identity`、`category`、`node` | `task_id` 是稳定的逻辑任务身份。`business_obligation` 使用 `obligation_id + output_identity` 标识一次业务产出，其他形态按 service/window/attempt 展示。A-G 分类固定在登记版本中 |
| 权威 | `execution_authority`、`queue_authority`、`worker_authority`、`trigger_source`、`business_receipt_owner` | 每个 task kind 只能有一个活动组合。ADR 0012 replay/event 不与 Prefect 共用组合 |
| 时间 | `knowledge_cutoff`、`hard_cutoff_at`、`completion_deadline_at`、`window_start`、`window_end`、`dispatch_ttl` | cutoff 和业务窗口由业务 Owner 确认。TTL 由 task kind 合同固定 |
| 输入和版本 | `input_manifest_sha256`、`code_revision`、`config_revision`、`policy_revision`、`dependency_ids` | 投递前和 Worker-start 二次核验。任何变化生成新登记版本 |
| 幂等和投递 | `idempotency_key`、`trigger_id`、`retrigger_event_id`、`cause_run_id`、`dispatch_intent_id` | 生成后必须先查已有 intent/run，再决定是否创建。`UNKNOWN` 只能查单和对账 |
| 资源 | `resource_class`、`memory_max`、`cpu_quota`、`disk_floor`、`calendar_snapshot_id`、`inflight_guard` | 日历只读提供快照和护栏。systemd/cgroup 或 Prefect Work Pool 才实际执行硬限制 |
| 状态 | `readiness_status`、`platform_status`、`receipt_status`、`delivery_status`、`cutoff_eligibility`、`business_outcome`、`reason_code` | 平台状态、回执观察和业务产出状态分开。`CANCELLED` 不关闭产出义务 |
| 租约和代际 | `lease_id`、`lease_epoch`、`platform_attempt_generation`、`business_admission_epoch`、`lease_expires_at` | 现有 core 的 `lease_epoch` 是 Worker claim generation。不得改作业务准入字段 |
| 回执和清场 | `run_id`、`platform_run_ref`、`start_receipt`、`heartbeat_observation`、`end_receipt`、`output_sha256`、`cleanup_receipt` | 回执必须能追到同一 intent、输入和输出。清场未确认进入 `BLOCKED` |
| 督办 | `priority`、`priority_basis`、`priority_expires_at`、`last_observed_at`、`next_gate`、`next_action`、`blocker`、`escalate_at`、`rollback_gate`、`evidence_ref` | 每两小时只更新事实、下一门、阻塞和清场，不新增隐含状态。用户或总策划明确指定的优先级必须写明依据和失效时间 |

业务产出状态只允许 `COMPLETE_ON_TIME`、`COMPLETE_LATE`、`RETRY_WAIT`、`BLOCKED` 或经批准的 `WAIVED`。一次运行的 `CANCELLED`、`FAILED`、`CRASHED` 仍要保留其产出义务。

## 页面、数据和控制集成的完成度

当前候选方案覆盖了端到端结构，交付状态分开记录：

| 层 | 候选方案 | 当前交付状态 | 还需完成 |
| --- | --- | --- | --- |
| 页面 | 五个只读视图、按 obligation 展开 attempt、失败/补数/资源冲突下钻 | 页面规格已形成 | 实现只读页面或报表、权限、刷新和空数据呈现 |
| 数据模型 | `task_registry`、`obligation_ledger`、`execution_attempt`、资源日历、宿主快照及稳定 ID 关联 | 字段和关联合同已形成 | 建立只读采集器、持久投影、来源版本和 freshness 记录 |
| 来源接线 | timer/cron、systemd/cgroup、业务 receipt、手工 lease、Prefect、Platform Kernel | 权威边界已列出 | CN02/OCI-US 现场逐项接线，补齐 Platform Kernel 实例和未知项 |
| 冲突计算 | 保护窗、在途锁、内存/CPU/磁盘、互斥组和预算超卖 | 计算规则已形成 | 用真实快照回放并校准阈值，验证一个刷新周期内可发现 |
| 控制集成 | A/C/D/E 保持原入口，B 类后续可选择 Prefect | 控制边界已形成，尚无写入权限 | M0.1 可见性通过后，再为单个 B task kind 做 M0.5/M1 接缝验收 |

因此，“从页面到数据再到控制”在设计上已经有完整骨架，当前可交付物仍是候选文档和清单。只读视图接线完成前不称为全局控制台，Prefect 部署和任何调度写操作也不属于当前完成项。

## CN02 与 OCI-US 任务清单

下表沿用候选 inventory 的现场快照。`快照` 表示来自文档记录的观察，`待核实` 表示本轮没有直接节点回执。角色名是唯一 Owner 的最小可维护表达，具体席位需要 Owner 回认后再替换。

| 节点 | 类别 | 任务 | 唯一 Owner | 入口 | 当前状态 | 占用资源 | 下一门 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| CN02 | A | P10 日采集 | P10 数据线 Owner | `cn02-p10-daily.timer` → `cn02-p10-container@daily.service` | timer active/waiting，最近 service failed（快照） | 容器 MemoryMax、CPU、磁盘待核实；纳入生产基线 | 影子登记与正式业务回执逐项对账 |
| CN02 | B | P10 recovery / late_backfill | P10 数据线 Owner | `cn02-p10-recovery.timer` 或本次 run sheet 指定入口 | timer active/waiting，最近 service failed（快照） | 需独立 lease、输入闭包和 B 类资源护栏 | `dispatch_intent`、确定性幂等键先查后建，Worker-start 二次准入 |
| CN02 | A | P10 delivery/backups | P10 数据线 Owner | `cn02-p10-delivery.timer` | 独立 delivery 入口，业务状态待回执 | 资源和容器生命周期待核实 | 取得 delivery receipt，并与数据成功分开登记 |
| CN02 | C | P10 forward news | P10 数据线 Owner | `quanthus-p10-forward-news-trial-c2f96fc2.service` | active loop（快照） | 常驻资源和 cgroup 待核实 | 只登记心跳、窗口包和异常，不接管触发 |
| CN02 | C | P10 cleanup | P10 数据线 Owner | `cn02-p10-cleanup.service`、`quanthus-data-cleanup-1` | service 已退出，容器仍运行（快照） | 容器、锁、临时根和磁盘回落待核实 | 确认停止条件、孤儿清理和释放回执 |
| CN02 | A | P12 日更 | P12 Owner | `quanthus-p12-daily.timer`，20:00/21:00/22:00/22:35/22:45/23:00 | timer active/waiting，service inactive/dead，历史有 `INPUT_BLOCKED` 空转（快照） | 重任务与轻量空转分开计量，MemoryMax/CPU 待核实 | 业务准入、cutoff 和正式回执登记 |
| CN02 | C | P12 isolated | P12 Owner | `quanthus-p12-isolated.service` | active running（快照） | 常驻 cgroup 资源待核实 | 心跳和停止条件登记 |
| CN02 | C | P12 acceptance | P12 Owner | `quanthus-p12-acceptance.service` | active running（快照） | 常驻 cgroup 资源待核实 | 心跳、回执和资源释放登记 |
| CN02 | C | P12 train runner | P12 Owner | `fp-train-runner.scope` | active，约 10 MB RSS，无待发射段（快照） | 约 10 MB RSS，其他配额待核实 | 按 C 类观察。若形成 D 类窗口，另建 drill 行，停止需事实确认 |
| CN02 | C | P12 pause watcher | P12 Owner | `fp-pause-watcher.scope` | active，约 12 MB RSS（快照） | 约 12 MB RSS，其他配额待核实 | 只登记心跳，不计入重任务预算 |
| CN02 | G | P6 replay 背景项 | P6 Owner | Docker scope `quanthus-p6-cn02-replay`、`cn02-p6-replay-1` | active，控制器关闭（快照） | Docker/cgroup 资源和业务状态待核实 | 保持既有 P6 边界，不误停、不转成 P12 或 Prefect 任务 |
| CN02 | A | P11 #759 rolling | P11 Owner | agentdock crontab，每 5 分钟 | cron 仍在，快照时未见 rolling 进程 | 进程和 cron 运行态待核实 | 保留 cron，按 A 类产出义务登记回执 |
| CN02 | A | P11 #759 seal | P11 Owner | agentdock crontab，每日 09:29 | 现行 seal 入口（快照） | 资源待核实 | 以 `SEALED/PUBLICATION` 业务回执作为完成门 |
| CN02 | F | #541 研究/预计算 | P11 研究 Owner | 输入闭包齐备后的 Owner 手工入口 | `BLOCKED_INPUT`，八件同版输入缺失（候选稿记录） | 不占用执行资源，直到输入门通过 | 补齐并固定输入 manifest，之后另行评估低优先级编排 |
| CN02 | G | AgentDock 维护循环 | 节点运维 Owner | agentdock crontab，每分钟 | active（快照） | 节点资源待核实 | 只登记观察，不进入 Quanthus 业务队列 |
| CN02 | G | xianyu scheduler | Xianyu 项目 Owner | Docker scope，端口 8091 | active，另一项目（快照） | 端口和 Docker 资源待核实 | 明确排除，不接管、不停用 |
| OCI-US | E | Base 2.6 F4 / release-set | Base 2.6 Owner | Owner 批准的手工 SSH/session 入口 | 无 Quanthus timer；候选稿记录有 `dwd-1d` 打包上传进程 | 单重写入、`BUILD.lock`、16 GiB free-floor 和实际水位待现场回执 | Base Owner START receipt、阶段资源登记和下一阶段批准 |
| OCI-US | G | Base 2.6 rclone | Base/节点基础服务 Owner | `rclone-base26.service` | active running（候选快照） | 服务配额和网络水位待核实 | 只登记健康，不当作构建调度器 |
| OCI-US | E | ODS archive / audit / controller seal | Base 2.6 Owner | F4 → release-set → archive → audit/seal 阶段入口 | GDrive archive/final seal `BLOCKED/HOLD`（候选快照） | 存储、网络和单写锁待核实 | 外部依赖恢复、阶段 END receipt 和 Owner seal |

当前快照还记录 CN02 MemAvailable 约 14 GiB、根盘可用约 18 GiB、swap 可用约 913 MiB。它们只作为历史 resource snapshot，不能直接当作本次 B 类准入水位。

## 只读 Resource Calendar 如何服务 B 类

Resource Calendar 是 `node × resource_class` 的只读投影。它登记 A/C/D/E 的时间、资源合同和在途事实，返回一个带版本的快照给 B 类 admission 和 Worker-start。它不创建 run、不维护积压、不分配节点、不发触发器、不续 lease，也不抢占 A/C/D/E。

| 来源 | 日历登记内容 | B 类使用方式 |
| --- | --- | --- |
| A 硬截止 | `window_start/end`、hard cutoff、预计 MemoryMax/CPU、在途锁、正式回执 | B 类只在快照允许的空档提交，排队期间再核验。A 类状态变化使 B 类退让 |
| C 常驻 | systemd/cgroup、MemoryMax、CPUQuota、端口、基础内存基线、心跳 | 作为不可回收的 baseline，不能被 B 类挤占 |
| D 手工钻测 | Owner 确认的 go-clock、独立 root、lease、资源 contract、清场时间 | D 类只占用已登记窗口。B 类看到冲突即 `RETRY_WAIT` 或 `BLOCKED` |
| E Base 2.6 | Base Owner 批准窗口、`BUILD.lock`、单重写入约束、free-floor、阶段 END 预计时间 | 只读资源和时间约束，不替 Base Owner 启动、停止或重试 |

日历快照至少含 `calendar_snapshot_id`、`observed_at`、`resource_contract_id`、`active_memory`、`memory_floor`、`disk_free`、`disk_floor`、`protected_window`、`inflight_locks`、`owner_receipts` 和 `expires_at`。B 类投递前和 Worker-start 必须读取同一版本或明确拒绝。`inflight_guard` 用来捕获 A/D/E 在途拖尾，解决只看静态窗口的问题。

唯一配额仲裁由实际运行面提供。CN02 的 systemd/cgroup 和 Prefect Work Pool、ADR 0012 的 PostgreSQL Worker 不得同时对同一资源池做动态选路。无法证明唯一配额仲裁时，B 类留在原入口。

## 临时任务排程和清场字段

临时任务只适用于 B 类受限恢复和 D 类手工钻测。它们都需要独立 `root`、`output_identity` 和 `resource_contract_id`。D 类的 `go_clock` 是 Owner 发射事实，B 类的 `go_clock` 是业务准入和调度 lease 均通过后的放行事实。用户明确要求立即完成的业务任务，使用 `priority_basis=user_directive` 覆盖默认排队顺序，并把其他任务退让原因写入冲突回执。

| 阶段 | 必填字段 | 收口条件 |
| --- | --- | --- |
| 排队 | `obligation_id`、`task_kind`、`category`、`priority`、`priority_basis`、`priority_expires_at`、`queued_at`、`window_start/end`、`hard_cutoff_at`、`calendar_snapshot_id`、`dispatch_ttl` | 唯一 idempotency key 已查过，依赖和资源快照仍有效。`user_directive` 或硬截止优先级未失效前，不能被普通临时任务占用窗口 |
| 准入 | `input_manifest_sha256`、PIT/cutoff、`business_admission_epoch`、`resource_contract_id`、`inflight_guard`、`rollback_gate` | 业务 Owner 和调度 Owner 各自的门均为通过 |
| Lease | `lease_id`、`lease_epoch`、签发者、持有者、`lease_expires_at`、`root`、`lock`、`run_id` | 运行面确认 lease。过期或代际不一致立即拒绝写入 |
| Go-clock | `go_clock_at`、`go_clock_by`、`go_clock_reason`、`go_clock_status`、`admission_expires_at` | 只允许在批准窗口内变为 `GO`。排队跨保护窗回到 `RETRY_WAIT` |
| 运行 | `platform_run_ref`、`pid/container`、实际 cgroup、`start_receipt`、`platform_attempt_generation`、`heartbeat_observation` | Worker-start 二次准入通过，平台和业务状态持续分开记录 |
| 清场 | `stop_requested_at`、`end_receipt`、退出码、子进程清单、端口、锁、临时根、产物 SHA、磁盘回落、`cleanup_receipt` | 子进程、锁、端口和临时根均已核对，资源回落有事实 |
| 督办 | `last_observed_at`、`next_gate`、`next_action`、`blocker`、`escalate_at`、`owner_ack`、`rollback_decision` | 业务回执、投递对账和清场回执齐全后关闭 |

`dispatch_intent` 只承载投递、幂等和对账。状态建议保持 `READY → SUBMITTING → SUBMITTED/UNKNOWN → RECONCILED`，取消使用 `CANCEL_REQUESTED`。`UNKNOWN` 或 `CANCEL_REQUESTED` 期间只查单，不自动重派。平台 run 未终态时不创建同一业务键的第二个 run。

## 两小时四栏督办

每两小时保留一行，不另造状态。四栏固定为“现场事实”“下一门和 Owner”“阻塞与资源”“清场和回滚”。

| 时间桶 | 现场事实 | 下一门和 Owner | 阻塞与资源 | 清场和回滚 |
| --- | --- | --- | --- | --- |
| `T0–T+2h` | `observed_at`、task/run/intent、平台状态、业务状态、最近回执、证据 SHA | 下一门、唯一 Owner、`go_clock` 或 `window_end`、`escalate_at` | blocker、`calendar_snapshot_id`、MemoryMax/CPU/disk、水位、冲突 lease | 进程/子进程、锁、端口、root、产物 SHA、cleanup 状态、rollback gate |

督办行的最小模板如下。

```text
时间桶：T0–T+2h
任务：<obligation_id> / <task_kind> / <category>
现场事实：<状态、run、intent、最近回执和证据 SHA>
下一门和 Owner：<下一门> / <唯一 Owner> / <截止或 go-clock>
阻塞与资源：<原因码、日历快照、占用、冲突 lease>
清场和回滚：<子进程、锁、端口、root、产物、cleanup、回滚决定>
```

### P11 #759：2026-12-04 08:00 前候选替换

2026-12-03 21:29（Asia/Shanghai）接收调度转交。调度模块统一维护排窗、冲突判断和放行请求；P11 业务 Owner 保留生产批准和业务验收。当前排窗判定：**HOLD，未签 lease**。本条仅登记候选窗口，现有 cron 继续按原计划运行。

| 现场事实 | 下一门和 Owner | 阻塞与资源 | 清场和回滚 |
| --- | --- | --- | --- |
| 候选 `a9fe30f16887d66d9898e4a03dc2641eefa0e486` / tree `05c3e0612d788e818043898d06728d6c09dc18ad` 为交接声明，本地 Git 对象不可读；交接称候选尚未发布。交接所报生产版 `a34ee93f` 的 Git 对象可读，节点实际版本未回读。平台：替换未发射；业务：隔离验收由交接方报告，08:00 正式产出尚未到点。 | P11 业务 Owner 先批准精确版本并提供候选可达引用、验收回执及回退证据。调度模块作临门窗口判断；2026-12-04 08:00–08:10 为候选旧结果日补齐窗口，09:29 仍为既有封存触发。 | 05:30–09:30 是 CN02 保护窗；08:00 每 5 分钟 rolling 与既有早间 P10 供数在同一保护段。现场内存、CPU、IO、磁盘、在途任务、预算余额及锁持有者均为 `UNVERIFIED`。 | 等一轮 rolling 有完成回执、退出且原 `.launcher.lock` 释放，确认无并行 rolling/seal。待核对旧版本回退点和所需时长；保留 REGISTRATION、在途 SESSION/INPUTS 及 12-02/03 封存。 |
| **12-03 21:35 补件（交接回执引用）**：候选隔离载体和绑定预检已登记。平台：`READY_FOR_APPROVAL_NOT_EXECUTED`，生产仍报 `a34ee93f/c1a7c434`；业务：P10 同意进入审批，生产切换批准待 P11 业务 Owner，08:00 正式产出尚未到点。 | 12-04 07:50 rolling 结束后重判 go-clock；07:55 留给原生 rolling 观察，08:00–08:10 留给业务。调度结论仍为 **HOLD**。 | P10 早间供数与 #759 共处保护窗；P12 已登记的日更时点均在前夜，早间重点核对拖尾、常驻基线和临时占用。当前四类冲突判定均待临门回执。 | 保留原入口和原锁。候选绑定回执待原件读回，现场锁、状态保全与回退耗时待核；窗口不够即保留旧版。 |
| **12-03 21:47 补件**：独立核对 GitHub 分支 `codex/issue-759-seal-window-fix` 的头为 `a9fe30f16887d66d9898e4a03dc2641eefa0e486`，GitHub commit API 的 tree 为 `05c3e0612d788e818043898d06728d6c09dc18ad`；候选可达缺口关闭。交接报告 P10 forward-news、P12 常驻为 active，P11 未见进程。平台仍记替换未发射；业务仍待批准。 | 交接提出 12-04 07:50–08:10。沿既定 go-clock，替换仍只考察 07:50 rolling 结束后至 07:55 前；07:55 为原生 rolling 观察点，08:00–08:10 为业务窗口。未收到 P11 业务 Owner 明确生产批准，保持 **HOLD**。 | 21:47 快照用于当晚观察，22:30 为晚间保护边界；次晨须重新确认 P10/P12 在途占用、内存/CPU/IO/磁盘、互斥和预算。 | 21:47 的进程观察不作为次晨锁释放证据。待同一轮 rolling 回执、原锁释放、无并行进程、生产版本读回及可回退耗时证据；未齐则留在旧版。 |
| **12-03 22:23 切换回执（Owner 转交）**：业务 Owner 已覆盖 HOLD。候选 `a9fe30f1/tree 05c3e061` 已安装，原 cron 未改；rolling 成功，control 到 22:00，systemd 为 success/exit 0，`.launcher.lock` 已释放。平台：切换运行成功；业务：2026-12-04 邮件未触发，正式业务收口待观察。 | 督办状态改为 **已切换 / 待观察**。下一门是核对 22:00 control 收口、业务 receipt、次晨窗口连续性和邮件门行为，由 P11 业务 Owner 确认。 | 本回执未附实时 P10/P12 资源水位、互斥组和预算快照，继续标记为待观察。 | 回退根为 `/srv/agentdock/quanthus-ops/p11-759-daily-eval/rollback/production-cutover-20261203T222310+0800`，receipt SHA256 为 `8ac42267a166153ecda4a600f51c92390111166860cf2defb6d5ea0b71d3edb8`。保留原 cron、锁边界和回退根，等待业务 Owner 复核。 |

补件来源：CN02 隔离代码 `/srv/agentdock/quanthus-ops/p11-759-release-preflight-20261203.PQdO5OLO/code`；绑定预检 `/srv/agentdock/quanthus-ops/p11-759-release-preflight-20261203.PQdO5OLO/binding-preflight/BINDING-PREFLIGHT.json`，交接报 SHA256 `d5c1b3c5d7b01a3766105041b42226cc04f2f95754df899a196392140446f695`。本轮只核对本地记录，未连接 CN02 或重算回执 SHA。

- **可审阅的窗口**：按每 5 分钟的既有 cron，优先考察 07:50 这一轮正常完成并释放锁后、07:55 下一轮触发前的空档。它位于保护窗内，只在业务 Owner 批准且不干扰正常 rolling 和 P10 供数时才有资格；07:55 保留为原生 rolling 观察点。实测剩余时间须能容纳替换、读回和必要回退，不能靠跳过任一 cron tick 凑时间。07:50 一轮拖尾、锁未释放、证据未齐或预算不足，放弃本窗口，保留原版本，不临时挪进 07:55–08:10。
- **临门四类冲突**：窗口：确认下一次 cron tick、早间供数和任何拖尾；资源红线：以内存、CPU、IO、磁盘最新快照对照已登记阈值；互斥：核对原 `.launcher.lock` 无持有者、无残留子进程或并行运行，获批执行也须沿同一锁边界避免抢跑；预算超卖：将常驻基线、在途任务和本次替换开销合计对照 CN02 已批准预算。四类分别记结论，缺证即 HOLD。
- **P10/P12 与水位核对**：快照中的 P10 daily（17:30）、recovery（21:15）及 P12 daily（20:00 至 23:00 的六个时点）没有 08:00–08:10 的静态触发重叠；P10 早间供数和 forward-news、P12 常驻服务与前夜拖尾须以临门记录核对。确认适用的 P10 供数回执或在途锁、P12 前夜终态和当晨临时任务登记。CN02 01:49 快照只有约 14 GiB MemAvailable、18 GiB 根盘可用和 913 MiB swap 可用，记录为历史水位；临门以带时间戳的节点资源、活动 cgroup 和磁盘水位对照当时预算。无新鲜记录时，资源红线和预算超卖保留 `UNVERIFIED`。
- **版本与回退门**：候选须可按准确 commit/tree 读回，核对相对 `a34ee93f` 的变更范围及验收回执。交接方报告 27 项定向测试、7 个时钟探针、隔离 seal 输入 1,526 条、产出 5 张卡、缺窗发送门尝试为 0；旧版回退须有可读版本、恢复方式、耗时及保留状态的证据。07:55 观察发现版本或状态不符时，按 Owner 批准的回退证据处理；08:00 后若已有新业务写入，先核对该次 attempt 与业务回执，再由 P11 Owner 裁定，避免重复运行或覆盖历史。
- **业务核对**：按正式 REGISTRATION 确认适用结果日和 08:00 旧结果日身份；确认 08:10 边界及缺登记、已知休市行为与候选合同相符。Cron/平台退出正常却缺合法业务回执时登记 `RECEIPT_MISSING`；未到点或原权威尚未回读时维持相应的待观察或 `UNVERIFIED`。

## 自动生成和必须确认的字段

### 现场回执可自动生成

- `observed_at`、节点、入口、进程或容器标识、PID、退出码、开始/结束时间。
- systemd/cgroup 的实际 MemoryMax、CPUQuota、峰值、子进程、端口和磁盘水位。
- `run_id`、platform run reference、lease timestamps、platform attempt generation、状态变更事件。
- 输入 manifest、代码/配置 revision、输出 SHA、日志和回执文件 SHA。
- `dispatch_intent` 的提交/应答时间、`UNKNOWN` 查单结果、重复键命中、`RECONCILED` 结果。
- 清场探针、锁释放、临时根消失、端口关闭和资源回落事实。

### 业务 Owner 或总策划必须确认

- 唯一 Owner、业务目的、task kind、execution/queue/Worker authority 和触发权。
- 输入闭包、PIT/knowledge cutoff、hard cutoff、completion deadline 和迟到 overlay 资格。
- `idempotency_key` 所依赖的业务身份、`business_admission_epoch`、重试矩阵和最大墙钟预算。
- D 类 go-clock、E 类 Base 批准窗口、A 类硬截止例外、C 类停止条件和 F 类用途门。
- `priority_basis`、优先级覆盖的签发人和 `priority_expires_at`。用户或总策划要求某项立即完成时，调度 Owner 负责把该覆盖写入 lease，并让冲突任务退让或进入 `RETRY_WAIT`。
- 业务成功、SEALED/PUBLICATION、delivery 状态、`WAIVED`、BLOCKED 原因解除和正式发布资格。
- `rollback_gate` 的指标、阈值、观察值、回滚决定和回退 Owner。量化门未登记时不得发射。

自动生成的回执只证明现场发生了什么。Owner 确认字段决定任务是否具备业务准入和完成资格，两者必须在同一 `obligation_id` 下对账。

## 当前未核实项

1. 本工作树的三份候选文档是候选修订稿，现场时钟来自既有快照，CN02 和 OCI-US 本轮没有重新建立节点连接。
2. OCI-US 直接 SSH 别名在候选 inventory 中仍不可解析，Base 状态、`dwd-1d` 进程、free-floor、`BUILD.lock` 和阶段回执待 Base Owner 直接回传。
3. CN02 Docker API 对当前 SSH 用户不可读，容器内业务状态、真实 MemoryMax、CPUQuota、停止条件和孤儿清场未独立核验。
4. ADR 0012 replay/event 的生产 Job/Run 实例和 Worker 现场映射尚未取得回执。CN02 P6 replay scope 不自动归入 ADR 0012。
5. P10 recovery、late_backfill、#759 overlay 的唯一 Owner 角色已列出，具体当前席位、P12 窗口和可用 lease 仍需业务 Owner 回认。
6. `dispatch_intent` durable outbox、`dispatch_ttl`、确定性幂等键先查后建、Worker-start 二次准入、双代际 CAS、动态在途护栏和量化回滚门尚未形成可执行合同和验收回执。
7. 本文没有启动节点任务、没有修改 timer/cron/CURRENT、没有部署 Prefect、没有发送外部消息。

# Quanthus 调度基线清单（2026-12-03 候选修订）

核对时钟为 CN02 2026-12-03 01:49:19 CST、OCI-US 2026-12-03 01:20:34 CST。核对只读，未停任务、未改 timer、未改 cron、未改 CURRENT。OCI-US 本轮直接 SSH 别名仍不可解析，沿用此前 NexusDock 只读快照并单列为非本轮复核事实。本文件是 M0 候选清单，不能作为 M0 已完成的证明。

## Owner 路由

P10 数据线的唯一现行责任席为调度交接会话 `01a2364f-cd56-71d3-8b47-6c5d343479b0`。旧会话 `01a2192e-7fcd-75b1-8776-3948de20e64b` 仅保留历史证据，不再接收派工、裁定或签发回执。P10 日更、补采、恢复、CN02 生产登记、调度 lease 和舆情供数许可均按此路由。

## 分类规则

| 类别 | 性质 | 调度边界 | 迁移处理 |
| --- | --- | --- | --- |
| A | 硬截止生产产出 | 业务线保留原生触发 | Quanthus 适配层只读登记预期产出和回执，Prefect 不接硬截止触发权 |
| B | 失败恢复、迟到补全 | 每次 run sheet 明确为 `systemd_cron` 或 `manual_owner`，未完成迁移前不默认指向 Prefect | 通过独立验收后，单个 task kind 才能选择 Prefect；Quanthus 保留业务幂等、补全和迟到台账 |
| C | 常驻服务、滚动采集、维护 | 现有服务或 cron 保活 | systemd 保持生命周期；周期产出登记预期槽位，适配层观察业务回执 |
| D | 钻测、验收、回放 | Owner 手工发射 | 永不混入生产队列，独立 root、独立标记 |
| E | OCI-US Base 构建阶段 | Base Owner 批准后手工发射 | 低频任务暂不进入统一执行队列，只在资源日历登记已批准窗口、容量和冲突；调度器不替 Base Owner 启动 |
| F | 研究和预计算 | 输入闭包和用途门通过后低优先级发射 | 后续再评估 Prefect 低权重 work pool；#541 输入缺失期间保持 `BLOCKED_INPUT`，不挂替代输入 |
| G | 节点辅助和外部项目 | 节点运维或其他项目所有 | 只登记观察结果，不纳入 Quanthus 业务队列 |

## CN02 现行任务

| 项目 | 现场入口 | 现状 | 归属和动作 |
| --- | --- | --- | --- |
| P10 日采集 | `cn02-p10-daily.timer` → `cn02-p10-container@daily.service`，17:30 | timer active/waiting，最近 service 为 failed | P10。先保留原生触发，失败回执进入 A 槽位 |
| P10 recovery | `cn02-p10-recovery.timer` → `cn02-p10-container@recovery.service`，21:15 | timer active/waiting，最近 service 为 failed | P10。B 类，等待资源 lease 和输入闭包后接一次隔离补跑 |
| P10 delivery | `cn02-p10-delivery.timer` | 单独 delivery/backups 入口 | P10。与采集分开登记，不能把 delivery 成功当数据成功 |
| P10 forward news | `quanthus-p10-forward-news-trial-c2f96fc2.service` | active loop，常驻进程 | P10。C 类，只记心跳和窗口包，不接触其触发权 |
| P10 cleanup | `cn02-p10-cleanup.service` 及 `quanthus-data-cleanup-1` | service 已退出，容器仍在运行 | P10。G/C 辅助项，先核清容器生命周期和释放条件 |
| P12 日更 | `quanthus-p12-daily.timer`，20:00/21:00/22:00/22:35/22:45/23:00 | timer active/waiting，service 当前 inactive/dead，历史常因 INPUT_BLOCKED 空转 | P12。A 类，先只读登记，不能与轻量空转混算重任务 |
| P12 isolated | `quanthus-p12-isolated.service` | active running | P12。C 类常驻服务，保留原生生命周期 |
| P12 acceptance | `quanthus-p12-acceptance.service` | active running | P12。C 类常驻服务，保留原生生命周期 |
| P12 train runner | `fp-train-runner.scope` | active，约 10 MB RSS，当前无待发射段 | P12。C/D 边界，纳入临时任务清单，停止需 P12 事实确认 |
| P12 pause watcher | `fp-pause-watcher.scope` | active，约 12 MB RSS，控制面 | P12。C 类守护，登记心跳，不纳入重任务预算 |
| P6 replay | Docker scope `quanthus-p6-cn02-replay`，worker `cn02-p6-replay-1` | active，预激活配置，控制器关闭 | P6。G/C 背景项，不能被调度器误停或当作 P12 任务 |
| P11 #759 rolling | agentdock crontab，每 5 分钟，08:00–23:59 与 00:00–09:59 | 01:49 复核时未见 rolling 进程，原生 cron 仍在 | P11。A/C 混合，保留 cron，封存回执登记到 A 槽位 |
| P11 #759 seal | agentdock crontab，每日 09:29 | 现行 seal 入口 | P11。A 类，正式封存成功必须由 SEALED/PUBLICATION 回执确认 |
| 维护循环 | agentdock crontab，每分钟 | active | AgentDock 维护线。G 类，不进入 Quanthus 业务队列 |
| xianyu scheduler | Docker scope `xianyu-scheduler`，端口 8091 | active，另一项目 | G 类，明确排除，调度器不接管、不停用 |

Docker API 对当前 SSH 用户不可读，本表对 Docker 使用 systemd scope、进程树和容器配置文件只读核对。容器内业务状态仍需由对应 Owner 的回执确认。

## OCI-US 现行任务

| 项目 | 现场入口 | 现状 | 归属和动作 |
| --- | --- | --- | --- |
| Base 2.6 F4/release-set | Owner 批准后的手工命令/SSH 会话 | 无 Quanthus timer；当前有 `dwd-1d` 打包上传进程，运行在用户 session scope | Base Owner。E 类，调度器记录 run/阶段/资源，不自动启动、停止或重试 |
| Base 2.6 rclone | `rclone-base26.service` | active running | Base/节点基础服务，G 类，不当作构建调度器 |
| Base 后续阶段 | release-set → ODS archive → audit/controller seal | GDrive archive/final seal 仍 BLOCKED/HOLD | E 类，按阶段回执推进，容量门和 owner approval 不变 |

## 01:49 CN02 补充观察

- MemAvailable 约 14 GiB，根盘可用约 18 GiB，swap 可用约 913 MiB。
- P12 `fp-pause-watcher.scope`、`fp-train-runner.scope` 为轻量值守。P10 forward-news 为常驻服务，P12 isolated/acceptance 为常驻服务。
- B4 五个 unit 未运行，4200/4299 无监听。22:30 后没有 `8416f3dd` smoke 发射记录。
- Docker scope 中的 P10 临时调度和 `quanthus.platform.worker` 只记为既有容器/平台背景项，未计入 B4 临时队列。当前 SSH 用户不能读取 Docker API，容器内业务状态不作推断。
- 当前没有核实到 ADR 0012 `replay`/`event` 的真实生产 Job/Run 实例。CN02 的 P6 replay Docker scope 是独立的既有 P6 运行面，不自动归入 ADR 0012，也不构成迁入 Prefect 的依据。

## 2026-12-03 P11 08:00 catch-up 隔离验收收口

- P10 daily 于 `18:54:42+08` 正常终态，`cn02-p10-container@daily.service` 为 `inactive/dead`，业务状态 `complete`。调度侧随后重新核对 CN02 资源和冲突，未改生产入口。
- P11 候选固定为 `cc798606b636d8c0e78c12bc84313ea3f4b81f6b`，tree `04744ef568cd5ed27b8548787788591ecbc8a809`。隔离 launcher 验收已闭合：旧 result day 的 `07:00→08:00` 生成 `66` 条，owner SHA `5e7fc47f69e7bed6fd9feeee4559b9088e06819c8640daa699a1975afcbfa76a`；同批重复调用 `reused_existing=true` 且 SHA 不变。
- 相邻新 result day 的 `09:00→12-04` 生成 `54` 条，owner SHA `5cee927804749710ec8bc0684005463ac5fbb7cbf59373c1407f233d501aa6b7`。`10` 分钟宽限探针证明 `08:05` 只调用旧 `08:00` 边界，`08:11` 已切换到 `12-04` control，未调用旧窗口。
- 隔离 seal/mail stub 通过，`real_external_send=false`。该回执只证明候选 launcher 的隔离行为和幂等性，不能作为生产 rollout 或 Prefect 迁移完成件。
- 隔离验收报告：`/srv/agentdock/quanthus-ops/p10-sentiment-supply-owner/daily-eval/diagnostic/20261203-0800-gap/DRY-RUN-REPORT-R2.json`，SHA256 `2ad06f40359c7833019e41aec1afd62af5913d56c5d621b901d8e18bc0b5d534`。
- 完整隔离复验补件：真实 launcher 根为 `/srv/agentdock/quanthus-ops/p11-759-daily-eval/diagnostic/catchup-run-20261203-r2`。08:00 worker RESULT SHA `fbc7e22fa835a43d91d58501188800fab3ba5a358f1e50e4e89586b766d6993f`，worker/SHA256SUMS SHA `c54bef8fa4ed743b754c44f9b6832a0298d20703cda7f1ce92ab1215c8ad7555`；09:00→12-04 worker RESULT SHA `fc8516b5ba5f2348cc4eb55232823264e4eeb57eb536f5f90dcd3ad1c9447005`。
- 隔离封存与展示回执：SEALED SHA `5885be2b563e98a008223863e469d9879d85afa684635b6168a6e120f2689c24`，PUBLICATION SHA `7a23df55371f331ebdf8d612a6840c2c4c0a831bbedeafc50a5c45f12b384c4c`，邮件替身回执 SHA `c24bf61598335129c6084a61f904b80f82dea98e12f641743994e5cfae3b18b2`。`external_call=false`，重复调用 skipped。失败探针 SHA 为 adapter binding `f15b076bcdb305bc2f5296f3b9f7f28346e9f3d1298a1a0051ee5f40b98dfe49`、PRE-RUN permissions `314699ae6fa74160ec9084aa62add3005893af11debb7fb9e58f39bdd92f3419`。这些证据仍属于隔离 launcher 验收，不构成生产 rollout。
- 正式 `cron`、`CURRENT`、正式 `SEALED/PUBLICATION` 和邮件均保持原状。正式 rollout 需由 P11 接任 Owner 按批准流程提交 runtime 替换、旧入口收口和生产预检后再单独裁定。

## 当前调度核心边界（候选迁移口径，待审计）

当前实现仍包含 queue、lease、worker heartbeat 和 resource chooser。候选方案拟在明确分配的 task kind 上把 Prefect Work Pool/Queue、Worker 生命周期、平台重试、并发槽位和 UI 交给 Prefect，把 Quanthus 收窄为业务准入、输入闭包、PIT/cutoff、业务幂等、补全台账、业务回执和证据投影。`dispatch_intent` 只作带 `dispatch_ttl` 的事务性 Outbox 和对账状态机，不是第二队列；Resource Calendar 只读汇聚 A/C/D/E 的窗口、预算和在途水位；B 类适配层不调用旧 scheduler core 的 resource chooser。该边界尚未冻结，替代能力逐项验收前不删除或改名现有实现。当前实现没有远程执行权、生产 timer 修改权、Docker 控制权、CURRENT 修改权或正式发布权。生产 timer 和 cron 仍由各 Owner 负责。

第一阶段可见性目标是建立只读 Global Operations View，把本清单、业务履约、执行尝试、资源日历和宿主快照投影到一处。它只读汇聚 timer/cron、systemd、手工 lease、Platform Kernel 和已登记 Prefect 任务的事实，不发触发器、不维护队列、不修改计划。

## M0 权威登记字段

每项任务都要补齐 `task_kind`、`execution_authority`、`queue_authority`、`worker_authority`、`trigger_source`、`business_receipt_owner`、`output_identity`、`resource_class`、`current_state`、`unknown_owner` 和 `next_gate`。同一业务键不能同时存在两个活动 trigger source。ADR 0012 已登记的 Platform Kernel replay/event Job 不纳入 Prefect 候选清单，除非先做单独的版本化迁移。

## 已知缺口

1. CN02 上现有 P10/P12/P6 服务和 Docker scope 还没有统一的 owner、purpose、queue/Worker authority、MemoryMax、停止条件登记。
2. P10 11-27 recovery 只有运行单和 resource gate 草案，尚未取得 P12 窗口和 scheduler lease。
3. #541 八件同版输入缺失，保持 `BLOCKED_INPUT`，不能用 Base 2.6 或代码 worktree 替代。
4. OCI-US 没有统一构建 timer，当前手工 SSH 长任务必须由 Base Owner 回传 START/END receipt。OCI-US 直接 SSH 本轮未核实，不能据此签发 Prefect 或外层排队权限。

5. 台账提交与外部平台 run 创建的 `dispatch_intent`、UNKNOWN 对账和 retry matrix 尚未落成，不能进入 M1/M2。
6. Global Operations View 尚未实现，当前只能阅读分散的清单和各线回执；M0.1 需要先完成只读投影和状态/资源冲突对账。

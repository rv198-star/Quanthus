# Quanthus 调度基线清单（2026-12-03）

核对时钟为 CN02 2026-12-03 01:49:19 CST、OCI-US 2026-12-03 01:20:34 CST。核对只读，未停任务、未改 timer、未改 cron、未改 CURRENT。OCI-US 本轮直接 SSH 别名仍不可解析，沿用此前 NexusDock 只读快照并单列为非本轮复核事实。

## 分类规则

| 类别 | 性质 | 调度边界 | 迁移处理 |
| --- | --- | --- | --- |
| A | 硬截止生产产出 | 业务线保留原生触发 | 调度器先登记预期产出和回执，稳定观察后再评估触发接管 |
| B | 失败恢复、迟到补全 | 允许调度器发起一次有界补跑 | 先接统一台账、租约、幂等和跨日补全 |
| C | 常驻服务、滚动采集、维护 | 现有服务或 cron 保活 | 记录心跳和资源，周期产出单独登记 |
| D | 钻测、验收、回放 | Owner 手工发射 | 永不混入生产队列，独立 root、独立标记 |
| E | OCI-US Base 构建阶段 | Base Owner 批准后手工发射 | 调度器登记阶段和资源，不替 Base Owner 启动 |
| F | 研究和预计算 | 输入闭包和用途门通过后低优先级发射 | #541 输入缺失期间保持阻塞，不挂替代输入 |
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

## 当前调度核心边界

新核心仅维护隔离台账、资源准入、租约、幂等触发、补全和证据投影。它当前没有远程执行权、生产 timer 修改权、Docker 控制权、CURRENT 修改权或正式发布权。生产 timer 和 cron 仍由各 Owner 负责，直到完成五个交易日的影子登记并通过迁移验收。

## 已知缺口

1. CN02 上现有 P10/P12/P6 服务和 Docker scope 还没有统一的 owner、purpose、MemoryMax、停止条件登记。
2. P10 11-27 recovery 只有运行单和 resource gate 草案，尚未取得 P12 窗口和 scheduler lease。
3. #541 八件同版输入缺失，保持 `BLOCKED_INPUT`，不能用 Base 2.6 或代码 worktree 替代。
4. OCI-US 没有统一构建 timer，当前手工 SSH 长任务必须由 Base Owner 回传 START/END receipt。

# Quanthus 调度控制面

状态：第一版可运行核心已实现，尚未部署到 CN02 或 OCI-US。

## 目标

调度器只负责预期产出、触发、资源准入、租约、补跑和证据投影。P10、P11、P12 与 Base 入口继续负责数据准入、PIT、业务判断、封存和正式发布。平台进程退出码不能单独把任务算作成功。

当前实现位于 `src/quanthus/scheduler/core.py`，提供以下事实源能力：

- 原子 JSON 台账与追加事件日志
- 同一产出单元的单写锁和 `lease_epoch` 代际
- `trigger_id`、`retrigger_event_id`、输入 manifest 的幂等绑定
- Worker 租约、心跳、进程死亡/租约过期对账
- 原子输出落盘，已发布字节不可覆盖
- 业务回执绑定产物摘要后才能形成 `COMPLETE_ON_TIME` 或 `COMPLETE_LATE`
- `RETRY_WAIT`、`BLOCKED`、`CANCELLED`、具名 `WAIVED` 的补全边界
- 优先级队列、保护窗口、内存总账和磁盘底线准入

任务性质和现场范围见 [quanthus-scheduler-inventory-20261203.md](quanthus-scheduler-inventory-20261203.md)，迁移阶段和临时调度指挥规则见 [quanthus-scheduler-migration-plan-20261203.md](quanthus-scheduler-migration-plan-20261203.md)。

入口是 `python -m quanthus.scheduler --root <ledger-root> ...`，或安装后的 `quanthus-scheduler`。这个入口没有远程执行、生产 timer 修改、CURRENT 修改或 Prefect 触发权。

## 任务分类和触发权

| 类别 | 任务 | 当前触发权 | 调度器首批动作 |
| --- | --- | --- | --- |
| A 硬截止生产 | P10 日采集/复采、P12 正式出包、#759 seal | 原生 systemd/cron 独占 | 只读登记预期产出、回执和缺口 |
| B 生产恢复 | P10 recovery、历史 recovery、#759 recovery overlay | 调度器一次性补跑入口，业务 Owner 签输入闭包和窗口 | 先接台账、租约、一次重触发与跨日补全 |
| C 常驻/滚动 | forward-news、#759 rolling、P12 watcher、cleanup、P6 replay | 本地 systemd 保活 | 守护进程记录心跳，周期产出另建槽位 |
| D 钻测/验收 | B4、P12 smoke、10-14 survey | Owner 手工单次发射 | 永不混入生产队列，独立 root 和 `replay_type=drill` |
| E Base 批处理 | F4、release-set、ODS archive、audit/seal | OCI-US Base Owner 批准后本地发射 | 外层只登记排队和阶段回执，不远程拉起 |
| F 研究/预计算 | #541、因子探索 | 输入闭包齐备后低优先级手工/补跑 | #541 当前 `BLOCKED_INPUT`，不挂替代件 |
| G 节点辅助 | 维护、探针、同步 | 节点运维 | 仅资源观察，不进入业务产出台账 |

## 状态不变量

`completion_state` 只表示开放缺口，取 `RETRY_WAIT` 或 `BLOCKED`。`completion_outcome` 只表示产出义务结果，取 `COMPLETE_ON_TIME`、`COMPLETE_LATE` 或 `WAIVED`。`CANCELLED` 只停止一次执行，不关闭产出义务。readiness、delivery、cutoff 三组字段独立保存。

每次补跑必须绑定原输入 manifest、PIT/knowledge cutoff、代码和配置身份、`cause_run_id`、`trigger_id`、`retrigger_event_id` 与 `lease_epoch`。迟到结果写独立产物和 `COMPLETE_LATE`，不能覆盖已封存字节或恢复过期动作。

## 排班和资源

CN02 的控制面按声明的 `MemoryMax` 累加，另加生产基线和磁盘底线。保护窗口直接拒绝非紧急派发，队列按优先级和入队时间稳定排序。当前不启用 Prefect 生产触发权，不新增系统服务，不修改现有 timer、cron 或 CURRENT。

迁移顺序固定为：

1. 只读清点并为 A/C/E 建预期产出槽位，连续五个交易日零漏登记。
2. 在隔离根接入 B 类一次性补跑，验重复触发、跨日、租约抢占、失败告警和旧结果字节不变。
3. 输入闭包齐备后接入 F 类低优先级批次，验证不挤占 A 类窗口。
4. 只有高频跨节点依赖、连续四周人工维护超过每周一小时或单机队列确实溢出时，重新评估 Prefect。重新评估仍需独立 PostgreSQL、Worker 强杀收敛、真实 cgroup、五日影子和回滚演练。

三问自检已经落实。现有 systemd、业务回执和锁能解决的地方不增加平台层。重复旧 watcher 或旧触发逻辑先收敛后接入补跑器。新增台账的代价是一个节点本地 JSON 状态根和事件日志，退场条件是统一入口已覆盖全部 B 类产出且五日对账无缺口，主路径用固定输入和原子发布测试防止退化。

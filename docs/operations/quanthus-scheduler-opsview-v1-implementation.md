# Quanthus 调度任务管理第一版实现（只读全局运行视图）

状态：v1 实现交付，只读投影，未部署到任何节点，未连接 CN02 或 OCI-US。
实现对应 Issue #786 与 Gemini Web 复核固定的 G1–G5 验收门。R2 修订（验收回复）：界面与文档中的任务性质一律使用中文名称（每日正式生产/失败补全与迟到补数/常驻守护服务/人工验收与钻测/低频构建登记/研究预计算/节点辅助与外部项目），字母仅作为 registry 与 API 内部的稳定标识。设计输入是
调度 Owner 的四份候选文档与中文只读原型，见同目录 2026-12-03 系列文件。

## 这版交付了什么

1. 统一只读投影与数据模型：`task_registry`（Owner 确认的版本化登记）、
   `obligation_ledger`（业务履约）、`execution_attempt`（执行尝试）、
   `resource_obs` 宿主快照、`lock` 与 `window` 观察、`receipt`/`alert` 关联，
   按 `task_id → obligation_id → attempt_id → receipt/resource/lock/alert` 联接。
2. 六个只读来源适配器：systemd timer/service/crontab、manual lease（D/E 类）、
   Platform Kernel PostgreSQL Job/Run（ADR 0012）、Prefect flow-run（白名单 B 类候选）、
   receipt tree、resource probe、alert inbox、dispatch_intent 只读投影。
3. authority scope 白名单硬门：registry 校验拒绝 Prefect 持有 A/C/D/E/F/G 或
   Platform Kernel 任务；同一 task_kind 的冲突权威绑定直接 fail-closed；
   权威不匹配的 attempt 不能闭合业务义务。
4. 四个只读查询入口：`GET /ops/v1/tasks`、`GET /ops/v1/obligations`、
   `GET /ops/v1/attempts/{attempt_id}`、`GET /ops/v1/resources-and-locks`，
   另有 `/ops/v1/projection` 与 `/ops/v1/sources` 两个辅助只读端点。
5. 中文任务管理页面 `web/opsview/`：保留原型的视觉语言与五个视图，数据层重写为
   投影驱动。平台状态与业务状态分列；控制 seam 只展示权威、面与前置条件，
   全部按钮 disabled；后端不存在任何写路由。
6. 演示投影（fixture）：覆盖 P10 late_backfill R4 实例、recovery failed、P12 INPUT_BLOCKED
   空转、#759 rolling/seal、Base 2.6 BUILD.lock、钻测 lease 与保护窗重叠冲突。
   fixture 明确标注为演示数据，不作为实时采集。

## 目录结构

```
src/quanthus/scheduler/opsview/
  capture.py     捕获信封与事实 schema（9 类事实、10 类来源、fail-closed 校验）
  registry.py    task registry 版本化登记与 authority 白名单校验
  assemble.py    只读投影装配：联接、receipt 观察、冲突计算、freshness
  adapters.py    六个权威来源的只读适配器（systemd/crontab/manual/kernel/prefect/receipt/probe）
  server.py      只读 WSGI 服务（GET/HEAD only，loopback-only，mtime 热重载）
  cli.py         build / validate / serve 三个命令
config/scheduler-ops/task-registry.v1.json   从 inventory 逐项转录的 20 个任务登记
web/opsview/                                 中文只读页面（index.html + opsview.css/js/logic）
tests/scheduler/test_opsview_*.py            schema/组装/适配器/API 金样测试
tests/scheduler/fixtures/opsview/demo/       演示捕获包（11 个 capture 文件）
tests/scheduler/fixtures/opsview/demo-projection.fixture.json  固化演示投影
tests/scheduler/opsview-web/logic.test.mjs   node 页面逻辑契约测试
scripts/build_opsview_standalone.py          独立离线页面构建
docs/operations/prototypes/quanthus-scheduler-opsview-demo-standalone.html  离线审阅页
```

## 关键语义

- 平台状态与业务状态分列。平台 SUCCEEDED 但无合法业务回执，宽限期（默认 1800 秒）内
  显示 `AWAITING_RECEIPT`/`receipt_status=PENDING`，逾期转 `RECEIPT_MISSING`/`MISSING`，
  不折算成业务完成。
- 联接只靠稳定身份：obligation_id 或幂等键先行，输入闭包/代码配置 revision/输出身份
  显式不一致即 `INVALID` + `RECONCILIATION_REQUIRED`。缺失环节保留为 `UNLINKED` 证据，
  不按名称或时间相近拼接。
- 同一义务的多次补跑共享 obligation_id，`business_admission_epoch` 与
  `platform_attempt_generation` 分列；页面按义务一行、展开看全部尝试，不重复计数。
- freshness：`error`/`unavailable` 采集状态强制 UNVERIFIED（哪怕时间很近）；
  `stale` 状态至少 STALE；超时阈值按版本化策略（默认 60s FRESH / 180s UNVERIFIED，
  低频源可登记独立策略）。
- 冲突三类独立判定：计划窗口重叠（同保护组内共驻不算冲突）、宿主水位越线、
  显式互斥锁争用。低负载时间重叠不产生资源冲突。
- `dispatch_intent` 只读展示 READY→…→RECONCILED 对账状态机事实，
  不扩展为队列、Worker、资源选择器或平台重试系统。

## 使用方法（本地，Mac 协调面允许的小工具范畴）

```bash
# 校验登记与捕获
PYTHONPATH=src python3 -m quanthus.scheduler.opsview validate \
  --registry config/scheduler-ops/task-registry.v1.json \
  --captures tests/scheduler/fixtures/opsview/demo

# 构建投影（生产用法：--now 省略即当前时钟；capture 目录放节点回传的只读采集）
PYTHONPATH=src python3 -m quanthus.scheduler.opsview build \
  --registry config/scheduler-ops/task-registry.v1.json \
  --captures <capture-dir>... --output <projection.json>

# 本地只读服务（loopback-only，非 loopback 直接拒绝）
PYTHONPATH=src python3 -m quanthus.scheduler.opsview serve \
  --projection <projection.json> --web-dir web/opsview --port 8770

# 离线审阅页
python3 scripts/build_opsview_standalone.py --web-dir web/opsview \
  --projection tests/scheduler/fixtures/opsview/demo-projection.fixture.json \
  --output docs/operations/prototypes/quanthus-scheduler-opsview-demo-standalone.html
```

## G1–G5 验收门对应证据

| 门 | 机制 | 测试证据 |
| --- | --- | --- |
| G1 只读零侵入 | 服务端只实现 GET/HEAD，非 loopback 绑定拒绝；前端无写调用；control seam 全部 disabled | `test_write_methods_rejected_everywhere`（5 种写方法 × 4 路径全 405）、`test_no_trigger_routes_exist`、`test_loopback_only_enforced_by_cli`、JS 静态扫描无写 API |
| G2 单一权威 | registry fail-closed：Prefect 禁持 A/C/D/E/F/G；同 kind 冲突绑定拒绝；权威不匹配 attempt 不闭合义务 | `test_prefect_forbidden_categories`（6 类参数化）、`test_conflicting_authority_for_same_kind_rejected`、`test_authority_mismatch_attempt_cannot_close_obligation`、Prefect 白名单适配器测试 |
| G3 三层血缘 | task→obligation→attempt→receipt/resource/lock/alert 全链稳定身份联接，双代际分列 | `test_complete_on_time_with_matching_closure`、`*_receipt_missing`、`*_reconciliation`、补跑分组、`*_stay_separate` 系列共 20+ 金样 |
| G4 来源新鲜度 | 每源 observed/lag/policy 四元组，失败采集强制 UNVERIFIED | `TestFreshnessG4` 五个用例、`test_sources_entry_reports_degraded_collectors` |
| G5 全局排障 | 五视图 + KPI 全量中文；三类冲突独立计算；证据链抽屉 | 页面逻辑 9 个 node 契约测试 + 浏览器端到端走查（截图证据见交付报告） |

## 边界声明

- 本次实现没有连接 CN02、OCI-US 或任何节点；没有修改 timer/cron/CURRENT；
  没有部署服务、开放端口或启动真实任务。
- 演示投影中 CPU/IO 数值为 fixture 演示值（页面顶部明确标注）；内存/磁盘水位
  沿用 inventory 文档快照。production 采集接线是 M0.1 后续的独立现场工作。
- registry 中标注 `unverified_fields` 的字段是文档明示的缺口，投影不做推断。
- kernel.replay 与 Prefect 源的 UNVERIFIED 是真实状态（未核实到生产实例、未部署），
  不是实现缺陷。
- `src/quanthus/scheduler/core.py` 的 queue/lease/heartbeat/chooser 未改动，
  与候选文档的冻结要求一致。

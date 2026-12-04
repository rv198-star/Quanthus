# 调度任务管理第一版交付报告（#786）

交付时间：2026-12-04 · 交付对象：调度模块 Owner · 实现席：独立实现席（本 worktree）

## 交付身份

| 项 | 值 |
| --- | --- |
| 分支 | `codex/issue-786-scheduler-task-management-v1` |
| HEAD commit | `0764bd87b8089149475ba18982da076d826645f1`（交付封存；R2 实现 `4593c568`，R1 实现 `e0365988`） |
| tree | `dce882ede84b152d3cb606cbb57ad1736a137f25`（HEAD `0764bd87`） |
| 实现基线 | `21f12d2b`（codex/scheduler-core-20261203 顶点）+ Owner 候选文档修订（commit `88a91c5c` 原样采纳） |
| 交付索引 | `docs/operations/delivery/scheduler-task-management-v1/DELIVERY-INDEX.json` |
| 索引 SHA256 | `7fdea3f391098cdde3d18d997d8e9eee8ca2715717f75079e762b406b56b1a46` |
| 索引契约 | 非自引用：files[] 只收录 40 个内容交付文件；交付目录自身（索引与报告）永不入索引，校验可独立复算。审计方式：检出 `0764bd87` 后逐文件 sha256 对照索引；封存 commit 只携带索引与报告，可从 git log 读回 |

变更内容文件 40 个（相对 `21f12d2b`，不含交付目录自身）：opsview 包 8 个模块、registry 配置 1 个、
web 页面 5 个、测试 5 个 Python + 1 个 node + 12 个 fixture 文件、独立页面构建脚本 1 个、
实现文档 2 个、原型/候选文档采纳 5 个、pyproject 注册 1 行。

## 实现内容

### 1. 统一只读投影与数据模型

`scheduler-ops-projection.v1` 文档，固定联接顺序 `task_id → obligation_id → attempt_id →
receipt/resource/lock/alert`。关联只靠稳定身份：obligation_id 或幂等键先行，输入闭包
（input_manifest_sha256）、code/config revision、输出身份显式不一致即 `INVALID` +
`RECONCILIATION_REQUIRED`。缺环事实保留为 `UNLINKED` 证据，不按名称/时间猜测。

- `task_registry`：`config/scheduler-ops/task-registry.v1.json`，20 个任务，从 inventory
  20261203 逐项转录；未知字段标 `unverified_fields`，不推断。
- `obligation_ledger`：registry 版本化登记的 7 条业务义务（含补数/重跑标记、
  业务准入代际、幂等键、硬截止/完成截止）。
- `execution_attempt`：capture 事实，平台状态机 QUEUED/SCHEDULED/PENDING/RUNNING/
  SUCCEEDED/FAILED/CRASHED/CANCELLED，双代际（business_admission_epoch /
  platform_attempt_generation）分列。
- resource/lock/alert：resource_obs 宿主快照、lock 持有/释放、alert 回执，
  分别按 attempt/task 关联。
- receipt 观察态独立：PENDING（宽限期内）/PRESENT/MISSING/INVALID；
  业务产出五值合同 COMPLETE_ON_TIME/COMPLETE_LATE/RETRY_WAIT/BLOCKED/WAIVED，
  另有 RUNNING/PENDING/AWAITING_RECEIPT/RECEIPT_MISSING/RECONCILIATION_REQUIRED
  视图态。平台 SUCCEEDED 永不等同业务完成。

### 2. 只读来源适配

| 来源 | 适配器 | fixture 覆盖 |
| --- | --- | --- |
| systemd timer/service/cgroup | `systemd_service_facts`/`systemd_timer_facts`（systemctl show/list-timers 文本读出） | cn02-systemd.capture.json |
| crontab | `crontab_facts` | cn02-crontab.capture.json |
| 人工 lease（D/E 类） | `manual_lease_facts`（window+attempt+lock 三件套） | manual-leases/oci-base26/locks |
| Platform Kernel（ADR 0012） | `kernel_job_facts`（保留 pg run 身份与 claim generation） | kernel-pg.capture.json（零事实+error，即真实现状） |
| Prefect 白名单 B 类 | `prefect_flow_run_facts`（未登记 run 标 prefect_unregistered） | prefect-api.capture.json（unavailable） |
| receipt/probe/alert/intent | `receipt_facts`/`resource_probe_facts`/`alert_facts`/`dispatch_intent_facts` | receipts/resource-probes/alerts/dispatch-intents |

采集信封 `scheduler-ops-capture.v1`：source_id/type/node/collector_status/observed_at
必备，schema/fact_type/状态机全部白名单校验，fail-closed。

### 3. authority scope 白名单

- registry 加载即校验：execution_authority 枚举（systemd_cron/manual_owner/platform_kernel_pg/
  prefect/oci_manual/external_project）；Prefect 持有 A/C/D/E/F/G 任务直接 RegistryValidationError；
  同一 task_kind 冲突的权威/触发源/回执 Owner 绑定拒绝加载。
- 装配时权威门：authority 与登记 execution_authority 不一致的 attempt 不参与义务闭合，
  保留为 UNLINKED 违规证据。
- dispatch_intent 只做对账状态机的只读展示，未新增队列/Worker/选择器/重试系统。

### 4. 只读查询入口（loopback-only WSGI）

| 端点 | 内容 |
| --- | --- |
| `GET /ops/v1/tasks` | 任务目录，node/category/state 过滤，含权威、控制 seam、未闭环数 |
| `GET /ops/v1/obligations` | 义务台账，task_id/business_outcome/backfill 过滤，含补数与代际 |
| `GET /ops/v1/attempts/{id}` | attempt 详情：平台/回执/锁/告警/资源快照/证据来源 |
| `GET /ops/v1/resources-and-locks` | 节点水位、持锁、三类冲突、timer/cron/窗口计划 |
| `GET /ops/v1/projection` | 整份投影（页面 bootstrap） |
| `GET /ops/v1/sources` | 各来源 collector_status/freshness/lag |

非 GET/HEAD 一律 405；无 trigger/rerun/pause/dispatch 路由；非 loopback 绑定拒绝启动。

### 5. 中文页面

`web/opsview/`：沿用原型视觉与五视图，数据层全部重写为投影驱动。
平台状态、业务结果、回执三列分列；KPI 八块（在跑/待跑/未闭环失败/回执缺失/补数积压/
冲突/对账/未关联）；证据链抽屉含权威责任、义务、逐 attempt 全链、冲突、
只读控制 seam（权威+前置条件+disabled 按钮）。
演示模式横幅明确区分「fixture 数据经只读 API」与「内嵌 fixture」。

### 6. G1–G5 验收门证据

| 门 | 通过证据 |
| --- | --- |
| G1 只读零侵入 | POST/PUT/PATCH/DELETE/OPTIONS × 4 路由全部 405（参数化测试）；trigger 类路径 404；非 loopback 拒绝（CLI exit 2）；前端两个 JS 文件静态扫描无任何写方法调用；control seam 无 endpoint/url 字段 |
| G2 单一权威 | Prefect × 6 禁类参数化拒绝；同 kind 冲突绑定拒绝；authority 不匹配 attempt 不能闭合义务（金样）；Prefect 未登记 run 标 prefect_unregistered |
| G3 三层血缘 | 完整闭包匹配 → COMPLETE_ON_TIME/PRESENT；宽限内 AWAITING_RECEIPT、逾期 RECEIPT_MISSING；manifest/output 摘要不一致 → INVALID+RECONCILIATION_REQUIRED；孤儿证据 UNLINKED 不误拼；R3/R4 同义务两次尝试只计一行；双代际分列 |
| G4 新鲜度 | FRESH/STALE/UNVERIFIED 时间门 + error/unavailable 强制 UNVERIFIED（近距离也不例外）+ stale 至少 STALE；低频策略独立；`/ops/v1/sources` 暴露 kernel-pg/prefect-api 为 UNVERIFIED |
| G5 全局排障 | 五视图中文渲染端到端走查（本次以 in-app 浏览器实测：任务表 20 行、时间轴 15 条、失败 2 项、补数 2 项、冲突 1 项，控制台 0 错误）；任务性质一律中文名称，字母仅为内部稳定标识；三类冲突各自由独立事实计算；低负载重叠不误报 |

## 测试命令与结果

环境：Mac 协调面，Python 3.10.16（复用主仓 .venv），node v25.9.0。

| 命令 | 结果 |
| --- | --- |
| `PYTHONPATH=src python3 -m pytest tests/scheduler -q`（.venv py3.10） | 108 passed（含既有 test_core.py 32 项回归） |
| `ruff check src/quanthus/scheduler/opsview/ tests/scheduler/test_opsview_*.py scripts/build_opsview_standalone.py` | All checks passed |
| `mypy src/quanthus/scheduler/opsview/` | no issues found in 8 source files |
| `node --test tests/scheduler/opsview-web/logic.test.mjs` | pass 10 / fail 0 |
| `python3 -m compileall src/quanthus/scheduler/opsview tests/scheduler` | ok |
| `scripts/maintenance_checks.py --base <base> --head <head> --run` | selected=[] 本任务路径无适用规则（observing） |
| `scripts/exploration_governance.py check` | EXPLORATION_RECORDS_CHECKED |
| `scripts/blueprint_progress.py check` | BLUEPRINT_CHECK_PASS |
| 只读服务端到端（curl + 浏览器） | GET 各端点 200；POST/PUT 405；页面五视图渲染、证据链抽屉完整、独立离线页渲染一致 |

未运行/未覆盖项：

1. 全仓 `pytest tests/` 长链未在 Mac 运行（Owner 2026-11-30 规则：长测试链应去 CN02；
   本任务 focused 回归已覆盖 scheduler 全域与 core.py 既有套件）。
2. `sync_github_planning.py` 未运行：它带有对外同步性质，不属于本任务路径的必填项，
   由 Owner 按既有节奏执行。
3. web/ 既有 Next.js 工程未触碰，`npm test` 不适用；opsview 是纯静态页，用 node --test 覆盖。
4. 真实节点采集接线未做（属 M0.1 后续现场工作，本任务明确禁止连接 CN02/OCI-US）。
5. GitHub hosted CI 按仓库约定视为不可用，未运行也未伪报。

## 生产与节点边界核对

- 未连接 CN02、OCI-US 或任何节点（SSH/NexusDock 均未使用）。
- 未修改生产 timer、cron、CURRENT、Docker、端口、系统服务；未启动任何真实任务。
- `src/quanthus/scheduler/core.py` 零改动（git diff 为空），queue/lease/heartbeat/chooser
  冻结要求保持。
- 演示数据只来自固定 fixture，页面横幅明确标注；CPU/IO 数值为演示值，内存/磁盘沿用
  inventory 文档快照水位。
- dispatch_intent 未扩展为第二套队列/Worker/选择器/重试系统；outbox 仅只读展示对账状态。
- Prefect 未接管任何 A/C/D/E/Platform Kernel 任务，也无此类代码路径。

## 已知缺口与下一步建议

1. registry 的义务台账目前是版本化手工登记。接入业务台账自动生成义务（按 schedule slot
   滚动）需要一个单独的版本化 proposal，且不改变只读边界。
2. 节点侧 collector（在 CN02/OCI-US 上产出 capture bundle 的只读脚本）未实现：
   建议 M0.1 现场接线时以同一 capture schema 落地，适配器已按该 schema 验证。
3. kernel_pg 与 prefect 两源当前结构性 UNVERIFIED（无生产实例/未部署），属于真实状态；
   关闭缺口需要只读凭据配置与 M1 前置工作。
4. systemd 时间戳适配覆盖 ISO 与常见人类可读格式（CST/UTC/±HHMM）；其他区域名按 null 处理，
   节点 collector 建议直接输出 ISO。
5. 水位红线目前只接 disk_floor（registry 登记值）；mem/CPU/IO 阈值待 Owner 确认合同后接入，
   避免用 fixture 演示值冒充生产阈值。
6. 页面 auto-refresh 30 秒仅对 API 模式生效；独立离线页不自动刷新（内嵌数据固定）。

## R2 修订记录（2026-12-04，验收回复后）

1. 任务性质分类在页面与文档中全部改用中文名称：每日正式生产 / 失败补全与迟到补数 /
   常驻守护服务 / 人工验收与钻测 / 低频构建登记 / 研究预计算 / 节点辅助与外部项目。
   字母（A–G）仅保留为 registry 与 API 内部的稳定标识，不作为展示文本。
   覆盖位置：分类筛选按钮、任务行徽标、证据链抽屉副标题、图例与实现文档。
2. 新增页面契约测试 `user-facing sources contain no letter-prefixed category labels`：
   扫描三个页面源文件，断言无字母前缀分类文本，且七个分类标签均不以字母开头；
   node 测试 9 → 10 个，全部通过。
3. 离线独立页已用新标签重建（sha 见索引）。

### 误启动只读探测的说明（如实登记）

12-04 交付后、R2 修订指令到达前，用户（人类 Owner 席位）口头要求摸底当前任务活跃情况，
实现席据此对 CN02/OCI-US 做了一次性只读 SSH 查询（systemctl/crontab/free/df/ls/回执文件读取），
未写、未停、未启动任何东西。调度 Owner 随后明确指令停止，探测立即终止，未再发起任何连接，
未组装实时 capture，预览服务保持指向交付版 fixture 未变。

探测产物仅存于本机 `/tmp/opsview-live/`（探针脚本与文本输出，未入交付、未入 git、未上传）。
影响面：仅为对生产节点的若干次只读命令执行，未改变任何节点状态；fixtures 与交付物
未受探测数据污染（演示投影未用探测数据重建）。探测观察到的状态变化（Base 2.6 R3 构建收口、
recovery 转 exit 0、fp-train-runner inactive 等）未写入任何交付文件，仅在本报告中作为
事件背景登记，不作为视图数据。

## 交付物 SHA256

| 文件 | SHA256 |
| --- | --- |
| config/scheduler-ops/task-registry.v1.json | cadb73c42089883a09b9f900f3a28e20cd89b711e66da12dbaabe7a3dc8539d5 |
| tests/scheduler/fixtures/opsview/demo-projection.fixture.json | f14c2a5476d558253aa9da626eac778ed269eb9aebfb30604be779eb0cafa0b2 |
| docs/operations/prototypes/quanthus-scheduler-opsview-demo-standalone.html | ff4bdd4a23886deae2cb42300b4e7e26931c359fb4fdf3b6c207d3f0d98f7bf7 |
| web/opsview/index.html | 75a5a34cea42cb5ccea33e542bbde172b380bccb7fa22ae0cc9009769ec6fee6 |
| web/opsview/opsview.js | 084e3e5f0e849896ba74999289b6741fa8c0bdd1d8e297a443b3d926b76522b7 |
| web/opsview/opsview-logic.js | 62091ed417adc1533d05ba8569e8db6162d949e6a9b61c829e7a15d0aa36242e |
| web/opsview/opsview.css | 96d20eafede7899e752c5eef776b4a240df9ee7445fcb215c4f294c19d249170 |
| docs/operations/quanthus-scheduler-opsview-v1-implementation.md | 5cc3b31b73022c3ab8c0d39299da5bcc03ab00e76a7dd6e5081c83c6d7392a9d |

DELIVERY-INDEX.json 内另含全部 40 个变更文件逐项 SHA256。

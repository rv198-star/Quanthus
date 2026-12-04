# CN01 Daily 发布同步父子任务合同 v1

Work item: #788（父项 #786）。合同版本 `cn01-daily-sync-contract-20261204-v1`。
Design status: approved-contract-draft（待调度模块 Owner 审计）；Delivery gate: blocked（activation_mode 固定 `contract_only`）。

机器可读锚点：

- `config/schedules/cn01_daily_sync.v1.json` — 父任务登记、trigger/cutoff/resource/retry/lease/state_root/receipt_root/notification policy。
- `config/pipelines/cn01_daily_publish.v1.json` — 共同输入门、四个目标的输入/输出/冻结与未冻结边界。
- `config/schemas/cn01-daily-sync.v1.json` — JOB.json、target receipt、transport receipt、deployment receipt 与输入标记的最小结构合同。
- `ops/systemd/quanthus-cn01-daily-sync@.service.example`、`ops/systemd/quanthus-cn01-daily-sync.timer.example` — 惰性仓库模板，离线校验由 `scripts/validate_cn01_daily_sync_contract.py` 与 `tests/unit/test_cn01_daily_sync_contract.py` 覆盖。

目标命名映射：#788 原文的 oci_us_mirror、s3_daily_backup、mail_summary 与 GDrive 状态槽位，按 2026-12-04 最新范围落定为本合同的 oci_us_daily_sync、s3_daily_backup、daily_delivery_mail 与 gdrive_daily_backup（disabled/BLOCKED）；语义一一对应，GDrive 从不展开的状态槽位落实为 disabled 目标槽位。

## 1. 版本源与唯一权威

Quanthus Git 仓库是 schedule、pipeline、schema、模板与本文档的唯一版本源。节点上的 unit 文件、环境文件和渲染产物都是下游副本，由各自部署专项持有；本合同修订不安装、不启用、不修改任何节点文件。systemd 模板渲染入口沿用仓库既有约定：unit 模板存放于 `ops/systemd/`，渲染产出以 deployment receipt 绑定 `rendered_sha256` 与本合同 `contract_revision`；离线渲染检查在仓库内用 `git diff --check` 与模板文件清单核对完成，本合同修订只新增惰性仓库模板 `ops/systemd/quanthus-cn01-daily-sync@.service.example` 与 `ops/systemd/quanthus-cn01-daily-sync.timer.example`：二者不安装、不启用、带 `ConditionPathExists=/etc/quanthus/cn01-daily-sync-enabled` 默认关闭门；service 固定 `ExecStart=/bin/false`（contract_only 无 runner），timer 不冻结任何 OnCalendar（同步父任务由上游终态事件驱动，墙钟不是授权）。模板内注释绑定本合同 `contract_revision` 与 deployment receipt 的 `rendered_sha256`；任何渲染落地都属于单独 activation 专项。既有生产 timer（cn02-p10-daily.timer、cn02-archive.timer、oci-dwd-daily-sync.timer 等）一字未改。

## 2. 权责边界

调度 Owner 管理注册、lease、receipt schema、模板和告警去重。P10、OCI/Base、S3、GDrive 各 Owner 保留本地执行、权限和发布授权。本合同不产生跨 Owner 的执行授权：合同字段冻结不等于部署，deployment receipt 在 `contract_only` 下为空集。

## 3. 上游现场事实（2026-12-04 运营报告，未经仓库复核）

以下事实按运营报告登记，证据等级为 `operator_reported_node_facts_not_repo_verified`；它们解释输入门设计，不宣称本轮已复核节点：

- `cn02-p10-daily.timer` 17:30 Asia/Shanghai 触发 `cn02-p10-container@daily.service`；同一 pipeline image 完成采集、ODS/DWD 校验、封存和 terminal event。
- Daily/recovery 终态后由同一 pipeline image 用 `/srv/agentdock/.config/quanthus-p10/operational-mail.env` 的 Resend 配置发 operational mail；没有独立 mail daemon。邮件失败保留事件；mail-only retry 不重新采集。
- `cn02-archive.timer` 每小时 :25（`RandomizedDelaySec=300`、`Persistent=true`）触发 `cn02-archive.service` 执行 `/usr/local/libexec/quanthus-daily-archive.py`：要求 READY+receipt.json，打包 `<date>.tar.zst`，上传 OCI staging `/srv/gdrive-staging/cn02-daily-nov/`，远端 stat 比对字节数，done marker 后清理 outbox；现有 lock/幂等/size 校验，但没有 manifest/SHA 级目标回执。
- `astock-evidence-sync.timer` 是独立证据链，排除在 Daily 产品同步之外，不注册为本合同任何目标。

## 4. 共同输入门（fail-closed）

共同输入根为 `/srv/quanthus/data/daily/<market_date>/<release_id>/`。消费前必须同时满足：READY 存在且最后写入；manifest.json 可解析并与登记 SHA256 一致；SHA256SUMS 覆盖全部 payload artifact 且逐项校验通过；receipt.json（上游发布方 terminal receipt）存在；`/srv/quanthus/data/daily/CURRENT.json` 只读指针的 market_date/release_id/manifest_sha256 与登记值一致。任一缺失、不可读、不匹配或摘要冲突即 fail closed：零消费、零传输、零成功通知。本合同永不写 CURRENT.json。输入根是冻结接口，本仓库尚无其发布方实现，合同不宣称该路径已存在数据。

父任务注册时冻结 market_date、release_id、source manifest SHA256 与 business obligation 引用；已注册 job 不接受同日替换或重指，更正发布是新的注册。墙钟不是授权来源，本轮未冻结墙钟截止（`wall_clock_deadline: null`）。

## 5. 父任务与派生状态

父 unit：`cn01-daily-sync/<market_date>`；子 unit：`cn01-daily-sync/<market_date>/<target_id>`。幂等键为确定性的 `cn01-daily-sync/<market_date>/<release_id>/<target_id>`，重试只递增 attempt 序号、不新建业务义务。lease、attempt、幂等键沿用既有平台合同，本合同只冻结字段值（lease_seconds=900、renew_seconds=300、并发 1），本轮不写任何真实 lease。

JOB.json 是运行证据与聚合视图，不是第二本业务状态账：父状态一律由子 target receipt 派生（pending/running/completed/partial/blocked/failed，枚举见 schedule 配置），JOB.json 不得作为业务事实的写入目标。disabled 目标永不终态、永不通过、也永不阻断其他目标。

## 6. 目标合同

### 6.1 oci_us_daily_sync

本轮只冻结 source manifest 绑定与结构化 verification 接口字段；物理目录、挂载/传输机制、节点部署和 OCI 本地路径全部另开专项，合同不宣称已部署。verification 接口必填字段：`method`（`sha256_recheck|byte_compare|remote_manifest_readback`）、`manifest_sha256_match`、`files_verified`、`bytes_verified`、`verified_at`、`passed`。成员为 null 或对象缺省表示未部署/未运行，任何读取方不得解释为成功；仅 `byte_compare`（对应既有 hourly archive 链做法）不构成 manifest 级验证。既有 CN01→OCI DWD 同步 runbook（`docs/operations/cn01-oci-dwd-sync.md`）的 READY-last、先验证后安装、同日不可变、摘要冲突 fail-closed 模式是设计参照，不是部署授权。

### 6.2 s3_daily_backup

归档逻辑根固定 `backups/quanthus-daily/`，对象键模板 `backups/quanthus-daily/<yyyy_mm>/<market_date>/<release-artifact>`，每个不可变 release artifact 一个对象，保留月/日层级；禁止平铺 manifest-sha 结构。对象 write-once，键已存在且 SHA256 不同即 fail-closed、永不覆盖。`bucket/endpoint/region/encryption/credential_ref` 未冻结，必须保持 null：任一非空占位符即合同违例；全 null 时目标 BLOCKED/config_unfrozen——零上传、零重试、零可消费指针。已观察示例 `/data/rustfs/backups/quanthus-daily/2026-12/2026-12-03/2026-12-03T093003967756Z.tar.zst`（运营报告的精确路径，未经仓库复核）仅用于说明层级，不是部署目标、不是授权、不是可消费指针。

### 6.3 gdrive_daily_backup

`enabled=false`、`passive_readonly`、`BLOCKED_EXTERNAL_CAPACITY`：不申请 lease、不触发重试、不执行上传；不得阻断 CN01 READY 发布、OCI 镜像、S3 备份或邮件汇总；不得写成成功。既有槽位即第 3 节的 hourly archive 链：它上传 OCI staging `/srv/gdrive-staging/cn02-daily-nov/` 且有 lock/幂等/size 校验，但缺 manifest/SHA 级目标回执；本合同只登记并保留该被动状态，不展开。

### 6.4 daily_delivery_mail

只消费 target receipts 与上游 terminal event，不重读、不重新采集行情。类别：`required`（父终态汇总：completed/partial/blocked/failed）与 `deferred`（信息性重复、恢复跟进通知）；父完成要求 required 类达到 delivered，deferred 失败只记录、不阻断父。传输状态三态分离：`submitted_unverified`/`delivered`/`failed`。 `submitted_unverified` 不自动升格 delivered、不盲目重发，只能由运营对账或可验证投递证据推进。dedup 键 `<event_class>/<market_date>/<release_id>/<target_id>/<manifest_sha256>`：同键重试不得产生第二封已接受邮件。mail-only retry 复用已持久化的 terminal event 与 receipts，绝不重跑采集或备份目标。

## 7. 状态与 fail-closed 规则汇总

- 输入门失败：零消费、零传输、零成功通知，父状态 blocked。
- S3 未冻结：BLOCKED/config_unfrozen，零上传、零重试、零可消费指针。
- OCI 未部署：verification 字段保持 null/缺省，任何状态不得写成已部署或已通过。
- GDrive：disabled 槽位不参与终结判定，不阻断其他目标，不写成成功。
- lease 过期：attempt 置 stale，仅允许同一幂等键下恰好一个后继 attempt 继续，原证据不改写。
- 重试边界：仅传输/验证失败类可按各目标 budget 重试；config_unfrozen、input_gate_failure、lease_stale 不可重试。
- `contract_only` 下 deployment receipt 为空集；出现 installed=true 即合同违例。

## 8. 本轮交付与未覆盖项

本轮只交付上述版本化合同与离线校验。未覆盖：OCI-US 物理目录/挂载/部署/本地路径专项；S3 bucket/endpoint/region/encryption/credential_ref 冻结专项；GDrive 容量与 activation 专项；墙钟截止与告警阈值的取值冻结；共同输入根 `/srv/quanthus/data/daily/` 的发布方实现；systemd 目标 unit 的运行器与 OnCalendar 取值（本轮模板惰性，activation 专项以新合同修订替换 ExecStart 并决定是否引入日历触发）。

# P12 消费取证记录与 sidecar 接线生产部署说明（文档件，未执行）

Task #726 / 派工轮 726-receipt-output-dev1-succ5-r1。本文档只说明生产启用
所需变更及事实来源；本次交付未在 CN02 做任何实际变更。

## 一、需要变更什么

### 1. systemd drop-in 增加证据目录写权限

现有 unit `ops/systemd/quanthus-p12-daily.service` 使用 `ProtectSystem=strict`，
只放行 `ReadWritePaths=/var/lib/quanthus-p12-isolated`（事实来源：unit 文件
`[Service]` 段）。生产启用取证输出时，需为服务添加 drop-in，例如
`/etc/systemd/system/quanthus-p12-daily.service.d/consumer-evidence.conf`：

```ini
[Service]
ReadWritePaths=/var/lib/quanthus-p12-isolated /srv/agentdock/quanthus-ops/p12-consumer-evidence
Environment=QUANTHUS_P12_EVIDENCE_DIR=/srv/agentdock/quanthus-ops/p12-consumer-evidence
Environment=QUANTHUS_P12_SIDECAR_ROOT=<P10 发布闭包确定的 sidecar 产品根>
```

`ReadWritePaths` 在 drop-in 中整体替换而非追加，因此必须同时保留原 state
目录路径。

### 2. 证据目录创建为 agentdock 组可写

unit 已带 `SupplementaryGroups=agentdock`（事实来源：unit 文件注释「agentdock
group grants read access to the P10 forward-calendar product root」及该配置行），
运行身份因此持有 agentdock 组。证据目录需组可写、文件落盘后即组可读，例如：

```bash
install -d -o root -g agentdock -m 2770 /srv/agentdock/quanthus-ops/p12-consumer-evidence
```

2770 的 setgid 位让运行身份写入的文件继承 agentdock 组；服务 `UMask=0077`
（事实来源：unit 文件）下程序已显式将证据文件 chmod 0640、新建目录 chmod 0750
（事实来源：`src/quanthus/p12_daily/consumer_evidence.py` 的
`EVIDENCE_FILE_MODE`/`EVIDENCE_DIR_MODE`），普通授权身份经 agentdock 组即可读，
无需 sudo，也不放开 world 权限。

### 3. sidecar 产品根路径随 P10 发布闭包最终布局确定

sidecar 冻结合同 v1（`/Users/william/Documents/Codex/2026-11-24/quanthus-p10-daily-sidecar-v1/SPEC.v1.md`
SHA256 b072a68a…）目前规格状态为 `FROZEN_SPEC_CANDIDATE_NOT_DEPLOYED`（事实来源：
同目录 `contract.v1.json` 的 `status` 字段），生产 publisher 未实现、真实产品根
最终布局由 P10 发布闭包确定（事实来源：协调评估
`artifacts/p12/experience-20261120/coordination/receipts/726-consumer-receipt-path-assessment-succ5/ASSESSMENT.json`
「no P10 purpose-bound publication/visibility/revision channel readable on CN02 today；
/srv/agentdock/quanthus-ops/p10-sidecar-726-184b4c5c is an empty git worktree placeholder」）。
因此本文档不写死具体根路径；drop-in 中的 `QUANTHUS_P12_SIDECAR_ROOT` 必须在 P10
发布闭包给出正式布局后再填。

P12 侧解析行为已按合同 v1 实现：产品根为一目录 append-only v1 事件记录，
解析同一交易日、同一用途（默认 `production_daily`）的修订链唯一终端，解析不到
走既有 fail-closed input-blocked 路径（事实来源：`src/quanthus/p12_daily/consumer_sidecar.py`
的 `resolve_sidecar_record`）。

## 二、行为与失败语义

- wrapper（`ops/bin/p12-daily-run`）读取 `QUANTHUS_P12_SIDECAR_ROOT` /
  `QUANTHUS_P12_EVIDENCE_DIR`。sidecar 根缺失或不是目录时走共享
  input-blocked 收据路径（与 DATES.json 解析失败同一失败语义）；证据目录
  缺失时只省略当次取证输出并在 stderr 明示，不阻断当日作业。
- 每个状态的 run receipt（PUBLISHED / ALREADY_PUBLISHED / INPUT_BLOCKED /
  FAILED / PRECHECK）落盘后，作业向证据目录原子写一份
  `quanthus.p12.consumer-evidence-record.v1`（tmp+fsync+rename）。记录只绑定
  run_id、用途、交易日、固定清单与成员摘要、原回执文件 sha256、处理状态、
  逐成员三时钟原值与具名缺项；预检/阻断/缺时钟按实际状态原样记录，不回填。
- 显式 `--sidecar` 与 `--sidecar-root` 同时使用按互斥 input-blocked 处理；
  两者都未配置时作业行为与接线前完全一致。

## 三、不在本次范围

- 未在 CN02 做任何实际变更（未建目录、未写 drop-in、未改 unit）；
- 未实现 P10 publisher 侧；生产 sidecar 根与首发组合语义树另沿既有版本程序；
- 未改动 8792、PIT、阈值、P6。

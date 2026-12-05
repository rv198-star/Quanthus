# Pulse API 与 CLI 契约

**Design status:** approved for the Pulse shadow package

**Delivery gate:** open for loopback use, production exposure remains separately gated

CLI 与 HTTP API 都调用 `quanthus.pulse.run()`，不维护第二套 provider 采集逻辑。

## CLI

```bash
pulse-cli run \
  --config /srv/quanthus/config/pipelines/pulse.v1.json \
  --secrets /srv/quanthus/config/secrets/vendor-keys.json \
  --work-root /srv/quanthus/work \
  --job-id <UTC timestamp-purpose-revision> \
  --since <UTC YYYYMMDDHHMMSS> \
  --until <UTC YYYYMMDDHHMMSS>
```

CLI 会把作业写入 `/srv/quanthus/work/<job-id>/`，并输出 JSON 结果摘要。密钥只从共享 secrets registry 读取。

## HTTP API

默认监听 loopback `127.0.0.1:8091`。Docker compose 仅把该端口映射到本机。

### `GET /health`

返回服务进程可响应状态。

```json
{"service":"pulse","schema":"pulse.v1","status":"healthy"}
```

### `GET /ready`

检查 Pulse 配置和共享 secrets registry 是否可读，并返回 provider 是否已登记。缺少单一 provider 时服务可报告 ready，作业会为该来源写具名 `UNAVAILABLE`。

### `POST /v1/runs`

请求体：

```json
{
  "job_id": "20261205T120000Z-pulse-a1b2c3d4",
  "since": "20261205000000",
  "until": "20261205120000"
}
```

`job_id` 只允许字母、数字、点、下划线和短横线，输出路径始终解析为 `/srv/quanthus/work/<job-id>/`。运行期间同一服务只允许一个作业，重复请求返回 HTTP 409。

成功响应包含 `status`、`schema`、`record_count`、`records_sha256`、`source_status`、`job_id` 和 `output`。每个来源状态保留 HTTP 状态、记录数、原始响应 SHA 和错误原因。请求 URL 中的 `token` 和 `apikey` 只在实际请求中存在，manifest 和回执统一脱敏。记录可带 `sector`、`event_types`、`market_indicators`、`event_link_role` 和 `event_cluster_keys`，供 P11 做竞争方向与事件簇判断。

## 容器

`ops/pulse/Dockerfile` 和 `ops/pulse/compose.yaml` 提供同一 CLI/API 镜像。容器通过只读挂载读取 `/srv/quanthus/config/secrets/vendor-keys.json`，使用 `/srv/quanthus/work/` 写作业，`/srv/quanthus/run/pulse/` 保存运行状态，`/srv/quanthus/logs/pulse/` 保存日志，`/srv/quanthus/receipts/pulse/` 保存回执。

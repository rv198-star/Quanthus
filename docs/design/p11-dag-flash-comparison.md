# P11 DAG 与 DeepSeek 4.1 Flash 对照工程

**状态：** `SHADOW_ONLY / HARNESS_STARTED`

这条工程线只读同一份冻结输入，定位 5+1 卡片质量问题出现于供数、确定性路由、事件簇或卡位晋升的哪一步。它不修改 DAG 规则、正式 CARD、SEALED、PUBLICATION、CURRENT、timer 或邮件。

## 固定步骤

1. `scripts/p11_dag_flash_compare.py freeze` 生成 `FROZEN-INPUT.jsonl` 和去除 DAG 标签后的 `FLASH-INPUT.jsonl`。两份文件绑定同一输入摘要，Flash 输入只保留标题、正文、来源和时间等事实字段。
2. 现行 DAG 原样输出 route ledger、clusters 和 5+1 cards。当前比较器把它们作为只读输入。
3. DeepSeek 4.1 Flash 读取 `FLASH-INPUT.jsonl`，返回 `p11.flash-screen.v1` 集群。调用方需保存 prompt、response、provider/model、usage、elapsed 和重试记录。
4. `compare` 生成 `EVENT-COMPARISON-TABLE.jsonl`、`EVENT-COMPARISON-TABLE.json`、`REVERSE-DAG-ONLY.json`、`RESULT.json` 和 `SHA256SUMS`。

## 四类分歧

| 分类 | 诊断方向 |
| --- | --- |
| `MATCHED_AND_CARDED` | 两边识别且 DAG 已入卡 |
| `MATCHED_BUT_NOT_CARDED` | DAG 识别但卡位晋升或排序丢失 |
| `ROUTED_LOW_VALUE` | DAG 在路由阶段判低价值或短路 |
| `NOT_IN_INPUT` | Flash 发现的事件不在冻结输入，回到 P10 覆盖检查 |

反向的 DAG 已入卡、Flash 未标记事件单独写入 `REVERSE-DAG-ONLY.json`，避免把它混入四类分歧。

## 当前状态

比较器和冻结输入骨架已落地，单元测试覆盖标签剥离、四类分歧和反向检查。真实窗口需要 P11 提供固定 `FROZEN-INPUT.jsonl`、DAG route ledger 和实际 Flash 响应后运行。结果根目录按 CN02 的 `/srv/quanthus/work/<job-id>/` 规范创建，`production_mutation=false`。

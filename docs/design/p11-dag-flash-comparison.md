# P11 DAG 与 DeepSeek 4.1 Flash 对照工程

**状态：** `SHADOW_ONLY / HARNESS_STARTED`

这条工程线只读同一份冻结输入，定位 5+1 卡片质量问题出现于供数、确定性路由、事件簇或卡位晋升的哪一步。它不修改 DAG 规则、正式 CARD、SEALED、PUBLICATION、CURRENT、timer 或邮件。

## 固定步骤

1. `scripts/p11_dag_flash_compare.py freeze` 必须接收一份包含 `result_date`、实际决策截点、SEALED/INPUTS/MATTERS/BRIEF-CARDS 绑定和批次 SHA 的 binding JSON，生成 `FROZEN-INPUT.jsonl` 和去除 DAG 标签后的 `FLASH-INPUT.jsonl`。截止绑定摘要进入 `RUN-MANIFEST.json`，不再只写一个 cutoff 字符串。
2. 现行 DAG 原样输出 route ledger、clusters 和 5+1 cards。比较器从实际簇成员和卡片成员判定入卡，不读取 `PROMOTE` 标签替代卡片事实。
3. `scripts/p11_flash_screen.py` 通过已验证的 Chat Completions 影子入口读取 `FLASH-INPUT.jsonl`，固定使用 `deepseek-v4.1-flash`，关闭工具和外部搜索，按固定批次返回 `p11.flash-screen.v1` 集群。系统指令要求只筛选有实质市场、宏观或行业影响的事件，普通行情和转载不凑数，没有重要事件时返回空集。作业保存 prompt 摘要、response、provider/model、usage、elapsed、缺答和重试记录。
4. `compare` 接受逐批 `FLASH-RESPONSE.jsonl`，只展开 `ANSWERED` 批次。批内簇号保留批次前缀，跨批按成员事件证据合并。失败/缺答批次写入 `FLASH-BATCH-STATUS.json`，不计为 Flash 漏选。最终生成 `EVENT-COMPARISON-TABLE.jsonl`、`EVENT-COMPARISON-TABLE.json`、`REVERSE-DAG-ONLY.json`、`SUPPLY-GAPS.json`、`RESULT.json` 和 `SHA256SUMS`。

## 四类分歧

| 分类 | 诊断方向 |
| --- | --- |
| `MATCHED_AND_CARDED` | 两边识别且 DAG 已入卡 |
| `MATCHED_BUT_NOT_CARDED` | DAG 识别但卡位晋升或排序丢失 |
| `ROUTED_LOW_VALUE` | DAG 在路由阶段判低价值或短路 |
| `NOT_IN_INPUT` | Flash 引用的 ID 不在冻结输入，记录为无效引用 |
| `LINK_EVIDENCE_MISSING` | 冻结输入中存在事件，但没有可核对的 DAG route/cluster/card 链路 |

反向的 DAG 已入卡、Flash 未标记事件按簇写入 `REVERSE-DAG-ONLY.json`。同窗独立参考事件清单通过 `--reference` 输入，只有它才能产生 `SUPPLY-GAPS.json`。`NOT_IN_INPUT` 不计作供数漏项。普通池、明确过滤、入簇未入卡和链路缺证分别保留在 `dag_states`。

## 当前状态

比较器和冻结输入骨架已落地，离线端到端回归覆盖两批成功、局部同名簇号分开、第三批失败不计漏选。真实窗口需要 P11 提供固定 `FROZEN-INPUT.jsonl`、DAG route ledger 和最终 SEALED 绑定后运行。结果根目录按 CN02 的 `/srv/quanthus/work/<job-id>/` 规范创建，`production_mutation=false`。Chat Completions canary 已在 CN02 返回 200，Decision API 不参与 B 路。

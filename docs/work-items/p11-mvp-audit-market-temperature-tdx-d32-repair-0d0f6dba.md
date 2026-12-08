# P11 行情 TDX D32 修补版独立复审

## 结论

**FAIL（第二轮独立复审）**。按连续两轮审计失败停线，D32 修补路线不再开第三轮实现。

固定对象：

- 实现闭包：`0d0f6dba9eb481fd5982af8abd0cc77a93c4d5c3`
- 实现 tree：`22729ef625fbba2b42504c994c963dc45debff3d`
- 交付头：`a44ccbbdf16a37a25f242568a74246d0ebd5b011`
- 交付 tree：`ab80834afdc7a2972bcb731d57b6548c99f3844f`
- R5 回退：`b12df522f4fc0ed8328feb03f1a458094cc12ad7` / tree `7502edef205dd9548b35e0a77b951752dbd82669`

审计在 CN02 隔离目录 `/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/audit.HvTwRixz/` 完成。Mac 未运行项目代码；未改候选、生产、cron、Astock、P10、CURRENT、SEALED 或 SESSION。

## 阻断项

### 1. 记录文档不是单次读取绑定，仍有 TOCTOU

`load_astock_tdx_records()` 先用 `read_json(document_path)` 解析记录，随后再用另一次 `read_bytes()` 计算 `records_sha256`。摘要并不绑定实际送入聚合的那一版字节。

确定性反例在两次读取之间替换文件：第一次提供篡改记录，第二次提供回执绑定的原文件，候选仍接受。篡改后的成交额为 `1556441761611.65` 元，绑定文件摘要为 `5cf22fb43b6e1c7b8e58916c61fbfe110518765efea4950e1974930b9e4e3cad`，被解析的篡改摘要为 `fd85bab176d5cc126499444077e6d648902d54232bf6979802334cb608984a9c`。

- 证据：`race-bytes-binding.json`
- SHA256：`a40e6fa3272a31023504143539ba72b23cc7e7b7fe6940bfb82af9c478c4ff73`

### 2. 五只固定宽基的身份没有锁定

合同加载只校验 `broad_indexes` 长度为 5、`required_index_count` 为 5，没有校验五个固定证券身份。

- 五个重复的 `sh.000001` 被合同加载接受并写出封存成员，只有下游消费端拒绝。
- 证券集合 `sh.000001`、`sh.000300`、`sh.600000`、`sh.601000`、`sh.603000` 被生产端和消费端整体接受。

证据：

- `five-fixed-identity-contract-gap.json`，SHA256 `fcd814275eaff2857da708f5afc3d0d0be587626946f84e9929b248cff8f5aa7`
- `five-fixed-identity-wrong-set.json`，SHA256 `1a25e141f6f8b6ef7d646cace3f591581d99c5ba4418b59423ca91a85e10dd78`

## 已通过项

- R5 无行情路径字节等价：候选与 R5 的 DRAFT 均为 `17d67fd5c5bcc50758d191393253572b830e66d6597d6a944ba311a6a89e802f`，PACKAGE 均为 `c5aad05c503b0855853da971ed3b8aeb80552cf07ab3cc51c2002ab162ae60ad`。
- 经正式 Astock launcher 独立运行 0.9.12 adapter；真实 12-08 包摘要为 `b2e9f0785b27b344f469277ff1aa304979af90942163fea16e9503f6540adf6f`。
- 真实行情事实逐字节复现，SHA256 `b366e406d9bd4a703fb69b6d7bf50725c5852239fa10e56896734664c358ab83`：沪深 5,225 行、5,223 有价，涨 4,882、跌 306、平 35，成交额 `1,557,138,509,913.65` 元，五只宽基齐全。
- 正式 `operator_mail.build` 在模拟 12-09 封存输入上正确显示真实 12-08 行情；错日、迟到、损坏、缺成员和 SESSION 绑定失败均只降级市场温度卡，新闻面与无行情基线一致。证据：`formal-build-results-12-09.json`，SHA256 `05845f4b8623b5f005821a45e13118d7fcbb4b28fd66787c5ad4bfb55aad390f`。
- 静态记录篡改、raw SHA 篡改和 receipt 缺失均 fail-closed。证据：`receipt-binding-cases.json`，SHA256 `bf9d58b718ffcf6d8d4631d4291bd19237e5bda18438558427601aed12c8f90d`。
- 测试：facts `23/23`、operator/resend `24/24`、sentiment 全套 `309/309` 通过；compileall 通过；维护检查 selected/executed 为空。
- 全仓 pytest：候选与 R5 均为 147 个既有收集错误、6 skipped，错误清单逐项相同；`make check` 两侧均因隔离副本没有 `origin/main` 在执行前停止，compile 段通过。

另一个残余观察不追加为第三项阻断：同时修改记录和 `ADAPTER-RECEIPT.json` 的 `received_at`、`records_sha256` 可被接受，因为 receipt 是未签名 JSON。该事实已保留，供生产信任边界评审。

## 产物

- `AUDIT-RESULTS.json`：`92e7442d0738d0eb0c27064a08176be57cfdc3e884c3760215233820996e0866`
- `AUDIT-HASHES.json`：`a53b23aaf487a783d2d8596f80288044c930caa809fe426044678081f15cf157`

剩余缺口仅为上述两项阻断；本版未进入生产集成、定时任务、跨节点传送、真实发送或上线批准。

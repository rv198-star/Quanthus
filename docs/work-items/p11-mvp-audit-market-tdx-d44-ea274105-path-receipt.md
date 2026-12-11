# P11 D44 路径修正独立只读复核回执（第 45 条状态账证据）

状态：AUDITED_2026-12-11-D44-PATH，结论：PASS（窄范围路径证据补记，不重评功能 PASS 本身）。
复核席：R6 原独立审计席。范围：只读核对，不改实现、生产或任何文件，未重跑 dryrun，零节点写入。

## 复核对象与绑定

- 候选：codex/p11-mvp-market-tdx-d44-20261211 系，commit ea27410585dfe680c24197a832bc804767b4fa15，tree 560b317cf8de51d398638263ce76932fc3213a23。
- 固定树实物：/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/fixed-tree/repo（实际存在，git 工作树干净，porcelain 计数 0）。
- 两份最终 manifest：/srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/dryrun/final-positive-replay-20261209/DRYRUN-MANIFEST.json 与 .../final-negative-original-window-20261211/DRYRUN-MANIFEST.json。

## 逐项复核结果

1. candidate.repo 路径与固定树：两份 manifest 的 candidate.repo 均为 /srv/quanthus/work/p11-mvp-market-tdx-d44-20261211/fixed-tree/repo，与现场实际路径一致；现场 git rev-parse HEAD=ea27410585dfe680c24197a832bc804767b4fa15、HEAD^{tree}=560b317cf8de51d398638263ce76932fc3213a23，与两份 manifest 的 candidate.commit/tree 精确一致。

2. manifest SHA256：
   - 正例 final-positive-replay-20261209：e37cfcdb7231ca033666e153f8093d1d2f269c6f74cd6977f16b319a8f31edf2（实测一致）。
   - 负例 final-negative-original-window-20261211：6ffd0a14ff3a2e80df920bb681bc9905699f16a0ab40564ad6876f6a079b7d4f（实测一致）。

3. 状态与输出摘要：
   - 正例 READY：binding_status=READY、card_status=READY；市场温度卡显示 TDX 日包 2026-12-08 沪深上涨 4882 家、下跌 306 家、成交额约 15571 亿元。
   - 负例 UNAVAILABLE：card_status=UNAVAILABLE、market_file_present=false、market_member_sha256=null；12-10 包实际 2026-12-11 13:06 北京时间到达，晚于 09:25 决策截止，市场温度单独降级。
   - sender_invoked=false 两份一致；dryrun 目录全域 find TRANSPORT-RECEIPT.json 计数为 0，无传输回执实物。
   - 既有输出摘要逐字节复核未变：正例 EMAIL-DRAFT sha256 93f92484ac3d8cdf0985de0793813c88d6a0bb4c6f813d577ae9b4b2b29f736d、EMAIL-PACKAGE 2704ef96e71733e9575dfa249ddeb1b31282c672dbe45f557707cfbd9f8c3e5b；负例 EMAIL-DRAFT 7280e00e7de5c19acec087523e77842c8d89e7dd07d4940f0167748d21cbbf7f、EMAIL-PACKAGE 7bce28af4d8b11b9ee8b068b2abc82dfe0f8e969334b1dca66a0087f20e0a248，与各自 manifest build_output 一致。

4. 生产未变：
   - /srv/quanthus/p11-daily/CODE-REVISION=5deb9bf655e793c762e8fdde4bf86da743a76487（D29），git 头 5deb9bf 一致。
   - crontab P11 三行原样（*/5 8-23 rolling、*/5 0-9 rolling、09:29 seal）。
   - 生产 2026-12-11 SEALED.json sha256=efe97888913ea5fecfeac7de344b328e2f07f57264a25436eac053aed7f3e1fe，与负例 manifest production_input.sealed_sha256_before_strip 一致，证明负例是对生产真实封存的隔离复制而非改写产物。

## 边界声明

本回执仅核已有功能 PASS 报告的路径证据（candidate.repo、manifest SHA、输出摘要、生产未变），不重新评定功能正确性本身；未执行 dryrun 重跑，未联系其他会话。

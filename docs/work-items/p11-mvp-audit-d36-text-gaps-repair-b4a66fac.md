# P11 第 36 条正文缺口返修独立复审 b4a66fac

2026-12-09（北京时间）· **总体结论：FAIL。** 返修正确撤回了首轮“删除所有‘的/了’”的误并规则，影响对象证据也通过受控正式构建证明可用；但第 36 条要求的跨文档重述合并仍未完成，12-09 正式输入上的可见日报与 D29 逐字节相同，车规芯片两条改写仍各占一项，优先的新能源事件也未进入固定卡。当前不能提交 Owner 上线批准包。

接收者：PM 会话。本轮只做 CN02 隔离复核和正式入口无发送构建，未改生产、cron、邮件发送、新闻或行情采集、Astock、P10、CURRENT、main 或共享文件；未联系 Owner 或其他会话。

## 固定对象与绑定

| 对象 | commit | tree | 核对 |
| --- | --- | --- | --- |
| 交付头 `codex/p11-d36-text-gaps` | `b4a66fac7978316cd4d84bcf91b1cb57daffc599` | `fd76be4847f13d3aa39712756230f3021b267083` | CN02 精确检出，工作树干净 |
| 实现闭包 | `c040dc2730a745bd9c7dc7a1b92654f6df75a49a` | `1eff7186c42ff21f966ae69e58240d78e3ce72ed` | 交付头的直接父提交 |
| D29 基线 | `5deb9bf655e793c762e8fdde4bf86da743a76487` | `6e19a8d1942f23ecf1f233b2648fc23dfd05eabf` | 候选祖先，精确检出干净 |
| 首轮审计 | `cc750583f37f9b41c29970e356a1422f2c70068a` | `9d6fe7e4af02aeaec4337bf43d7e052ebfdd86b6` | 本席审计分支起点 |

- 交付头相对实现闭包只改了 `docs/work-items/p11-mvp-d36-text-gaps-delivery.md`，`src/config/scripts/tests` 零差异。
- 候选相对 D29 只改五个路径：
  - `config/sentiment/daily-eval/operator_mail.py`
  - `src/quanthus/sentiment/global_projection.py`
  - 两份聚焦测试
  - 交付记录
- 候选源文件 SHA256：
  - `global_projection.py`：`54fe8dea1c0bef6caeacfc9678d2f3565bade48e94d3d436538b374fd241d9bb`
  - `operator_mail.py`：`b2d6bc8d2ccebb072f22001e3fae0a562b70f93f6e47e4587928de9d4699f7c5`
- D29 对应 SHA256：
  - `global_projection.py`：`43148c8538b4d4f3e4eba71f506655195160de383768170be8e7121dda20fd1b`
  - `operator_mail.py`：`4a3623833bc33f755069855f4bb5afd20f8773b3c79f6025703818cb95293f2d`
- 绑定机读证据：`BINDINGS.json`，SHA256 `884fcd9445447461f2cd80698bb49a92a8629c4abc91fc313dcfae1211e36024`。

固定对象已闭合，首轮审计指出的实现 tree 误报在本轮关闭。

## 执行边界

- 执行节点：CN02；Python `3.10.12`，pytest `6.2.5`。
- SSH：`BatchMode=yes`、`StrictHostKeyChecking=yes`。
- 证据根：`/srv/quanthus/work/p11-mvp-audit-d36-text-gaps-repair-20261209/`。
- 正式输入只用 12-09 已封存包。没有读取、展示或评估 12-10 输入；没有执行新交易日验证。
- 12-09 `SEALED.json` SHA256：`c5a7d2a0137125c520cadc5def0f1f339175ba890833f97b3f0c8d163b37e592`。
- 12-09 `control/2026-12-09.json` SHA256：`280041ccf736753d0cc1a4d936009dd717aeb0d4f2e1c4db6d8c23e14f9b0cd1`。
- 生产前后只读快照一致：
  - CODE-REVISION 仍为 D29 `5deb9bf655e793c762e8fdde4bf86da743a76487`；
  - crontab SHA256 仍为 `dee2023d19d2823e8033b85d9df32f066985df82dc2e748bd774167ef879bc2c`；
  - 12-09 SEALED 与 control 摘要前后均未变化。

## 12-09 真实封存对照

候选与 D29 都通过正式 `operator_mail.py` CLI，在同一 SEALED、同一 control、同一主题族与 watchlist 上无发送构建。

| 版本 | EMAIL-DRAFT SHA256 | EMAIL-PACKAGE SHA256 |
| --- | --- | --- |
| D29 `5deb9bf6` | `a08c7324dc0a0d92ace3289be9ebbf955e04be9cbfdc160c0e4c58680a5ad7b6` | `bb45499fd5412bafaeab15950baba9098d0bc8bad9badc0bc4f3b1e8ca55985f` |
| 候选 `b4a66fac` | `a08c7324dc0a0d92ace3289be9ebbf955e04be9cbfdc160c0e4c58680a5ad7b6` | `c5bb19f8fbb466bb4ea9a993bef8069917392f974b707bc181035f7e58dbd83e` |

- 草稿逐字节相同，用户可见正文没有任何改善。
- 机器包有 18 个 JSON 叶子差异，路径只涉及 cards 的 `impact_scope`、动态卡的内部 `impact_scope`；可见事件清单、标题、方向、影响文字、证据时点、可靠性、排序和总判断完全相同。
- 两条车规芯片改写仍分别单列：
  - `4b002ac1de2e1c5f3fd31254007526f01f4fecb3f286e64cdf9bf4d1f0d837d2`
  - `e9829e6b4d379af998cb0cccd9ab09b78d6c500695a34d8051668af850a95134`
- 两条都各自 `merged_event_count=1`；没有合并为一个位置。
- 优先的新能源事件 `ddc3880a975ef4dbbfe070b26056d5f8c03164882531096e4657a61a3d8efbe6` 不在任何可见固定卡或动态卡中。
- 因此 D29 的方向计数与缺口仍在：偏利好 1、偏利空 3、多空冲突 4，环境判断“偏冷”。

真实 12-09 只能证明返修避免了首轮误并，不能证明第 36 条的跨文档合并缺口已关闭。

## 影响对象证据修复：PASS

正式构建的受控正反例只改变同一封存事件的 `target`：

| 用例 | target | 正文影响对象 | 草稿 SHA256 |
| --- | --- | --- | --- |
| `target-synthetic-present` | `NEW_ENERGY_VEHICLE` | `新能源车` | `91be91879f48c52d80c1cbfb6d8dbd52a9f5f1ca3b7cc11a9dcb7ab110ef527b` |
| `target-synthetic-missing` | 缺失 | `无明确对象` | `9fb9ef664d30ad8265b351188f0396a4f043947ffffe9f2f633d15cff0dfdaea` |

- 两次都由正式入口返回 0，均生成两张新闻卡，无传输回执。
- 事件 ID 与顺序、方向、方向标签、证据时点、可靠性、动态主导卡、方向计数、环境判断、总判断主要事实和首要风险在正反例间相同。
- 变化只沿受影响事件的影响对象、解释、为何重要和后续观察文字传播。
- 该结果与代码一致：`operator_mail._project_card()` 同时读取 `target` 与 `instrument`，`global_projection._impact_labels()` 对同一显示标签去重。

机读结果：`probes/target-build-results.json`，SHA256 `d333045b6a8dfd86ea836a27ea7976bb4666fc978fe70568b1dbf402b372df18`。

## 合并与重复计数缺口：FAIL

返修把 `_dedupe_key()` 恢复为 D29 语义：只做 NFKC、小写、去空白和标点、去“据悉”，不做字符级删除。独立探针在候选和 D29 上得到完全相同行为，全部 9 个预期成立：

| 用例 | 预期 | 结果 |
| --- | --- | --- |
| 不同公司：美的集团 / 美集团 | 分列 | PASS |
| 不同对象：李的控股 / 李控股 | 分列 | PASS |
| 相反方向的上调 / 下调 | 分列 | PASS |
| 不同动作：启动 / 暂停 | 分列 | PASS |
| 不同时间：9 月 / 10 月 | 分列 | PASS |
| 已投产 / 未投产 | 分列 | PASS |
| 空格和标点归一后完全相同 | 合并 | PASS |
| 仅差通用电头“据悉” | 合并 | PASS |
| 真实车规芯片改写，仅差“了”等句法 | 分列 | 按最窄安全规则 PASS，但产品缺口未关闭 |

候选和 D29 的 9 项结果逐项一致，说明返修没有重新引入首轮的误并，也没有新增合并能力。车规芯片的真实两条改写仍在，方向事实和位置计数仍重复；第 36 条正文缺口因此保持未完成。

机读结果：`probes/dedup-comparison.json`，SHA256 `f35b4680ef0039b4f75585b86c36b4ca24f147bbe8d8180b1de6c5fab781bcc4`。

## 检查结果

| 检查 | 实际结果 | 证据 SHA256 |
| --- | --- | --- |
| global projection + operator mail + notifier 聚焦测试 | `48 passed`，退出 0 | `logs/audit-focused.log` = `f3a2379fa826c282cf8cc02c84f3f782a73df2915bcb5dec665881a3916ca43a` |
| `tests/unit/sentiment` | `284 passed`，退出 0，3.06s | `logs/audit-sentiment.log` = `7a3d97e15c8153e191fe7b76d031b2f7c275fd5f82e8a47e1d5997acf5106db5` |
| compileall | 退出 0，空输出 | `logs/audit-compileall.log` = `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| maintenance checks，base D29 / head 候选 / `--run` | 退出 0；selected、executed 为空，observing | `logs/audit-maintenance.log` = `9ea15cce0f0ffa872a463a361edc3cf447c186d2726c4a171f6f59671f4ea071` |
| 全仓 pytest 收集，候选 | 退出 2；7323 collected、147 errors | `logs/audit-collect-candidate.log` = `96bd6bf02f523ef02030249bbe6f1fd8acc506f60455a9fdd39704a26698c94f` |
| 全仓 pytest 收集，D29 | 退出 2；7317 collected、147 errors | `logs/audit-collect-baseline.log` = `3f88b72b499dc3d37a780d850613dea7bbc0d98043140091f6cbb3642e386a8c` |
| 收集错误对照 | 147 个错误文件逐项相同；候选多 6 个已收集测试 | `logs/audit-collect-comparison.json` = `5631aaf062ce67fa6c0b9a084cbc2edb598e95e51411dd1e2e6d87177a031da8` |
| `make check` | 实际退出 2；doctor、compileall 完成后在 pytest 收集阶段停止，147 errors、6 skipped；planning-check 未执行 | `logs/audit-make-check.log` = `0b6063864b0e3cee72e5cb80fdf4c3898bf133b367358a24b5fefba6104ef1ca` |

全仓错误主要是隔离环境缺少既有依赖，候选与 D29 的错误文件清单相同。`make check` 仍按实际退出码记为 FAIL，不写成通过。

结构差异机读证据：

- `STRUCTURAL-DIFF.json`：`c9f996a2dd4c3c9b1892e02526d129adfe0746a6df6c35e25fbe11c4c03a47ba`
- `probes/structural-diff.py`：`2bbd214a364cc7be6169911322125ee40a3c466b042391e220b06697ddfe840c`
- `PRODUCTION-READONLY-comparison.json`：`3985a92106af1279d0e18844968fcedf05a85f999a59be1fad41797624bf3a19`

## 未完成项与边界

- 12-09 是 Worker 参与调整的已知样本，且本返修的正文与 D29 完全相同，不能作为新日改善证据。
- 12-10 输入本轮未读取，未做独立新日影子或整稿复核。
- 跨文档重述合并仍依赖上游同一事项身份证据或受控分词；在目前证据下，渲染层没有安全办法把两条改写证明为同一事项。
- 本轮没有真实邮件传输；候选输出目录没有 `TRANSPORT-RECEIPT.json`。
- 12-09 已发日报未回写、未补发、未追评。

## 结论

| 审计分项 | 判定 |
| --- | --- |
| 固定 commit/tree/交付头绑定 | PASS |
| 影响对象证据修复 | PASS |
| 不同主体、不同对象、相反方向等误并防护 | PASS |
| 跨文档重述合并与重复计数缺口 | FAIL，未关闭 |
| 已知交易日用户可见改善 | FAIL，草稿与 D29 字节相同 |
| 未参与调整的新交易日验证 | NOT RUN，12-10 输入未读取 |

返修适合保留为“影响对象证据修复”的候选增量，但整体仍未完成第 36 条正文缺口，不能提交 Owner 上线批准包。维持生产 D29；若继续，应以新的固定版本解决跨文档同一事项身份，再对未参与调整的新交易日做独立复核。

# P11 D32 Astock TDX 消费路线定向修复交付（首轮审计 FAIL 后唯一一轮）

## 固定对象

- 分支：codex/p11-market-tdx-d32-repair（已推送 GitHub）
- 交付头 commit：见交付时 git rev-parse（实现与验证闭包同一提交）
- 实现闭包 commit：97af2d45cab3f74f4582bb5f208b7134e4fe60d2 + 测试修正 0d0f6dba9eb481fd5982af8abd0cc77a93c4d5c3
- 基底：D32 固定版 8dfebc87edca7935f531a1835051b556360abef5（tree 8ac5dc92…）；R5 回退点 b12df522 保留
- 差异范围：config/sentiment/daily-eval/operator_mail.py、src/quanthus/sentiment/global_projection.py、market_temperature_facts.py、market_temperature_binding.py、scripts/p11_tdx_astock_adapter.py、tests/unit/sentiment/test_market_temperature_facts.py、test_operator_mail.py；未触生产、cron、Astock、P10、CURRENT、main、跨节点传输、timer

## 四项审计阻断处置

1. 无合同/无成员时与 R5 字节等价：operator_mail 仅在 SEALED.members 含 MARKET-FACTS.json 时启用绑定并写 market_facts_binding 字段；无成员时 market_binding=None，投影行为与 R5 完全一致。读者可见的内部错误码（"（行情快照降级原因：…）"）已删除，降级态渲染回 R5"资料不足"原文，降级原因只进包内元数据；overall_assessment 的 market_background 键只在 READY 出现。
2. adapter receipt 绑定：load_astock_tdx_records 强制校验 ADAPTER-RECEIPT.json——schema、records_sha256 对记录文档实际字节、raw_sha256 对包实际字节、received_at/market_date 一致；篡改 records 或 received_at 即 fail-closed。adapter 落盘 receipt 补 raw_bytes。
3. SESSION 绑定：SESSION.json 必须在 SEALED.members 有 64 位摘要且与实际字节一致才被信任；sealed_session_fields 严格要求 receipt.previous_session 在场且匹配。
4. 五指数门槛：合同校验 broad_indexes 必须恰好 5 条且 required_index_count=5；消费端 validate_facts_snapshot 要求恰好 5 个不同 security_id、name 非空、change_ratio 全部非空，删掉一只或重复身份即降级。

## CN02 验证（/srv/quanthus/work/p11-market-temperature-tdx-d32-repair-20261209/，Python 3.10.12）

- 聚焦：tests/unit/sentiment/test_market_temperature_facts.py 23/23；test_operator_mail.py + test_resend_notifier.py 24/24（focused-facts.log / focused-operator.log）
- sentiment 全套 309/309（sentiment-suite.log）；compileall rc=0；maintenance_checks --base b12df522 --run rc=0、selected/executed 空（maintenance.log）
- R5 字节等价实证（r5-equivalence/equivalence-report.json）：同一 12-08 生产封存（SEALED sha256 a412b6aa…，无行情成员）输入上，候选与 R5 b12df522 基线的 EMAIL-DRAFT.md sha256 均为 17d67fd5c5bcc50758d191393253572b830e66d6597d6a944ba311a6a89e802f、EMAIL-PACKAGE.json sha256 均为 c5aad05c503b0855853da971ed3b8aeb80552cf07ab3cc51c2002ab162ae60ad，draft_equal=true、package_equal=true，候选包内 market_facts_binding 不存在
- 真实 2026-12-08 包再生（real-regen/REAL-MARKET-FACTS-20261208.json，sha256 b366e406d9bd4a703fb69b6d7bf50725c5852239fa10e56896734664c358ab83）：使用 Owner 授权下载的原包（raw sha256 b2e9f078…，received_at 2026-12-08T18:59:39.946578+00:00）与 adapter receipt，经新绑定校验后重建事实：涨 4882/跌 306/平 35、成交额 1,557,138,509,913.65 元、5,225 行/5,223 有价，五只宽基齐全（上证 +1.08%、深证成指 +1.59%、沪深300 +0.49%、创业板指 +1.51%、科创50 +2.85%），validate PASS，数值与首审独立复算一致
- 真实材料篡改反例（tamper/tamper-report.json）：records 修改 → ASTOCK_ADAPTER_RECEIPT_MISMATCH:records_sha256；received_at 回拨 → MISMATCH:received_at；receipt 缺失 → ADAPTER_RECEIPT_MISSING；receipt sha 篡改 → MISMATCH:records_sha256
- 正式入口 READY 正例探针（ready-probe/ready-report.json）：真实快照经 members 摘要与 SESSION 绑定封入 12-09 演示会话时钟后，同一 operator_mail.build 内市场温度卡 READY（上涨 4882 家、成交额约 15571 亿元、科创50收1366.1623点、2026-12-09 02:59 北京时间全部入卡入正文），总判断带市场背景，正文无内部错误码，新闻动态主导事件正常；draft sha256 d754a2fe…。该探针为真实数值的绑定路径演示，新闻基底沿用 12-08 生产封存，非生产封存
- 全仓 pytest 收集对照：候选与 R5 基线均为 147 个收集错误且 diff 为空（collect-errors-*.txt、COLLECT_IDENTICAL），属隔离环境既有依赖缺失基线；本克隆无 origin/main，make check 未复跑，如实列示

## 传输说明

Mac 本机仓库为浅克隆（36 条浅边界），完整 bundle 缺父对象；改用以 bcdc1ea6 为先决的增量 bundle 经 SSH 管道传入 CN02，fetch 进完整审计克隆后精确检出，sha256 逐段核验。CN02 直连 GitHub 不稳的问题沿用既有绕行，未新开网络通路。

## 未决项与边界

- 生产合同文件 config/sentiment/market-temperature-minimum.v1.json 仍不在仓库/生产，封存不写成员、生产行为与 R5 完全一致；市场温度卡继续"资料不足"
- 生产接入、定时安排、回执读取根落位需 Owner 单独批准；TDX 包须在每日封存前可用的问题（第 33 条三问之三）不在本修复范围
- 解释层、下载器、timer/cron、跨节点传输均未实现未执行；未新采、未回补
- 测试修正 0d0f6dba 只改 member-missing 用例的夹具声明（原用例未声明成员即走了未启用路径，属用例缺陷非代码缺陷），不动实现代码
- 若复审再 FAIL，按治理第 7 条停此路线

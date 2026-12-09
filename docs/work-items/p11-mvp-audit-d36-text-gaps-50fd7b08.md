# P11 第 36 条正文缺口定向修复独立审计 50fd7b08

2026-12-09（北京时间）· **结论：FAIL。** 候选在真实 12-09 封存上完成了两项主要产品改善：两条同事项车规芯片快讯合并为一个位置，另一条国防法案保持独立；instrument 缺失时开始读取封存 target，使工信部标准征求意见事件如实显示“新能源车”。但固定对象声明中的实现 tree 错误，且新的合并规则无条件删除所有“的/了”，已用通用反例复现不同主体、不同对象和相反方向事实被压成一条。当前不能提交 Owner 上线批准包。

接收者：PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。本轮只做 CN02 隔离复核和无发送构建，未改生产、cron、新闻、采集、行情、P10/Astock/CURRENT/main，未真实发送邮件，也未联系 Owner 或其他会话。

## 模型与固定对象

- 宿主 nodeRepl.requestMeta.x-codex-turn-metadata 记录本轮 thread 01a2570f-602b-7d50-b8a2-abd7e8e49268、turn 01a25a86-c7e2-7e90-aec8-9a7cd3271a58，model=group/deepseek-v4.1-flash、reasoning_effort=xhigh、thread_source=subagent。本席没有网关底层模型的独立回执，记录的是宿主实际路由元数据。
- 交付头：codex/p11-d36-text-gaps@9fab5a8c61f6b11bff3d52913f4e2f6120971aa2，tree f9c2e3a92165e35639662aae0cd106b1f72c069d。
- 声明的实现闭包：50fd7b0887f6530a565cc4559502d039e883b3e6。
- 声明给出的实现 tree：d008199f399d424c8ca3f724317d2a8b2e679149。
- 50fd7b08 的实际 tree：8a0fa268929ea4caf9aadc0447c5d541f5a7e043。
- d008199f 实际属于父提交 9b818c22aa1005c8aa4edbf99e60ad3140a8f3b8；50fd7b08 只修订测试。9b818c22..50fd7b08 没有新增实现文件，但 tree 已变化。
- 基底 D29：5deb9bf655e793c762e8fdde4bf86da743a76487，tree 6e19a8d1942f23ecf1f233b2648fc23dfd05eabf。
- Mac 与 origin/codex/p11-d36-text-gaps 均为交付头 9fab5a8c/tree f9c2e3a9。交付头相对实现闭包只新增 docs/work-items/p11-mvp-d36-text-gaps-delivery.md。
- CN02 两个精确检出均干净：candidate 50fd7b08/tree 8a0fa268，baseline 5deb9bf6/tree 6e19a8d1。

固定树不一致是阻断。实际代码可以被审查，但 PM 状态文档、Worker 回件和审计对象公开使用的 tree 没有共同指向被审闭包，违反固定对象绑定纪律。修复回件必须同时更正实现 commit、实际 tree、交付头和状态记录，再按同一对象复审。

## 执行边界

- 执行节点：CN02 quanthus-cn02，Python 3.10.12；SSH 使用 BatchMode=yes、StrictHostKeyChecking=yes。
- 证据根：/srv/quanthus/work/p11-mvp-audit-d36-text-gaps-20261209/。
- 正式封存：SEALED.json SHA256 c5a7d2a0137125c520cadc5def0f1f339175ba890833f97b3f0c8d163b37e592，result_date=2026-12-09，sealed_at=2026-12-09T09:29:07.542603+08:00，PUBLICATION.json 为 ON_TIME。
- 同一 control/2026-12-09.json SHA256 280041ccf736753d0cc1a4d936009dd717aeb0d4f2e1c4db6d8c23e14f9b0cd1，runtime_revision=b12df522…；watchlist 和主题族均取候选检出内同一版本。

从正式 operator_mail.py CLI 独立重建后，结果与 Worker 交付件逐字节一致；该入口没有传输参数，未调用发送器。

| 版本 | 草稿 SHA256 | 机器包 SHA256 |
| --- | --- | --- |
| D29 5deb9bf6 | a08c7324dc0a0d92ace3289be9ebbf955e04be9cbfdc160c0e4c58680a5ad7b6 | bb45499fd5412bafaeab15950baba9098d0bc8bad9badc0bc4f3b1e8ca55985f |
| D36 50fd7b08 | 11af30c1b7ef4722874a6bdab28e8544ca84729f8a80db4c390a79debfa73e8f | 02e1539a8faeadc2f175e8fc309477d0d989121f149400a1b7d3d437b44c8386 |

## 阻断一：不同主体和对象被合并

global_projection._dedupe_key() 在去空白和标点后执行字符级替换，删除所有“的”和“了”，包括它们出现在词内部时的词义。

独立探针从公共 build_global_projection() 入口验证：

| 用例 | 原文 | 结果 |
| --- | --- | --- |
| 不同主体 | 美的集团宣布启动半导体扩建 / 美集团宣布启动半导体扩建 | 同一键，合并为一条 |
| 不同对象 | 美的集团收购李的控股半导体股权 / 美的集团收购李控股半导体股权 | 同一键，合并为一条 |
| 不同主体且方向相反 | 前者 TAILWIND，后者 HEADWIND | 合并成一条 CONFLICT/多空冲突，两个方向事实只计一次 |
| 不同动作 | 启动半导体扩建 / 终止半导体扩建 | 保持分开，符合预期 |
| 不同时间 | 昨日宣布 / 今日宣布 | 保持分开，符合预期 |
| 发生状态不同 | 尚未启动 / 已启动 | 保持分开，符合预期 |
| 纯语法助词差异 | 启动了半导体扩建项目 / 启动半导体扩建项目 | 合并，符合预期 |

7 个用例中 3 个误并。真实车规芯片修复之所以成功，是因为两个标题恰好只差该规则可删除的字符；这不能证明规则可泛化到其他事实。当前规则会改变事件数量、方向和总判断依据，属于产品阻断。

最有价值的改进是把“同一事项”身份放在封存证据或受控分词结果上；没有可靠同事件身份时，保留 D29 的去标点/去“据悉”归一并在同一位置暴露待核对的重复，不用字符级删除猜合并。修复不得增加案例词，复审须继续跑不同主体、对象、动作、时间和方向冲突反例。

## 已成立的产品改善

### 真实重复已合并

2026-12-09 行业卡的两个车规芯片快讯现在只占一个位置：

- 事件 ID：4b002ac1de2e1c5f3fd31254007526f01f4fecb3f286e64cdf9bf4d1f0d837d2 与 e9829e6b4d379af998cb0cccd9ab09b78d6c500695a34d8051668af850a95134。
- 标题仅差一个逗号、空白和一个“了”。
- merged_event_count=2，merged_event_ids 两个都保留。
- 证据时点分别保留为 2026-12-08T11:28:21.327682+08:00 与 2026-12-08T12:48:30.186330+08:00。
- 两个文档 ID 5264802、5264914 均可在 INPUTS.json、MATTERS.json、FORECASTS.json、TITLES.json 回溯；来源均为 sina-7x24/attributed，target 均为 SEMICONDUCTOR，instrument 均为 512480。
- 独立“美众议院提出包含芯片出口管制措施的国防法案”事件 6952fe0f… 保持单独位置。

### 总判断随合并后事实重算

- D29：偏利好 1、偏利空 3、多空冲突 4，环境“偏冷”。
- D36：偏利好 1、偏利空 2、多空冲突 5，环境仍“偏冷”。
- 减少的一条利空来自重复车规芯片合并；增加的一条多空冲突来自释放位置后进入的 ddc3880a… 工信部标准征求意见事件。环境判断不是预先指定结果，而是按合并后固定卡事实重算。

### 封存 target 被接上

工信部事件在 FORECASTS.json 的 v2.6.14、v2.6.15 均带 target=NEW_ENERGY_VEHICLE、instrument=515030；候选正文显示“新能源车”，不再落成“其他行业”。operator_mail._project_card() 同时读取 target 与 instrument，_merge_cards() 跨版本取集合并去重。

受影响对象没有放大事件数量：

- 合并后的方向事实仍只计一条，不按两个 source ID 计两次。
- ordinal_max 取最大值为 3，没有把 1 与 3 相加。
- document_count 取最大值为 4，没有把 2 与 4 相加。
- 同一 source 的 SEMICONDUCTOR 与 512480 只显示一个“半导体”标签。
- 影响范围标签只读卡片的 target/instrument，不按标题推断。

真实日仍有 6 个固定事件显示“其他行业”。逐项回追均来自封存卡片中至少一个版本的 target=OTHER_SECTOR、instrument=null；现有输入没有更细的行业对象，渲染层没有补猜。

## 结构与范围保持

候选与同一封存上的 D29 共 37 个 JSON 叶子差异，顶层只涉及 cards 和 global_projection：

- 车规芯片两条合并为一个位置，保留两个 ID 和两个证据时点。
- 可归因 target 进入正文，释放的行业位置由工信部事件补入。
- 总判断方向计数和三张行业卡正文随上述事实传播。
- 动态主导事件仍是“10年期国债期货主力合约续刷历史新高，报110.36元”，标题、方向、正文影响均不变；内部 impact_scope 补入封存 BROAD_MARKET。
- 市场温度仍为 UNAVAILABLE/资料不足，四项缺项不变。
- 硬风险仍为空，watchlist 仍为已配置空清单并折叠“无重大变化”。
- 宏观、外部市场两张固定卡事实与顺序不变。
- 正文流程词扫描保持 D29 口径；高材料性、四维排序、晋升、候选、入卡、READY/PARTIAL/UNAVAILABLE、方向枚举均为 0。“输入窗口证据强度”仍是既有数据缺口说明。

## 检查结果

| 检查 | 结果 | 证据 SHA256 |
| --- | --- | --- |
| 候选 global_projection + operator_mail 聚焦测试 | 43/43，退出 0 | focused-final.log 90683946fdf603f18d1fd7d64f5bc56dbec99cefc495430d7b8d7afd59e10fa6 |
| sentiment 全套 | 284/284，退出 0，2.44s | sentiment-final.log 0626a6b9a80c844bdde2752d72be75ec9f463dac7cc96889a19ad8df8ffba83d |
| compileall | 退出 0，空输出 | compileall-final.log e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 |
| maintenance_checks --base 5deb9bf6 --head 50fd7b08 --run | 退出 0；selected/executed 为空，observing | maintenance-final.json ff00d4059a62260106f7c10acad51997efcfb95db9c4e0eb0aa978e3e4cb4be5 |
| 全仓 pytest 收集 | 候选与 D29 均退出 2，各 147 errors；候选 7323 tests，基线 7317 tests | 错误文件清单逐项相同，collect-errors.diff 为空 |

本轮没有执行完整 make check。全仓 pytest 收集错误集合相同，主要是隔离环境缺少 duckdb、pyarrow 等既有依赖；候选新增 6 个测试，因此 collected 总数比 D29 多 6。完整 make check 不能据此写成通过。

## 未做项与边界

- 12-09 是 Worker 参与调整的已知样本，不能替代未参与调整的新交易日。
- 截至 2026-12-09T11:47:18Z，生产目录尚未形成 2026-12-10/SEALED.json；新日整稿复核待该封存形成后另行执行。
- 生产仍为 D29 5deb9bf6；cron SHA256 dee2023d19d2823e8033b85d9df32f066985df82dc2e748bd774167ef879bc2c，与切换时一致。
- 12-09 正式日报已有发送回执，本轮不回写、不补发、不追评。
- 本轮没有真实邮件传输，候选输出目录只有草稿和机器包，没有 TRANSPORT-RECEIPT.json。

## 结论

D36 对真实重复和封存 target 的产品修复有效，影响范围与总判断传播也按事实重算。固定 tree 不一致，以及删除所有“的/了”造成不同主体、对象和相反方向事实误并，构成两项上线阻断。维持生产 D29，不提交 Owner 批准包；修复固定对象绑定和通用合并安全性后，对新的固定版本重新独立审计。

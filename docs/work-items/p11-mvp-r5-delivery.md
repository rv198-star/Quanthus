# P11 MVP R5 结构固定版本交付记录

状态：FIXED-2026-12-07；生产未切换。任务标记：P11/R5-STRUCTURE。
交付对象：现 PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。R4 固定版本保留供审计、批准和回退，不被本版修改。

## 固定版本

- 分支：codex/p11-mvp-r5-structure
- 起点：R4 实现闭包 40dcff4065914fce7103ea9ece19a3cc27d0b1f0。
- 实现闭包固定提交：bcdc1ea61fa1d24c364b961b50b25e1b5ecada38，tree caa85fe7446277644eca9716dadf7cc123d096ba。
- 审计对象以 PM 转交的分支头为准；本交付记录提交只追加文档，src/、config/、scripts/、tests/ 闭包与 bcdc1ea6 保持一致。
- R4 回退版本保持 40dcff4065914fce7103ea9ece19a3cc27d0b1f0；R3 回退版本保持 codex/p11-mvp-r3-structure@0299fbb2a393ba9772a48837d1801f17fe2c0c54。

## 第 18 条第 3 项实现

1. 总判断点名主要事实，不再只计票。overall_assessment 从最多三个不同固定视角各取该视角排序第一的事件，按“一是/二是/三是”列出视角、标题和方向；
   标题仅在正文超长时截断，完整标题保留在 key_facts 结构字段。仍保留固定视角方向计数作为环境判断依据；无足够固定事实时显式资料不足。
2. 一件事只占一个位置。新增确定性标题归一合并：NFKC、大小写、空白和标点归一，去除通用“据悉”标记；不使用案例词或主题相似度猜测。
   同一归一标题的多条快讯在排序和放置前合并，方向合并规则为单一显著方向沿用、相反显著方向记为多空冲突，证据时点与影响范围取并集，
   预期外程度取最高、持续性取最大文档数，合并成员保留 merged_event_count 与 merged_event_ids。12-02 样张中“日本央行官员据悉认为……”与其后续快讯合并为一个位置。
3. 动态主导事件先按既有晋升/四维规则选出；PROMOTED_FIXED_VIEW 候选不进入动态竞争。动态主导一经选出，同一归一事项从固定视角候选中排除，
   不再通过 high_impact_pool_shared 复用已入固定卡的事件；该共享来源已删除。四日样张检查均为 lead in fixed = false。
4. 每卡一句解释保留：固定视角事件仍输出 explanation_sentence，动态主导事件也保留一句解释；不改变 R4 已通过的硬风险置顶、持仓/观察清单和市场温度资料不足边界。

## CN02 精确版本验证（bcdc1ea6）

- 精确检出：/srv/quanthus/work/p11-mvp-r3-structure-20261207/final-code，HEAD=bcdc1ea61fa1d24c364b961b50b25e1b5ecada38，tree=caa85fe7446277644eca9716dadf7cc123d096ba，工作区干净。
- Python 3.10.12；compileall 通过。
- maintenance_checks --base bbb92d25422bab5591211783785f14962e562a57 --run：0 个维护规则触发，通过。
- 聚焦回归：tests/unit/sentiment/test_global_projection.py、test_operator_mail.py、test_p11_route_promotion_repair.py、test_resend_notifier.py，48/48 通过。
- sentiment 套件：278/278 通过。
- 四天隔离样张与正式入口无发送再生：EMAIL-DRAFT.md、EMAIL-PACKAGE.json 每天逐字节一致，8/8。
- 日志：/srv/quanthus/work/p11-mvp-r3-structure-20261207/validation.log 与 sample-validation.log。

## 样张 SHA256（实现提交 bcdc1ea6）

EMAIL-DRAFT.md：

| 日期 | SHA256 | 封存状态 |
|---|---|---|
| 2026-12-02 | f11f3923d65070b5489d6bec4411e964544fee5b0e8210bd33e4ceb20b5b0a3c | LATE，隔离重封 |
| 2026-12-03 | faf1f3160ae08d834f2def81e69209dcc5ad5b27915867650ec4495a141613a9 | ON_TIME |
| 2026-12-04 | 1ab885905a00107255f007365fc0be6cfbe3e3b2104d48cfd8e4a171bddd4010 | ON_TIME |
| 2026-12-07 | 14b3bd8880e0202b80a3184aebf2daa8ee20c28f8bfcac8b837c43c14595e8c7 | LATE，隔离重封 |

EMAIL-PACKAGE.json 依次为：9c5fea659d0d99ea151979772ec01b5fdf3a73b67bb81079fedeeb3eb59c9e69、
96671139b8eef3f3f5784f7b8d149554be44af32b1715a6827dc7f4d1cfe6567、
6537d04493d702b9c67682dbc6f349c00449ecc2c6c40597eb2bc16f89432f2e、
66cdcb4c402e2bd3d6c24f4ca082c3e14906eb8162ba883c4a2cec3afc99db2c。

四日总判断环境结果：2026-12-02 分歧，2026-12-03 偏暖，2026-12-04 偏冷，2026-12-07 偏暖。每日总判断均点名三个不同固定视角的主要事实；
正文长标题按 60 字截断，完整标题在 EMAIL-PACKAGE.json 的 overall_assessment.key_facts 中保留。12-02 日本央行快讯 merged_event_count=2，合并成员及事件 id 保留在该事件的 merged_event_ids 字段。
12-02 与 12-07 因原生产为 LATE，在隔离内按当前时钟重封；跨独立重封运行的哈希会变，本次字节一致性是在同一份重封输入上比较隔离回放与直接入口。

## 审计边界与未决项

- 生产仍为 R2 e63291ca3949c974584cecba50946b7891cc81c0；cron、发送、采集、P10 数据、main 未变。
- 全仓 make check 仍不能写成通过：pytest 收集在 147 个非 P11 既有测试模块上报错，CHECK_STATUS=2；该基线问题与 P11 聚焦验证分开列示。
- 12-08 正式 SEALED 尚未到 09:29 封存时点；本版只使用 12-02/03/04/07 历史封存输入验证，未基于新日调参。待 PM 12-08 核对封存后可沿同一固定版本做新日影子。
- 归一合并只处理标题规范化后完全相同的一事多报，不做语义模糊合并；不同措辞描述同一宏观事件仍可能分列，这是已知保守限制。
- 后量子/MiniMax 冒烟限制不变：不补案例词、不逐案调阈值。市场温度仍无治理后的当日 CURRENT 行情产品，保持资料不足。

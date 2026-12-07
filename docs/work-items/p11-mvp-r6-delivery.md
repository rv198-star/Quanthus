# P11 MVP R6 结构固定版本交付记录

状态：FIXED-2026-12-07；生产未切换。任务标记：P11/R6-STRUCTURE。
交付对象：现 PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。R5/R4 固定版本保留供审计、批准和回退，不被本版修改。

## 固定版本

- 分支：codex/p11-mvp-r6-structure
- 起点：R5 实现闭包 bcdc1ea61fa1d24c364b961b50b25e1b5ecada38。
- 实现闭包固定提交：e828d4c488d5c4820dbdac4804381eea3a1b01d9，tree 60f1dc720262b280f06bf654fda1802a5dcf85a4。
- R5 回退版本保持 bcdc1ea61fa1d24c364b961b50b25e1b5ecada38；R4 回退版本保持 40dcff4065914fce7103ea9ece19a3cc27d0b1f0。

## 第 20 条实现

1. 解释层模型化。新增 src/quanthus/sentiment/explanations.py：按固定视角事件、动态主导事件和硬风险展示行收集已确定事实，
   通过既有 magpie 网关 /v1/chat/completions 调用 deepseek-v4.1-flash，使用 QUANTHUS_DECISION_KEY_MAGPIE 环境变量；
   不新增 provider、不新增付费 key、不明文读写凭证。模型只接收标题、方向、影响对象、证据等级、证据时点和板块；
   一批最多 8 条，要求严格 JSON 输出。
2. 每张卡的“一句解释 / 为何重要 / 接下来看什么”都由模型输出逐条覆盖；事实标题、方向、影响对象、证据等级和时点不变。
   模型无输出、传输失败、JSON 不合法、含交易建议/内部枚举/哈希、含事实输入外的 ASCII 数字或事实重合不足时，该行三个字段统一显式写“暂缺”，
   不回落统一模板句。global_projection 默认输出也是“暂缺”，模板拼句函数已删除。
3. 结果按 canonical fact key 缓存在 EXPLANATIONS.json；正式入口可用同一缓存复现。缓存路径不写进 EMAIL-PACKAGE.json，
   避免路径成为输出身份；样张与直接入口在同一封存输入和同一缓存下 8/8 字节一致。
4. 同一事件不同说法合并升级：在 R5 标题归一合并之外，增加受控宏观统计锚点（国家 + 月份 + 就业/通胀/利率决议/增长/零售/景气），
   月份不抹除，只归并同一统计口径的措辞变体；同时把数字归一后的三字 n-gram 用于行情快讯合并。
   12-07 “美国11月就业意外负增长 扰动下周美联储议息”和“11月非农就业数据意外萎缩，美国国债价格飙升。”已归并为一项；
   合并后作为动态主导出现，外部市场卡不再重复出现同一事项。实际样张中就业事项 merged_event_count=4，保留 merged_event_ids。
   合并成员的 routing_titles 参与固定视角路由，避免代表标题措辞变化导致已识别事实失去归因。

## CN02 精确版本验证（e828d4c4）

- 精确检出：/srv/quanthus/work/p11-mvp-r3-structure-20261207/final-code，HEAD=e828d4c488d5c4820dbdac4804381eea3a1b01d9，
  tree=60f1dc720262b280f06bf654fda1802a5dcf85a4，工作区干净。
- Python 3.10.12；compileall 通过。
- maintenance_checks --base bbb92d25422bab5591211783785f14962e562a57 --run：0 个维护规则触发，通过。
- 聚焦回归：tests/unit/sentiment/test_global_projection.py、test_operator_mail.py、test_explanations.py、
  test_p11_route_promotion_repair.py、test_resend_notifier.py，57/57 通过。
- sentiment 套件：287/287 通过。
- 四天正式入口无发送再生在同一封存输入和同一解释缓存下与隔离输出逐字节一致，8/8。
- 12-08 正式 SEALED 尚未形成：CN02 20:00 后目录只有 INPUTS/TITLES/SESSION/SENTINELS，SEALED/PUBLICATION/BRIEF/FORECASTS 均不存在；
  本版不能用新日输入验证，未基于新日调参。

## 样张 SHA256（实现提交 e828d4c4，正式入口输出）

EMAIL-DRAFT.md：

| 日期 | SHA256 | 封存状态 |
|---|---|---|
| 2026-12-02 | 090ad230db26deaf2835b00746eacab1f5237d4b3ec893fe719bbf07806c8c4a | LATE，隔离重封 |
| 2026-12-03 | bccf58e11002c8e48ce6f119e389c01841b143b576d93924d7a898a38b38ca81 | ON_TIME |
| 2026-12-04 | b874c60cf348bb5674976dfd00f5e00525ae3b0942209d999da67dbe93b26a5a | ON_TIME |
| 2026-12-07 | 83795acfde51543cb93cc4d59e074435f13594394ae11e96e8919a2ab6d3c54f | LATE，隔离重封 |

EMAIL-PACKAGE.json 依次为：8946a2f52728001c602f81d43f74d4f73e3116dfc025c276f946de9251fb8972、
ce0808190ba870fd8cebc21d092fbacebda7a3693cc8c6d9e34622ca1b7db856、
8be8380fac4967b5414d77d449585ba779041450db205e63d66d36d7ada06be3、
e3085054c468205be94918dbd54430126717b147e97c4939c807cd87e9d8926c。

## 审计边界与未决项

- 生产仍为 R2 e63291ca3949c974584cecba50946b7891cc81c0；cron、发送、采集、P10 数据、main 未变。
- 全仓 make check 仍不能写成通过：pytest 收集在 147 个非 P11 既有测试模块上报错，CHECK_STATUS=2；该基线问题与 P11 聚焦验证分开列示。
- 首次实时生成中个别模型输出未通过保守校验，按要求写“暂缺”：12-02 两条、12-03 一条、12-04 三条；12-07 十条全部通过。
  失败文本不缓存，之后同一输入若重新生成可能变化；已验证成功的文本会缓存并能字节级复现。该限制按“模型无输出写暂缺”执行，不用模板补平。
- 解释调用使用同一已注册 magpie 网关和 deepseek-v4.1-flash；12-07 实测小批量约 12 秒/批，usage 记录 cost=0，网关返回 list_cost 很小；
  生产部署前仍需要 PM/Owner 决定正式入口是否在 09:29 窗口内允许该实时调用及超时预算。
- 宏观统计锚点是受控小词表（就业/通胀/利率决议/增长/零售/景气），不是后量子/MiniMax 案例词；不同月份不合并。
  语义相近但不同统计口径的事件仍可能分列，这是保守限制。
- 后量子/MiniMax 冒烟限制与市场温度无治理后 CURRENT 输入的限制不变。


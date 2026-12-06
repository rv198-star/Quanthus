# P11 MVP W1 R3.1 交付证据与恢复记录（2026-12-07）

状态：DELIVERED-2026-12-07-R3.1
轮次：W1 R3.1 审计修复交付；接收者：PM；授权来源：PM R3.1 派发（审计对 016581f0 不通过）
固定版本：codex/p11-mvp-w1 @ 交付消息中的提交哈希；W2 集成沿用 ee2d5c11（远端 4d697d3c cherry-pick）

## 五项审计阻断的处置

1. 动态卡 R2 旧排序文案已删除，改为四维排序（影响范围、预期外程度、持续性、证据质量）
   的当前语义描述，样张扫描确认“方向已判定优先/证据首见时间晚者优先”零出现。
2. 解释层改为对象/范围/条件驱动：锚点从标题提取发言人或数值事实，
   观察条件按事件类型匹配（政策看细则、数据看延续、冲突看升级），
   去掉标题引用后跨事件仍可区分；残留不足见未决风险 2。
3. 市场温度正文只写读者语句“当日无可用的市场行情与广度数据，本视角无法形成判断”，
   内部路径/manifest/CURRENT/sha256 全部只进 EMAIL-PACKAGE.json 的 market_data_input 回执块。
4. 样张与正式入口分叉已消除：回放驱动不再使用独立 --market-evidence 文件，
   生产与回放统一读仓库内 config/sentiment/market-data-input.v1.json 合同；
   证据为字节级一致（见下）。
5. W2 修复（远端 4d697d3c）已在 R3 集成进本分支，随本版本一并交付；
   其作用于 DAG 路由账本层，与生产 entry 过滤的关系仍待 W2 新日对照。

## 验证（全部 CN02 /srv/quanthus/work/p11-mvp-w1-r3.1-20261207/）

- 聚焦测试 30/30 通过（operator_mail、global_projection、resend_notifier、
  p11_route_promotion_repair）。
- run2 四天完整样张，失败条件逐日自动核查全部 PASS（含 R3.1 新增四条）。
  草稿 SHA256：
  2026-12-02 2c0c709ebcee4a55492a474b76a3d1d86c3d0224c029241043a3565290b6fa2c
  2026-12-03 227067ba463a9e50e1fda4efd848a7de8cd02bf93a6007ac30ac04fe719c428f
  2026-12-04 23b6b50458c91ca1527d58e9b6543ed2c25c57ecdc34453216a33e27860f29c8
  2026-12-07 b0c0e022fef13f2f76f1e55cb390726a4e82284a7f4a40aba33fdeaee7dcdbe3
- 生产入口与回放字节级一致证据：对同一封存输入分别用
  scripts/p11_isolated_sample.py（回放路径）与 config/sentiment/daily-eval/operator_mail.py
  CLI（生产入口路径）生成，四天 EMAIL-DRAFT.md 与 EMAIL-PACKAGE.json 全部 BYTE_IDENTICAL，
  对照输出保留在 run2 同级的 direct-out/ 与 logs。
- 生成命令：与 run2 目录 SAMPLE-RECEIPT.json 一致；一致性验证命令见其上方会话记录，
  均已写入 logs/。

## 未满足项与未决风险

1. 量子/MiniMax 冒烟仍不满足（entry 层 FILTERED/MISSING，未进 ordinal-3）；
   W2 修复在生产链路的生效依赖新日对照，当前阻塞未解除。
2. 解释层残留不足：锚点提取在无发言人/无数值标题上退化为首分句，
   “事件主体或官方渠道的后续确认”兜底条件在部分事件上偏泛；
   数值锚点在“5000亿”类标题上语义可读但截断式表达仍粗糙。
   完全内容化需要事件级摘要，列为 R3.1 后第一优先候选。
3. 市场温度仍为 UNAVAILABLE 事实状态；宏观政策仅个别日就绪；固定视角未扩池；
   持仓/观察清单沿用空配置——均与 R3 一致，性质未变。
4. 部署申请草案沿用 docs/design/p11-mvp-deployment-application-r3.md，
   两项 Owner 待决（current 软链接归属、sealed work 保留策略）未变。

## 后续由 PM 接管的动作

1. 固定版本与 run2 样张交审计席复审。
2. 12-07 封存后的新日影子对照补做后，再请 Owner 批准部署；禁止生产切换维持有效。
3. W1 停止待命。

## 恢复动作

读本文件；分支 codex/p11-mvp-w1 固定于交付消息哈希；
CN02 /srv/quanthus/work/p11-mvp-w1-r3.1-20261207/ 保留全部证据。


# P11 MVP R3 结构收尾交付记录

状态：DRAFT-2026-12-07；生产未切换。任务标记：P11/R3-STRUCTURE。
交付对象：现 PM 会话 01a24e77-ac70-72d0-8a1c-d855b9811f3d。审计席只审本文件绑定的最终固定提交。

## 固定版本

- 分支：codex/p11-mvp-r3-structure
- 基底合并：origin/codex/p11-mvp@2d347b3333d152b426d72adddf005680e0e24821 + codex/p11-mvp-w1@1d97a6baff75a2f7d0dfc9f954587a7e13c3671d。
- W2 起点材料：codex/p11-mvp-w2-r3@4d697d3cada5235275374ad8ddc83cd2d6ad6244；ee2d5c11 已确认为 R3.2 祖先，未重复引入。
- 最终 commit/tree、CN02 检出、命令、日志与样张哈希在本文件验收后补齐。

## 结构改动

1. 正式渲染入口 config/sentiment/daily-eval/operator_mail.py 从封存绑定的 FORECASTS.json 构建晋升池：
   state=JUDGED 且 ordinal 为 2 或 3 的事件跨三版本按 matter 合并，固定视角不再只从 BRIEF-CARDS.json 五卡分配。
2. 固定视角按 config/sentiment/topic-families.v1.json 的版本化主题族从各自晋升候选取内容；
   无相关配置时显式不路由，不以案例词救结果。global_projection.py 删除内嵌 MiniMax、量子、加密、密码等案例反推回落表。
3. 动态主导事件优先取未进入固定卡的晋升候选；若高影响候选已全部进入固定卡，则仍按同一四维规则在全量晋升池中取主导。
   排序只使用影响范围、预期外程度、持续性、证据质量的确定性代理，不按方向或证据时间。
4. 删除数值锚点拼句和类型化观察条件；锚点为空时回落到已审计通过的对象驱动通用句。解释层模型化、新总判断、系统性硬风险置顶不在本轮范围。
5. watchlist 配置文件存在但清单为空时，持仓/观察清单板块显示“无重大变化”，不再误显示未配置；样张与生产入口共用 config/sentiment/watchlist.v1.json。
6. 市场温度只记录 astock 0.9.11 已部署能力边界；CN02 当前无治理后的当日宽基/成交额/涨跌家数产品或指针，仍按合同显式 UNAVAILABLE，不补采、不开数据源。

## 运行边界

- Mac 本机未运行测试、回放、数据处理或容器；只做读写、git、协调和 SSH。
- CN02 隔离作业根：/srv/quanthus/work/p11-mvp-r3-structure-20261207/。
- 生产 cron、生产代码、正式发信、付费 key、新 provider、系统服务、共享文件、P10 修复、main 合并均未变更。

## 待补验收结果

待 CN02 固定检出走完后补齐：maintenance_checks、聚焦回归、make check、四天样张/直接入口字节一致、
12-02 后量子与 MiniMax 冒烟实际结果、12-08 影子输入可用性和风险。

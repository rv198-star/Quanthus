# P11 第 36 条正文缺口定向修复交付（审计 FAIL cc750583 后返修版）

## 固定对象

- 分支：codex/p11-d36-text-gaps（已推送 GitHub）
- 交付头 commit/tree：见交付时 rev-parse（实现与验证闭包 50fd7b0887f6530a565cc4559502d039e883b3e6；文档提交仅追加本文件）
- 基底：已审 D29 固定头 5deb9bf655e793c762e8fdde4bf86da743a76487（R5 回退边界 b12df522 保留；D29 仍按既有安排独立报批，本候选在其上叠加，不并入 D29 批准范围）
- 差异范围：config/sentiment/daily-eval/operator_mail.py、src/quanthus/sentiment/global_projection.py、tests/unit/sentiment/test_global_projection.py、test_operator_mail.py；未触生产、cron、行情、采集、Astock、P10、CURRENT、main；未发送

## 两处缺口与修复（首轮方案，已被审计 FAIL 取代，见下方返修说明）

首轮交付 50fd7b08 用字符级删"的/了"合并重述快讯并修复 target 读取。审计 cc750583 判定 FAIL：固定 tree 误报、字符级规则误并不同主体/对象/方向。target 修复本身被审计确认有效并保留。首轮证据保留于 /srv/quanthus/work/p11-mvp-d36-text-gaps-20261209/ 作历史对照，不再作为候选。

## 返修说明（审计 FAIL cc750583 两项阻断处置）

阻断一（固定对象 tree 不符）：已确证。50fd7b08 的真实 tree 为 8a0fa268929ea4caf9aadc0447c5d541f5a7e043，首轮回件误抄父提交 tree（d008199f 属 9b818c22）。本次返修交付以 git cat-file 逐项核对：返修提交 c040dc2730a745bd9c7dc7a1b92654f6df75a49a，真实 tree 1eff7186c42ff21f966ae69e58240d78e3ce72ed（git rev-parse HEAD^{tree} 与 cat-file 一致，CN02 检出同一值）。

阻断二（字符级删"的/了"误并）：已撤回。审计复现证明该规则把不同主体（美的集团/美集团）、不同对象（李的控股/李控股）和相反方向事实压成一条。返修分析结论：在字符层面不存在安全的通用合并规则——"了解/为了/美的"等内容词含同一字符，无受控分词无法区分语法助词与词内字，而 jieba/pkuseg 在生产 Python 3.10.12 环境均不可用，新增依赖超出本返修范围；封存证据中 INPUTS.title_trigrams 是上游 matter 分组的输入而非同事件身份证明，上游分组本身已把两条快讯判为不同 matter。按审计 Option B 与 PM 指示交付最窄安全候选：

- 合并只保留 D29 既有的精确归一标题合并（去空白/标点/据悉后逐字相同）；重述快讯不再合并，各居其位
- 准确停点：跨文档重述（如 12-09 车规芯片两条）的合并在当前证据基础上不可证安全，属上游 matter 分组的证据问题，渲染层不猜；该处缺口以停点收口而非误并
- 已通过审计的封存 target 修复完整保留：impact_scope 读 target+instrument 并集、跨版本合并、阅读标签去重；独立反例（GOLD/TELECOM_COMPUTE/OTHER_SECTOR/UNAVAILABLE）继续通过

## 返修验证（CN02 /srv/quanthus/work/p11-mvp-d36-text-gaps-repair-20261209/，NexusDock 通道，Python 3.10.12）

- 检出 c040dc27，tree 1eff7186（与 Mac 端 rev-parse 一致），工作树干净
- 聚焦 43/43（focused.log）：含审计反例全套——不同主体、不同对象、不同动作、不同时间、发生状态不同均不合并；粒子重述在无身份证据时不合并（准确停点）；精确重述仍合并
- sentiment 全套 284/284；compileall rc=0；maintenance --base 5deb9bf6 rc=0 selected/executed 空；全仓收集错误 147 与 D29 基线 diff 为空（既有依赖基线）
- 同 12-09 封存对照：候选草稿 sha256 a08c7324dc0a0d92ace3289be9ebbf955e04be9cbfdc160c0e4c58680a5ad7b6 与 D29 基线逐字节一致（合并收窄后该日事实面回到 D29；target 修复在该日前三名构图下无可见差异，其价值由独立反例与单测证明）

## 相对 D29 的最终差异

src/quanthus/sentiment/global_projection.py：仅 _impact_labels 去重、merge_duplicate_pairs 文档化的精确合并语义（行为同 D29）；config/sentiment/daily-eval/operator_mail.py：impact_scope 读封存 target+instrument 并集、跨版本合并。测试新增独立反例。

## 未决项与边界

- 车规芯片重述合并在上游 matter 分组给出同事件身份证据前不做，属准确停点；若 Owner 后续要求，需先解决受控分词或上游分组证据
- 12-09 已发日报不回写、不补发；未参与调整交易日的复核由 PM 组织
- 人名脱敏占位、行情、解释层、生产、cron、采集、Astock、P10、CURRENT、main 均未触碰；未发送
- 固定后请 PM 交原审计席复审

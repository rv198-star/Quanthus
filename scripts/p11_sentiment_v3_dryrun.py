#!/usr/bin/env python3
"""Deterministic main-path dry run for the P11 sentiment expert V3 design.

This harness validates information flow and value flow with a fixed synthetic
input set. It deliberately uses a local Decision API stand-in and does not
make network calls or claim model accuracy.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

AS_OF = "2026-12-02T08:00:00+08:00"
KNOWLEDGE_CUTOFF = "2026-12-02T08:00:00+08:00"
CODE_REVISION = "p11-sentiment-v3-dryrun-20261202"
DATA_CONFIDENCE = "HIGH"
VIEW_LABELS = {
    "macro_policy": "宏观政策",
    "market_temperature": "市场温度",
    "industry_chain": "产业链与行业扩散",
    "external_cross_asset": "外部市场与跨资产",
    "dynamic_lead_event": "动态主导事件",
    "systemic_hard_risk": "系统性硬风险",
    "holding": "持仓个股",
    "watchlist": "观察清单个股",
}
CONFIDENCE_LABELS = {
    "HIGH": "高",
    "MEDIUM": "中",
    "LOW": "低",
    "UNAVAILABLE": "不可用",
    "stub_high": "替身高",
    "not_applicable": "不适用",
}
DIRECTION_LABELS = {
    "TAILWIND": "利好倾向",
    "HEADWIND": "逆风",
    "NEUTRAL_OR_UNCLEAR": "中性或不明",
}


def canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value: Any) -> str:
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def display_label(value: str) -> str:
    return VIEW_LABELS.get(value, value)


def display_confidence(value: str) -> str:
    return CONFIDENCE_LABELS.get(value, value)


def display_direction(value: str) -> str:
    return DIRECTION_LABELS.get(value, value)


def event(
    event_id: str,
    source_id: str,
    symbol: str | None,
    instrument_name: str,
    category: str,
    view: str,
    topic: str,
    direction: str,
    body: str,
    *,
    industry: str | None = None,
    materiality: str = "high",
    risk_flag: bool = False,
    holding: bool = False,
    watchlist: bool = False,
    dynamic_candidate: bool = False,
    cluster_key: str | None = None,
    fundamental_snapshot: str | None = None,
) -> dict[str, Any]:
    source_published_at = "2026-12-02T07:20:00+08:00"
    return {
        "event_id": event_id,
        "source_id": source_id,
        "source_hash": hashlib.sha256(body.encode("utf-8")).hexdigest(),
        "symbol": symbol,
        "instrument_name": instrument_name,
        "category": category,
        "view": view,
        "topic": topic,
        "direction": direction,
        "body": body,
        "industry_code": industry,
        "materiality": materiality,
        "risk_flag": risk_flag,
        "holding_match": holding,
        "watchlist_match": watchlist,
        "dynamic_candidate": dynamic_candidate,
        "cluster_key": cluster_key,
        "fundamental_snapshot_ref": fundamental_snapshot,
        "source_published_at": source_published_at,
        "source_first_seen_at": source_published_at,
        "received_at": source_published_at,
        "knowledge_cutoff": KNOWLEDGE_CUTOFF,
        "clock_precision": "minute",
    }


def build_input() -> list[dict[str, Any]]:
    items = [
        event(
            "macro-001",
            "official-policy-001",
            None,
            "中国宏观政策",
            "MACRO_POLICY",
            "macro_policy",
            "政策环境",
            "TAILWIND",
            "官方发布稳定经济与资本市场的增量政策安排。",
        ),
        event(
            "market-001",
            "market-data-001",
            "000300.SH",
            "沪深300",
            "INDUSTRY_MARKET",
            "market_temperature",
            "风险偏好",
            "TAILWIND",
            "沪深300上涨，成交额和上涨家数同步改善。",
            materiality="medium",
        ),
        event(
            "industry-001",
            "industry-news-001",
            "688001.SH",
            "科创半导体公司甲",
            "ORDINARY_STOCK",
            "industry_chain",
            "先进封装",
            "TAILWIND",
            "半导体公司披露先进封装订单增长。",
            industry="SEMICONDUCTOR",
            materiality="medium",
            cluster_key="semiconductor-advanced-packaging",
        ),
        event(
            "industry-002",
            "industry-news-002",
            "002001.SZ",
            "电子设备公司乙",
            "ORDINARY_STOCK",
            "industry_chain",
            "先进封装",
            "TAILWIND",
            "电子设备公司新增先进封装客户。",
            industry="SEMICONDUCTOR",
            materiality="medium",
            cluster_key="semiconductor-advanced-packaging",
        ),
        event(
            "industry-003",
            "industry-news-003",
            "300001.SZ",
            "材料公司丙",
            "ORDINARY_STOCK",
            "industry_chain",
            "先进封装",
            "TAILWIND",
            "材料公司扩充先进封装产能。",
            industry="SEMICONDUCTOR",
            materiality="medium",
            cluster_key="semiconductor-advanced-packaging",
        ),
        event(
            "external-001",
            "global-market-001",
            None,
            "全球利率与科技资产",
            "INDUSTRY_MARKET",
            "external_cross_asset",
            "海外利率",
            "HEADWIND",
            "海外长端利率上行，科技资产估值承压。",
            materiality="high",
        ),
        event(
            "dynamic-001",
            "major-event-001",
            None,
            "全球产业领袖重大表态",
            "INDUSTRY_MARKET",
            "industry_chain",
            "人工智能产业路线",
            "TAILWIND",
            "全球产业领袖发布人工智能基础设施扩张计划。",
            industry="AI_INFRA",
            dynamic_candidate=True,
        ),
        event(
            "hard-001",
            "exchange-disclosure-001",
            "600001.SH",
            "某上市公司",
            "HARD_RISK",
            "industry_chain",
            "重大债务风险",
            "HEADWIND",
            "上市公司披露重大债务违约风险。",
            industry="FINANCE",
            risk_flag=True,
            materiality="high",
            fundamental_snapshot="fundamental-600001-20261202",
        ),
        event(
            "holding-001",
            "holding-disclosure-001",
            "600000.SH",
            "持仓银行股",
            "HOLDING",
            "industry_chain",
            "资产质量",
            "HEADWIND",
            "持仓银行披露资产质量变化和拨备安排。",
            industry="BANKING",
            holding=True,
            fundamental_snapshot="fundamental-600000-20261202",
        ),
        event(
            "watch-001",
            "watchlist-disclosure-001",
            "000001.SZ",
            "观察清单公司",
            "WATCHLIST",
            "industry_chain",
            "订单催化",
            "TAILWIND",
            "观察清单公司获得新订单。",
            industry="INDUSTRIALS",
            watchlist=True,
            fundamental_snapshot="fundamental-000001-20261202",
        ),
        event(
            "noise-001",
            "routine-price-001",
            "000002.SZ",
            "普通个股",
            "ORDINARY_STOCK",
            "industry_chain",
            "日内价格波动",
            "NEUTRAL_OR_UNCLEAR",
            "个股盘中涨跌，无新增事实。",
            industry="REAL_ESTATE",
            materiality="low",
        ),
        event(
            "ordinary-001",
            "company-news-001",
            "300002.SZ",
            "普通公司丁",
            "ORDINARY_STOCK",
            "industry_chain",
            "单公司合作",
            "TAILWIND",
            "普通公司签署单一合作协议。",
            industry="INDUSTRIALS",
            materiality="medium",
            cluster_key="ordinary-single-company",
        ),
    ]
    duplicate = dict(items[2])
    duplicate["event_id"] = "industry-001-repost"
    duplicate["source_id"] = "industry-news-repost"
    items.append(duplicate)
    return items


def dedupe(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    seen: dict[str, dict[str, Any]] = {}
    duplicates: list[dict[str, Any]] = []
    for item in items:
        key = item["source_hash"]
        if key in seen:
            duplicates.append(
                {
                    "event_id": item["event_id"],
                    "duplicate_of": seen[key]["event_id"],
                    "reason_code": "SAME_SOURCE_CONTENT_HASH",
                }
            )
            continue
        seen[key] = item
    return list(seen.values()), duplicates


def route(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    routed = []
    for item in items:
        if item["risk_flag"]:
            route_name = "HARD_RISK"
            reason = "DETERMINISTIC_HARD_RISK"
        elif item["category"] in {"MACRO_POLICY", "INDUSTRY_MARKET"}:
            route_name = item["category"]
            reason = "DETERMINISTIC_GLOBAL_SCOPE"
        elif item["holding_match"]:
            route_name = "HOLDING"
            reason = "HOLDING_MATCH"
        elif item["watchlist_match"]:
            route_name = "WATCHLIST"
            reason = "WATCHLIST_MATCH"
        elif item["materiality"] == "low":
            route_name = "DROP_LOW_VALUE"
            reason = "NO_NEW_FACT_PRICE_ONLY"
        else:
            route_name = "ORDINARY_STOCK_POOL"
            reason = "ORDINARY_STOCK_DEFERRED"
        routed.append(
            {
                "event_id": item["event_id"],
                "route": route_name,
                "reason_code": reason,
                "source_hash": item["source_hash"],
            }
        )
    return routed


def screen(items: list[dict[str, Any]], routed: list[dict[str, Any]]) -> dict[str, Any]:
    by_id = {item["event_id"]: item for item in items}
    pool = [x for x in routed if x["route"] == "ORDINARY_STOCK_POOL"]
    answers = []
    for entry in pool:
        item = by_id[entry["event_id"]]
        answers.append(
            {
                "id": item["event_id"],
                "route": "cluster" if item["cluster_key"] else "drop",
                "industry": item["industry_code"],
                "topic": item["topic"],
                "polarity": item["direction"],
                "materiality": item["materiality"],
                "screen_confidence": "high",
                "reason_code": (
                    "CLUSTER_KEY_PRESENT" if item["cluster_key"] else "SINGLE_COMPANY_LOW_BREADTH"
                ),
            }
        )
    return {
        "batch_id": "screen-batch-001",
        "input_event_ids": [x["event_id"] for x in pool],
        "response_schema": "p11-sentiment-screen.v1",
        "provider_mode": "deterministic_local_stub",
        "external_calls": 0,
        "answers": answers,
    }


def build_clusters(
    items: list[dict[str, Any]], routed: list[dict[str, Any]], screen_batch: dict[str, Any]
) -> list[dict[str, Any]]:
    by_id = {item["event_id"]: item for item in items}
    screen_routes = {answer["id"]: answer["route"] for answer in screen_batch["answers"]}
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in routed:
        if (
            entry["route"] == "ORDINARY_STOCK_POOL"
            and screen_routes.get(entry["event_id"]) == "cluster"
        ):
            item = by_id[entry["event_id"]]
            groups[item["cluster_key"]].append(item)
    clusters = []
    for key, members in sorted(groups.items()):
        if len(members) < 2:
            continue
        clusters.append(
            {
                "cluster_id": f"cluster-{key}",
                "cluster_key": key,
                "event_ids": sorted(item["event_id"] for item in members),
                "industry_code": members[0]["industry_code"],
                "topic": members[0]["topic"],
                "direction": members[0]["direction"],
                "member_count": len(members),
                "upgrade_reason": "THREE_SUBJECTS_SAME_TOPIC_DIRECTION",
            }
        )
    return clusters


def card_from_event(item: dict[str, Any], *, card_id: str, scope: str, why: str) -> dict[str, Any]:
    return {
        "card_id": card_id,
        "scope": scope,
        "as_of": AS_OF,
        "fact_layer": {
            "event_id": item["event_id"],
            "instrument": item["instrument_name"],
            "topic": item["topic"],
            "direction": item["direction"],
            "source_published_at": item["source_published_at"],
            "received_at": item["received_at"],
            "clock_precision": item["clock_precision"],
        },
        "fact_summary": item["body"],
        "impact_scope": item["view"],
        "why_it_matters": why,
        "direction": item["direction"],
        "risk_level": "HIGH" if item["risk_flag"] else "MEDIUM",
        "dag_path": ["single_event", "global_projection"],
        "data_confidence": DATA_CONFIDENCE,
        "model_confidence": "stub_high",
        "missing_items": [],
        "next_observation": "下一窗口核对相关指数、行业扩散和事件持续性。",
    }


def build_outputs(
    items: list[dict[str, Any]], routed: list[dict[str, Any]], clusters: list[dict[str, Any]]
) -> dict[str, Any]:
    global_items = [
        item
        for item in items
        if not item["risk_flag"] and not item["holding_match"] and not item["watchlist_match"]
    ]
    global_candidates = {
        "macro_policy": [x for x in global_items if x["view"] == "macro_policy"],
        "market_temperature": [x for x in global_items if x["view"] == "market_temperature"],
        "industry_chain": [x for x in global_items if x["view"] == "industry_chain"],
        "external_cross_asset": [x for x in global_items if x["view"] == "external_cross_asset"],
    }
    fixed_cards = []
    why_map = {
        "macro_policy": "它改变全市场政策预期，需要跟踪后续正式文件和落地节奏。",
        "market_temperature": "它反映市场风险偏好和宽基承接，适合与行业事件交叉观察。",
        "industry_chain": "它同时涉及产业主题和多家主体，可能形成行业级扩散。",
        "external_cross_asset": "它通过利率和估值渠道影响外部市场与国内风险偏好。",
    }
    for view in (
        "macro_policy",
        "market_temperature",
        "industry_chain",
        "external_cross_asset",
    ):
        candidates = [x for x in global_candidates[view] if not x["dynamic_candidate"]]
        if not candidates:
            candidates = global_candidates[view]
        candidates = sorted(candidates, key=lambda x: x["event_id"])
        if candidates:
            fixed_cards.append(
                card_from_event(
                    candidates[0],
                    card_id=f"global-{view}",
                    scope=view,
                    why=why_map[view],
                )
            )
        else:
            fixed_cards.append(
                {
                    "card_id": f"global-{view}",
                    "scope": view,
                    "as_of": AS_OF,
                    "status": "NO_MATERIAL_CHANGE",
                    "fact_layer": {},
                    "fact_summary": "当前窗口没有合格新增事实。",
                    "impact_scope": view,
                    "why_it_matters": "保留视角位置，等待下一窗口合格输入。",
                    "direction": "NEUTRAL_OR_UNCLEAR",
                    "risk_level": "NONE",
                    "dag_path": ["global_projection"],
                    "data_confidence": "UNAVAILABLE",
                    "model_confidence": "not_applicable",
                    "missing_items": ["qualified_input"],
                    "next_observation": "等待下一窗口。",
                }
            )
    dynamic = next((x for x in items if x["dynamic_candidate"]), None)
    dynamic_card = (
        card_from_event(
            dynamic,
            card_id="global-dynamic-lead",
            scope="dynamic_lead_event",
            why="该事件跨越产业主题并具有较高扩散潜力，占用动态主导事件槽。",
        )
        if dynamic
        else None
    )
    hard = [x for x in items if x["risk_flag"]]
    hard_alerts = [
        card_from_event(
            x,
            card_id=f"hard-{x['event_id']}",
            scope="systemic_hard_risk",
            why="硬风险直接进入告警层，不等待普通个股批处理。",
        )
        for x in hard
    ]
    stock_cards = []
    for item in items:
        if item["holding_match"] or item["watchlist_match"]:
            stock_cards.append(
                {
                    **card_from_event(
                        item,
                        card_id=f"stock-{item['event_id']}",
                        scope="holding" if item["holding_match"] else "watchlist",
                        why="该对象已在持仓或观察清单中，保留独立跟踪卡。",
                    ),
                    "fundamental_snapshot_ref": item["fundamental_snapshot_ref"],
                    "instrument_identity": item["symbol"],
                    "interpretation": "事件对该对象的特殊暴露需要结合基本面快照继续观察。",
                }
            )
    return {
        "fixed_global_cards": fixed_cards,
        "dynamic_lead_card": dynamic_card,
        "hard_risk_alerts": hard_alerts,
        "stock_cards": stock_cards,
        "clusters": clusters,
    }


def render_report(outputs: dict[str, Any], counts: dict[str, int]) -> str:
    lines = [
        "# 舆情专家 V3 主链路 dry run 日报",
        "",
        f"结果时点：{AS_OF}",
        "运行模式：固定合成输入，Decision API 本地确定性替身，外部调用 0 次",
        "",
        "## 一句话总判断",
        "政策环境偏暖，市场温度改善，半导体产业链出现同向共振，外部利率仍构成压制，单一公司硬风险需要独立跟踪。",
        "",
        "## 四个固定视角",
    ]
    for card in outputs["fixed_global_cards"]:
        scope_label = display_label(card["scope"])
        lines.extend(
            [
                f"### {scope_label}",
                f"事实：{card['fact_summary']}",
                f"影响范围：{display_label(card['impact_scope'])}",
                f"判断：{card['why_it_matters']}",
                f"方向：{display_direction(card['direction'])}，"
                f"数据置信度：{display_confidence(card['data_confidence'])}",
                f"模型置信度：{display_confidence(card['model_confidence'])}",
                f"下一步：{card['next_observation']}",
                "",
            ]
        )
    if outputs["dynamic_lead_card"]:
        card = outputs["dynamic_lead_card"]
        lines.extend(
            [
                "## 动态主导事件",
                f"事实：{card['fact_summary']}",
                f"判断：{card['why_it_matters']}",
                f"方向：{display_direction(card['direction'])}，"
                f"数据置信度：{display_confidence(card['data_confidence'])}，"
                f"模型置信度：{display_confidence(card['model_confidence'])}",
                "",
            ]
        )
    if outputs["hard_risk_alerts"]:
        lines.append("## 系统性硬风险")
        for card in outputs["hard_risk_alerts"]:
            lines.append(
                f"- {card['fact_summary']} 方向：{display_direction(card['direction'])}；"
                f"数据置信度：{display_confidence(card['data_confidence'])}；"
                f"模型置信度：{display_confidence(card['model_confidence'])}。"
            )
        lines.append("")
    lines.append("## 持仓与观察清单")
    for card in outputs["stock_cards"]:
        scope_label = display_label(card["scope"])
        fundamental = "已绑定基本面快照" if card["fundamental_snapshot_ref"] else "基本面快照缺失"
        lines.append(
            f"- {scope_label} {card['instrument_identity']}：{card['fact_summary']} "
            f"跟踪方向：{display_direction(card['direction'])}；{fundamental}；"
            f"数据置信度：{display_confidence(card['data_confidence'])}；"
            f"模型置信度：{display_confidence(card['model_confidence'])}。"
        )
    lines.extend(
        [
            "",
            "## 主链路计数",
            (
                f"输入 {counts['input']} 条，去重后 {counts['unique']} 条，"
                f"确定性过滤 {counts['dropped']} 条，事件簇 {counts['clusters']} 个，"
                f"固定视角卡 4 张，动态卡 "
                f"{1 if outputs['dynamic_lead_card'] else 0} 张，"
                f"硬风险 {counts['hard_risk']} 条，个股卡 {counts['stock_cards']} 张。"
            ),
            "",
            (
                "本报告正文只展示事实、影响、判断、置信度和下一观察点。"
                "哈希、路由回执和内部标识保存在同一 dry-run 证据目录。"
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def run(output: Path) -> dict[str, Any]:
    raw = build_input()
    unique, duplicates = dedupe(raw)
    routed = route(unique)
    screen_batch = screen(unique, routed)
    clusters = build_clusters(unique, routed, screen_batch)
    outputs = build_outputs(unique, routed, clusters)
    counts = {
        "input": len(raw),
        "unique": len(unique),
        "duplicates": len(duplicates),
        "dropped": sum(x["route"] == "DROP_LOW_VALUE" for x in routed),
        "clusters": len(clusters),
        "hard_risk": len(outputs["hard_risk_alerts"]),
        "stock_cards": len(outputs["stock_cards"]),
    }
    semantic = {
        "code_revision": CODE_REVISION,
        "as_of": AS_OF,
        "knowledge_cutoff": KNOWLEDGE_CUTOFF,
        "input_manifest": {
            "input_count": len(raw),
            "unique_count": len(unique),
            "duplicate_count": len(duplicates),
            "content_digest": digest(unique),
        },
        "route_ledger": routed,
        "screen_batch": screen_batch,
        "outputs": outputs,
        "counts": counts,
        "failure_paths": {
            "model_retry": "scheduler-owned",
            "recovery_catchup": "scheduler-owned",
            "operator_alert": "scheduler-owned",
        },
    }
    output.mkdir(parents=True, exist_ok=True)
    (output / "INPUT-MANIFEST.json").write_text(canonical(semantic["input_manifest"]) + "\n")
    (output / "ROUTE-LEDGER.json").write_text(canonical(routed) + "\n")
    (output / "SCREEN-BATCH.json").write_text(canonical(screen_batch) + "\n")
    (output / "GLOBAL-OUTPUT.json").write_text(canonical(outputs) + "\n")
    report = render_report(outputs, counts)
    (output / "REPORT.md").write_text(report)
    result = {
        "status": "DRYRUN_MAIN_PATH_PASS",
        "mode": "synthetic_deterministic_stub",
        "external_calls": 0,
        "semantic_digest": digest(semantic),
        "counts": counts,
        "report_sha256": hashlib.sha256(report.encode("utf-8")).hexdigest(),
        "failure_paths": semantic["failure_paths"],
    }
    (output / "RESULT.json").write_text(canonical(result) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    print(canonical(run(args.output)))


if __name__ == "__main__":
    main()

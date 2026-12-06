"""Build the P11 Chinese five-plus-one daily projection from sealed event cards.

Four fixed perspectives plus one dynamic lead card, hard risk and watchlist
sections separate. All user-facing text is Chinese; internal enums and model
probabilities never enter the projection output.
"""

from __future__ import annotations

from typing import Any

SCHEMA = "quanthus.sentiment.global-projection.v3"

PERSPECTIVES: tuple[tuple[str, str, tuple[str, ...], str], ...] = (
    (
        "macro_policy",
        "宏观与政策",
        (
            "央行", "货币政策", "降准", "降息", "利率", "逆回购", "MLF", "LPR",
            "财政", "国务院", "发改委", "证监会", "交易所", "监管", "政策", "关税",
            "政治局", "两会", "央行行长", "银保监", "金监", "汇金", "社保", "养老",
            "房地产政策", "收储", "化债", "特别国债", "赤字",
        ),
        "国内外宏观政策与监管动向，影响全市场的政策预期。",
    ),
    (
        "market_temperature",
        "市场温度与宽基",
        (
            "沪指", "上证", "深成指", "创业板", "科创", "北证", "沪深300", "沪深 300",
            "A股", "A 股", "两市", "成交额", "涨停", "跌停", "涨跌", "个股", "牛市",
            "指数", "大盘", "开盘", "收盘", "融资", "两融", "新开户", "ETF 资金",
            "汇金增持", "回购", "增持",
        ),
        "A 股整体行情、成交与资金温度。",
    ),
    (
        "industry_supply_chain",
        "行业与产业链",
        (
            "半导体", "芯片", "算力", "服务器", "光模块", "AI", "人工智能", "大模型",
            "MiniMax", "量子", "加密", "密码", "机器人", "新能源", "锂电", "光伏",
            "储能", "汽车", "医药", "创新药", "疫苗", "白酒", "银行", "券商", "保险",
            "地产", "稀土", "有色", "铜", "铝", "锂", "煤炭", "钢铁", "化工",
            "军工", "船舶", "航空", "电力", "电网", "通信", "5G", "6G", "卫星",
            "半导体设备", "存储", "游戏", "影视", "家电", "农业", "猪",
        ),
        "具体行业或产业链环节的供需、成本与预期变化。",
    ),
    (
        "external_cross_asset",
        "外部市场与跨资产",
        (
            "美股", "道指", "纳指", "标普", "纳斯达克", "美联储", "美元",
            "美债", "日元", "欧元", "英镑", "人民币", "汇率", "离岸", "在岸", "港元",
            "港股", "恒生", "黄金", "金价", "白银", "原油", "油价", "布伦特", "WTI",
            "期货", "大宗", "铜价", "中概股", "比特币", "加密货币", "欧股", "日经",
            "韩国", "新兴市场", "特斯拉", "英伟达", "苹果", "微软", "谷歌", "亚马逊",
        ),
        "海外市场、汇率、利率与大宗商品的传导线索。",
    ),
)

PERSPECTIVE_TITLES = {key: title for key, title, _, _ in PERSPECTIVES}

TARGET_LABELS = {
    "BROAD_MARKET": "全市场（沪深 300）",
    "SEMICONDUCTOR": "半导体",
    "TELECOM_COMPUTE": "通信与算力",
    "NEW_ENERGY_VEHICLE": "新能源车",
    "SOLAR": "光伏",
    "INNOVATIVE_DRUG": "创新药",
    "GOLD": "黄金",
    "NONFERROUS": "有色金属",
    "HIGH_DIVIDEND": "红利与高股息",
    "OTHER_SECTOR": "清单外行业",
    "NONE": "无明确对象",
}

INSTRUMENT_LABELS = {
    "000300.SH": "全市场（沪深 300）",
    "512480": "半导体",
    "515880": "通信与算力",
    "515030": "新能源车",
    "515790": "光伏",
    "159992": "创新药",
    "518880": "黄金",
    "512400": "有色金属",
    "510880": "红利与高股息",
}

DIRECTION_LABELS = {
    "TAILWIND": "偏利好",
    "HEADWIND": "偏利空",
    "CONFLICT": "多空冲突",
    "ABSTAINED": "方向不明",
    "NO_CLEAR_A_SHARE_DIRECTION": "无明确 A 股方向",
    "NEUTRAL_OR_UNCLEAR": "方向不明",
    "UNAVAILABLE": "缺失",
}

DIRECTION_WATCH = {
    "TAILWIND": "关注该方向能否获得后续事实与资金的持续验证，警惕情绪透支后的回吐。",
    "HEADWIND": "关注利空是否扩散到关联环节，以及是否出现官方回应、对冲政策或数据证伪。",
    "CONFLICT": "同一事件不同解读方向冲突，等待更明确的单一事实落地再评估。",
    "ABSTAINED": "保持观察，等待可判定方向的新事实。",
}

GRADE_LABELS = {
    "official": "官方或一手披露",
    "attributed": "媒体署名快讯",
    "media": "媒体报道",
    "UNGRADED": "来源等级缺失，按低可信处理",
}


def consensus_direction(card: dict[str, Any]) -> str:
    directions = [d for d in card.get("direction", {}).values() if d]
    if not directions:
        return "UNAVAILABLE"
    settled = set(directions)
    if len(settled) == 1:
        return directions[0]
    return "CONFLICT"


def _impact_labels(card: dict[str, Any]) -> list[str]:
    labels = []
    for scope in card.get("impact_scope", []):
        if str(scope) in ("UNAVAILABLE", "None", ""):
            continue
        labels.append(TARGET_LABELS.get(str(scope), INSTRUMENT_LABELS.get(str(scope), str(scope))))
    return labels or ["未映射对象"]


def _route(title: str) -> str | None:
    order = ("industry_supply_chain", "external_cross_asset", "macro_policy", "market_temperature")
    for key in order:
        keywords = next(item[2] for item in PERSPECTIVES if item[0] == key)
        lowered = title.lower()
        if any(keyword.lower() in lowered for keyword in keywords):
            return key
    return None


def _evidence_reliability(card: dict[str, Any], grade: str) -> str:
    parts = []
    parts.append(GRADE_LABELS.get(grade, GRADE_LABELS["UNGRADED"]))
    direction = consensus_direction(card)
    if direction == "CONFLICT":
        parts.append("三个版本判断不一致，证据分歧大")
    elif direction in ("TAILWIND", "HEADWIND"):
        parts.append("三个版本方向一致" if len(set(card.get("direction", {}).values())) == 1 else "版本判断基本一致")
    else:
        parts.append("方向未判定")
    times = sorted(t for t in card.get("evidence_time", []) if t not in (None, "UNAVAILABLE"))
    if times:
        parts.append(f"证据时点 {times[0][:16].replace('T', ' ')}")
    return "；".join(parts)


def _title_record(value: Any) -> dict[str, str]:
    if isinstance(value, dict):
        return {
            "title": str(value.get("title") or ""),
            "grade": str(value.get("grade") or "UNGRADED"),
        }
    return {"title": str(value or ""), "grade": "UNGRADED"}


def _event_entry(card: dict[str, Any], titles: dict[str, Any]) -> dict[str, Any]:
    event_id = str(card.get("event", "UNAVAILABLE"))
    record = _title_record(titles.get(event_id))
    direction = consensus_direction(card)
    return {
        "event_id": event_id,
        "title": record["title"] or "标题缺失",
        "title_missing": not record["title"],
        "grade": record["grade"],
        "direction": direction,
        "direction_label": DIRECTION_LABELS.get(direction, "方向不明"),
        "impact_labels": _impact_labels(card),
        "impact_scope": card.get("impact_scope", []),
        "evidence_time": sorted(t for t in card.get("evidence_time", []) if t),
        "reliability": _evidence_reliability(card, record["grade"]),
        "watch": DIRECTION_WATCH.get(direction, DIRECTION_WATCH["ABSTAINED"]),
    }


def _why_matters(perspective_key: str, entry: dict[str, Any]) -> str:
    direction = entry["direction"]
    scope = "、".join(entry["impact_labels"])
    reason = next((r for k, _, _, r in PERSPECTIVES if k == perspective_key), "")
    if direction == "TAILWIND":
        return f"该事件属于{reason}若属实，对{scope}方向偏利好，会改变对应板块的预期。"
    if direction == "HEADWIND":
        return f"该事件属于{reason}若属实，对{scope}方向偏利空，会压制对应板块的预期。"
    return f"该事件属于{reason}当前证据不足以确定单一方向，列入观察。"


def _fixed_card(
    perspective_key: str,
    result_date: str,
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    key, title, _, _reason = next(p for p in PERSPECTIVES if p[0] == perspective_key)
    if not entries:
        missing = {
            "macro_policy": "合格宏观政策输入",
            "market_temperature": "合格行情与温度指标输入",
            "industry_supply_chain": "可归因行业事件输入",
            "external_cross_asset": "合格外部市场与跨资产输入",
        }[perspective_key]
        return {
            "card_id": f"{result_date}:{perspective_key}",
            "perspective": perspective_key,
            "title": title,
            "status": "UNAVAILABLE",
            "fact_summary": f"今日输入中没有可归入本视角的合格事件，保留资料缺口。",
            "missing_items": [missing],
            "events": [],
        }
    status = "READY"
    if perspective_key == "market_temperature":
        status = "PARTIAL"
    events = []
    for entry in entries:
        events.append(
            {
                "title": entry["title"],
                "direction_label": entry["direction_label"],
                "impact": "、".join(entry["impact_labels"]),
                "why_matters": _why_matters(perspective_key, entry),
                "reliability": entry["reliability"],
                "watch": entry["watch"],
                "title_missing": entry["title_missing"],
                "evidence_time": entry["evidence_time"],
            }
        )
    titles_joined = "；".join(e["title"] for e in events)
    fact = f"本视角今日命中 {len(events)} 条入卡事件：{titles_joined[:180]}"
    missing = ["qualified_market_temperature_facts"] if status == "PARTIAL" else []
    return {
        "card_id": f"{result_date}:{perspective_key}",
        "perspective": perspective_key,
        "title": title,
        "status": status,
        "fact_summary": fact,
        "missing_items": missing,
        "events": events,
    }


def build_global_projection(
    event_cards: list[dict[str, Any]],
    *,
    result_date: str,
    titles: dict[str, str] | None = None,
    watchlist: dict[str, list[str]] | None = None,
    dynamic_pool: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return the four fixed perspectives, dynamic lead, hard risk and watchlist.

    Ordering uses the frozen deterministic promotion rule only: judged direction
    over undecided, broad-market impact over single-sector, later first-seen
    evidence over earlier, event id as the final tiebreak. Model confidence and
    joint probabilities never participate in ordering or selection.
    """
    titles = titles or {}
    entries = []
    for card in event_cards:
        merged = dict(card)
        merged.setdefault("event", card.get("event", "UNAVAILABLE"))
        entries.append((card, _event_entry(card, titles)))

    def rank_key(pair: tuple[dict[str, Any], dict[str, Any]]) -> tuple[int, int, str, str]:
        entry = pair[1]
        directional = 0 if entry["direction"] in ("TAILWIND", "HEADWIND") else 1
        broad = 0 if "BROAD_MARKET" in entry["impact_scope"] else 1
        seen = max((str(t) for t in entry["evidence_time"] if t), default="")
        inverted = "".join(chr(0x10FFFF - ord(c)) for c in seen)
        return (directional, broad, inverted, entry["event_id"])

    pool_entries = []
    for card in dynamic_pool or []:
        pool_entries.append((card, _event_entry(card, titles)))

    routed: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {
        key: [] for key, _, _, _ in PERSPECTIVES
    }
    for card, entry in entries:
        key = _route(entry["title"]) if not entry["title_missing"] else None
        if key is not None:
            routed[key].append((card, entry))

    fixed = []
    used_events: set[str] = set()
    for key, _title, _k, _r in PERSPECTIVES:
        ranked = sorted(routed[key], key=rank_key)
        chosen_entries = [entry for _card, entry in ranked[:3]]
        for entry in chosen_entries:
            used_events.add(entry["event_id"])
        fixed.append(_fixed_card(key, result_date, chosen_entries))

    dynamic = None
    lead_source = "none"
    unused_pool = [pair for pair in pool_entries if pair[1]["event_id"] not in used_events]
    candidates = sorted(unused_pool or pool_entries or entries, key=rank_key)
    if unused_pool:
        lead_source = "high_impact_pool"
    elif pool_entries:
        lead_source = "high_impact_pool_shared"
    elif entries:
        lead_source = "brief_fallback"
    if candidates:
        _card, lead = candidates[0]
        dynamic = {
            "title": lead["title"],
            "direction_label": lead["direction_label"],
            "impact": "、".join(lead["impact_labels"]),
            "fact_summary": f"{lead['title']}（{lead['direction_label']}）",
            "why_matters": (
                "该事件来自高影响晋升池，按固定晋升规则（方向已判定优先、全市场影响优先、"
                "证据首见时间晚者优先）列为主导事件，与固定视角对照。"
                if lead_source.startswith("high_impact")
                else "今日没有高影响晋升事件，该事件按同一固定规则从入卡事件中选出。"
            ),
            "reliability": lead["reliability"],
            "watch": lead["watch"],
            "title_missing": lead["title_missing"],
            "evidence_time": lead["evidence_time"],
            "direction": lead["direction"],
            "impact_scope": lead["impact_scope"],
            "promotion_source": lead_source,
        }

    hard_risk = []
    for card, entry in entries:
        if entry["direction"] in ("HEADWIND", "CONFLICT") and (
            "BROAD_MARKET" in entry["impact_scope"] or entry["direction"] == "HEADWIND"
        ):
            hard_risk.append(
                {
                    "title": entry["title"],
                    "direction_label": entry["direction_label"],
                    "impact": "、".join(entry["impact_labels"]),
                    "reliability": entry["reliability"],
                    "watch": entry["watch"],
                    "title_missing": entry["title_missing"],
                }
            )

    configured = watchlist or {}
    watch_entries = []
    for key in ("holdings", "watchlist"):
        symbols = configured.get(key) or []
        if not symbols:
            continue
        for symbol in symbols:
            matched = [
                entry["title"]
                for _card, entry in entries
                if symbol in entry["impact_scope"] and not entry["title_missing"]
            ]
            watch_entries.append(
                {
                    "symbol": symbol,
                    "kind": key,
                    "label": TARGET_LABELS.get(symbol, symbol),
                    "matched_titles": matched[:5],
                }
            )

    return {
        "schema": SCHEMA,
        "result_date": result_date,
        "fixed_global_cards": fixed,
        "dynamic_lead_card": dynamic,
        "hard_risk_alerts": hard_risk,
        "watchlist_sections": {
            "configured": bool(watch_entries),
            "entries": watch_entries,
        },
        "event_card_count": len(event_cards),
        "title_missing_count": sum(1 for _c, e in entries if e["title_missing"]),
    }


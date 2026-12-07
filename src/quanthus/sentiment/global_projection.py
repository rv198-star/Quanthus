"""Build the P11 Chinese five-plus-one daily projection from sealed event cards.

Four fixed perspectives plus one dynamic lead card, hard risk and watchlist
sections separate. All user-facing text is Chinese; internal enums and model
probabilities never enter the projection output.
"""

from __future__ import annotations

from typing import Any

SCHEMA = "quanthus.sentiment.global-projection.v4"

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

def _watch(entry_direction: str, impact: str, condition: str, subject: str) -> str:
    topic = subject if subject else f"影响{impact}的该事件"
    if entry_direction == "TAILWIND":
        return f"围绕{topic}观察：{condition}；若兑现且{impact}的资金反应同向，则预期修正成立，否则按短期噪音处理。"
    if entry_direction == "HEADWIND":
        return f"围绕{topic}观察：{condition}；若利空扩散到{impact}的关联环节则压力确立，出现证伪数据或对冲政策则解除。"
    if entry_direction == "CONFLICT":
        return f"围绕{topic}观察：{condition}；多空分歧需要更明确的单一事实落地，此前不对{impact}定性。"
    return f"围绕{topic}观察：{condition}；出现可判定方向的新事实时再评估{impact}，此前保持观察。"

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


def _flatten_families(config: dict[str, Any]) -> dict[str, list[tuple[str, str, str]]]:
    """Return perspective key -> ordered (family, label, keywords-list-joined) matchers."""
    result: dict[str, list[tuple[str, str, list[str]]]] = {}
    for perspective in config.get("perspectives", []):
        result[perspective["key"]] = [
            (family["family"], family["label"], list(family["keywords"]))
            for family in perspective.get("families", [])
        ]
    return result


def load_topic_config(path: Any) -> dict[str, Any]:
    import json

    return json.loads(path.read_bytes())


def _route(title: str, families: dict[str, list[tuple[str, str, list[str]]]] | None = None) -> str | None:
    order = ("industry_supply_chain", "external_cross_asset", "macro_policy", "market_temperature")
    lowered = title.lower()
    if families:
        for key in order:
            for _family, _label, keywords in families.get(key, []):
                if any(keyword.lower() in lowered for keyword in keywords):
                    return key
        return None
    for key in order:
        keywords = next(item[2] for item in PERSPECTIVES if item[0] == key)
        if any(keyword.lower() in lowered for keyword in keywords):
            return key
    return None


def match_hard_risk_family(title: str, config: dict[str, Any]) -> str | None:
    lowered = title.lower()
    for family in config.get("hard_risk_families", []):
        if any(keyword.lower() in lowered for keyword in family["keywords"]):
            return str(family["label"])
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
    ordinals = [v for v in card.get("ordinal", {}).values() if isinstance(v, int)]
    anchor, condition = _anchor_and_condition(record["title"])
    return {
        "event_id": event_id,
        "title": record["title"] or "标题缺失",
        "title_missing": not record["title"],
        "grade": record["grade"],
        "anchor": anchor,
        "watch_condition": condition,
        "direction": direction,
        "direction_label": DIRECTION_LABELS.get(direction, "方向不明"),
        "impact_labels": _impact_labels(card),
        "impact_scope": card.get("impact_scope", []),
        "evidence_time": sorted(t for t in card.get("evidence_time", []) if t),
        "reliability": _evidence_reliability(card, record["grade"]),
        "watch": _watch(direction, "、".join(_impact_labels(card)), condition, anchor),
        "ordinal_max": max(ordinals) if ordinals else 0,
        "document_count": int(card.get("document_count") or 1),
    }


def _why_matters(perspective_key: str, entry: dict[str, Any]) -> str:
    direction = entry["direction"]
    scope = "、".join(entry["impact_labels"])
    anchor = entry.get("anchor")
    if direction == "TAILWIND":
        if anchor:
            return (
                f"{anchor}若兑现，{scope}的供需、成本或政策环境改善，"
                f"其幅度看{entry.get('watch_condition', '后续事实')}。"
            )
        return (
            f"{scope}因该事件获得正向预期：传导链条是事件事实改善{scope}的供需、"
            f"成本或政策环境，幅度看{entry.get('watch_condition', '后续事实')}。"
        )
    if direction == "HEADWIND":
        if anchor:
            return (
                f"{anchor}若成立，{scope}的基本面或风险偏好承压，"
                f"压力大小看{entry.get('watch_condition', '后续事实')}及是否扩散到关联环节。"
            )
        return (
            f"{scope}因该事件承压：事件事实削弱{scope}的基本面或风险偏好，"
            f"压力大小看{entry.get('watch_condition', '后续事实')}及是否扩散到关联环节。"
        )
    if anchor:
        return (
            f"{anchor}对{scope}的方向影响未定：现有证据同时支持多空解读，"
            f"定性看{entry.get('watch_condition', '后续事实')}。"
        )
    return (
        f"该事件对{scope}的方向影响未定：现有证据同时支持多空解读，"
        f"定性看{entry.get('watch_condition', '后续事实')}。"
    )


def _anchor_and_condition(title: str) -> tuple[str, str]:
    """Extract an event anchor and its observable condition from a Chinese headline.

    The anchor names what the event claims; the condition names what a reader can
    watch next. Both are deterministic transformations of the title, never
    case-specific keywords.
    """
    import re

    clean = title.strip().rstrip("。")
    first_clause = re.split("[，。；：、]", clean, maxsplit=1)[0] or clean
    speaker = ""
    if "：" in clean:
        speaker = clean.split("：", 1)[0].strip()
    raw_numbers = re.findall(r"\d+(?:\.\d+)?(?:%|万亿|亿|万|个基点|bp)?", clean)
    numbers = []
    for number in raw_numbers:
        digits = number.rstrip("%万亿个基点bp")
        if re.fullmatch(r"(19|20)\d{2}", digits):
            continue
        if re.fullmatch(r"\d{1,2}", digits) and not re.search(r"[%亿万]|基点|bp", number):
            continue
        numbers.append(number)
    numbers = numbers[:1]
    anchor = clean[:36]
    if speaker and len(speaker) <= 24:
        if numbers:
            anchor = f"{speaker}提到的{numbers[0]}相关表态"
        else:
            anchor = f"{speaker}的表态"
    elif numbers:
        anchor = f"{first_clause[:18]}中{numbers[0]}这一量化事实"
    else:
        anchor = ""
    if re.search(r"战争|冲突|触雷|袭击|军演|导弹|开火", clean):
        return anchor, "局势是否升级及航运与能源价格反应"
    if re.search(r"央行|美联储|降准|降息|加息|利率|MLF|LPR|国债收益率", clean):
        return anchor, "后续议息与公开市场操作、关键数据公布"
    if re.search(r"关税|制裁|出口管制|贸易", clean):
        return anchor, "正式文件签署、执行细则与受影响方反制"
    if re.search(r"出口|营收|出货|订单|产量|销量|价格|市场规模", clean):
        return anchor, "下一周期同类数据是否延续该趋势"
    if re.search(r"政策|监管|新规|试点|批复|产业政策", clean):
        return anchor, "配套细则、首批落地名单与执行进度"
    return anchor, "事件主体的后续披露是否证实或修正该说法"


def _fixed_card(
    perspective_key: str,
    result_date: str,
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    key, title, _, _reason = next(p for p in PERSPECTIVES if p[0] == perspective_key)
    if not entries:
        missing = {
            "macro_policy": "合格宏观政策输入",
            "industry_supply_chain": "可归因行业事件输入",
            "external_cross_asset": "合格外部市场与跨资产输入",
        }.get(perspective_key)
        return {
            "card_id": f"{result_date}:{perspective_key}",
            "perspective": perspective_key,
            "title": title,
            "status": "UNAVAILABLE",
            "fact_summary": (
                "当日无可用的市场行情与广度数据，本视角无法形成判断。"
                if perspective_key == "market_temperature"
                else "今日输入中没有可归入本视角的合格事件，保留资料缺口。"
            ),
            "missing_items": [missing] if missing else [],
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
    missing = ["当日无行情与广度指标，温度判断不完整"] if status == "PARTIAL" else []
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
    topic_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the four fixed perspectives, dynamic lead, hard risk and watchlist.

    The dynamic lead ranks on impact scope, surprise, persistence and evidence
    quality only - never on direction or evidence recency. Hard risk only
    lists delisting, suspension, restructuring, major regulatory action,
    major litigation and default events matched by versioned topic families.
    """
    titles = titles or {}
    families = _flatten_families(topic_config) if topic_config else None
    entries = []
    for card in event_cards:
        merged = dict(card)
        merged.setdefault("event", card.get("event", "UNAVAILABLE"))
        entries.append((card, _event_entry(card, titles)))

    def rank_key(pair: tuple[dict[str, Any], dict[str, Any]]) -> tuple[int, int, int, int, str]:
        entry = pair[1]
        broad = {"BROAD_MARKET", "000300.SH"} & set(entry["impact_scope"])
        scope_rank = 0 if broad else (2 if entry["impact_labels"] == ["未映射对象"] else 1)
        surprise_rank = -int(entry.get("ordinal_max") or 0)
        persistence_rank = -int(entry.get("document_count") or 1)
        quality_rank = {"official": 0, "attributed": 1}.get(entry.get("grade"), 2)
        return (scope_rank, surprise_rank, persistence_rank, quality_rank, entry["event_id"])

    pool_entries = []
    for card in dynamic_pool or []:
        pool_entries.append((card, _event_entry(card, titles)))

    routed: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {
        key: [] for key, _, _, _ in PERSPECTIVES
    }
    for card, entry in entries:
        key = _route(entry["title"], families) if not entry["title_missing"] else None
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
                f"在今日高影响晋升候选中，该事件按影响范围、预期外程度、持续性与证据质量"
                f"四维排序居首：其影响对象为{'、'.join(lead['impact_labels'])}，"
                f"是否构成主导取决于{lead['watch_condition']}。"
                if lead_source.startswith("high_impact")
                else f"今日没有高影响晋升候选，该事件按同一四维规则在入卡事件中居前，"
                f"影响对象为{'、'.join(lead['impact_labels'])}。"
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
        risk_family = None
        if not entry["title_missing"]:
            if topic_config:
                risk_family = match_hard_risk_family(entry["title"], topic_config)
        if risk_family:
            hard_risk.append(
                {
                    "title": entry["title"],
                    "direction_label": entry["direction_label"],
                    "impact": "、".join(entry["impact_labels"]),
                    "risk_family": risk_family,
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


def bind_market_input_evidence(
    projection: dict[str, Any],
    evidence: dict[str, Any] | None,
) -> dict[str, Any]:
    """Attach governed-market-product probe evidence to the temperature card.

    The card stays UNAVAILABLE when no current governed input exists; historical
    packages are cited as evidence, never consumed as live input.
    """
    if not evidence:
        return projection
    import re

    def shorten(text: str) -> str:
        return re.sub(r"[0-9a-f]{64}", lambda m: m.group(0)[:16] + "…", text)

    notes = []
    for candidate in evidence.get("candidates", []):
        notes.append(
            shorten(
                f"{candidate.get('product', '?')}（{candidate.get('location', '?')}）：{candidate.get('observed', '?')}"
            )
        )
    if evidence.get("conclusion"):
        notes.append(str(evidence["conclusion"]))
    for card in projection.get("fixed_global_cards", []):
        if card.get("perspective") == "market_temperature":
            card = dict(card)
            card["input_evidence"] = notes
            cards = [c if c.get("perspective") != "market_temperature" else card for c in projection["fixed_global_cards"]]
            return {**projection, "fixed_global_cards": cards}
    return projection


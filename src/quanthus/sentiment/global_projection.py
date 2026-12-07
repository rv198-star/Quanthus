"""Build the P11 Chinese five-plus-one daily projection from sealed event cards.

Four fixed perspectives plus one dynamic lead card, hard risk and watchlist
sections separate. All user-facing text is Chinese; internal enums and model
probabilities never enter the projection output.
"""

from __future__ import annotations

from typing import Any

SCHEMA = "quanthus.sentiment.global-projection.v6"

# Perspective identity and reader-facing reason only. Routing keywords live in the
# versioned topic-family configuration; there is deliberately no embedded keyword
# fallback, because prior fallbacks accumulated case-derived terms.
PERSPECTIVES: tuple[tuple[str, str, str], ...] = (
    (
        "macro_policy",
        "宏观与政策",
        "国内外宏观政策与监管动向，影响全市场的政策预期。",
    ),
    (
        "market_temperature",
        "市场温度与宽基",
        "A 股整体行情、成交与资金温度。",
    ),
    (
        "industry_supply_chain",
        "行业与产业链",
        "具体行业或产业链环节的供需、成本与预期变化。",
    ),
    (
        "external_cross_asset",
        "外部市场与跨资产",
        "海外市场、汇率、利率与大宗商品的传导线索。",
    ),
)

PERSPECTIVE_TITLES = {key: title for key, title, _reason in PERSPECTIVES}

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
    "OTHER_SECTOR": "其他行业（未映射到既有行业清单）",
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


def _event_explanation(perspective_key: str, entry: dict[str, Any]) -> str:
    """Return one bounded explanation sentence from sealed card facts."""
    perspective = PERSPECTIVE_TITLES.get(perspective_key, "该视角")
    scope = "、".join(entry["impact_labels"])
    direction = entry["direction_label"]
    if entry["title_missing"]:
        return f"这条事件标题缺失，只能按{perspective}的候选记录保守处理，证据完整性不足。"
    return (
        f"这条事件属于{perspective}的高材料性候选，方向判断为{direction}，"
        f"主要影响{scope}；其重要性取决于后续披露是否证实该事实。"
    )


def _anchor_and_condition(title: str) -> tuple[str, str]:
    """Return the frozen object-driven explanation inputs.

    R3 removes numeric-anchor sentence assembly and typed observation clauses:
    both produced factual or mismatched reader-facing text in audit. The empty
    anchor deliberately selects the already audited object-driven generic
    wording in the explanation helpers. The remaining condition is one generic
    observable that applies to every attributed or official event and does not
    depend on case-specific title matching.
    """
    return "", "事件主体或官方渠道的后续披露是否证实或修正该说法"


def _overall_assessment(
    fixed: list[dict[str, Any]],
    dynamic: dict[str, Any] | None,
    hard_risk: list[dict[str, Any]],
    title_missing_count: int,
) -> dict[str, Any]:
    """Judge the market environment from facts already present in fixed cards.

    The dynamic lead may share an underlying event with a fixed card, but it is
    not an input to this judgment. This keeps the overall assessment from
    restating the dynamic headline instead of reading the fixed-perspective
    evidence.
    """
    ready = sum(1 for card in fixed if card.get("status") == "READY")
    partial = sum(1 for card in fixed if card.get("status") == "PARTIAL")
    unavailable = sum(1 for card in fixed if card.get("status") == "UNAVAILABLE")
    gaps = []
    if unavailable:
        gaps.append(f"{unavailable} 个固定视角缺合格输入")
    if partial:
        gaps.append(f"{partial} 个固定视角只有部分输入")
    if title_missing_count:
        gaps.append(f"{title_missing_count} 张入卡事件标题缺失")

    direction_counts = {"TAILWIND": 0, "HEADWIND": 0, "CONFLICT": 0}
    fact_titles: list[str] = []
    headwind_fact: tuple[dict[str, Any], dict[str, Any]] | None = None
    conflict_fact: tuple[dict[str, Any], dict[str, Any]] | None = None
    for card in fixed:
        card_has_fact = False
        for event in card.get("events", []):
            direction = str(event.get("direction") or "")
            if direction in direction_counts:
                direction_counts[direction] += 1
                card_has_fact = True
            if direction == "HEADWIND" and headwind_fact is None:
                headwind_fact = (card, event)
            if direction == "CONFLICT" and conflict_fact is None:
                conflict_fact = (card, event)
        if card_has_fact:
            fact_titles.append(str(card.get("title") or "固定视角"))

    tailwind = direction_counts["TAILWIND"]
    headwind = direction_counts["HEADWIND"]
    conflict = direction_counts["CONFLICT"]
    if tailwind > headwind:
        environment = "偏暖"
    elif headwind > tailwind:
        environment = "偏冷"
    elif tailwind and headwind:
        environment = "分歧"
    elif conflict:
        environment = "分歧"
    else:
        environment = "资料不足"

    if fact_titles:
        basis = "、".join(fact_titles)
        fact_text = (
            f"按{basis}卡已入卡事实计，偏利好 {tailwind} 条、偏利空 {headwind} 条、"
            f"多空冲突 {conflict} 条"
        )
    else:
        fact_text = "固定视角卡没有足够已入卡方向事实"

    if hard_risk:
        top_risk = hard_risk[0]
        risk_text = (
            f"最该盯的风险是{top_risk.get('risk_family', '系统性硬风险')}，"
            f"影响{top_risk.get('impact', '未映射对象')}"
        )
    elif headwind_fact is not None:
        risk_card, risk_event = headwind_fact
        risk_text = (
            f"最该盯的风险是{risk_card.get('title', '固定视角')}中影响{risk_event.get('impact', '未映射对象')}"
            f"的偏利空事实，后续看{risk_event.get('watch_condition', '后续事实是否延续')}"
        )
    elif conflict_fact is not None:
        risk_card, risk_event = conflict_fact
        risk_text = (
            f"最该盯的风险是{risk_card.get('title', '固定视角')}中影响{risk_event.get('impact', '未映射对象')}"
            "的多空分歧事实，后续看单一事实能否落地"
        )
    elif gaps:
        risk_text = f"最该盯的风险是输入缺口：{'、'.join(gaps)}"
    else:
        risk_text = "当前固定视角事实未列出需要单独置顶的首要风险"

    status = "PARTIAL" if gaps else "READY"
    gap_text = "；".join(gaps) if gaps else "四个固定视角输入完整"
    status_label = {"READY": "完整", "PARTIAL": "部分输入", "UNAVAILABLE": "不可用"}.get(status, status)
    if environment == "资料不足":
        environment_text = "今日市场环境资料不足，不能形成偏暖、偏冷或分歧判断"
    else:
        environment_text = f"今日市场环境判断为{environment}"
    if gaps:
        input_text = f"输入状态为{status_label}：{gap_text}；该判断只覆盖已有事实，不把缺失输入补成方向判断。"
    else:
        input_text = f"{gap_text}；该判断覆盖四个固定视角已有事实。"
    text = f"{fact_text}，{environment_text}。{risk_text}。{input_text}"

    if dynamic is None:
        direction_label = "方向不明"
        impact = "未映射对象"
    else:
        direction_label = str(dynamic.get("direction_label") or "方向不明")
        impact = str(dynamic.get("impact") or "未映射对象")
    return {
        "status": status,
        "text": text,
        "environment_judgment": environment,
        "direction_fact_counts": dict(direction_counts),
        "fact_perspectives": fact_titles,
        "primary_risk": risk_text,
        "lead_direction_label": direction_label,
        "lead_impact": impact,
        "fixed_ready_count": ready,
        "fixed_partial_count": partial,
        "fixed_unavailable_count": unavailable,
        "hard_risk_count": len(hard_risk),
        "input_gaps": gaps,
    }


def _fixed_card(
    perspective_key: str,
    result_date: str,
    entries: list[dict[str, Any]],
) -> dict[str, Any]:
    key, title, _reason = next(p for p in PERSPECTIVES if p[0] == perspective_key)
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
                "资料不足：当日没有合格的沪深主要宽基、成交额、涨跌广度或波动代理数据，"
                "本视角不形成市场温度判断。"
                if perspective_key == "market_temperature"
                else "今日输入中没有可归入本视角的合格事件，保留资料缺口。"
            ),
            "missing_items": (
                ["沪深主要宽基指数", "成交额", "涨跌广度", "波动代理"]
                if perspective_key == "market_temperature"
                else ([missing] if missing else [])
            ),
            "events": [],
        }
    status = "READY"
    events = []
    for entry in entries:
        events.append(
            {
                "title": entry["title"],
                "direction": entry["direction"],
                "direction_label": entry["direction_label"],
                "impact": "、".join(entry["impact_labels"]),
                "why_matters": _why_matters(perspective_key, entry),
                "explanation_sentence": _event_explanation(perspective_key, entry),
                "reliability": entry["reliability"],
                "watch": entry["watch"],
                "watch_condition": entry["watch_condition"],
                "title_missing": entry["title_missing"],
                "evidence_time": entry["evidence_time"],
            }
        )
    titles_joined = "；".join(e["title"] for e in events)
    fact = f"本视角今日命中 {len(events)} 条入卡事件：{titles_joined[:180]}"
    return {
        "card_id": f"{result_date}:{perspective_key}",
        "perspective": perspective_key,
        "title": title,
        "status": status,
        "fact_summary": fact,
        "missing_items": [],
        "events": events,
    }


def build_global_projection(
    event_cards: list[dict[str, Any]],
    *,
    result_date: str,
    titles: dict[str, str] | None = None,
    watchlist: dict[str, list[str]] | None = None,
    promotion_pool: list[dict[str, Any]] | None = None,
    topic_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the four fixed perspectives, dynamic lead, hard risk and watchlist.

    Fixed perspectives consume their own promotion candidates from the merged
    judged pool, not the five-card brief assignment. The dynamic lead ranks on
    impact scope, surprise, persistence and evidence quality only - never on
    direction or evidence recency. Hard risk only lists delisting, suspension,
    restructuring, major regulatory action, major litigation and default events
    matched by versioned topic families.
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

    def fixed_rank_key(pair: tuple[dict[str, Any], dict[str, Any]]) -> tuple[int, int, int, str]:
        entry = pair[1]
        surprise_rank = -int(entry.get("ordinal_max") or 0)
        persistence_rank = -int(entry.get("document_count") or 1)
        quality_rank = {"official": 0, "attributed": 1}.get(entry.get("grade"), 2)
        return (surprise_rank, persistence_rank, quality_rank, entry["event_id"])

    pool_entries = []
    for card in promotion_pool or []:
        pool_entries.append((card, _event_entry(card, titles)))

    # When topic configuration is absent the explicit behavior is no routing:
    # cards render their input gaps rather than reviving hardcoded keywords.
    routed: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {
        key: [] for key, _title, _reason in PERSPECTIVES
    }
    for card, entry in pool_entries:
        key = _route(entry["title"], families) if not entry["title_missing"] else None
        if key is not None:
            routed[key].append((card, entry))

    fixed = []
    used_events: set[str] = set()
    for key, _title, _reason in PERSPECTIVES:
        ranked = sorted(routed[key], key=fixed_rank_key)
        chosen_entries = [entry for _card, entry in ranked[:3]]
        for entry in chosen_entries:
            used_events.add(entry["event_id"])
        fixed.append(_fixed_card(key, result_date, chosen_entries))

    dynamic = None
    lead_source = "none"
    unused_pool = [pair for pair in pool_entries if pair[1]["event_id"] not in used_events]
    promoted_dynamic = [
        pair
        for pair in unused_pool
        if (pair[0].get("repair") or {}).get("route") == "PROMOTED_DYNAMIC_EVENT"
    ]
    dynamic_candidates = promoted_dynamic or unused_pool
    unused_entries = [pair for pair in entries if pair[1]["event_id"] not in used_events]
    candidates = sorted(dynamic_candidates or pool_entries or unused_entries, key=rank_key)
    if promoted_dynamic:
        lead_source = "repair_promoted_dynamic"
    elif unused_pool:
        lead_source = "high_impact_pool"
    elif pool_entries:
        lead_source = "high_impact_pool_shared"
    elif unused_entries:
        lead_source = "brief_fallback"
    if candidates:
        _card, lead = candidates[0]
        lead = dict(lead)
        lead["repair"] = (_card.get("repair") or None)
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
            "explanation_sentence": (
                f"这条事件在今日高影响候选中按四维排序居前，方向判断为{lead['direction_label']}，"
                f"主要影响{'、'.join(lead['impact_labels'])}；其主导性取决于后续事实是否延续。"
            ),
            "reliability": lead["reliability"],
            "watch": lead["watch"],
            "title_missing": lead["title_missing"],
            "evidence_time": lead["evidence_time"],
            "direction": lead["direction"],
            "impact_scope": lead["impact_scope"],
            "promotion_source": lead_source,
            "repair": lead.get("repair"),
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

    title_missing_count = sum(1 for _c, e in entries if e["title_missing"])
    return {
        "schema": SCHEMA,
        "result_date": result_date,
        "overall_assessment": _overall_assessment(fixed, dynamic, hard_risk, title_missing_count),
        "fixed_global_cards": fixed,
        "dynamic_lead_card": dynamic,
        "hard_risk_alerts": hard_risk,
        "watchlist_sections": {
            "configured": watchlist is not None,
            "entries": watch_entries,
        },
        "event_card_count": len(event_cards),
        "title_missing_count": title_missing_count,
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


"""Build the P11 Chinese five-plus-one daily projection from sealed event cards.

Four fixed perspectives plus one dynamic lead card, hard risk and watchlist
sections separate. All user-facing text is Chinese; internal enums and model
probabilities never enter the projection output.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

SCHEMA = "quanthus.sentiment.global-projection.v7"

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


def _dedupe_key(title: str, event_id: str) -> str:
    """Return the deterministic same-matter key for visible event titles.

    Only whitespace and punctuation are normalized. No case-specific words are
    removed, so differing facts do not merge merely because they share a topic.
    Missing titles never merge: each unresolved record keeps its event identity.
    """
    if not title:
        return "missing:" + event_id
    normalized = unicodedata.normalize("NFKC", title).lower()
    # Generic wire-service attribution markers do not change the underlying matter;
    # stripping them lets exact follow-up flashes collapse without case keywords.
    normalized = normalized.replace("据悉", "")
    compact = "".join(re.findall(r"[\w]+", normalized, flags=re.UNICODE))
    return "title:" + compact if compact else "missing:" + event_id


_MERGE_STOP_TOKENS = {
    "官员", "表示", "认为", "预计", "预期", "可能", "将会", "或将", "据悉", "消息",
    "市场", "最新", "日内", "突破", "上涨", "下跌", "升至", "跌至", "数据", "意外",
    "扰动", "下周", "本周", "美国", "中国", "全球", "国债", "价格", "收益率", "影响",
    "推动", "继续", "已经", "成为", "出现", "投资者", "分析", "机构", "报道", "显示",
    "称", "将", "在", "对", "为", "和", "与", "的", "了", "是",
}


def _normalized_merge_text(title: str) -> str:
    normalized = unicodedata.normalize("NFKC", title).lower().replace("据悉", "")
    normalized = re.sub(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])", "<n>", normalized)
    normalized = normalized.replace("<n><n>", "<n>")
    return normalized


def _merge_tokens(title: str) -> frozenset[str]:
    normalized = _normalized_merge_text(title)
    segments = [part for part in re.split(r"[^\w<nc]+", normalized) if part]
    grams: set[str] = set()
    for segment in segments:
        if len(segment) >= 4:
            grams.update(segment[index : index + 4] for index in range(len(segment) - 3))
        elif len(segment) >= 2:
            grams.add(segment)
    return frozenset(token for token in grams if token not in _MERGE_STOP_TOKENS)


_MACRO_COUNTRIES = ("美国", "中国", "日本", "欧元区", "英国", "德国", "法国")
_MACRO_STATS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("住户调查就业", ("住户调查就业", "住户调查", "家庭调查就业", "家庭调查")),
    ("adp就业", ("adp就业", "adp")),
    ("非农就业", ("非农",)),
    ("通胀", ("cpi", "通胀", "消费者物价")),
    ("利率决议", ("利率决议", "加息", "降息", "美联储议息")),
    ("经济增长", ("gdp", "国内生产总值")),
    ("零售销售", ("零售销售",)),
    ("景气指数", ("pmi", "采购经理")),
)
_CHINESE_MONTHS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _explicit_stat_year(normalized: str, month_start: int) -> str:
    """Return the year closest to the observed month, never a comparison year."""
    matches = list(re.finditer(r"(20\d{2})\s*年", normalized))
    if not matches:
        return "年份未明"
    before = [match for match in matches if match.end() <= month_start]
    chosen = before[-1] if before else min(matches, key=lambda match: abs(match.start() - month_start))
    return chosen.group(1)


def _macro_stat_anchor(title: str) -> str | None:
    """Canonicalize only explicit same-statistic, same-period macro prints.

    There is deliberately no generic employment-to-nonfarm mapping. A title that
    names only an unspecified employment number does not merge with the nonfarm
    payroll series; ambiguous observations stay separate. Explicit years bind to
    the year nearest the observed month so comparison years cannot become the
    observation year.
    """
    normalized = unicodedata.normalize("NFKC", title).lower()
    month = re.search(r"(?<![\d.])(\d{1,2})月(?![\d.])", normalized)
    if not month:
        return None
    country = next((name for name in _MACRO_COUNTRIES if name in normalized), None)
    if country is None and "非农" in normalized:
        # Nonfarm payroll is a United States statistical series even when a
        # follow-up Chinese flash omits the country prefix.
        country = "美国"
    if country is None:
        return None
    stat = next(
        (name for name, terms in _MACRO_STATS if any(term in normalized for term in terms)),
        None,
    )
    if stat is None:
        return None
    averaging = re.search(
        r"(\d{1,2}|[一二两三四五六七八九十])\s*个?月\s*(?:的)?(?:内|移动平均|平均|均值)",
        normalized,
    )
    if averaging:
        raw_span = averaging.group(1)
        span = int(raw_span) if raw_span.isdigit() else _CHINESE_MONTHS.get(raw_span, 1)
    else:
        span = 1
    if span > 1:
        period_key = f"截至{int(month.group(1))}月的{span}个月均值"
    else:
        period_key = f"{int(month.group(1))}月"
    year_key = _explicit_stat_year(normalized, month.start())
    return f"macrostat:{country}:{year_key}:{period_key}:{stat}"


def _same_matter_key(entry: dict[str, Any]) -> str:
    if entry.get("title_missing"):
        return "missing:" + str(entry.get("event_id") or "")
    title = str(entry.get("title") or "")
    anchor = _macro_stat_anchor(title)
    if anchor is not None:
        return anchor
    tokens = _merge_tokens(title)
    if tokens:
        normalized = _normalized_merge_text(title)
        segments = [part for part in re.split(r"[^\w<nc]+", normalized) if part]
        short: set[str] = set()
        for segment in segments:
            if len(segment) >= 3:
                short.update(segment[index : index + 3] for index in range(len(segment) - 2))
        specific = sorted(token for token in short if len(token) == 3 and token not in _MERGE_STOP_TOKENS)
        if specific:
            return "tokens3:" + ",".join(specific)
        return "tokens:" + ",".join(sorted(tokens))
    return _dedupe_key(title, str(entry.get("event_id") or ""))


def _merge_directions(directions: list[str]) -> str:
    significant = {"TAILWIND", "HEADWIND", "CONFLICT"}
    present = {direction for direction in directions if direction in significant}
    if len(present) == 1:
        return next(iter(present))
    if len(present) > 1:
        return "CONFLICT"
    for direction in directions:
        if direction:
            return direction
    return "UNAVAILABLE"


def _merge_pair_group(group: list[tuple[dict[str, Any], dict[str, Any]]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Merge exact normalized-title duplicates into one displayed position."""
    def preference(pair: tuple[dict[str, Any], dict[str, Any]]) -> tuple[int, int, int, int, str]:
        _card, entry = pair
        quality = {"official": 0, "attributed": 1}.get(entry.get("grade"), 2)
        return (
            quality,
            -int(entry.get("ordinal_max") or 0),
            -int(entry.get("document_count") or 1),
            -len(str(entry.get("title") or "")),
            str(entry.get("event_id") or ""),
        )

    ordered = sorted(group, key=preference)
    preferred_card, preferred = ordered[0]
    merged = dict(preferred)
    directions = [str(entry.get("direction") or "") for _card, entry in group]
    direction = _merge_directions(directions)
    impact_scope = sorted({str(scope) for _card, entry in group for scope in entry.get("impact_scope", [])})
    impact_card = {"impact_scope": impact_scope}
    impact_labels = _impact_labels(impact_card)
    evidence_time = sorted({str(time) for _card, entry in group for time in entry.get("evidence_time", []) if time})
    merged.update(
        {
            "event_id": str(min(str(entry.get("event_id") or "") for _card, entry in group)),
            "direction": direction,
            "direction_label": DIRECTION_LABELS.get(direction, "方向不明"),
            "impact_scope": impact_scope,
            "impact_labels": impact_labels,
            "evidence_time": evidence_time,
            "ordinal_max": max(int(entry.get("ordinal_max") or 0) for _card, entry in group),
            "document_count": max(int(entry.get("document_count") or 1) for _card, entry in group),
            "merged_event_count": len(group),
            "merged_event_ids": sorted(str(entry.get("event_id") or "") for _card, entry in group),
        }
    )
    merged["watch"] = _watch(direction, "、".join(impact_labels), merged["watch_condition"], merged.get("anchor") or "")

    def repair_rank(route: str) -> int:
        return {
            "PROMOTED_DYNAMIC_EVENT": 0,
            "PROMOTED_FIXED_VIEW": 1,
            "RETAINED_EVENT_POOL": 2,
        }.get(route, 3)

    card = min(
        (card for card, _entry in group),
        key=lambda item: (
            repair_rank(str((item.get("repair") or {}).get("route") or "")),
            str(item.get("event") or ""),
        ),
    )
    if not isinstance(card.get("repair"), dict) and isinstance(preferred_card.get("repair"), dict):
        card = preferred_card
    return card, merged


def merge_duplicate_pairs(
    pairs: list[tuple[dict[str, Any], dict[str, Any]]],
) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Collapse same-matter flash rows before ranking or placement."""
    groups: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    order: list[str] = []
    for pair in pairs:
        entry = pair[1]
        key = _same_matter_key(entry)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(pair)
    return [_merge_pair_group(groups[key]) for key in order]


def _short_fact(title: str, limit: int = 60) -> str:
    clean = " ".join(str(title or "").split())
    if len(clean) <= limit:
        return clean
    return clean[: limit - 1].rstrip("，。；、：,. ") + "…"


def _overall_assessment(
    fixed: list[dict[str, Any]],
    dynamic: dict[str, Any] | None,
    hard_risk: list[dict[str, Any]],
    title_missing_count: int,
    market_binding: dict[str, Any] | None = None,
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

    key_facts = []
    used_fact_keys = set()
    for card in fixed:
        if not card.get("events"):
            continue
        event = card["events"][0]
        fact_key = _same_matter_key(event)
        if fact_key in used_fact_keys:
            continue
        used_fact_keys.add(fact_key)
        key_facts.append(
            {
                "perspective": str(card.get("title") or "固定视角"),
                "title": str(event.get("title") or "标题缺失"),
                "direction_label": str(event.get("direction_label") or "方向不明"),
            }
        )
        if len(key_facts) == 3:
            break

    markers = ("一是", "二是", "三是")
    if key_facts:
        named_facts = "；".join(
            f"{markers[index]}【{fact['perspective']}】{_short_fact(fact['title'])}（{fact['direction_label']}）"
            for index, fact in enumerate(key_facts)
        )
        basis = "、".join(fact_titles)
        fact_text = (
            f"固定视角主要事实：{named_facts}。按{basis}卡已入卡事实计，"
            f"偏利好 {tailwind} 条、偏利空 {headwind} 条、多空冲突 {conflict} 条"
        )
    else:
        fact_text = "固定视角卡没有足够已入卡方向事实，无法点名主要事实"

    if hard_risk:
        top_risk = hard_risk[0]
        risk_text = (
            f"最该盯的风险是{top_risk.get('risk_family', '系统性硬风险')}："
            f"{_short_fact(str(top_risk.get('title') or '标题缺失'))}，影响{top_risk.get('impact', '未映射对象')}"
        )
    elif headwind_fact is not None:
        risk_card, risk_event = headwind_fact
        risk_text = (
            f"最该盯的风险是{risk_card.get('title', '固定视角')}中的偏利空事实"
            f"{_short_fact(str(risk_event.get('title') or '标题缺失'))}，影响{risk_event.get('impact', '未映射对象')}，"
            f"后续看{risk_event.get('watch_condition', '后续事实是否延续')}"
        )
    elif conflict_fact is not None:
        risk_card, risk_event = conflict_fact
        risk_text = (
            f"最该盯的风险是{risk_card.get('title', '固定视角')}中的多空分歧事实"
            f"{_short_fact(str(risk_event.get('title') or '标题缺失'))}，影响{risk_event.get('impact', '未映射对象')}，"
            "后续看单一事实能否落地"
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
    market_background = ""
    if market_binding is not None and market_binding.get("status") == "READY":
        facts = market_binding.get("facts") or {}
        breadth = facts.get("breadth", {})
        amount = int(float(facts.get("turnover", {}).get("amount_cny") or 0) / 100000000)
        market_background = (
            f"市场背景：{facts.get('market_date')} 沪深上涨 {breadth.get('advancing')} 家、"
            f"下跌 {breadth.get('declining')} 家，成交额约 {amount} 亿元。"
        )
    text = f"{fact_text}，{environment_text}。{risk_text}。{input_text}" + market_background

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
        "key_facts": key_facts,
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
        "market_background": market_background,
    }


def _market_facts_text(facts: dict[str, Any]) -> str:
    """Render one TDX snapshot as reader-facing Beijing-time background text."""

    from quanthus.sentiment.market_temperature_facts import display_instant

    breadth = facts.get("breadth", {})
    amount = int(float(facts.get("turnover", {}).get("amount_cny") or 0) / 100000000)
    pieces = [
        (
            f"TDX 日包显示，{facts.get('market_date')} 沪深市场上涨 {breadth.get('advancing')} 家、"
            f"下跌 {breadth.get('declining')} 家、平盘 {breadth.get('unchanged')} 家；成交额约 {amount} 亿元"
        )
    ]
    pieces.extend(
        f"{row.get('name')}收{row.get('close')}点，涨跌 {float(row.get('change_ratio')) * 100:.2f}%"
        for row in facts.get("broad_indexes", [])
    )
    pieces.append(f"整包实际收到 {display_instant(facts.get('knowledge_cutoff'))}")
    return "；".join(pieces) + "。"


def _fixed_card(
    perspective_key: str,
    result_date: str,
    entries: list[dict[str, Any]],
    market_binding: dict[str, Any] | None = None,
) -> dict[str, Any]:
    key, title, _reason = next(p for p in PERSPECTIVES if p[0] == perspective_key)
    market = None
    market_text = None
    market_reason = None
    if perspective_key == "market_temperature" and market_binding is not None:
        market_facts = market_binding.get("facts") if market_binding.get("status") == "READY" else None
        market = {
            "status": market_binding.get("status"),
            "reason": market_binding.get("reason"),
            "market_date": market_binding.get("market_date"),
            "effective_cutoff": market_binding.get("effective_cutoff"),
            "member_sha256": market_binding.get("member_sha256"),
            "available": market_facts is not None,
        }
        if market_facts is not None:
            market_text = _market_facts_text(market_facts)
        else:
            market_reason = market_binding.get("reason") or "MARKET_FACTS_UNBOUND"
    if not entries:
        missing = {
            "macro_policy": "合格宏观政策输入",
            "industry_supply_chain": "可归因行业事件输入",
            "external_cross_asset": "合格外部市场与跨资产输入",
        }.get(perspective_key)
        if perspective_key == "market_temperature" and market_text is not None:
            return {
                "card_id": f"{result_date}:{perspective_key}",
                "perspective": perspective_key,
                "title": title,
                "status": "READY",
                "fact_summary": market_text,
                "missing_items": [],
                "events": [],
                "market_facts": market,
            }
        return {
            "card_id": f"{result_date}:{perspective_key}",
            "perspective": perspective_key,
            "title": title,
            "status": "UNAVAILABLE",
            "fact_summary": (
                "资料不足：当日没有合格的沪深主要宽基、成交额、涨跌广度数据，"
                "本视角不形成市场温度判断。"
                + (f"（行情快照降级原因：{market_reason}）" if market_reason else "")
                if perspective_key == "market_temperature"
                else "今日输入中没有可归入本视角的合格事件，保留资料缺口。"
            ),
            "missing_items": (
                (
                    ["沪深主要宽基指数", "成交额", "涨跌广度"]
                    if market is not None
                    else ["沪深主要宽基指数", "成交额", "涨跌广度", "波动代理"]
                )
                if perspective_key == "market_temperature"
                else ([missing] if missing else [])
            ),
            "events": [],
            **({"market_facts": market} if market is not None else {}),
        }
    status = "READY"
    events = []
    for entry in entries:
        events.append(
            {
                "event_id": entry["event_id"],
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
                "merged_event_count": entry.get("merged_event_count", 1),
                "merged_event_ids": entry.get("merged_event_ids", [entry.get("event_id")]),
            }
        )
    titles_joined = "；".join(e["title"] for e in events)
    fact = f"本视角今日命中 {len(events)} 条入卡事件：{titles_joined[:180]}"
    if perspective_key == "market_temperature" and market is not None:
        if market_text is not None:
            fact = market_text + fact
        elif market_reason:
            status = "PARTIAL"
            fact = f"行情快照资料不足（{market_reason}）；" + fact
    return {
        "card_id": f"{result_date}:{perspective_key}",
        "perspective": perspective_key,
        "title": title,
        "status": status,
        "fact_summary": fact,
        "missing_items": [],
        "events": events,
        **({"market_facts": market} if market is not None else {}),
    }


def build_global_projection(
    event_cards: list[dict[str, Any]],
    *,
    result_date: str,
    titles: dict[str, str] | None = None,
    watchlist: dict[str, list[str]] | None = None,
    promotion_pool: list[dict[str, Any]] | None = None,
    topic_config: dict[str, Any] | None = None,
    market_binding: dict[str, Any] | None = None,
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
    raw_entries = []
    for card in event_cards:
        merged = dict(card)
        merged.setdefault("event", card.get("event", "UNAVAILABLE"))
        raw_entries.append((card, _event_entry(card, titles)))
    entries = merge_duplicate_pairs(raw_entries)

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

    raw_pool_entries = []
    for card in promotion_pool or []:
        raw_pool_entries.append((card, _event_entry(card, titles)))
    pool_entries = merge_duplicate_pairs(raw_pool_entries)

    dynamic = None
    lead_source = "none"
    promoted_dynamic = [
        pair
        for pair in pool_entries
        if (pair[0].get("repair") or {}).get("route") == "PROMOTED_DYNAMIC_EVENT"
    ]
    dynamic_pool = [
        pair
        for pair in pool_entries
        if (pair[0].get("repair") or {}).get("route") != "PROMOTED_FIXED_VIEW"
    ]
    dynamic_candidates = promoted_dynamic or dynamic_pool
    fallback_candidates = [] if pool_entries else entries
    candidates = sorted(dynamic_candidates or fallback_candidates, key=rank_key)
    if promoted_dynamic:
        lead_source = "repair_promoted_dynamic"
    elif dynamic_pool:
        lead_source = "high_impact_pool"
    elif fallback_candidates:
        lead_source = "brief_fallback"

    lead_key = None
    if candidates:
        lead_card, lead = candidates[0]
        lead_key = _same_matter_key(lead)
        lead = dict(lead)
        lead["repair"] = (lead_card.get("repair") or None)
        dynamic = {
            "title": lead["title"],
            "direction_label": lead["direction_label"],
            "impact": "、".join(lead["impact_labels"]),
            "fact_summary": f"{lead['title']}（{lead['direction_label']}）",
            "why_matters": (
                f"在今日高影响晋升候选中，该事件按影响范围、预期外程度、持续性与证据质量"
                f"四维排序居首：其影响对象为{'、'.join(lead['impact_labels'])}，"
                f"是否构成主导取决于{lead['watch_condition']}。"
                if lead_source in ("repair_promoted_dynamic", "high_impact_pool")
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
            "merged_event_count": lead.get("merged_event_count", 1),
            "merged_event_ids": lead.get("merged_event_ids", [lead.get("event_id")]),
        }

    # When topic configuration is absent the explicit behavior is no routing:
    # cards render their input gaps rather than reviving hardcoded keywords.
    routed: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {
        key: [] for key, _title, _reason in PERSPECTIVES
    }
    for card, entry in pool_entries:
        entry_key = _same_matter_key(entry)
        if lead_key is not None and entry_key == lead_key:
            continue
        key = _route(entry["title"], families) if not entry["title_missing"] else None
        if key is not None:
            routed[key].append((card, entry))

    fixed = []
    for key, _title, _reason in PERSPECTIVES:
        ranked = sorted(routed[key], key=fixed_rank_key)
        chosen_entries = [entry for _card, entry in ranked[:3]]
        fixed.append(_fixed_card(key, result_date, chosen_entries, market_binding if key == "market_temperature" else None))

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
        "overall_assessment": _overall_assessment(fixed, dynamic, hard_risk, title_missing_count, market_binding),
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


"""Build an operator-only Chinese daily email draft from a sealed daily evaluation.

The draft carries four fixed perspectives plus one dynamic lead card, hard risk
and watchlist sections separate. User-facing text is Chinese; event hashes,
English enums and model probabilities stay out of the markdown body.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
from collections import OrderedDict
from pathlib import Path
from typing import Any

from quanthus.sentiment.explanations import (
    apply_explanations,
    default_cache_path,
    load_cache as load_explanation_cache,
)
from quanthus.sentiment.global_projection import build_global_projection, load_topic_config
from quanthus.sentiment.market_temperature_binding import load_bound_market_facts
from quanthus.sentiment.route_promotion import repair_promotion_pool

MAX_CARDS = 5
VERSIONS = ("v2.6.13", "v2.6.14", "v2.6.15")
TOPIC_CONFIG = Path(__file__).resolve().parents[1] / "topic-families.v1.json"
MARKET_CONTRACT = Path(__file__).resolve().parents[1] / "market-data-input.v1.json"

STATUS_LABELS = {
    "READY": "就绪",
    "PARTIAL": "部分可用",
    "UNAVAILABLE": "不可用",
}

DISPLAY_STATUSES = {"UNAVAILABLE", "PARTIAL"}

PUBLICATION_LABELS = {
    "ON_TIME": "按时封存",
    "LATE": "延迟封存",
}


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path: Path) -> Any:
    return json.loads(path.read_bytes())


def _value(card: dict[str, Any], names: tuple[str, ...], default: Any = None) -> Any:
    for name in names:
        if name in card and card[name] not in (None, ""):
            return card[name]
    return default


def _model_confidence(card: dict[str, Any]) -> Any:
    return _value(
        card, ("joint_probability", "direction_confidence", "object_probability", "confidence")
    )


def _evidence_confidence(card: dict[str, Any]) -> str:
    value = _value(card, ("data_confidence", "source_confidence", "evidence_confidence", "grade"))
    return str(value) if value is not None else "UNKNOWN"


def _state(card: dict[str, Any]) -> str:
    state = card.get("state")
    if state == "JUDGED" and card.get("business_direction") in (
        None,
        "ABSTAINED",
        "NEUTRAL_OR_UNCLEAR",
    ):
        return "ABSTAINED"
    return str(state or "MISSING")


def _card_key(card: dict[str, Any]) -> str:
    return str(_value(card, ("matter", "id", "item_key"), "UNKNOWN"))


def _data_missing(card: dict[str, Any]) -> list[str]:
    fields = []
    for name in ("body_available_at", "content_sha256", "business_direction", "instrument"):
        if card.get(name) in (None, ""):
            fields.append(name)
    if _state(card) == "MISSING":
        fields.append(str(card.get("stage", "answer")))
    return sorted(set(fields))


def _project_card(version: str, card: dict[str, Any]) -> dict[str, Any]:
    direction = _value(card, ("business_direction", "direction"), "UNAVAILABLE")
    return {
        "version": version,
        "event": _value(card, ("matter", "id", "item_key"), "UNNAMED"),
        "impact_scope": _value(card, ("instrument", "target", "primary_target"), "UNAVAILABLE"),
        "content_sha256": _value(card, ("content_sha256",), ""),
        "direction": direction,
        "confidence": _model_confidence(card),
        "model_confidence": _model_confidence(card),
        "data_confidence": _evidence_confidence(card),
        "evidence_time": _value(card, ("first_seen", "received_at", "cutoff"), "UNAVAILABLE"),
        "source_arrival_at": _value(
            card, ("received_at", "body_available_at", "first_seen"), "UNAVAILABLE"
        ),
        "data_missing": _data_missing(card),
        "missing_items": _data_missing(card),
        "status": _state(card),
        "ordinal": card.get("ordinal"),
    }


def _merge_cards(brief: dict[str, list[dict[str, Any]]], limit: int | None = MAX_CARDS) -> list[dict[str, Any]]:
    grouped: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    for version in VERSIONS:
        for card in brief.get(version, []):
            grouped.setdefault(_card_key(card), []).append(_project_card(version, card))
    merged = []
    for event, rows in grouped.items():
        ordinals = {}
        for row in rows:
            if isinstance(row.get("ordinal"), int):
                ordinals[row["version"]] = row["ordinal"]
        merged.append(
            {
                "event": event,
                "impact_scope": sorted({str(row["impact_scope"]) for row in rows}),
                "content_sha256": sorted({str(row["content_sha256"]) for row in rows if row.get("content_sha256")}),
                "ordinal": ordinals,
                "direction": {row["version"]: row["direction"] for row in rows},
                "confidence": {row["version"]: row["confidence"] for row in rows},
                "model_confidence": {row["version"]: row["model_confidence"] for row in rows},
                "data_confidence": {row["version"]: row["data_confidence"] for row in rows},
                "source_arrival_at": {
                    row["version"]: [row["source_arrival_at"]]
                    for row in rows
                    if row["source_arrival_at"] not in (None, "UNAVAILABLE")
                },
                "evidence_time": sorted({str(row["evidence_time"]) for row in rows}),
                "data_missing": sorted({item for row in rows for item in row["data_missing"]}),
                "missing_items": sorted({item for row in rows for item in row["missing_items"]}),
                "status": {row["version"]: row["status"] for row in rows},
                "versions": rows,
            }
        )
        if limit is not None and len(merged) == limit:
            break
    return merged


def _merge(brief: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    return _merge_cards(brief, MAX_CARDS)


def load_titles(control: Path) -> dict[str, str]:
    """Read plaintext titles and grades from digest-bound P10 owner returns."""
    descriptor = read(control)
    titles: dict[str, dict[str, str]] = {}
    for name in sorted(descriptor.get("slots", {})):
        source = descriptor["slots"][name]
        owner_path = Path(source["owner_path"])
        expected = source.get("owner_sha256")
        if expected and digest(owner_path) != expected:
            raise ValueError("OWNER_RETURN_DIGEST_MISMATCH")
        owner = read(owner_path)
        for row in owner.get("window", {}).get("rows", []):
            title = str(row.get("title") or "").strip()
            if title:
                kind = str(row.get("kind") or "")
                grade = "official" if kind == "announcement-extracted-markdown" else "attributed"
                titles.setdefault(
                    str(row["source_document_id"]),
                    {"title": title, "grade": grade},
                )
    return titles


def load_sealed_titles(sealed: Path) -> dict[str, dict[str, str]]:
    """Read the intake-time title artifact written into the sealed folder."""
    path = sealed / "TITLES.json"
    if not path.is_file():
        return {}
    members_path = sealed / "SEALED.json"
    if members_path.is_file():
        members = read(members_path).get("members", {})
        bound = members.get("TITLES.json")
        if bound is not None and bound != digest(path):
            raise ValueError("TITLES_DIGEST_MISMATCH")
    records = read(path)
    result = {}
    for document_id, record in records.items():
        if isinstance(record, dict):
            result[str(document_id)] = {
                "title": str(record.get("title") or ""),
                "grade": str(record.get("grade") or "UNGRADED"),
                "source_id": str(record.get("source_id") or ""),
            }
    return result


def load_watchlist(path: Path | None) -> dict[str, list[str]]:
    if path is None or not path.is_file():
        return {}
    data = read(path)
    result = {}
    for key in ("holdings", "watchlist"):
        symbols = data.get(key) or []
        if isinstance(symbols, list):
            result[key] = [str(symbol) for symbol in symbols]
    return result


def matter_documents(sealed: Path) -> dict[str, list[str]]:
    """Map each grouped matter to its source document ids using sealed inputs."""
    inputs_path = sealed / "INPUTS.json"
    matters_path = sealed / "MATTERS.json"
    if not inputs_path.is_file():
        return {}
    inputs = read(inputs_path)
    key_to_matter = {}
    if matters_path.is_file():
        key_to_matter = read(matters_path).get("items", {})
    matter_ids: dict[str, list[str]] = {}
    for window in sorted(inputs):
        source = inputs[window]
        for item in source.get("items", []):
            matter = str(key_to_matter.get(item["key"], item.get("id", "UNKNOWN")))
            document = item.get("matter_evidence", {}).get("document")
            document_id = (
                str(document[1])
                if isinstance(document, list) and len(document) == 2
                else str(item.get("id", ""))
            )
            if document_id and document_id not in matter_ids.setdefault(matter, []):
                matter_ids[matter].append(document_id)
    return matter_ids


def resolve_titles(
    cards: list[dict[str, Any]],
    matter_ids: dict[str, list[str]],
    id_titles: dict[str, dict[str, str]],
) -> dict[str, dict[str, str]]:
    """Resolve one display title per merged event through its matter documents."""
    resolved: dict[str, dict[str, str]] = {}
    for card in cards:
        event = str(card.get("event", "UNAVAILABLE"))
        candidates = matter_ids.get(event, [])
        if not candidates:
            candidates = [event]
        record = next(
            (id_titles[doc] for doc in candidates if doc in id_titles and id_titles[doc].get("title")),
            None,
        )
        if record is None and event in id_titles:
            record = id_titles[event]
        if record is not None and record.get("title"):
            resolved[event] = record
    return resolved


def _clock(text: Any) -> str:
    return str(text or "").replace("T", " ")[:16]


def _render_event(lines: list[str], event: dict[str, Any], index: int | None = None) -> None:
    prefix = f"{index}. " if index is not None else ""
    lines.append(f"{prefix}发生了什么：{event['title']}（判断：{event['direction_label']}）")
    lines.append(f"　影响哪里：{event['impact']}")
    lines.append(f"　一句解释：{event.get('explanation_sentence', event['why_matters'])}")
    lines.append(f"　为何重要：{event['why_matters']}")
    lines.append(f"　证据多可靠：{event['reliability']}")
    lines.append(f"　接下来看什么：{event['watch']}")
    lines.append("")


def render_markdown(package: dict[str, Any], projection: dict[str, Any]) -> str:
    """Render the Chinese operator draft; no hashes, enums or probabilities."""
    lines = [
        "Subject: Quanthus 舆情日报 " + package["result_date"],
        "",
        "一、总判断",
        "",
        projection.get("overall_assessment", {}).get("text", package["summary"]),
        "",
        "二、系统性硬风险",
        "",
    ]
    if not projection["hard_risk_alerts"]:
        lines.extend(["今日入卡事件中没有触发硬风险列示的事件。", ""])
    else:
        for index, alert in enumerate(projection["hard_risk_alerts"], start=1):
            lines.append(
                f"{index}. {alert['title']}（{alert['direction_label']}，影响：{alert['impact']}）"
            )
            lines.append(f"　证据多可靠：{alert['reliability']}")
            lines.append(f"　接下来看什么：{alert['watch']}")
            lines.append("")
    lines.extend([
        "三、四个固定视角",
        "",
    ])
    for card in projection["fixed_global_cards"]:
        status = card["status"]
        label = STATUS_LABELS.get(status, status)
        if status in DISPLAY_STATUSES:
            lines.append(f"【{card['title']}】状态：{status}（{label}）")
        else:
            lines.append(f"【{card['title']}】状态：{label}")
        lines.append(f"　{card['fact_summary']}")
        if card["missing_items"]:
            lines.append("　缺少输入：" + "、".join(card["missing_items"]))
        lines.append("")
        for index, event in enumerate(card["events"], start=1):
            _render_event(lines, event, index)
    lines.extend(["四、动态主导事件", ""])
    dynamic = projection["dynamic_lead_card"]
    if dynamic is None:
        lines.extend(["今日没有合格的动态主导事件候选。", ""])
    else:
        _render_event(lines, dynamic)
    lines.extend(["五、持仓与观察清单", ""])
    watchlist = projection["watchlist_sections"]
    if not watchlist["configured"]:
        lines.extend(["持仓与观察清单尚未配置正式来源，本板块暂以未配置呈现。", ""])
    elif not watchlist["entries"]:
        lines.extend(["持仓与观察清单已配置；当前无新增事件、催化或硬风险，记为无重大变化。", ""])
    else:
        for entry in watchlist["entries"]:
            kind = "持仓" if entry["kind"] == "holdings" else "观察"
            if entry["matched_titles"]:
                lines.append(
                    f"- 【{kind}】{entry['label']}：今日相关事件 " + "；".join(entry["matched_titles"])
                )
            else:
                lines.append(f"- 【{kind}】{entry['label']}：今日无相关入卡事件。")
        lines.append("")
    lines.extend(["六、数据缺口与限制", ""])
    slot_status = package.get("slot_status") or {}
    admitted = sum(1 for slot in slot_status.values() if slot.get("accepted"))
    empty = sum(1 for slot in slot_status.values() if slot.get("status") == "EMPTY")
    total = len(slot_status)
    gaps = package.get("missing_windows") or []
    strength = "完整" if not gaps and admitted else ("不足" if not admitted else "部分")
    lines.append(
        f"- 输入窗口证据强度：{strength}。已准入 {admitted}/{total} 个窗口，"
        f"空窗口 {empty} 个，缺失窗口段 {len(gaps)} 段。"
    )
    for left, right in gaps[:6]:
        lines.append(f"　缺失段：{_clock(left)} 至 {_clock(right)}")
    if len(gaps) > 6:
        lines.append(f"　另有 {len(gaps) - 6} 段未列出，详见封存回执。")
    missing = projection.get("title_missing_count", 0)
    if missing:
        lines.append(f"- {missing} 张入卡事件未能从输入解析出标题，相应位置标为标题缺失。")
    lines.append("- 固定视角的事件归属使用确定性关键词近似，归属偏差按归因流程修正，不逐案改排版。")
    lines.append("")
    lines.extend(
        [
            f"封存时间：{_clock(package['sealed_at'])}",
            f"发布时间：{_clock(package['published_at'])}",
            "发送状态：operator-only 只读通告，不构成任何交易建议。",
        ]
    )
    return "\n".join(lines) + "\n"


def build(
    sealed: Path,
    output: Path,
    *,
    control: Path | None = None,
    watchlist: Path | None = None,
    market_evidence: Path | None = None,
    explanation_cache: Path | None = None,
) -> dict[str, Any]:
    publication_path = sealed / "PUBLICATION.json"
    receipt_path = sealed / "SEALED.json"
    brief_path = sealed / "BRIEF-CARDS.json"
    for path in (publication_path, receipt_path, brief_path):
        if not path.is_file():
            raise ValueError(f"SEALED_MEMBER_MISSING:{path.name}")
    publication = read(publication_path)
    receipt = read(receipt_path)
    if publication["receipt_sha256"] != digest(receipt_path):
        raise ValueError("PUBLICATION_RECEIPT_DIGEST_MISMATCH")
    if publication["status"] not in ("ON_TIME", "LATE"):
        raise ValueError("PUBLICATION_STATUS_INVALID")
    if not receipt.get("sealed_at"):
        raise ValueError("SEALED_AT_MISSING")
    members = receipt.get("members", {})
    expected_brief = members.get("BRIEF-CARDS.json")
    if expected_brief is None or expected_brief != digest(brief_path):
        raise ValueError("BRIEF_DIGEST_MISMATCH")
    brief = read(brief_path)
    cards = _merge(brief)
    id_titles = load_sealed_titles(sealed)
    if not id_titles and control is not None:
        id_titles = load_titles(control)
    matter_ids = matter_documents(sealed)
    configured = load_watchlist(watchlist)
    promotion_pool: list[dict[str, Any]] = []
    forecasts_path = sealed / "FORECASTS.json"
    if forecasts_path.is_file():
        bound = members.get("FORECASTS.json")
        if bound is not None and bound != digest(forecasts_path):
            raise ValueError("FORECASTS_DIGEST_MISMATCH")
        forecasts = read(forecasts_path)
        pool_brief: dict[str, list[dict[str, Any]]] = {}
        for version in VERSIONS:
            pool_brief[version] = [
                row
                for row in forecasts.get(version, [])
                if row.get("state") == "JUDGED" and row.get("ordinal") in (2, 3)
            ]
        promotion_pool = _merge_cards(pool_brief, None)
    titles = resolve_titles(cards + promotion_pool, matter_ids, id_titles)
    for merged in (*cards, *promotion_pool):
        merged["document_count"] = len(matter_ids.get(str(merged.get("event", "")), [])) or 1
    repair_result = repair_promotion_pool(promotion_pool, titles)
    repair_rows = repair_result["rows"]
    for row in repair_rows:
        row["card"]["repair"] = {key: value for key, value in row["repair"].items() if key != "title"}
    topic_config = load_topic_config(TOPIC_CONFIG) if TOPIC_CONFIG.is_file() else None
    session_payload = None
    session_path = sealed / "SESSION.json"
    if session_path.is_file():
        bound_session = members.get("SESSION.json")
        try:
            candidate = read(session_path)
            if bound_session is None or bound_session == digest(session_path):
                session_payload = candidate
        except (OSError, ValueError):
            session_payload = None
    market_bound = load_bound_market_facts(
        sealed_dir=sealed,
        sealed_receipt=receipt,
        session=session_payload,
    )
    market_binding = {
        "status": market_bound.status,
        "reason": market_bound.reason,
        "market_date": market_bound.market_date,
        "effective_cutoff": market_bound.effective_cutoff,
        "member_sha256": market_bound.member_sha256,
        "actual_sha256": market_bound.actual_sha256,
        "facts": market_bound.facts,
    }
    global_projection = build_global_projection(
        cards,
        result_date=receipt["result_date"],
        titles=titles,
        watchlist=configured,
        promotion_pool=promotion_pool,
        topic_config=topic_config,
        market_binding=market_binding,
    )
    started = time.monotonic()
    if explanation_cache is None:
        explanation_cache = default_cache_path(output, receipt["result_date"])
    cache_rows, cache_error = load_explanation_cache(explanation_cache)
    global_projection = apply_explanations(global_projection, cache=cache_rows)
    layer = global_projection.get("explanation_layer", {})
    layer["model_io"] = False
    layer["cache_write"] = False
    if cache_error:
        layer["cache_error"] = cache_error
    global_projection["explanation_layer"] = layer
    evidence_source = market_evidence if market_evidence is not None else MARKET_CONTRACT
    package_evidence = None
    if evidence_source is not None and evidence_source.is_file():
        raw_evidence = read(evidence_source)
        package_evidence = {
            "contract": str(raw_evidence.get("schema", "unknown")),
            "sha256": hashlib.sha256(evidence_source.read_bytes()).hexdigest(),
            "probed_at": raw_evidence.get("probed_at"),
            "conclusion": raw_evidence.get("conclusion"),
            "candidates": raw_evidence.get("candidates"),
        }
    counts = receipt.get("counts", {})
    status_label = PUBLICATION_LABELS.get(publication["status"], publication["status"])
    summary = (
        f"{receipt['result_date']} 舆情日报已封存（{status_label}），"
        f"今日入卡事件 {len(cards)} 条；"
        "四个固定视角中"
        + "、".join(
            f"{card['title']}{STATUS_LABELS.get(card['status'], card['status'])}"
            for card in global_projection["fixed_global_cards"]
        )
        + "。"
    )
    package = {
        "schema": "quanthus.sentiment.operator-email.v2",
        "audience": "operator-only",
        "transport": "resend-or-manual-review",
        "send_enabled": True,
        "result_date": receipt["result_date"],
        "summary": summary,
        "cards": cards,
        "global_projection": global_projection,
        "route_promotion_repair": {
            "schema": repair_result["schema"],
            "policy_version": repair_result["policy_version"],
            "sealed_member": "FORECASTS.json",
            "sealed_member_sha256": members.get("FORECASTS.json"),
            "candidate_count": repair_result["candidate_count"],
            "route_counts": repair_result["route_counts"],
        },
        "sealed_package_sha256": digest(receipt_path),
        "sealed_at": receipt.get("sealed_at"),
        "published_at": publication["published_at"],
        "publication_status": publication["status"],
        "counts": counts,
        "missing_windows": receipt.get("missing_windows", []),
        "slot_status": receipt.get("slots", {}),
        "model_condition": receipt.get("model_condition"),
        "market_data_input": package_evidence,
        "market_facts_binding": {
            "status": market_bound.status,
            "reason": market_bound.reason,
            "market_date": market_bound.market_date,
            "seal_at": market_bound.seal_at,
            "planned_cutoff": market_bound.planned_cutoff,
            "effective_cutoff": market_bound.effective_cutoff,
            "member_sha256": market_bound.member_sha256,
            "actual_sha256": market_bound.actual_sha256,
            "sealed_member": "MARKET-FACTS.json",
            "sealed_member_digest": members.get("MARKET-FACTS.json"),
        },
    }
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    json_path = output / "EMAIL-PACKAGE.json"
    md_path = output / "EMAIL-DRAFT.md"
    payload = (json.dumps(package, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    with tempfile.NamedTemporaryFile(prefix=".email.", dir=output, delete=False) as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
        staging = Path(stream.name)
    os.replace(staging, json_path)
    md_path.write_text(render_markdown(package, global_projection))
    timing_payload = (json.dumps({
        "schema": "quanthus.sentiment.operator-render-timing.v1",
        "result_date": receipt["result_date"],
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "explanation_model_io": False,
        "explanation_cache_write": False,
        "explanation_cache_error": cache_error,
        "explanation_rows": layer.get("row_count", 0),
        "explanation_missing_count": layer.get("missing_count", 0),
    }, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    with tempfile.NamedTemporaryFile(prefix=".timing.", dir=output, delete=False) as stream:
        stream.write(timing_payload)
        stream.flush()
        os.fsync(stream.fileno())
        timing_staging = Path(stream.name)
    os.replace(timing_staging, output / "TIMING.json")
    return package


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sealed", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--control", type=Path, default=None)
    parser.add_argument("--watchlist", type=Path, default=None)
    parser.add_argument("--market-evidence", type=Path, default=None)
    parser.add_argument("--explanation-cache", type=Path, default=None)
    args = parser.parse_args()
    sealed = args.sealed
    if not (sealed / "SEALED.json").is_file():
        candidates = sorted(
            path.parent
            for path in sealed.glob("*/SEALED.json")
            if (path.parent / "PUBLICATION.json").is_file()
        )
        if not candidates:
            raise SystemExit("SEALED_PACKAGE_NOT_FOUND")
        sealed = candidates[-1]
    package = build(
        sealed,
        args.out / read(sealed / "SEALED.json")["result_date"],
        control=args.control,
        watchlist=args.watchlist,
        market_evidence=args.market_evidence,
        explanation_cache=args.explanation_cache,
    )
    print(
        json.dumps(
            {
                "result_date": package["result_date"],
                "cards": len(package["cards"]),
                "sealed_package_sha256": package["sealed_package_sha256"],
                "publication_status": package["publication_status"],
                "json": str(args.out / "EMAIL-PACKAGE.json"),
                "markdown": str(args.out / "EMAIL-DRAFT.md"),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()


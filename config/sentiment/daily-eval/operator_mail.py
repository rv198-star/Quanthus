"""Build an operator-only email draft from a sealed daily evaluation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

from quanthus.sentiment.global_projection import build_global_projection

MAX_CARDS = 5
VERSIONS = ("v2.6.13", "v2.6.14", "v2.6.15")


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
        "direction": direction,
        "confidence": _model_confidence(card),
        "model_confidence": _model_confidence(card),
        "data_confidence": _evidence_confidence(card),
        "evidence_time": _value(card, ("cutoff", "received_at", "first_seen"), "UNAVAILABLE"),
        "source_arrival_at": _value(
            card, ("received_at", "body_available_at", "first_seen"), "UNAVAILABLE"
        ),
        "data_missing": _data_missing(card),
        "missing_items": _data_missing(card),
        "status": _state(card),
        "ordinal": card.get("ordinal"),
    }


def _merge(brief: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    grouped: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
    for version in VERSIONS:
        for card in brief.get(version, []):
            grouped.setdefault(_card_key(card), []).append(_project_card(version, card))
    merged = []
    for event, rows in grouped.items():
        merged.append(
            {
                "event": event,
                "impact_scope": sorted({str(row["impact_scope"]) for row in rows}),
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
        if len(merged) == MAX_CARDS:
            break
    return merged


def build(sealed: Path, output: Path, *, market_facts: Path | None = None) -> dict[str, Any]:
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
    facts_payload = read(market_facts) if market_facts is not None else None
    global_projection = build_global_projection(
        cards,
        result_date=receipt["result_date"],
        market_facts=facts_payload,
        seal_at=receipt["sealed_at"],
    )
    counts = receipt.get("counts", {})
    summary = (
        f"{receipt['result_date']} 舆情评测已封存，"
        f"三版本共 {sum(sum(states.values()) for states in counts.values())} 个状态，"
        f"简报展示 {len(cards)} 张卡片，封存状态为 {publication['status']}。"
    )
    package = {
        "schema": "quanthus.sentiment.operator-email.v1",
        "audience": "operator-only",
        "transport": "resend-or-manual-review",
        "send_enabled": True,
        "result_date": receipt["result_date"],
        "summary": summary,
        "cards": cards,
        "global_projection": global_projection,
        "sealed_package_sha256": digest(receipt_path),
        "sealed_at": receipt.get("sealed_at"),
        "published_at": publication["published_at"],
        "publication_status": publication["status"],
        "counts": counts,
        "missing_windows": receipt.get("missing_windows", []),
        "model_condition": receipt.get("model_condition"),
        "market_facts_input": (
            {
                "schema": facts_payload.get("schema"),
                "source_used": facts_payload.get("source_used"),
                "market_date": facts_payload.get("market_date"),
                "knowledge_cutoff": facts_payload.get("knowledge_cutoff"),
                "sha256": hashlib.sha256(market_facts.read_bytes()).hexdigest(),
            }
            if facts_payload is not None
            else None
        ),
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
    lines = [
        "Subject: Quanthus 舆情评测日报 " + receipt["result_date"],
        "",
        summary,
        "",
        "总判断背景",
        "",
        global_projection["overall_assessment"]["text"],
        "",
    ]
    lines.extend(["五张全局卡", ""])
    for card in global_projection["fixed_global_cards"]:
        lines.extend(
            [
                f"{card['title']}：{card['status']}",
                f"   {card['fact_summary']}",
                f"   缺少信息：{', '.join(card['missing_items']) or '无'}",
                "",
            ]
        )
    dynamic = global_projection["dynamic_lead_card"]
    lines.extend(["动态主导事件", ""])
    if dynamic is None:
        lines.extend(["暂无达到门槛的动态主导事件。", ""])
    else:
        lines.extend(
            [
                f"影响范围：{', '.join(dynamic['impact_scope']) or '未映射'}",
                f"判断：{dynamic['direction']}",
                f"证据时点：{', '.join(dynamic['evidence_time']) or '未知'}",
                "",
            ]
        )
    lines.extend(["事件明细附录", ""])
    for index, card in enumerate(cards, start=1):
        lines.extend(
            [
                f"{index}. 事件编号：{card['event']}",
                f"   影响范围：{', '.join(card['impact_scope'])}",
                f"   方向：{json.dumps(card['direction'], ensure_ascii=False, sort_keys=True)}",
                f"   置信度：{json.dumps(card['confidence'], ensure_ascii=False, sort_keys=True)}",
                f"   证据时点：{', '.join(card['evidence_time'])}",
                f"   数据缺项：{', '.join(card['data_missing']) or '无'}",
                f"   状态：{json.dumps(card['status'], ensure_ascii=False, sort_keys=True)}",
                "",
            ]
        )
    lines.extend(
        [
            f"sealed package SHA256：{package['sealed_package_sha256']}",
            f"封存时间：{package['sealed_at']}",
            f"发布回执时间：{package['published_at']}",
            (
                "发送状态：operator-only 只读通告。Resend transport receipt "
                "独立记录提交与送达状态，不触碰交易与计分。"
            ),
        ]
    )
    md_path.write_text("\n".join(lines) + "\n")
    return package


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sealed", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--market-facts", type=Path, default=None)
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
        market_facts=args.market_facts,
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

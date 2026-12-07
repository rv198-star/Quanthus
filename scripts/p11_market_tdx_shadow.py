"""Isolated validation harness for the D28 TDX market binding."""

from __future__ import annotations

import argparse
import hashlib
import json
from copy import deepcopy
from pathlib import Path

from quanthus.sentiment.market_temperature_binding import MEMBER_NAME, load_bound_market_facts
from quanthus.sentiment.market_temperature_facts import (
    build_facts,
    display_instant,
)


def write_json(path: Path, payload) -> bytes:
    data = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def market_card_text(facts) -> str:
    if facts is None:
        return "资料不足：封存前没有同日合格 TDX 日包快照，新闻与其他板块照常。"
    breadth = facts["breadth"]
    amount = int(float(facts["turnover"]["amount_cny"]) / 100000000)
    pieces = [
        f"TDX 日包显示，{facts['market_date']} 沪深市场上涨 {breadth['advancing']} 家、下跌 {breadth['declining']} 家、平盘 {breadth['unchanged']} 家；成交额约 {amount} 亿元。"
    ]
    pieces.extend(
        f"{row['name']}收{row['close']}点，涨跌 {float(row['change_ratio']) * 100:.2f}%"
        for row in facts["broad_indexes"]
    )
    pieces.append(f"整包实际收到 {display_instant(facts['knowledge_cutoff'])}。")
    return "；".join(pieces)


def build_shadow_call(sealed_dir: Path, receipt: dict, session: dict) -> dict:
    """Simulate one formal no-send build using the shared binding function."""

    bound = load_bound_market_facts(sealed_dir=sealed_dir, sealed_receipt=receipt, session=session)
    market_text = market_card_text(bound.facts)
    return {
        "status": bound.status,
        "reason": bound.reason,
        "market_temperature_card": {
            "status": bound.status,
            "fact_summary": market_text,
            "missing_items": [] if bound.facts else ["沪深主要宽基指数", "成交额", "涨跌广度"],
        },
        "overall_background": (
            "市场背景：" + market_text if bound.facts else "市场背景资料不足；新闻判断不受影响。"
        ),
        "news": {"cards": ["news-a", "news-b", "news-c"], "ordering": "unchanged"},
        "binding": {
            "market_date": bound.market_date,
            "seal_at": bound.seal_at,
            "planned_cutoff": bound.planned_cutoff,
            "effective_cutoff": bound.effective_cutoff,
            "member_sha256": bound.member_sha256,
            "actual_sha256": bound.actual_sha256,
        },
    }


def base_facts() -> dict:
    return {
        "schema": "quanthus.sentiment.market-temperature-facts.v1",
        "market_date": "2026-12-07",
        "knowledge_cutoff": "2026-12-07T14:24:03+00:00",
        "source_used": "tdx-daily-package",
        "breadth": {"advancing": 1534, "declining": 3554, "unchanged": 134},
        "turnover": {"amount_cny": "1573883654225.70", "volume_shares": 103469335896},
        "broad_indexes": [
            {"id": "sse_composite", "name": "上证指数", "security_id": "sh.000001", "close": "3600.6209", "change_ratio": "-0.004993"},
            {"id": "szse_component", "name": "深证成指", "security_id": "sz.399001", "close": "10599.238", "change_ratio": "-0.009515"},
            {"id": "csi_300", "name": "沪深300", "security_id": "sh.000300", "close": "3994.1096", "change_ratio": "-0.002916"},
            {"id": "chinext", "name": "创业板指", "security_id": "sz.399006", "close": "2301.0727", "change_ratio": "-0.022521"},
            {"id": "star_50", "name": "科创50", "security_id": "sh.000688", "close": "1328.3672", "change_ratio": "-0.024037"},
        ],
        "provenance": {"endpoint": "https://www.tdx.com.cn/products/data/data/g4day/20261207.zip"},
    }


def friday_facts() -> dict:
    """Synthetic Friday snapshot proving session-calendar binding, labeled as such."""

    snapshot = deepcopy(base_facts())
    snapshot["market_date"] = "2026-12-04"
    snapshot["knowledge_cutoff"] = "2026-12-04T14:24:03+00:00"
    snapshot["provenance"]["synthetic_fixture"] = True
    return snapshot


def prepare_case(
    root: Path,
    facts: dict | None,
    *,
    seal_at="2026-12-08T09:29:58+08:00",
    cutoff="2026-12-08T09:30:00+08:00",
    result_date="2026-12-08",
    previous_session="2026-12-07",
    digest_mode="valid",
) -> tuple[Path, dict, dict]:
    sealed = root / "sealed"
    members = {}
    if facts is not None:
        data = write_json(sealed / MEMBER_NAME, facts)
        members[MEMBER_NAME] = hashlib.sha256(data).hexdigest()
        if digest_mode == "mismatch":
            members[MEMBER_NAME] = "0" * 64
    receipt = {
        "result_date": result_date,
        "previous_session": previous_session,
        "sealed_at": seal_at,
        "cutoff": cutoff,
        "members": members,
    }
    write_json(sealed / "SEALED.json", receipt)
    session = {"previous_session": previous_session, "result_date": result_date}
    write_json(sealed / "SESSION.json", session)
    return sealed, receipt, session


def evaluate_case(name: str, root: Path, facts: dict | None, **kwargs) -> dict:
    sealed, receipt, session = prepare_case(root / name, facts, **kwargs)
    result = build_shadow_call(sealed, receipt, session)
    result.update(
        {
            "sealed_member_sha256": receipt["members"].get(MEMBER_NAME),
            "news_preserved": result["news"]["cards"] == ["news-a", "news-b", "news-c"],
        }
    )
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--tdx-receipt", type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    facts = base_facts()
    if args.tdx_receipt is not None:
        facts = build_facts(
            contract_path=Path(__file__).parents[1] / "config/sentiment/market-temperature-minimum.v1.json",
            market_date="2026-12-07",
            tdx_receipt=args.tdx_receipt,
            seal_at="2026-12-08T09:29:58+08:00",
        )
    cases = {}
    cases["valid_same_day"] = evaluate_case("valid", out, facts)
    cases["weekend_monday_binds_friday"] = evaluate_case(
        "weekend",
        out,
        friday_facts(),
        result_date="2026-12-07",
        previous_session="2026-12-04",
        seal_at="2026-12-07T09:29:58+08:00",
        cutoff="2026-12-07T09:30:00+08:00",
    )
    cases["stale_daily_package_rejected"] = evaluate_case(
        "stale",
        out,
        friday_facts(),
        result_date="2026-12-08",
        previous_session="2026-12-07",
        seal_at="2026-12-08T09:29:58+08:00",
        cutoff="2026-12-08T09:30:00+08:00",
    )
    late = deepcopy(facts)
    late["knowledge_cutoff"] = "2026-12-08T09:30:00+08:00"
    cases["late_rejected"] = evaluate_case("late", out, late)
    widened = deepcopy(facts)
    widened["knowledge_cutoff"] = "2026-12-08T09:45:00+08:00"
    cases["late_seal_does_not_widen"] = evaluate_case(
        "late-seal",
        out,
        widened,
        seal_at="2026-12-08T10:05:00+08:00",
        cutoff="2026-12-08T09:30:00+08:00",
    )
    cases["digest_mismatch_rejected"] = evaluate_case("digest-mismatch", out, deepcopy(facts), digest_mode="mismatch")
    cases["member_missing_degrades"] = evaluate_case("member-missing", out, None)
    malformed = deepcopy(facts)
    malformed["schema"] = "wrong"
    cases["bad_schema_degrades"] = evaluate_case("bad-schema", out, malformed)
    result = {
        "schema": "p11-market-tdx-binding-shadow.v1",
        "cases": cases,
        "beijing_display_check": display_instant("2026-12-07T14:24:03+00:00"),
    }
    write_json(out / "binding-shadow-result.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

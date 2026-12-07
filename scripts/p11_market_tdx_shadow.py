"""Isolated seal-to-card shadow validation for the TDX-only market candidate.

The harness exercises the real operator-email build entry twice: once with a
validated market snapshot and once after controlled rejection. It writes no
production files and never mutates the sealed fixture.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tempfile
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


def write_json(path: Path, payload) -> bytes:
    data = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return data


def load_operator_mail(repo: Path):
    module_path = repo / "config/sentiment/daily-eval/operator_mail.py"
    spec = spec_from_file_location("operator_mail", module_path)
    module = module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def sealed_fixture(root: Path) -> Path:
    sealed = root / "sealed"
    brief = {
        version: [
            {
                "id": "matter-1",
                "matter": "matter-1",
                "instrument": "512480",
                "business_direction": "TAILWIND",
                "direction_confidence": "0.8",
                "cutoff": "2026-12-08T09:25:00+08:00",
                "received_at": "2026-12-08T08:00:00+08:00",
                "first_seen": "2026-12-07T20:00:00+08:00",
                "body_available_at": "2026-12-07T20:01:00+08:00",
                "content_sha256": "a" * 64,
                "grade": "official",
                "state": "JUDGED",
                "ordinal": 3,
            }
        ]
        for version in ("v2.6.13", "v2.6.14", "v2.6.15")
    }
    brief_bytes = write_json(sealed / "BRIEF-CARDS.json", brief)
    receipt = {
        "result_date": "2026-12-08",
        "frozen_at": "2026-12-08T09:29:59+08:00",
        "sealed_at": "2026-12-08T09:29:58+08:00",
        "members": {"BRIEF-CARDS.json": hashlib.sha256(brief_bytes).hexdigest()},
        "counts": {
            version: {"JUDGED": 1, "FILTERED": 0, "MISSING": 0}
            for version in ("v2.6.13", "v2.6.14", "v2.6.15")
        },
        "model_condition": "UNCHANGED",
    }
    receipt_bytes = write_json(sealed / "SEALED.json", receipt)
    publication = {
        "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
        "published_at": "2026-12-08T09:29:59+08:00",
        "status": "ON_TIME",
    }
    write_json(sealed / "PUBLICATION.json", publication)
    return sealed


def facts_from_tdx(repo: Path, receipt: Path, output: Path) -> Path:
    from quanthus.sentiment.market_temperature_facts import build_facts

    facts = build_facts(
        contract_path=repo / "config/sentiment/market-temperature-minimum.v1.json",
        market_date="2026-12-07",
        tdx_receipt=receipt,
        seal_at="2026-12-08T09:29:58+08:00",
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(facts, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return output


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summarize_draft(path: Path) -> dict:
    text = path.read_text()
    return {
        "sha256": sha(path),
        "bytes": path.stat().st_size,
        "has_news_title": "半导体" in text or "事件编号：matter-1" in text,
        "has_market_ready": "市场温度与宽基表现：READY" in text and "TDX 日包" in text,
        "has_market_unavailable": "资料不足" in text and "TDX 日包" in text,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--tdx-receipt", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    repo = args.repo.resolve()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    operator_mail = load_operator_mail(repo)
    sealed = sealed_fixture(out / "fixture")
    result = {"schema": "p11-market-tdx-shadow.v1", "repo": str(repo), "cases": {}}

    facts_path = out / "MARKET-FACTS.json"
    if args.tdx_receipt is not None:
        facts_from_tdx(repo, args.tdx_receipt, facts_path)
    if facts_path.is_file():
        good_out = out / "with-market"
        package = operator_mail.build(sealed, good_out, market_facts=facts_path)
        result["cases"]["valid_tdx"] = {
            "status": "rendered",
            "package": summarize_draft(good_out / "EMAIL-DRAFT.md"),
            "temperature_status": next(
                card["status"]
                for card in package["global_projection"]["fixed_global_cards"]
                if card["perspective"] == "market_temperature"
            ),
            "overall_text": package["global_projection"]["overall_assessment"]["text"],
        }
    else:
        result["cases"]["valid_tdx"] = {"status": "not_run", "reason": "tdx-receipt-not-provided"}

    bad_facts = out / "MARKET-FACTS-late.json"
    if facts_path.is_file():
        payload = json.loads(facts_path.read_text())
        payload["knowledge_cutoff"] = "2026-12-08T09:30:00+08:00"
        write_json(bad_facts, payload)
    else:
        write_json(bad_facts, {"schema": "wrong"})
    rejected = None
    try:
        operator_mail.build(sealed, out / "late-market", market_facts=bad_facts)
    except ValueError as exc:
        rejected = str(exc)
    fallback_out = out / "without-market"
    fallback = operator_mail.build(sealed, fallback_out)
    result["cases"]["late_or_invalid"] = {
        "rejected": rejected,
        "fallback": summarize_draft(fallback_out / "EMAIL-DRAFT.md"),
        "temperature_status": next(
            card["status"]
            for card in fallback["global_projection"]["fixed_global_cards"]
            if card["perspective"] == "market_temperature"
        ),
        "news_cards": len(fallback["cards"]),
    }
    result["files"] = {
        str(path.relative_to(out)): {"sha256": sha(path), "bytes": path.stat().st_size}
        for path in sorted(out.rglob("*"))
        if path.is_file() and path.name != "shadow-result.json"
    }
    write_json(out / "shadow-result.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

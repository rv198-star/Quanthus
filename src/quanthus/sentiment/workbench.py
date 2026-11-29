"""Stage 0/1 read-only serialization; no formal governance imports."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

from .contracts import WatchEnvelope, digest
from .dag import DisclosureFinding, Receipt
from .trees import Gauge, SectorFinding


def _url(value: str) -> str | None:
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    return (
        value
        if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username
        else None
    )


def _card(item: DisclosureFinding) -> dict[str, Any]:
    pending = item.pending_review
    return {
        "security_id": item.security.security_id,
        "listing_code": item.security.listing_code,
        "venue": item.security.venue,
        "summary": item.title,
        "label": "观望提示" if item.position_states == ("empty",) else "资讯提醒",
        "reason": item.status,
        "source_id": item.clock.source_id,
        "revision": item.clock.revision,
        "source_url": _url(item.source_url),
        "published_at": item.clock.published_at.isoformat(),
        "received_at": item.clock.received_at.isoformat(),
        "precision": item.clock.precision,
        "evaluated_at": item.evaluated_at.isoformat() if item.evaluated_at else None,
        "pending_review": {
            "reason": pending.reason,
            "label": "待复核",
            "revision": pending.clock.revision,
            "received_at": pending.clock.received_at.isoformat(),
            "checked_at": pending.checked_at.isoformat(),
        }
        if pending
        else None,
        "first_eligible_at": item.clock.first_eligible_at.isoformat()
        if item.clock.first_eligible_at
        else None,
        "amount_band": item.amount_band,
        "denominator_observed_at": item.amount_denominator.observed_at.isoformat()
        if item.amount_denominator
        else None,
    }


def _gauge(item: Gauge) -> dict[str, Any]:
    return {
        "state": item.state,
        "coverage": item.cover,
        "missing": list(item.missing),
        "observations": [
            {
                "metric": row.name,
                "source": row.source_id,
                "value": str(row.value),
                "observed_at": row.observed_at.isoformat(),
                "received_at": row.received_at.isoformat(),
                "label": "日线冲高回落代理量" if row.name == "daily_ohlc_proxy" else row.name,
            }
            for row in item.metrics
        ],
    }


def _sector(item: SectorFinding) -> dict[str, Any]:
    bar, close_return = item.anchor, item.close_return
    return {
        "cluster_id": item.cluster_id,
        "reason": item.status,
        "regime": item.regime,
        "risk_reason": item.entry_risk,
        "close_return": str(close_return) if close_return is not None else None,
        "anchor": bar.anchor_id if bar else None,
        "anchor_source": bar.source_id if bar else None,
        "anchor_session_close": bar.session_close.isoformat() if bar else None,
        "anchor_received_at": bar.received_at.isoformat() if bar else None,
        "event_title": item.event.title,
        "event_published_at": item.event.clock.published_at.isoformat(),
        "event_source": item.event.clock.source_id,
        "event_certainty": item.event.certainty,
    }


def workbench_view(
    receipt: Receipt,
    envelope: WatchEnvelope,
    *,
    stage: int,
    package_sha256: str,
    decision_set_digest: str,
    account_snapshot_digest: str,
    allow_trial_preview: bool = False,
    qualified_source_ids: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Stage 0 emits stats. Stage 1 requires a current package and admitted sources."""
    if type(stage) is not int or stage not in {0, 1}:
        raise ValueError("INVALID_WORKBENCH_STAGE")
    base = {
        "schema_version": "quanthus.sentiment-workbench.v1",
        "stage": stage,
        "receipt_sha256": receipt.sha256,
        "as_of": receipt.cutoff.isoformat(),
        "trade_date": receipt.batch.trade_date.isoformat(),
        "read_only": True,
    }
    if stage == 0:
        return {
            **base,
            "visible": False,
            "coverage": receipt.coverage,
            "issues": list(receipt.issues),
            "stats": {
                "disclosures": len(receipt.disclosures),
                "events": len(receipt.events),
                "duplicates": (
                    sum(item.status == "DUPLICATE" for item in receipt.disclosures)
                    + sum(item.status == "DUPLICATE" for item in receipt.events),
                ),
            },
        }
    batch = receipt.batch
    if (
        envelope.batch != batch
        or digest(envelope) != receipt.envelope_digest
        or (
            package_sha256,
            decision_set_digest,
            account_snapshot_digest,
        )
        != (batch.package_sha256, batch.decision_set_digest, batch.account_snapshot_digest)
    ):
        return {
            **base,
            "visible": True,
            "state": "PARTIAL_OR_NOT_EVALUATED",
            "label": "部分覆盖／未评估",
            "reason": "PACKAGE_VERSION_MISMATCH",
            "event_cards": [],
            "market": None,
        }

    def admitted(source: str) -> bool:
        return allow_trial_preview or source in qualified_source_ids

    related = {row.cluster.cluster_id for row in envelope.rows if row.cluster is not None}
    sectors: list[dict[str, Any]] = []
    seen = set()
    withheld = False
    items = sorted(
        receipt.sectors,
        key=lambda item: (
            item.entry_risk is None,
            -item.event.clock.published_at.timestamp(),
            item.cluster_id,
            item.event.item_id,
        ),
    )
    for item in items:
        if item.cluster_id not in related:
            continue
        if item.entry_risk is None and item.status not in {
            "GENUINE_OVERNIGHT_BID",
            "ANCHOR_UNAVAILABLE",
        }:
            continue
        if not admitted(item.event.clock.source_id) or (
            item.anchor and not admitted(item.anchor.source_id)
        ):
            withheld = True
            continue
        key = (item.event.clock.source_id, item.event.item_id)
        if key not in seen and len(sectors) < 3:
            seen.add(key)
            sectors.append(_sector(item))

    cards = []
    for disclosure in sorted(
        receipt.disclosures,
        key=lambda item: (
            not item.proposed_entry_veto and item.status != "STATUTORY_HARD_HAZARD",
            -item.clock.published_at.timestamp(),
            item.security,
            item.item_id,
        ),
    ):
        if disclosure.alert:
            if admitted(disclosure.clock.source_id) and (
                disclosure.amount_denominator is None
                or admitted(disclosure.amount_denominator.source_id)
            ):
                cards.append(_card(disclosure))
            else:
                withheld = True

    gauges = {}
    for name, gauge in (
        ("external", receipt.external),
        ("internal", receipt.internal),
        ("preopen", receipt.preopen),
    ):
        if gauge is None:
            continue
        if all(admitted(row.source_id) for row in gauge.metrics):
            gauges[name] = _gauge(gauge)
        else:
            withheld = True
            gauges[name] = {"state": "UNVERIFIED", "coverage": "NOT_EVALUATED"}

    gauge_states = {gauge["state"] for gauge in gauges.values()}
    risk = any(item["regime"] in {"HEADWIND", "TAILWIND", "CONTESTED"} for item in sectors) or bool(
        gauge_states
        & {
            "EXT_RISK_OFF",
            "EXT_RISK_ON",
            "EXT_RISK_OFF_PREOPEN",
            "EXT_MIXED_WATCH",
            "INT_OVERHEATED_DAMPING",
            "INT_ICE_OR_PANIC",
            "INT_LIQUIDITY_WATCH",
        }
    )
    partial = (
        withheld
        or receipt.coverage != "COMPLETE"
        or any(item["coverage"] != "COMPLETE" for item in gauges.values())
        or any(item["reason"] == "ANCHOR_UNAVAILABLE" for item in sectors)
    )
    state, label = (
        ("ANOMALY", "有异常")
        if cards or risk
        else ("PARTIAL_OR_NOT_EVALUATED", "部分覆盖／未评估")
        if partial
        else ("NO_MAJOR_ANOMALY", "未见重大异常")
    )
    return {
        **base,
        "visible": True,
        "state": state,
        "label": label,
        "coverage": "PARTIAL_COVERAGE" if partial else "COMPLETE",
        "issues": list(receipt.issues),
        "market": {**gauges, "sectors": sectors},
        "event_cards": cards,
    }

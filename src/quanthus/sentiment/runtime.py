"""Local Stage 1 reader. Public reconstruction never supplies account inputs."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from quanthus.decision_api import DecisionError, ReplayBackend, dialect_parser, request_digest

from .contracts import AnchorBar, AnchorSession, SourceClock, TimedMetric, canonical, digest
from .dag import _cluster_ids
from .decisions import PublicCase, _opinion, batch_request
from .trees import (
    EventFinding,
    Policy,
    clean_public_text,
    external_gauge,
    fingerprint,
    internal_gauge,
    is_duplicate,
    price_tree,
    statutory_hazard,
)

BJT = ZoneInfo("Asia/Shanghai")
SCHEMA = "quanthus.sentiment.local-input.v2.6"
PUBLIC = "public_reconstruction"
ACTUAL = "actual_receipt"
GRADES = {
    "official": "HIGH",
    "independently_correlated": "HIGH",
    "attributed": "MEDIUM",
    "single_market_source": "MEDIUM",
    "unconfirmed": "LOW",
}
C01_EXACT = {
    ("raw", "d01"): "e0efcedc7604e648c37c19263372b043bfe2e9975a63b86121cd2f6f216cb88c",
    ("raw", "d02"): "93785a97b9505c9b1f6c961a37c46635f00f9c56d0da31497429854c80fe9a0b",
    ("anonymized", "d01"): "7f3e063bf4a9a34f56cec5c48f0aaa5df26558e8a104e6dc03021241ac244fd4",
    ("anonymized", "d02"): "abebad49dd47e26e3bd787bfa21b6bec60bfc2ab77239b2d2053736490b284dd",
}
BASE_FIELDS = ("id", "revision", "source_id", "url", "precision", "published_at", "received_at")


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clock(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("CLOCK_WITHOUT_ZONE")
    return parsed


def _public_time(row):
    if row["precision"] == "DATE":
        return datetime.combine(
            date.fromisoformat(row["published_at"]) + timedelta(days=1), time(), BJT
        )
    if row["precision"] not in {"EXACT", "MINUTE", "HOUR", "SESSION_SCHEDULE"}:
        raise ValueError("CLOCK_PRECISION_UNSUPPORTED")
    return _clock(row["published_at"])


def _visible(row, mode):
    public = _public_time(row)
    if mode == PUBLIC:
        return public
    if not row["received_at"]:
        raise ValueError("ACTUAL_RECEIPT_UNAVAILABLE")
    received = _clock(row["received_at"])
    if received < public:
        raise ValueError("RECEIPT_BEFORE_PUBLIC_BOUND")
    return received


def _load_sources(package, mode):
    accepted, rejected = [], []
    seen = set()
    purpose = "stage1_public_text_or_market" if mode == PUBLIC else "stage1_actual_shadow"
    for row in package["records"]:
        try:
            for key in BASE_FIELDS:
                row[key]
            if row["kind"] not in {"news", "disclosure", "suspension", "market", "schedule"}:
                raise ValueError("UNSUPPORTED_INPUT_KIND")
            if purpose not in row["uses"]:
                raise ValueError("USE_NOT_ADMITTED")
            if urlsplit(row["url"]).scheme != "https" or not urlsplit(row["url"]).netloc:
                raise ValueError("PUBLIC_SOURCE_UNBOUND")
            if not all(row[k] for k in ("id", "source_id", "revision")):
                raise ValueError("SOURCE_IDENTITY_UNBOUND")
            if any(
                not isinstance(row[field], str) or not row[field].strip()
                for field in ("title", "content", "basis")
            ):
                raise ValueError("PUBLIC_CONTENT_INCOMPLETE")
            if row.get("track") is not None and (
                package["case"] != "C01"
                or row["id"] not in {"d01", "d02"}
                or row["track"] not in {"raw", "anonymized"}
                or row["kind"] != "news"
            ):
                raise ValueError("UNAPPROVED_EXACT_TEXT_TRACK")
            content = row["content"]
            if row.get("track") and C01_EXACT[row["track"], row["id"]] != row["content_sha256"]:
                raise ValueError("C01_APPROVED_SHA256_MISMATCH")
            if sha256_text(content) != row["content_sha256"]:
                raise ValueError("CONTENT_SHA256_MISMATCH")
            if not row["evidence"] or any(
                len(ref["sha256"]) != 64
                or not ref["ref"]
                or any(ch not in "0123456789abcdef" for ch in ref["sha256"])
                for ref in row["evidence"]
            ):
                raise ValueError("SOURCE_EVIDENCE_UNBOUND")
            visible = _visible(row, mode)
            key = (row["source_id"], row["id"], row["revision"], row.get("track"))
            if key in seen:
                raise ValueError("DUPLICATE_SOURCE_VERSION")
            seen.add(key)
            accepted.append((visible, row, GRADES[row["grade"]]))
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            rejected.append({"id": row.get("id"), "reason": str(error)})
    return sorted(
        accepted, key=lambda item: (item[0], item[1]["id"], item[1].get("track", ""))
    ), rejected


def _evidence(row, grade, mode, visible):
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title": row["title"],
        "source_id": row["source_id"],
        "revision": row["revision"],
        "url": row["url"],
        "confidence": grade,
        "precision": row["precision"],
        "published_at": row["published_at"],
        "visible_at": visible.isoformat(),
        "received_at": row["received_at"],
        "clock_basis": mode,
        "content_sha256": row["content_sha256"],
        "evidence": row["evidence"],
        "track": row.get("track"),
        "uses": row["uses"],
    }


def _news(row, known, policy, replay, model, fingerprints, visible):
    original = row.get("track") in {"raw", "anonymized"}
    text = (
        row["content"] if original else clean_public_text(row["content"])[: policy.max_text_chars]
    )
    topics = tuple(
        sorted(
            set(_cluster_ids(row["content"] + " " + row["title"], policy))
            | set(row.get("topics", ()))
        )
    )
    if original:
        topics = ("macro",)
    clock = SourceClock(row["source_id"], row["revision"], visible, visible)
    fp = fingerprint(row.get("track") or "news", row["id"], "", text, clock)
    if not original and is_duplicate(fp, fingerprints, policy):
        return {"status": "DUPLICATE", "topics": topics}
    fingerprints.append(fp)
    topics = tuple(topic for topic in topics if topic in policy.clusters)
    if not topics:
        return {"status": "NO_EVENT_SHORT_CIRCUIT", "topics": topics}
    request = batch_request(
        model,
        (
            PublicCase(
                "news",
                text,
                topics,
                known_material=None if original else known,
            ),
        ),
    )
    out = {
        "topics": topics,
        "request_sha256": request_digest(request),
        "status": "MODEL_PENDING_756" if replay is None else "MODEL_REPLAY_UNAVAILABLE",
    }
    if replay is not None:
        try:
            opinion = _opinion(replay.decide(request), request, 0, "news")
        except (DecisionError, ValueError, TypeError, ArithmeticError) as error:
            out["reason"] = type(error).__name__
            return out
        out.update(status="REPLAYED_EXACT_REQUEST", opinion=json.loads(canonical(opinion)))
    return out


def _market(visible_rows, cutoff, policy):
    metrics, observations, bars, sessions = [], [], [], []
    for visible, row, grade, evidence in visible_rows:
        if row["kind"] not in {"market", "schedule"}:
            continue
        market = row.get("market", {})
        if row["kind"] == "schedule":
            observations.append(
                {
                    **evidence,
                    "status": "SCHEDULE_REFERENCE_ONLY",
                    "reason": "发布日程已到窗，数值及实际到件另验",
                }
            )
            if grade != "LOW" and market.get("session_proof") is True:
                try:
                    session = AnchorSession(
                        market["instrument"],
                        _clock(market["session_open"]),
                        _clock(market["session_close"]),
                        visible,
                    )
                except (KeyError, ValueError, TypeError):
                    observations[-1]["status"] = "MARKET_FIELD_UNAVAILABLE"
                else:
                    sessions.append(session)
            continue
        try:
            session_open = _clock(market["session_open"])
            session_close = _clock(market["session_close"])
            if not session_open < session_close <= visible or not market["complete"]:
                raise ValueError("SESSION_INCOMPLETE")
            close = Decimal(market["close"])
            movement = Decimal(market["return"]) if "return" in market else None
            if not close.is_finite() or (movement is not None and not movement.is_finite()):
                raise ValueError("MARKET_VALUE_INVALID")
            observations.append(
                {
                    **evidence,
                    "status": "DIRECTION_OBSERVATION",
                    "instrument": market["instrument"],
                    "session_close": market["session_close"],
                    "value": str(close),
                    "return": None if movement is None else str(movement),
                    "direction": None
                    if movement is None
                    else ("UP" if movement > 0 else "DOWN" if movement < 0 else "FLAT"),
                }
            )
            if grade == "LOW":
                observations[-1].update(status="BACKGROUND_ONLY", direction=None)
                continue
            if market.get("metric"):
                metrics.append(
                    TimedMetric(market["metric"], close, session_close, visible, row["source_id"])
                )
            if market.get("previous_close_same_series") is True:
                fields = [
                    Decimal(market[k]) for k in ("open", "high", "low", "close", "previous_close")
                ]
                anchor = market["instrument"]
                ratio = Decimal(market["volume_ratio"]) if "volume_ratio" in market else None
                bars.append(
                    AnchorBar(
                        anchor,
                        session_open,
                        session_close,
                        visible,
                        *fields,
                        row["source_id"],
                        ratio,
                    )
                )
        except (KeyError, TypeError, ArithmeticError, ValueError) as error:
            observations.append(
                {**evidence, "status": "MARKET_FIELD_UNAVAILABLE", "reason": str(error)}
            )
    return (
        external_gauge(tuple(metrics), cutoff, policy),
        internal_gauge(tuple(metrics), cutoff, policy),
        observations,
        bars,
        sessions,
    )


def run(package, policy, mode, *, model="pending-756", replay=None):
    if (
        package["schema"] != SCHEMA
        or not package.get("input_version")
        or policy.overnight_clock != "08:00"
    ):
        raise ValueError("INPUT_OR_POLICY_VERSION_MISMATCH")
    if mode not in {PUBLIC, ACTUAL}:
        raise ValueError("CLOCK_BASIS_UNSUPPORTED")
    signal = date.fromisoformat(package["signal_date"])
    target = date.fromisoformat(package["target_date"])
    if signal >= target:
        raise ValueError("SESSION_ORDER_INVALID")
    windows = [
        ("TRG-1", datetime.combine(signal, time(22, 30), BJT)),
        ("TRG-2", datetime.combine(target, time(8), BJT)),
        ("TRG-3", datetime.combine(target, time(9, 5), BJT)),
    ]
    if package.get("target_session_close") is True:
        windows.append(("TRG-1", datetime.combine(target, time(22, 30), BJT)))
    rows, rejected = _load_sources(package, mode)
    stages, processed, fingerprints, news = [], set(), [], []
    for trigger, cutoff in windows:
        preopen = trigger == "TRG-3"
        visible_rows = [
            (time_seen, row, grade, _evidence(row, grade, mode, time_seen))
            for time_seen, row, grade in rows
            if time_seen <= cutoff
        ]
        cards = []
        for visible, row, grade, evidence in visible_rows:
            identity = (row["source_id"], row["id"], row["revision"], row.get("track"))
            kind = row["kind"]
            if identity in processed or kind in {"market", "schedule"}:
                continue
            if preopen and kind not in {"disclosure", "suspension"}:
                continue
            hard = kind == "disclosure" and statutory_hazard(row["title"], row["content"])
            if preopen and (grade == "LOW" or not (hard or kind == "suspension")):
                continue
            processed.add(identity)
            card = {**evidence, "reason": row["basis"], "action": "READ_ONLY"}
            if grade == "LOW":
                card["status"] = "UNCONFIRMED_LEAD"
            elif kind == "news":
                known = tuple(
                    clean_public_text(old["content"])[: policy.max_text_chars]
                    for old_visible, old, _, _ in news
                    if old.get("event")
                    and old.get("event") == row.get("event")
                    and not old.get("track")
                    and (old["id"], old["revision"]) != (row["id"], row["revision"])
                    and old_visible < visible
                )
                result = _news(row, known, policy, replay, model, fingerprints, visible)
                card.update(result, branch="Tree-2")
                news.append((visible, row, grade, result))
            else:
                card.update(
                    branch="Tree-4",
                    status="DISCLOSURE_FACT_ALERT"
                    if hard
                    else "SUSPENSION_FACT_ALERT"
                    if kind == "suspension"
                    else "DISCLOSURE_FACT",
                    matched_rule="R5_STATUTORY_PATTERN" if hard else None,
                    account_state="NOT_EVALUATED",
                    sizing="AMOUNT_SCALE_UNAVAILABLE",
                    runup="RUNUP_UNAVAILABLE",
                    gray_zone="LOCAL_ONLY" if preopen or hard else "MODEL_PENDING_756",
                )
            card["public_excerpt"] = row["content"]
            cards.append(card)
        parent = stages[-1] if stages and trigger != "TRG-1" else None
        stage = {
            "trigger": trigger,
            "cutoff": cutoff.isoformat(),
            "parent_sha256": parent["sha256"] if parent else None,
            "cards": cards,
            "account_path": "NOT_EVALUATED_REQUIRES_FORMAL_BATCH",
            "network_calls": 0,
            "coverage": "PARTIAL_COVERAGE" if visible_rows else "NOT_EVALUATED",
        }
        if preopen:
            stage["market"] = {"carried_from": parent["sha256"], "status": "INHERITED_NO_RECHECK"}
        else:
            ext, internal, obs, bars, sessions = _market(visible_rows, cutoff, policy)
            stage["market"] = {
                "external": ext.state,
                "internal": internal.state,
                "external_missing": ext.missing,
                "internal_missing": internal.missing,
                "observations": obs,
            }
            stage["price"] = []
            for visible, row, grade, result in news:
                for cluster in result["topics"]:
                    anchor = policy.clusters[cluster][0]
                    if not anchor:
                        continue
                    opinion = result.get("opinion")
                    status = "ANCHOR_UNAVAILABLE"
                    if opinion and opinion["direction"] and bars:
                        clock = SourceClock(
                            row["source_id"], row["revision"], _public_time(row), visible
                        )
                        status = price_tree(
                            EventFinding(
                                row["id"],
                                row["title"],
                                clock,
                                row["url"],
                                (cluster,),
                                "ACCEPTED"
                                if Decimal(opinion["probability"]) >= policy.t("shock_min")
                                and Decimal(opinion["confidence"]) >= policy.t("model_confidence")
                                else "NOT_EVALUATED",
                                opinion["direction"],
                            ),
                            cluster,
                            tuple(bars),
                            cutoff,
                            internal,
                            policy,
                            sessions=tuple(sessions),
                        ).status
                    stage["price"].append(
                        {
                            **_evidence(row, grade, mode, visible),
                            "anchor": anchor,
                            "status": status,
                            "reason": "完整会话、同码前收或合格事件方向须齐备",
                        }
                    )
        stage["sha256"] = digest((policy.policy_digest, mode, package["case"], stage))
        stages.append(stage)
    return {
        "schema": SCHEMA,
        "case": package["case"],
        "policy": policy.policy_digest,
        "clock_basis": mode,
        "material_ceiling": datetime.combine(target, time(9, 15), BJT).isoformat(),
        "input_version": package["input_version"],
        "input_sha256": digest(package),
        "stages": stages,
        "rejected": rejected,
        "input_gaps": package.get("input_gaps", []),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--policy", type=Path, default=Path("config/sentiment/dag.v2.6.json"))
    parser.add_argument("--mode", choices=(PUBLIC, ACTUAL), default=ACTUAL)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--dialect", default="openai-ga")
    parser.add_argument("--model", default="pending-756")
    args = parser.parse_args()
    package = json.loads(args.input.read_bytes())
    replay = ReplayBackend(args.replay, dialect_parser(args.dialect)) if args.replay else None
    result = run(package, Policy.load(args.policy), args.mode, model=args.model, replay=replay)
    print(json.dumps(json.loads(canonical(result)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

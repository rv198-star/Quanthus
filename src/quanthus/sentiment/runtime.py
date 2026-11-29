"""Local Stage 1 reader. Public reconstruction never supplies account inputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from quanthus.decision_api import DecisionError, ReplayBackend, request_digest
from quanthus.decision_api import replay as replay_api

from .contracts import (
    AnchorBar,
    AnchorSession,
    NewsItem,
    SourceClock,
    TimedMetric,
    canonical,
    digest,
    latest_published_revision,
)
from .dag import _cluster_ids, _event, _NewsCase, _wants_review
from .decisions import DecisionLane, DecisionResult, PublicCase, _opinion, batch_request
from .trees import (
    EventFinding,
    Fingerprint,
    Gauge,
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
JsonRow = dict[str, Any]
SourceKey = tuple[str, str, str | None]
VisibleRow = tuple[datetime, JsonRow, str]
EvidenceRow = tuple[datetime, JsonRow, str, JsonRow]
PendingNews = tuple[_NewsCase, JsonRow]
EventKey = tuple[str, str, str]

BASE_FIELDS = ("id", "revision", "source_id", "url", "precision", "published_at", "received_at")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clock(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("CLOCK_WITHOUT_ZONE")
    return parsed


def _public_time(row: JsonRow) -> datetime:
    if row["precision"] == "DATE":
        return datetime.combine(
            date.fromisoformat(row["published_at"]) + timedelta(days=1), time(), BJT
        )
    if row["precision"] not in {"EXACT", "MINUTE", "HOUR", "SESSION_SCHEDULE"}:
        raise ValueError("CLOCK_PRECISION_UNSUPPORTED")
    return _clock(row["published_at"])


def _visible(row: JsonRow, mode: str) -> datetime:
    public = _public_time(row)
    if mode == PUBLIC:
        return public
    if not row["received_at"]:
        raise ValueError("ACTUAL_RECEIPT_UNAVAILABLE")
    received = _clock(row["received_at"])
    if row["precision"] == "EXACT" and received < public:
        raise ValueError("RECEIPT_BEFORE_PUBLIC_BOUND")
    return received


def _load_sources(package: JsonRow, mode: str) -> tuple[list[VisibleRow], list[JsonRow]]:
    accepted: list[VisibleRow] = []
    rejected: list[JsonRow] = []
    purpose = "stage1_public_text_or_market" if mode == PUBLIC else "stage1_actual_shadow"
    for row in package["records"]:
        if not isinstance(row, dict):
            rejected.append({"id": None, "reason": "SOURCE_ROW_MALFORMED"})
            continue
        try:
            for key in BASE_FIELDS:
                row[key]
            if row["kind"] not in {"news", "disclosure", "suspension", "market", "schedule"}:
                raise ValueError("UNSUPPORTED_INPUT_KIND")
            if not isinstance(row["uses"], (list, tuple)) or purpose not in row["uses"]:
                raise ValueError("USE_NOT_ADMITTED")
            if urlsplit(row["url"]).scheme != "https" or not urlsplit(row["url"]).netloc:
                raise ValueError("PUBLIC_SOURCE_UNBOUND")
            if not all(
                isinstance(row[k], str) and row[k].strip() for k in ("id", "source_id", "revision")
            ):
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
            if "topics" in row and (
                not isinstance(row["topics"], (list, tuple))
                or not all(isinstance(topic, str) for topic in row["topics"])
            ):
                raise ValueError("TOPIC_METADATA_MALFORMED")
            if "market" in row and not isinstance(row["market"], dict):
                raise ValueError("MARKET_METADATA_MALFORMED")
            order = row.get("revision_order")
            if order is not None and (type(order) is not int or order < 0):
                raise ValueError("INVALID_REVISION_ORDER")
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
            accepted.append((visible, row, GRADES[row["grade"]]))
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            rejected.append({"id": row.get("id"), "reason": str(error)})
    return sorted(accepted, key=lambda item: (item[0], digest(item[1]))), rejected


def _evidence(row: JsonRow, grade: str, mode: str, visible: datetime) -> JsonRow:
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


# Restrict background-only routing to articles with a market move or an outlook.
# A reported policy, regulatory or operating action in the body overrides that filter.
_OUTLOOK = re.compile(r"后市|超卖|超买|反弹幅度|买入机会|短期可关注|看涨|看跌|走势展望")
_PRICE_MOVE = re.compile(
    r"[涨跌]幅|(?:上涨|下跌|涨超|跌超|暴跌|暴涨|涨|跌).{0,4}\d+(?:\.\d+)?\s*[%％]"
)
_MARKET_REACTION = re.compile(
    r"(?:后)?(?:推动|带动|提振|导致|引发|促使|令|使得)?"
    r"(?:该公司|相关|该)?(?:股价|股票价格|股指|指数|大盘|板块|证券价格)"
    r"(?:随之|应声|一度|大幅|小幅)?"
    r"(?:上涨|下跌|走强|走弱|飙升|重挫|回落|拉升|上扬|下挫|涨超|跌超|暴涨|暴跌|涨|跌)"
    r"(?:\s*(?:约|逾|超)?\s*[+-]?\d+(?:\.\d+)?\s*(?:[%％]|点))?"
)
_ACTION = re.compile(
    r"发布.{0,4}(?:公告|通知|报告|规则)|发布《|批准|撤回|放弃.{0,30}(?:规则|方案|计划)|"
    r"(?:集中|集体|联合)约谈|实施.{0,12}(?:新规|停产|禁令)|"
    r"(?:宣布|公布).{0,18}(?:收购|减产|停产|指引|新规|制裁|限制|召回|税率)|"
    r"申请.{0,16}(?:许可|破产)|正式签署|提起诉讼|启动.{0,10}(?:调查|召回)"
)
_CLAUSES = re.compile(r"[，,。！？；;\n]+")
_CAPITAL_MARKET_BRIEFING = re.compile(
    r"\A\s*(?:(?:\d{4}年)?\d{1,2}月\d{1,2}日[，,]\s*)?"
    r"国务院常务会议(?:专题)?(?:研究|审议|部署)"
    r"[^，,。！？；;\n]*资本市场投融资[^，,。！？；;\n]*"
)


def _news_text(row: JsonRow) -> tuple[str, str]:
    """Return the model text and the title eligible for topic matching."""
    text = re.sub(r"^【[^】]+】", "", row["content"])
    title = row["title"]
    clauses = tuple(part.strip() for part in _CLAUSES.split(text) if part.strip())
    factual = any(_ACTION.search(part) and not _OUTLOOK.search(part) for part in clauses)
    has_price = _PRICE_MOVE.search(text) or _MARKET_REACTION.search(text)
    clean = clean_public_text(text)
    background = not factual and (
        _OUTLOOK.search(title)
        or _PRICE_MOVE.search(title)
        or _MARKET_REACTION.search(title)
        or (has_price and not clean)
        or (
            bool(clauses)
            and all(
                _OUTLOOK.search(part) or _PRICE_MOVE.search(part) or _MARKET_REACTION.search(part)
                for part in clauses
            )
        )
    )
    if background:
        # A commentary headline can conceal a reported policy fact in the lead.
        briefing = _CAPITAL_MARKET_BRIEFING.match(text)
        return (clean_public_text(briefing[0]) if briefing else ""), ""
    if factual and has_price:
        # Remove the reaction inside a mixed clause before the general sentence filter.
        # Price clauses that remain unparsed still go through the conservative filter.
        retained = (_MARKET_REACTION.sub("", part).strip() for part in clauses)
        clean = clean_public_text(
            " ".join(part for part in retained if not _PRICE_MOVE.search(part))
        )
    return clean, title


def _observation_target(row: JsonRow) -> dict[str, str] | None:
    target = row.get("observation_target")
    if not isinstance(target, dict):
        return None
    code, venue = target.get("security_code"), target.get("venue")
    if not isinstance(code, str) or re.fullmatch(r"[0-9]{6}", code) is None:
        return None
    if not isinstance(venue, str) or venue not in ("XSHG", "XSHE", "BJSE"):
        return None
    return {"security_code": code, "venue": venue}


def _news_card(
    card: JsonRow,
    main: DecisionResult,
    review: DecisionResult | None,
    event: EventFinding,
    policy: Policy,
    *,
    replayed: bool,
) -> None:
    opinion = main.opinion
    if opinion is None:
        card["status"] = main.reason
        return
    card.update(
        status="REPLAYED_EXACT_REQUEST" if replayed else event.status,
        opinion=json.loads(canonical(opinion)),
        event_status=event.status,
        event_direction=opinion.direction,
        decision_digests=event.decision_digests,
    )
    if opinion.direction is not None and any(
        result is not None
        and result.opinion is not None
        and result.opinion.confidence < policy.t("model_confidence")
        for result in (main, review)
    ):
        card["direction_label"] = "低置信倾向"


def _news(
    row: JsonRow,
    known: tuple[str, ...],
    policy: Policy,
    replay: ReplayBackend | None,
    model: str,
    exterior: Gauge,
    fingerprints: list[Fingerprint],
    visible: datetime,
) -> tuple[JsonRow, _NewsCase | None]:
    original = row.get("track") in {"raw", "anonymized"}
    topics: tuple[str, ...]
    if original:
        text, topics = row["content"], ("macro",)
    else:
        text, topic_title = _news_text(row)
        if not text:
            return {"status": "MARKET_BACKGROUND", "topics": ()}, None
        topics = tuple(
            sorted(
                set(_cluster_ids(text + " " + topic_title, policy))
                | {topic for topic in row.get("topics", ()) if topic in policy.clusters}
            )
        )
    text = text if original else text[: policy.max_text_chars]
    visibility_clock = SourceClock(row["source_id"], row["revision"], visible, visible)
    identity = row["source_id"] + ":" + row["id"] + ":" + row["revision"]
    fp = fingerprint(row.get("track") or "news", identity, "", text, visibility_clock)
    if not original and is_duplicate(fp, fingerprints, policy):
        return {"status": "DUPLICATE", "topics": topics}, None
    fingerprints.append(fp)
    if not topics:
        return {"status": "NO_EVENT_SHORT_CIRCUIT", "topics": topics}, None
    payload = PublicCase("news", text, topics, known_material=None if original else known)
    request = batch_request(model, (payload,))
    out: JsonRow = {
        "topics": topics,
        "request_sha256": request_digest(request),
        "status": "MODEL_PENDING_756",
    }
    if not original:
        # Visibility admits a row to the window; publication anchors the market reaction.
        clock = SourceClock(
            row["source_id"], row["revision"], _public_time(row), visible, row["precision"]
        )
        return out, _NewsCase(NewsItem(row["id"], row["title"], text, clock, row["url"]), payload)
    if replay is not None:
        out["status"] = "MODEL_REPLAY_UNAVAILABLE"
        try:
            opinion = _opinion(replay.decide(request), request, 0, "news")
        except (DecisionError, ValueError, TypeError, ArithmeticError) as error:
            out["reason"] = type(error).__name__
        else:
            decision = DecisionResult(opinion, "MODEL_OK")
            case = _NewsCase(
                NewsItem(row["id"], row["title"], text, visibility_clock, row["url"]), payload
            )
            event = _event(case, decision, None, policy, exterior)
            _news_card(out, decision, None, event, policy, replayed=True)
    return out, None


def _run_news_batch(
    pending: list[PendingNews],
    lane: DecisionLane,
    policy: Policy,
    day: date,
    night: bool,
    deadline: float | None,
    exterior: Gauge,
) -> dict[EventKey, EventFinding]:
    primary = lane.classify(
        tuple(case.payload for case, _ in pending),
        policy,
        day,
        night=night,
        window_deadline=deadline,
    )
    review_slots = [
        index
        for index, ((case, _), hit) in enumerate(zip(pending, primary, strict=True))
        if hit.opinion is not None and _wants_review(case, hit.opinion, policy, exterior)
    ]
    review = (
        lane.classify(
            tuple(pending[i][0].payload for i in review_slots),
            policy,
            day,
            review=True,
            night=night,
            window_deadline=deadline,
        )
        if review_slots
        else ()
    )
    reviews = dict(zip(review_slots, review, strict=True))
    events: dict[EventKey, EventFinding] = {}
    for index, ((case, card), result) in enumerate(zip(pending, primary, strict=True)):
        card.pop("request_sha256", None)
        checked = reviews.get(index)
        receipts = [
            hit.batch_receipt_id
            for hit in (result, checked)
            if hit is not None and hit.batch_receipt_id is not None
        ]
        if receipts:
            card["batch_receipt_ids"] = receipts
        event = _event(case, result, checked, policy, exterior)
        events[(event.clock.source_id, event.item_id, event.clock.revision)] = event
        _news_card(card, result, checked, event, policy, replayed=lane.replay is not None)
    return events


def _window_sources(
    rows: list[VisibleRow],
    cutoff: datetime,
) -> tuple[list[VisibleRow], set[SourceKey]]:
    """Choose the newest provable visible revision, with its first qualified receipt."""
    groups: dict[SourceKey, list[VisibleRow]] = {}
    for visible, row, grade in rows:
        if visible > cutoff:
            break
        key = (row["source_id"], row["id"], row.get("track"))
        groups.setdefault(key, []).append((visible, row, grade))
    qualified: list[VisibleRow] = []
    conflicts: set[SourceKey] = set()
    for key, versions in groups.items():
        seen: dict[str, VisibleRow] = {}
        orders: dict[str, int] = {}
        for visible, row, grade in versions:
            revision = row["revision"]
            order = row.get("revision_order")
            if type(order) is int and orders.setdefault(revision, order) != order:
                conflicts.add(key)
            previous = seen.get(revision)
            if previous is None:
                seen[revision] = (visible, row, grade)
            elif any(
                previous[1].get(k) != row.get(k)
                for k in ("content_sha256", "published_at", "precision", "kind", "title", "grade")
            ):
                conflicts.add(key)
        if key in conflicts:
            continue
        selected = latest_published_revision(
            {
                revision: (_public_time(row), orders.get(revision))
                for revision, (_, row, _) in seen.items()
            }
        )
        if selected is None:
            conflicts.add(key)
        else:
            qualified.append(seen[selected])
    return sorted(
        qualified, key=lambda item: (item[0], item[1]["id"], item[1].get("track") or "")
    ), conflicts


def _market(
    visible_rows: list[EvidenceRow],
    cutoff: datetime,
    policy: Policy,
    *,
    warmup_internal: Gauge | None = None,
) -> tuple[Gauge, Gauge, list[JsonRow], list[AnchorBar], list[AnchorSession]]:
    metrics: list[TimedMetric] = []
    observations: list[JsonRow] = []
    bars: list[AnchorBar] = []
    sessions: list[AnchorSession] = []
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
                anchor = market["instrument"]
                ratio = Decimal(market["volume_ratio"]) if "volume_ratio" in market else None
                bars.append(
                    AnchorBar(
                        anchor,
                        session_open,
                        session_close,
                        visible,
                        open=Decimal(market["open"]),
                        high=Decimal(market["high"]),
                        low=Decimal(market["low"]),
                        close=close,
                        previous_close=Decimal(market["previous_close"]),
                        source_id=row["source_id"],
                        volume_ratio=ratio,
                    )
                )
        except (KeyError, TypeError, ArithmeticError, ValueError) as error:
            observations.append(
                {**evidence, "status": "MARKET_FIELD_UNAVAILABLE", "reason": str(error)}
            )
    return (
        external_gauge(tuple(metrics), cutoff, policy),
        warmup_internal
        if warmup_internal is not None
        else internal_gauge(tuple(metrics), cutoff, policy),
        observations,
        bars,
        sessions,
    )


def run(
    package: JsonRow,
    policy: Policy,
    mode: str,
    *,
    model: str = "pending-756",
    replay: ReplayBackend | None = None,
    lane: DecisionLane | None = None,
    window_deadline: float | None = None,
) -> JsonRow:
    if lane is not None and lane.online is not None and window_deadline is not None:
        window_deadline = lane.online.deadline(window_deadline)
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
    if replay is not None and lane is not None:
        raise ValueError("DECISION_MODE_AMBIGUOUS")
    if replay is not None:
        lane = DecisionLane(model, model + "-review", replay=replay)
    if lane is not None:
        model = lane.primary
    rows, rejected = _load_sources(package, mode)
    observe_security_news = mode == ACTUAL and package.get("use") == "RAW_TRIAL_ONLY"
    stages: list[JsonRow] = []
    processed: set[tuple[str, str, str, str | None]] = set()
    fingerprints: list[Fingerprint] = []
    news: list[tuple[datetime, JsonRow, str, JsonRow]] = []
    events: dict[EventKey, EventFinding] = {}
    warmup_internal: Gauge | None = None
    disclosure_rows = [entry for entry in rows if entry[1]["kind"] in {"disclosure", "suspension"}]
    for trigger, cutoff in windows:
        preopen = trigger == "TRG-3"
        window_rows, conflicts = _window_sources(disclosure_rows if preopen else rows, cutoff)
        active_versions = {
            (row["source_id"], row["id"], row.get("track")): row["revision"]
            for _, row, _ in window_rows
        }
        visible_rows = [
            (time_seen, row, grade, _evidence(row, grade, mode, time_seen))
            for time_seen, row, grade in window_rows
        ]
        if not preopen:
            ext, internal, obs, bars, sessions = _market(
                visible_rows,
                cutoff,
                policy,
                warmup_internal=warmup_internal if trigger == "TRG-2" else None,
            )
        cards: list[JsonRow] = []
        pending: list[PendingNews] = []
        for visible, row, grade, evidence in visible_rows:
            identity = (row["source_id"], row["id"], row["revision"], row.get("track"))
            kind = row["kind"]
            if identity in processed or kind in {"market", "schedule"}:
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
                    _news_text(old)[0][: policy.max_text_chars]
                    for old_visible, old, _, old_card in news
                    if old.get("event")
                    and old.get("event") == row.get("event")
                    and not old.get("track")
                    and old_card["status"] not in {"DUPLICATE", "MARKET_BACKGROUND"}
                    and (old["id"], old["revision"]) != (row["id"], row["revision"])
                    and old_visible < visible
                )
                result, candidate = _news(
                    row, known, policy, replay, model, ext, fingerprints, visible
                )
                card.update(result, branch="Tree-2")
                if observe_security_news and result["status"] == "NO_EVENT_SHORT_CIRCUIT":
                    observed = _observation_target(row)
                    if observed is not None:
                        card.update(status="OBSERVATION_NEWS", observation_target=observed)
                news.append((visible, row, grade, card))
                if candidate is not None and lane is not None:
                    if lane.online is not None and (
                        mode != ACTUAL
                        or package.get("use") == "RAW_TRIAL_ONLY"
                        or "stage1_model_transport" not in row["uses"]
                    ):
                        card["status"] = "MODEL_TRANSPORT_NOT_ADMITTED"
                    elif lane.online is not None and window_deadline is None:
                        card["status"] = "MODEL_WINDOW_DEADLINE_MISSING"
                    else:
                        pending.append((candidate, card))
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
            if package.get("use") != "RAW_TRIAL_ONLY":
                card["public_excerpt"] = row["content"]
            cards.append(card)
        parent = stages[-1] if stages and trigger != "TRG-1" else None
        stage: JsonRow = {
            "trigger": trigger,
            "cutoff": cutoff.isoformat(),
            "parent_sha256": parent["sha256"] if parent else None,
            "cards": cards,
            "account_path": "NOT_EVALUATED_REQUIRES_FORMAL_BATCH",
            "network_calls": 0 if preopen or lane is None or lane.online is None else None,
            "version_conflicts": [
                {"source_id": src, "id": item, "track": track}
                for src, item, track in sorted(conflicts, key=str)
            ],
            "coverage": (
                "PARTIAL_COVERAGE"
                if visible_rows
                or conflicts
                or (preopen and parent and parent["coverage"] != "NOT_EVALUATED")
                else "NOT_EVALUATED"
            ),
        }
        if preopen:
            assert parent is not None
            stage["market"] = {"carried_from": parent["sha256"], "status": "INHERITED_NO_RECHECK"}
        else:
            if trigger == "TRG-1":
                warmup_internal = internal
            if pending and lane is not None:
                events.update(
                    _run_news_batch(
                        pending, lane, policy, signal, trigger == "TRG-2", window_deadline, ext
                    )
                )
            stage["market"] = {
                "external": ext.state,
                "internal": internal.state,
                "external_missing": ext.missing,
                "internal_missing": internal.missing,
                "observations": obs,
            }
            stage["price"] = []
            anchor_bars, anchor_sessions = tuple(bars), tuple(sessions)
            for visible, row, grade, result in news:
                if (
                    result["status"] in {"DUPLICATE", "MARKET_BACKGROUND"}
                    or active_versions.get((row["source_id"], row["id"], row.get("track")))
                    != row["revision"]
                ):
                    continue
                event = events.get((row["source_id"], row["id"], row["revision"]))
                if result.get("opinion", {}).get("impact_scope") == "MACRO_OR_MARKET":
                    continue
                for cluster in result["topics"]:
                    anchor = policy.clusters[cluster][0]
                    if not anchor:
                        continue
                    status = "ANCHOR_UNAVAILABLE"
                    reason: str | None = "完整会话、同码前收或合格事件方向须齐备"
                    price_details: JsonRow = {}
                    if event is not None:
                        if event.status != "ACCEPTED":
                            status, reason = "EVENT_NOT_QUALIFIED", event.status
                        elif event.clock.precision in {"EXACT", "MINUTE", "HOUR"}:
                            finding = price_tree(
                                event,
                                cluster,
                                anchor_bars,
                                cutoff,
                                internal,
                                policy,
                                sessions=anchor_sessions,
                            )
                            status = finding.status
                            close_return = finding.close_return
                            if close_return is not None:
                                reason = None
                                price_details = {
                                    "close_return": str(close_return),
                                    "risk_reason": finding.entry_risk,
                                    "regime": finding.regime,
                                }
                    stage["price"].append(
                        {
                            **_evidence(row, grade, mode, visible),
                            "anchor": anchor,
                            "status": status,
                            "reason": reason,
                            **price_details,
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
        "rejected": [*package.get("input_rejections", []), *rejected],
        "use": package.get("use"),
        "input_gaps": package.get("input_gaps", []),
    }


def _replay_backend(path: Path, dialect: str) -> ReplayBackend:
    # R2 supplied a parser callback. The fixed R6 adapter binds the dialect itself.
    legacy_parser = getattr(replay_api, "dialect_parser", None)
    return ReplayBackend(path, legacy_parser(dialect) if legacy_parser else dialect)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input", type=Path)
    source.add_argument("--p10-return", type=Path)
    parser.add_argument("--p10-return-sha256")
    parser.add_argument("--target-date")
    parser.add_argument("--policy", type=Path, default=Path("config/sentiment/dag.v2.6.json"))
    parser.add_argument("--mode", choices=(PUBLIC, ACTUAL), default=ACTUAL)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--dialect", default="openai-ga")
    parser.add_argument("--model", default="pending-756")
    args = parser.parse_args()
    if args.p10_return:
        from .shadow_input import load_shadow

        if not args.p10_return_sha256 or not args.target_date or args.mode != ACTUAL:
            parser.error(
                "P10 shadow needs an authorized return SHA256, target date and actual receipt mode"
            )
        package = load_shadow(args.p10_return, args.p10_return_sha256, args.target_date)
    else:
        package = json.loads(args.input.read_bytes())
    replay = _replay_backend(args.replay, args.dialect) if args.replay else None
    result = run(package, Policy.load(args.policy), args.mode, model=args.model, replay=replay)
    print(json.dumps(json.loads(canonical(result)), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

"""Deterministic arithmetic, text prefilters and post-model rules."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from pathlib import Path
from types import MappingProxyType

from .contracts import (
    AnchorBar,
    AnchorSession,
    Disclosure,
    SourceClock,
    TimedMetric,
    aware,
    digest,
    fixed,
    nonblank,
)


@dataclass(frozen=True)
class Policy:
    version: str
    policy_digest: str
    max_text_chars: int
    simhash_distance: int
    online_batch_limit: int
    online_seconds: int
    online_usd: Decimal
    external_max_age_seconds: int
    internal_max_age_seconds: int
    preopen_max_age_seconds: int
    thresholds: Mapping[str, Decimal]
    clusters: Mapping[str, tuple[str | None, tuple[str, ...]]]
    overnight_clock: str = "06:30"

    @classmethod
    def load(cls, path: Path) -> Policy:
        raw = json.loads(path.read_text(encoding="utf-8"))
        thresholds = {key: fixed(Decimal(value)) for key, value in raw["thresholds"].items()}
        clusters = {
            key: (value["anchor"], tuple(term.casefold() for term in value["terms"]))
            for key, value in raw["clusters"].items()
        }
        return cls(
            raw["version"],
            digest(raw),
            raw["max_text_chars"],
            raw["simhash_distance"],
            raw["online_batch_limit"],
            raw["online_seconds"],
            Decimal(raw["online_usd"]),
            raw["external_max_age_seconds"],
            raw["internal_max_age_seconds"],
            raw["preopen_max_age_seconds"],
            MappingProxyType(thresholds),
            MappingProxyType(clusters),
            raw.get("overnight_clock", "06:30"),
        )

    def t(self, name: str) -> Decimal:
        return self.thresholds[name]


@dataclass(frozen=True)
class Gauge:
    state: str
    cover: str
    metrics: tuple[TimedMetric, ...]
    missing: tuple[str, ...]


_EXTERNAL = (
    "vix",
    "vix_return",
    "cnh_z",
    "dxy_z",
    "us10y_bps",
    "sox_return",
    "ndx_return",
    "index_volume_ratio",
    "a50_return",
)
_INTERNAL = (
    "turnover_p20",
    "turnover_p60",
    "tail_down_share",
    "true_open_limit_fade",
    "daily_ohlc_proxy",
    "etf_late_volume_ratio",
    "margin_buy_percentile",
)
_PREOPEN = ("a50_preopen", "n225_preopen", "cnh_preopen_z", "margin_buy_percentile")
_UNIT_INTERVAL = frozenset(
    {
        "turnover_p20",
        "turnover_p60",
        "tail_down_share",
        "true_open_limit_fade",
        "daily_ohlc_proxy",
        "margin_buy_percentile",
    }
)


def select_metrics(
    samples: tuple[TimedMetric, ...],
    names: tuple[str, ...],
    cutoff: datetime,
    age: int,
) -> dict[str, TimedMetric]:
    eligible: dict[str, TimedMetric] = {}
    ambiguous: set[str] = set()
    for row in samples:
        if row.name not in names or not row.visible(cutoff, age):
            continue
        try:
            value = fixed(row.value)
        except ValueError:
            continue
        if row.name in _UNIT_INTERVAL and not 0 <= value <= 1:
            continue
        if row.name in {"vix", "index_volume_ratio", "etf_late_volume_ratio"} and value <= 0:
            continue
        row = TimedMetric(row.name, value, row.observed_at, row.received_at, row.source_id)
        prior = eligible.get(row.name)
        clock = (row.observed_at, row.received_at)
        if prior is None or clock > (prior.observed_at, prior.received_at):
            eligible[row.name] = row
            ambiguous.discard(row.name)
        elif clock == (prior.observed_at, prior.received_at) and row != prior:
            ambiguous.add(row.name)
    return {name: row for name, row in eligible.items() if name not in ambiguous}


def _gauge(state: str, present: dict[str, TimedMetric], needed: tuple[str, ...]) -> Gauge:
    missing = tuple(name for name in needed if name not in present)
    cover = "COMPLETE" if not missing else "PARTIAL_COVERAGE" if present else "NOT_EVALUATED"
    return Gauge(state, cover, tuple(present[key] for key in sorted(present)), missing)


def external_gauge(samples: tuple[TimedMetric, ...], cutoff: datetime, policy: Policy) -> Gauge:
    present = select_metrics(samples, _EXTERNAL, cutoff, policy.external_max_age_seconds)
    v = {key: row.value for key, row in present.items()}
    t = policy.t
    if not any(key in v for key in ("vix", "cnh_z", "sox_return", "ndx_return", "a50_return")):
        state = "EXT_UNVERIFIED"
    elif (
        v.get("vix_return", Decimal(0)) >= t("vix_rise")
        and v.get("cnh_z", Decimal(0)) >= t("z_deadband")
        and v.get("a50_return", Decimal(0)) <= t("a50_risk")
    ):
        state = "EXT_RISK_OFF"
    elif (
        min(v.get("sox_return", Decimal(0)), v.get("ndx_return", Decimal(0))) >= t("index_risk_on")
        and v.get("index_volume_ratio", Decimal(0)) >= t("index_volume_ratio")
        and "cnh_z" in v
        and abs(v["cnh_z"]) < t("z_deadband")
        and "vix" in v
        and v["vix"] < t("vix_level")
    ):
        state = "EXT_RISK_ON"
    elif (
        len(v) == len(_EXTERNAL)
        and max(abs(v["cnh_z"]), abs(v["dxy_z"])) < t("z_deadband")
        and v["vix"] < t("vix_level")
        and abs(v["vix_return"]) < t("vix_rise")
        and abs(v["us10y_bps"]) < t("us10y_bps")
        and max(abs(v[key]) for key in ("a50_return", "sox_return", "ndx_return"))
        < t("index_deadband")
    ):
        state = "EXT_QUIET"
    else:
        state = "EXT_MIXED_WATCH"
    return _gauge(state, present, _EXTERNAL)


def internal_gauge(samples: tuple[TimedMetric, ...], cutoff: datetime, policy: Policy) -> Gauge:
    present = select_metrics(samples, _INTERNAL, cutoff, policy.internal_max_age_seconds)
    v = {key: row.value for key, row in present.items()}
    t = policy.t
    turnover = tuple(v[key] for key in ("turnover_p20", "turnover_p60") if key in v)
    fade = v.get("true_open_limit_fade", v.get("daily_ohlc_proxy", Decimal(0)))
    if v.get("tail_down_share", Decimal(0)) >= t("tail_panic") or (
        len(turnover) == 2 and max(turnover) < t("turnover_ice")
    ):
        state = "INT_ICE_OR_PANIC"
    elif len(turnover) == 2 and min(turnover) > t("turnover_hot") and fade >= t("fade_hot"):
        state = MARKET_HEAT
    elif v.get("etf_late_volume_ratio", Decimal(0)) >= t("etf_volume_ratio") or v.get(
        "margin_buy_percentile", Decimal(0)
    ) >= t("margin_high"):
        state = "INT_LIQUIDITY_WATCH"
    elif len(turnover) < 2:
        state = "INT_UNVERIFIED"
    else:
        state = "INT_NEUTRAL"
    return _gauge(state, present, _INTERNAL)


def preopen_gauge(samples: tuple[TimedMetric, ...], cutoff: datetime, policy: Policy) -> Gauge:
    present = select_metrics(samples, _PREOPEN, cutoff, policy.preopen_max_age_seconds)
    v = {key: row.value for key, row in present.items()}
    t = policy.t
    if (
        v.get("a50_preopen", Decimal(0)) <= t("a50_extreme")
        or v.get("n225_preopen", Decimal(0)) <= t("n225_extreme")
        or (
            v.get("a50_preopen", Decimal(0)) <= t("a50_risk")
            and v.get("cnh_preopen_z", Decimal(0)) >= t("z_deadband")
        )
    ):
        state = "EXT_RISK_OFF_PREOPEN"
    else:
        state = "PREOPEN_NO_OVERRIDE" if present else "PREOPEN_UNVERIFIED"
    return _gauge(state, present, _PREOPEN)


@dataclass(frozen=True)
class EventFinding:
    item_id: str
    title: str
    clock: SourceClock
    source_url: str
    clusters: tuple[str, ...]
    status: str
    direction: str | None = None
    certainty: str | None = None
    probability: Decimal | None = None
    horizon: int | None = None
    decision_digests: tuple[str, ...] = ()


MARKET_HEAT = "INT_OVERHEATED_DAMPING"
_PRICE_ENTRY_RISKS = frozenset({"CONFIRMED_HEADWIND", "GAP_AND_FADE_TRAP"})
SECTOR_ENTRY_RISKS = _PRICE_ENTRY_RISKS | {MARKET_HEAT}


@dataclass(frozen=True)
class SectorFinding:
    cluster_id: str
    event: EventFinding
    status: str
    regime: str
    anchor: AnchorBar | None
    heat_damped: bool = False

    @property
    def entry_risk(self) -> str | None:
        if self.status in _PRICE_ENTRY_RISKS:
            return self.status
        return MARKET_HEAT if self.heat_damped else None

    @property
    def close_return(self) -> Decimal | None:
        if self.anchor is None:
            return None
        with localcontext() as context:
            context.prec = 40
            return (self.anchor.close - self.anchor.previous_close) / self.anchor.previous_close


def _qualified_bar(row: AnchorBar, published: datetime, cutoff: datetime) -> bool:
    prices = (row.open, row.high, row.low, row.close, row.previous_close)
    return (
        row.status == "COMPLETE"
        and bool(row.source_id.strip())
        and all(aware(clock) for clock in (row.session_open, row.session_close, row.received_at))
        and published <= row.session_open < row.session_close <= row.received_at <= cutoff
        and all(isinstance(price, Decimal) and price.is_finite() and price > 0 for price in prices)
        and row.low <= min(row.open, row.close) <= max(row.open, row.close) <= row.high
    )


def price_tree(
    event: EventFinding,
    cluster_id: str,
    bars: tuple[AnchorBar, ...],
    cutoff: datetime,
    internal: Gauge,
    policy: Policy,
    *,
    sessions: tuple[AnchorSession, ...] = (),
) -> SectorFinding:
    anchor_id = policy.clusters[cluster_id][0]
    clock = event.clock
    reported_span = {"MINUTE": timedelta(minutes=1), "HOUR": timedelta(hours=1)}.get(
        clock.precision
    )
    # Validate the reported clock's identity and visibility. Its original precision still
    # determines whether the first full post-release session can be identified below.
    checked_clock = replace(clock, precision="EXACT") if reported_span else clock
    if event.status != "ACCEPTED" or checked_clock.check(cutoff) is not None:
        return SectorFinding(cluster_id, event, "EVENT_NOT_QUALIFIED", "UNVERIFIED_WATCH", None)
    if event.direction not in {"TAILWIND", "HEADWIND"}:
        return SectorFinding(cluster_id, event, "NO_DIRECTIONAL_CONFIRMATION", "CONTESTED", None)
    if clock.precision != "EXACT" and reported_span is None:
        return SectorFinding(cluster_id, event, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None)
    # The opening gap is meaningful only if the session starts at or after publication.
    # Keep the first scheduled session even when its price observation is missing.
    proofs: dict[tuple[datetime, datetime], bool] = {}
    for session in sessions:
        if session.anchor_id != anchor_id:
            continue
        start, end = session.session_open, session.session_close
        if not aware(start):
            return SectorFinding(cluster_id, event, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None)
        if start < clock.published_at:
            continue
        if not aware(end) or start >= end:
            return SectorFinding(cluster_id, event, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None)
        key = (start, end)
        proofs[key] = proofs.get(key, False) or session.visible(cutoff)
    if not proofs:
        return SectorFinding(cluster_id, event, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None)

    # An unproved first interval remains the expected session. A later one cannot stand in for it.
    first_close = min(end for _, end in proofs)
    first_sessions = {key for key, visible in proofs.items() if key[1] == first_close and visible}
    if len(first_sessions) != 1:
        return SectorFinding(cluster_id, event, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None)
    first_session = next(iter(first_sessions))
    if reported_span is not None and first_session[0] - clock.published_at < reported_span:
        return SectorFinding(cluster_id, event, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None)
    first = {
        row
        for row in bars
        if row.anchor_id == anchor_id
        and aware(row.session_open)
        and aware(row.session_close)
        and (row.session_open, row.session_close) == first_session
        and aware(row.received_at)
        and row.received_at <= cutoff
    }
    if len(first) != 1:
        return SectorFinding(cluster_id, event, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None)
    row = next(iter(first))
    if not _qualified_bar(row, clock.published_at, cutoff):
        return SectorFinding(cluster_id, event, "ANCHOR_UNAVAILABLE", "UNVERIFIED_WATCH", None)
    t = policy.t
    with localcontext() as context:
        context.prec = 40
        gap = (row.open - row.previous_close) / row.previous_close
        close_location = (
            None if row.high == row.low else (row.close - row.low) / (row.high - row.low)
        )
    if close_location is None:
        status, regime = "NEUTRAL_DRIFT", "NEUTRAL"
    elif event.direction == "TAILWIND":
        if gap > t("anchor_gap") and (
            close_location < t("anchor_low_close") or row.close < row.open
        ):
            status, regime = "GAP_AND_FADE_TRAP", "CONTESTED"
        elif row.close > max(row.open, row.previous_close) and close_location >= t(
            "anchor_high_close"
        ):
            status, regime = "GENUINE_OVERNIGHT_BID", "TAILWIND"
        else:
            status, regime = "PRICE_IGNORES_NEWS", "NEUTRAL"
    elif (
        row.close < min(row.open, row.previous_close)
        and close_location < t("anchor_low_close")
        and isinstance(row.volume_ratio, Decimal)
        and row.volume_ratio.is_finite()
        and row.volume_ratio >= t("anchor_volume_ratio")
    ):
        status, regime = "CONFIRMED_HEADWIND", "HEADWIND"
    elif (
        gap < -t("anchor_gap")
        and row.close > row.previous_close
        and close_location >= t("anchor_high_close")
    ):
        status, regime = "SHOCK_ABSORBED", "CONTESTED"
    else:
        status, regime = "NEUTRAL_DRIFT", "NEUTRAL"
    heat_damped = (
        internal.state == MARKET_HEAT
        and event.direction == "TAILWIND"
        and close_location is not None
    )
    return SectorFinding(
        cluster_id, event, status, "CONTESTED" if heat_damped else regime, row, heat_damped
    )


_HARD = re.compile(
    r"立案(?:调查|告知书)|被立案|行政处罚事先告知书|(?:实施|被实施).*?退市风险警示|"
    r"(?:实施|变更为)\s*\*ST|无法表示意见|否定意见|保留意见的审计报告|"
    r"(?:实控人|实际控制人).{0,24}(?:刑事拘留|被留置)|重大(?:债务)?违约|"
    r"(?:未能|无法)按期兑付(?:本金|本息)",
    re.I,
)
# A denial cannot extend past the end of its statement.
_HARD_NEGATED = re.compile(
    r"(?:不存在|并未|尚未|未收到|无需|撤销|解除|未被|终止|取消|关于撤回)[^。!?;\r\n]{0,10}$"
)
_REASSURANCE = re.compile(
    r"(?:本公司|公司)?(?:目前)?(?:生产经营|日常经营|经营活动|经营)(?:一切)?(?:均)?(?:正常|有序)(?:开展|运行)?[。；;，,]?"
    r"|不会对(?:公司)?(?:正常)?(?:日常)?(?:经营|生产经营)产生重大影响",
)
_ROUTINE = re.compile(
    r"章程(?:修订|修正|修改)|修订.{0,4}章程|理财.{0,16}(?:到期|赎回)|无实质性进展|股东大会(?:通知|决议)"
)
_MATERIAL = re.compile(
    r"亏损|担保|逾期|诉讼|减持|收购|重整|破产|大幅|协议|合同|立案|冻结|违规|违约|处罚"
)
_MARKET_TEXT = re.compile(
    r"[^。！？!?；;\n]*(?:涨跌幅|涨幅|跌幅|股价|股票价格|收盘价|开盘价|高开低走|跳空|"
    r"K\s*线|超额收益|外盘走势|指数(?:涨|跌)|(?:暴涨|暴跌|上涨|下跌)\s*[+-]?\d|"
    r"(?:涨|跌|涨约|跌约)\s*[+-]?\d+(?:\.\d+)?\s*[%％]|(?:rallied|rose|fell|gained|dropped|"
    r"plunged|surged|up|down)\s+(?:by\s+)?[\d.]+%|after.hours trading|stock price|closed at)"
    r"[^。！？!?；;\n]*[。！？!?；;]?",
    re.I,
)


def clean_public_text(text: str) -> str:
    """Strip market performance passages from public text before model use."""
    text = unicodedata.normalize("NFKC", text)
    return " ".join(_MARKET_TEXT.sub(" ", text).split())


def strip_reassurance(text: str) -> str:
    return _REASSURANCE.sub("", text).strip()


def statutory_hazard(title: str, public_text: str) -> bool:
    for text in (title, public_text):
        text = unicodedata.normalize("NFKC", text)
        if any(
            not _HARD_NEGATED.search(text[max(0, m.start() - 18) : m.start()])
            for m in _HARD.finditer(text)
        ):
            return True
    return False


def disclosure_valid(row: Disclosure) -> bool:
    if (
        not isinstance(row.title, str)
        or not isinstance(row.public_text, str)
        or not nonblank(row.item_id)
        or not row.title.strip()
        or row.truncated
    ):
        return False
    if row.extraction_status == "NATIVE":
        return row.parent_pdf_sha256 is None and row.extraction_version is None
    return bool(
        row.extraction_status == "DERIVED_OK"
        and row.extraction_version
        and isinstance(row.parent_pdf_sha256, str)
        and re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", row.parent_pdf_sha256)
        and 0 < len(row.public_text.encode("utf-8")) < 32 * 1024
    )


def routine_disclosure(title: str, text: str) -> bool:
    return _ROUTINE.search(title) is not None and _MATERIAL.search(f"{title}\n{text}") is None


@dataclass(frozen=True)
class Fingerprint:
    scope: str
    item_id: str
    text_digest: str
    simhash: int
    published_at: datetime


def fingerprint(scope: str, item_id: str, title: str, text: str, clock: SourceClock) -> Fingerprint:
    normalized = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", f"{title}\n{text}").casefold())
    terms = {normalized[i : i + 3] for i in range(max(1, len(normalized) - 2))}
    hashes = [
        int.from_bytes(hashlib.blake2b(term.encode(), digest_size=8).digest(), "big")
        for term in terms
    ]
    code = sum(
        (1 << bit)
        for bit in range(64)
        if sum((value >> bit) & 1 for value in hashes) * 2 >= len(hashes)
    )
    return Fingerprint(scope, item_id, digest(normalized), code, clock.published_at)


def is_duplicate(row: Fingerprint, prior: list[Fingerprint], policy: Policy) -> bool:
    return any(
        row.scope == old.scope
        and row.item_id != old.item_id
        and timedelta(0) <= row.published_at - old.published_at <= timedelta(days=7)
        and (
            row.text_digest == old.text_digest
            or (row.simhash ^ old.simhash).bit_count() <= policy.simhash_distance
        )
        for old in prior
    )

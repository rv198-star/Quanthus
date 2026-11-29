"""Point-in-time inputs shared by all three triggers."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass, is_dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from enum import Enum


class SentimentError(ValueError):
    """A rejected input with a stable reason code."""

    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


def _encode(value: object) -> object:
    if isinstance(value, (date, Decimal, Enum)):
        return str(value)
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(type(value).__name__)


def canonical(value: object) -> str:
    return json.dumps(
        value, default=_encode, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def digest(value: object) -> str:
    return "sha256:" + hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def nonblank(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def aware(value: datetime) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def latest_published_revision(
    versions: dict[str, tuple[datetime, int | None]],
) -> str | None:
    """Return the single provably newest revision. Arrival time only gates visibility."""

    def newer(incoming: tuple[datetime, int | None], observed: tuple[datetime, int | None]) -> bool:
        incoming_time, incoming_order = incoming
        observed_time, observed_order = observed
        if incoming_order is not None and observed_order is not None:
            return incoming_order > observed_order
        return incoming_time > observed_time

    winners = [
        revision
        for revision, clock in versions.items()
        if all(newer(clock, other) for key, other in versions.items() if key != revision)
    ]
    return winners[0] if len(winners) == 1 else None


def fixed(value: Decimal) -> Decimal:
    """Quantize to DECIMAL(10,6), rejecting floats and out-of-range inputs."""
    if not isinstance(value, Decimal) or not value.is_finite() or abs(value) >= 10000:
        raise SentimentError("INVALID_DECIMAL_10_6")
    with localcontext() as context:
        context.prec = 40
        result = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_EVEN)
    if abs(result) >= 10000:
        raise SentimentError("INVALID_DECIMAL_10_6")
    return result


@dataclass(frozen=True)
class BatchKey:
    run_id: str
    trade_date: date
    next_trade_date: date
    snapshot_id: str
    profile_version: str
    signal_close: datetime
    knowledge_cutoff: datetime
    decision_at: datetime
    rule_commit: str
    release_manifest_sha256: str
    scan_input_closure_digest: str
    account_snapshot_digest: str
    package_sha256: str
    decision_set_digest: str

    def validate(self) -> None:
        if (
            not all(
                aware(value)
                for value in (self.signal_close, self.knowledge_cutoff, self.decision_at)
            )
            or not self.signal_close <= self.knowledge_cutoff <= self.decision_at
            or self.trade_date >= self.next_trade_date
        ):
            raise SentimentError("INVALID_BATCH_CLOCK")
        if (
            not self.run_id.strip()
            or not self.snapshot_id.strip()
            or not self.profile_version.strip()
        ):
            raise SentimentError("INVALID_BATCH_IDENTITY")
        if not re.fullmatch(r"[0-9a-f]{40}", self.rule_commit) or any(
            not re.fullmatch(r"(?:sha256:)?[0-9a-f]{64}", value)
            for value in (
                self.release_manifest_sha256,
                self.scan_input_closure_digest,
                self.account_snapshot_digest,
                self.package_sha256,
                self.decision_set_digest,
            )
        ):
            raise SentimentError("INVALID_BATCH_DIGEST")


@dataclass(frozen=True, order=True)
class SecurityKey:
    venue: str
    listing_code: str
    security_id: str

    def valid(self) -> bool:
        return all(value.strip() for value in (self.venue, self.listing_code, self.security_id))


@dataclass(frozen=True)
class ListingBridge:
    security: SecurityKey
    version: str
    effective_from: date
    effective_until: date | None
    available_at: datetime

    def qualifies(self, batch: BatchKey) -> bool:
        return (
            self.security.valid()
            and bool(self.version.strip())
            and aware(self.available_at)
            and self.available_at <= batch.knowledge_cutoff
            and self.effective_from <= batch.trade_date
            and (self.effective_until is None or batch.trade_date < self.effective_until)
        )


@dataclass(frozen=True)
class ClusterBinding:
    cluster_id: str
    version: str
    effective_from: date
    available_at: datetime

    def qualifies(self, batch: BatchKey, cutoff: datetime) -> bool:
        return (
            bool(self.cluster_id.strip() and self.version.strip())
            and aware(self.available_at)
            and self.available_at <= cutoff
            and self.effective_from <= batch.trade_date
        )


@dataclass(frozen=True)
class ScanCandidate:
    security: SecurityKey
    scan_event_id: str
    trigger_summary: str = ""
    cluster: ClusterBinding | None = None


@dataclass(frozen=True)
class AccountState:
    security: SecurityKey
    position_state: str
    cluster: ClusterBinding | None = None


@dataclass(frozen=True)
class WatchRow:
    security: SecurityKey
    pit_mapping_version: str
    scan_event_id: str | None
    trigger_summary: str
    position_states: tuple[str, ...]
    cluster: ClusterBinding | None

    @property
    def is_empty(self) -> bool:
        return self.position_states == ("empty",)


@dataclass(frozen=True)
class WatchEnvelope:
    batch: BatchKey
    rows: tuple[WatchRow, ...]
    scan_status: str
    screen_count: int | None
    rejected: tuple[tuple[str, str], ...]
    schema_version: str = "quanthus.sentiment-watch-envelope.v1"

    def pair(self, expected: BatchKey) -> None:
        expected.validate()
        if self.batch != expected or self.schema_version != "quanthus.sentiment-watch-envelope.v1":
            raise SentimentError("WATCH_ENVELOPE_BATCH_MISMATCH")


def build_watch_envelope(
    batch: BatchKey,
    candidates: tuple[ScanCandidate, ...] | None,
    account: tuple[AccountState, ...] | None,
    bridges: tuple[ListingBridge, ...],
) -> WatchEnvelope:
    """Join post-scan candidates with same-snapshot positions by qualified dual key."""
    batch.validate()
    by_security: dict[str, list[ListingBridge]] = {}
    by_listing: dict[tuple[str, str], list[ListingBridge]] = {}
    for bridge in bridges:
        if bridge.qualifies(batch):
            key = bridge.security
            by_security.setdefault(key.security_id, []).append(bridge)
            by_listing.setdefault((key.venue, key.listing_code), []).append(bridge)

    candidate_rows: dict[SecurityKey, ScanCandidate] = {}
    states: dict[SecurityKey, set[str]] = {}
    clusters: dict[SecurityKey, set[ClusterBinding]] = {}
    rejected: set[tuple[str, str]] = set()
    items: tuple[ScanCandidate | AccountState, ...] = (*(candidates or ()), *(account or ()))
    for item in items:
        key = item.security
        identity = by_security.get(key.security_id, [])
        listing = by_listing.get((key.venue, key.listing_code), [])
        if (
            not key.valid()
            or len(identity) != 1
            or identity != listing
            or identity[0].security != key
        ):
            rejected.add((key.security_id, "WATCH_SECURITY_BRIDGE_MISMATCH"))
            continue
        if isinstance(item, ScanCandidate):
            if not item.scan_event_id.strip() or key in candidate_rows:
                rejected.add((key.security_id, "WATCH_SCAN_EVENT_INVALID"))
                continue
            candidate_rows[key] = item
        else:
            if item.position_state != "empty":
                states.setdefault(key, set()).add(item.position_state or "unresolved_unknown")
        if item.cluster is not None and item.cluster.qualifies(batch, batch.knowledge_cutoff):
            clusters.setdefault(key, set()).add(item.cluster)

    rows = []
    bad_ids = {security_id for security_id, _ in rejected}
    for key in sorted(candidate_rows.keys() | states.keys()):
        scan = candidate_rows.get(key)
        position = states.get(key)
        if account is None or key.security_id in bad_ids:
            position = (position or set()) | {"unresolved_unknown"}
        bindings = clusters.get(key, set())
        rows.append(
            WatchRow(
                key,
                by_security[key.security_id][0].version,
                scan.scan_event_id if scan else None,
                scan.trigger_summary if scan else "",
                tuple(sorted(position)) if position else ("empty",),
                next(iter(bindings)) if len(bindings) == 1 else None,
            )
        )
    scan_status = (
        "NOT_EVALUATED"
        if candidates is None or account is None
        else "ZERO_CANDIDATES"
        if not candidates
        else "SCANNED"
    )
    return WatchEnvelope(
        batch,
        tuple(rows),
        scan_status,
        len(candidates) if candidates is not None else None,
        tuple(sorted(rejected)),
    )


@dataclass(frozen=True)
class SourceClock:
    source_id: str
    revision: str
    published_at: datetime
    received_at: datetime
    precision: str = "EXACT"
    first_eligible_at: datetime | None = None
    # Monotonic ordinal supplied by the source within the item's revision history.
    revision_order: int | None = None

    def check(self, cutoff: datetime) -> str | None:
        if (
            not nonblank(self.source_id)
            or not nonblank(self.revision)
            or not aware(self.published_at)
            or not aware(self.received_at)
            or self.received_at < self.published_at
        ):
            return "UNKNOWN_CLOCK"
        if self.precision == "GRADE_C_DATE_ONLY_EOD":
            if (
                self.first_eligible_at is None
                or not aware(self.first_eligible_at)
                or self.first_eligible_at.date() <= self.published_at.date()
            ):
                return "UNKNOWN_CLOCK"
            if self.first_eligible_at > cutoff:
                return "NOT_YET_VISIBLE"
        elif self.precision != "EXACT" or self.first_eligible_at is not None:
            return "UNKNOWN_CLOCK"
        if self.received_at > cutoff or self.published_at > cutoff:
            return "NOT_YET_VISIBLE"
        if self.revision_order is not None and (
            type(self.revision_order) is not int or self.revision_order < 0
        ):
            return "INVALID_REVISION_ORDER"
        return None


@dataclass(frozen=True)
class TimedMetric:
    name: str
    value: Decimal
    observed_at: datetime
    received_at: datetime
    source_id: str
    completed: bool = True

    def visible(self, cutoff: datetime, max_age_seconds: int) -> bool:
        return (
            self.completed
            and bool(self.source_id.strip())
            and aware(self.observed_at)
            and aware(self.received_at)
            and self.observed_at <= self.received_at <= cutoff
            and (cutoff - self.observed_at).total_seconds() <= max_age_seconds
        )


@dataclass(frozen=True)
class AnchorSession:
    anchor_id: str
    session_open: datetime
    session_close: datetime
    available_at: datetime

    def visible(self, cutoff: datetime) -> bool:
        return (
            aware(self.session_open)
            and aware(self.session_close)
            and aware(self.available_at)
            and self.available_at <= cutoff
            and self.session_open < self.session_close
        )


@dataclass(frozen=True)
class AnchorBar:
    anchor_id: str
    session_open: datetime
    session_close: datetime
    received_at: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    previous_close: Decimal
    source_id: str
    volume_ratio: Decimal | None = None
    status: str = "COMPLETE"


@dataclass(frozen=True)
class NewsItem:
    item_id: str
    title: str
    public_text: str
    clock: SourceClock
    source_url: str = ""


@dataclass(frozen=True)
class Disclosure:
    item_id: str
    security: SecurityKey
    title: str
    public_text: str
    clock: SourceClock
    source_url: str = ""
    parent_pdf_sha256: str | None = None
    extraction_version: str | None = None
    extraction_status: str = "NATIVE"
    truncated: bool = False
    suspension: bool = False


@dataclass(frozen=True)
class SecurityMeasurements:
    security: SecurityKey
    amount: TimedMetric | None = None
    market_cap: TimedMetric | None = None
    excess_return_10d: TimedMetric | None = None
    disclosure_id: str | None = None

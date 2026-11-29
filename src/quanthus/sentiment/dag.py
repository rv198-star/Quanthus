"""Explicit in-memory trigger graph and auditable stage outputs."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from decimal import Decimal, localcontext
from enum import Enum
from zoneinfo import ZoneInfo

from .contracts import (
    AnchorBar,
    AnchorSession,
    BatchKey,
    Disclosure,
    NewsItem,
    SecurityKey,
    SecurityMeasurements,
    SentimentError,
    SourceClock,
    TimedMetric,
    WatchEnvelope,
    WatchRow,
    aware,
    digest,
    latest_published_revision,
    nonblank,
)
from .decisions import DecisionLane, DecisionResult, Opinion, PublicCase
from .trees import (
    MARKET_HEAT,
    EventFinding,
    Fingerprint,
    Gauge,
    Policy,
    SectorFinding,
    clean_public_text,
    disclosure_valid,
    external_gauge,
    fingerprint,
    internal_gauge,
    is_duplicate,
    preopen_gauge,
    price_tree,
    routine_disclosure,
    statutory_hazard,
    strip_reassurance,
)


class Trigger(str, Enum):
    WARMUP = "TRG-1"
    OVERNIGHT = "TRG-2"
    PREOPEN = "TRG-3"


@dataclass(frozen=True)
class TriggerInput:
    batch: BatchKey
    envelope: WatchEnvelope
    trigger: Trigger
    cutoff: datetime
    coverage: str
    metrics: tuple[TimedMetric, ...] = ()
    news: tuple[NewsItem, ...] = ()
    disclosures: tuple[Disclosure, ...] = ()
    anchors: tuple[AnchorBar, ...] = ()
    measurements: tuple[SecurityMeasurements, ...] = ()
    window_deadline: float | None = None
    anchor_sessions: tuple[AnchorSession, ...] = ()


_HARD_HAZARDS = frozenset({"STATUTORY_HARD_HAZARD", "HIDDEN_HARD_HAZARD"})


@dataclass(frozen=True)
class DisclosureReview:
    clock: SourceClock
    checked_at: datetime
    reason: str
    decision_digests: tuple[str, ...]


@dataclass(frozen=True)
class DisclosureFinding:
    security: SecurityKey
    item_id: str
    title: str
    clock: SourceClock
    source_url: str
    position_states: tuple[str, ...]
    status: str
    amount_band: str = "AMOUNT_SCALE_UNAVAILABLE"
    runup_band: str = "RUNUP_UNAVAILABLE"
    amount_denominator: TimedMetric | None = None
    decision_digests: tuple[str, ...] = ()
    binding_force: str | None = None
    evaluated_at: datetime | None = None
    pending_review: DisclosureReview | None = None

    @property
    def proposed_entry_veto(self) -> bool:
        return self.position_states == ("empty",) and self.status in _HARD_HAZARDS

    @property
    def alert(self) -> bool:
        if self.position_states != ("empty",):
            return self.status in {"STATUTORY_HARD_HAZARD", "HIDDEN_HARD_HAZARD", "SUSPENSION"}
        return self.proposed_entry_veto or self.status in {
            "NON_BINDING_AGREEMENT",
            "RUNUP_WARNING",
            "GAP_AND_FADE_WARNING",
            "MARKET_HEAT_WARNING",
            "SUSPENSION",
        }


@dataclass(frozen=True)
class DisclosureVersionConflict:
    security: SecurityKey
    item_id: str
    checked_at: datetime
    clocks: tuple[SourceClock, ...]


@dataclass(frozen=True)
class DisclosureOrderEvidence:
    security: SecurityKey
    item_id: str
    checked_at: datetime
    observed_clock: SourceClock
    order_clock: SourceClock


@dataclass(frozen=True)
class Receipt:
    batch: BatchKey
    trigger: Trigger
    cutoff: datetime
    policy_digest: str
    envelope_digest: str
    coverage: str
    internal: Gauge
    external: Gauge
    preopen: Gauge | None
    events: tuple[EventFinding, ...]
    sectors: tuple[SectorFinding, ...]
    disclosures: tuple[DisclosureFinding, ...]
    issues: tuple[tuple[str, str], ...]
    fingerprints: tuple[Fingerprint, ...]
    delta_disclosures: tuple[DisclosureFinding, ...]
    parent_digest: str | None
    input_digest: str
    disclosure_version_conflicts: tuple[DisclosureVersionConflict, ...] = ()
    disclosure_order_evidence: tuple[DisclosureOrderEvidence, ...] = ()

    @property
    def sha256(self) -> str:
        return digest(self)


def _clock(batch: BatchKey, trigger: Trigger, policy: Policy) -> datetime:
    tz = ZoneInfo("Asia/Shanghai")
    if trigger is Trigger.WARMUP:
        return datetime.combine(batch.trade_date, time(22, 30), tz)
    clock = (
        time.fromisoformat(policy.overnight_clock) if trigger is Trigger.OVERNIGHT else time(9, 5)
    )
    return datetime.combine(batch.next_trade_date, clock, tz)


def _validate(inp: TriggerInput, prior: Receipt | None, policy: Policy) -> None:
    inp.envelope.pair(inp.batch)
    if (
        not isinstance(inp.trigger, Trigger)
        or not aware(inp.cutoff)
        or (
            inp.cutoff != _clock(inp.batch, inp.trigger, policy)
            or inp.cutoff < inp.batch.knowledge_cutoff
            or inp.batch.signal_close.astimezone(ZoneInfo("Asia/Shanghai")).date()
            != inp.batch.trade_date
        )
    ):
        raise SentimentError("TRIGGER_CLOCK_MISMATCH")
    if inp.coverage not in {"COMPLETE", "PARTIAL_COVERAGE", "NOT_EVALUATED"}:
        raise SentimentError("INVALID_COVERAGE")
    if prior is None:
        if inp.trigger is Trigger.PREOPEN:
            raise SentimentError("OVERNIGHT_PARENT_REQUIRED")
        return
    expected = Trigger.WARMUP if inp.trigger is Trigger.OVERNIGHT else Trigger.OVERNIGHT
    if (
        inp.trigger is Trigger.WARMUP
        or prior.trigger is not expected
        or prior.cutoff >= inp.cutoff
        or prior.batch != inp.batch
        or prior.envelope_digest != digest(inp.envelope)
        or prior.policy_digest != policy.policy_digest
    ):
        raise SentimentError("TRIGGER_PARENT_MISMATCH")


def _texts(title: str, text: str, policy: Policy) -> str:
    return clean_public_text(strip_reassurance(f"{title}\n{text}"))[: policy.max_text_chars]


def _cluster_ids(text: str, policy: Policy) -> tuple[str, ...]:
    folded = text.casefold()
    return tuple(
        sorted(
            cluster
            for cluster, (_, terms) in policy.clusters.items()
            if any(
                term in folded if not term.isascii() else _ascii_term(term, folded)
                for term in terms
            )
        )
    )


def _ascii_term(term: str, text: str) -> bool:
    import re

    return re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", text) is not None


def _amount(
    row: SecurityMeasurements | None,
    disclosure_id: str,
    at: datetime,
    policy: Policy,
) -> tuple[str, TimedMetric | None]:
    if row and row.disclosure_id == disclosure_id and row.amount and row.market_cap:
        amount, cap = row.amount, row.market_cap
        if (
            amount.name == "announcement_amount_cny"
            and cap.name == "market_cap_cny"
            and amount.visible(at, 7 * 86400)
            and cap.visible(at, 7 * 86400)
            and isinstance(amount.value, Decimal)
            and isinstance(cap.value, Decimal)
            and amount.value.is_finite()
            and cap.value.is_finite()
            and amount.value >= 0
            and cap.value > 0
        ):
            with localcontext() as ctx:
                ctx.prec = 40
                ratio = amount.value / cap.value
            band = (
                "HIGH"
                if ratio >= policy.t("amount_high")
                else "MEDIUM"
                if ratio >= policy.t("amount_medium")
                else "LOW"
            )
            return band, cap
    return "AMOUNT_SCALE_UNAVAILABLE", None


def _runup(row: SecurityMeasurements | None, published_at: datetime, policy: Policy) -> str:
    value = row.excess_return_10d if row else None
    if (
        value is None
        or value.name != "excess_return_10d"
        or not value.visible(published_at, 7 * 86400)
        or value.observed_at >= published_at
        or not isinstance(value.value, Decimal)
        or not value.value.is_finite()
    ):
        return "RUNUP_UNAVAILABLE"
    return "RUNUP_OVER_15PCT" if value.value > policy.t("runup") else "RUNUP_AT_OR_BELOW_15PCT"


@dataclass(frozen=True)
class _NewsCase:
    row: NewsItem
    payload: PublicCase


@dataclass(frozen=True)
class _DisclosureCase:
    row: Disclosure
    watch: WatchRow
    payload: PublicCase
    runup: str
    cap: TimedMetric | None


def _finding(
    row: Disclosure,
    watch: WatchRow,
    status: str,
    amount_band: str = "AMOUNT_SCALE_UNAVAILABLE",
    runup: str = "RUNUP_UNAVAILABLE",
    cap: TimedMetric | None = None,
    refs: tuple[str, ...] = (),
    binding_force: str | None = None,
) -> DisclosureFinding:
    return DisclosureFinding(
        row.security,
        row.item_id,
        row.title,
        row.clock,
        row.source_url,
        watch.position_states,
        status,
        amount_band,
        runup,
        cap,
        refs,
        binding_force,
    )


def _retryable(status: str) -> bool:
    return status in {
        "MODEL_NOT_EVALUATED",
        "ONLINE_DECISION_TIMEOUT",
        "BUDGET_SKIPPED",
        "BUDGET_LEDGER_UNAVAILABLE",
        "MODEL_REQUEST_FAILED",
        "MODEL_REPLAY_UNAVAILABLE",
        "MODEL_ANSWER_UNAVAILABLE",
    }


_UNRESOLVED_DISCLOSURES = frozenset(
    {
        "PREOPEN_HARD_CHECK_ONLY",
        "DUPLICATE",
        "NO_QUALIFIED_PUBLIC_TEXT",
        "MODEL_LOW_CONFIDENCE",
        "DISCLOSURE_CONTESTED_BY_MODELS",
        "HAZARD_NOT_RESOLVED",
        "STATUTORY_REVIEW_REQUIRED",
    }
)
_DisclosureKey = tuple[SecurityKey, str, str]


def _record_disclosure(
    findings: dict[_DisclosureKey, DisclosureFinding],
    issues: set[tuple[str, str]],
    candidate: DisclosureFinding,
    cutoff: datetime,
) -> None:
    key = (candidate.security, candidate.clock.source_id, candidate.item_id)
    previous = findings.get(key)
    reason = candidate.status
    unresolved = _retryable(reason) or reason in _UNRESOLVED_DISCLOSURES
    if previous and previous.status in _HARD_HAZARDS and reason == "SUSPENSION":
        unresolved = True
    if unresolved:
        issues.add((candidate.security.security_id, reason))
        attempt = DisclosureReview(candidate.clock, cutoff, reason, candidate.decision_digests)
        effective = (
            previous
            if previous and (previous.evaluated_at is not None or previous.status in _HARD_HAZARDS)
            else candidate
        )
        findings[key] = replace(effective, pending_review=attempt)
    else:
        findings[key] = replace(candidate, evaluated_at=cutoff)


_VERSION_CONFLICT = "DISCLOSURE_VERSION_CONFLICT"


def _revision_relation(incoming: SourceClock, observed: SourceClock) -> int | None:
    """Compare two eligible clocks of the same source and disclosure identity."""
    new_order, old_order = incoming.revision_order, observed.revision_order
    if incoming.revision == observed.revision:
        if new_order is not None and old_order is not None and new_order != old_order:
            return None
        return 0
    if new_order is not None and old_order is not None:
        if new_order == old_order:
            return None
        return 1 if new_order > old_order else -1
    if incoming.received_at == observed.received_at:
        return None
    return 1 if incoming.received_at > observed.received_at else -1


def _select_disclosure_version(
    rows: list[Disclosure],
    observed: tuple[SourceClock, ...],
) -> Disclosure | None:
    # Require one version to outrank every contender. Never use the text of an ID
    # to order distinct revisions. Repeated copies use the earliest eligible receipt.
    clocks = {row.clock for row in rows}
    clocks.update(observed)
    best = [
        row
        for row in rows
        if all(_revision_relation(row.clock, clock) in (0, 1) for clock in clocks)
    ]
    return min(best, key=lambda row: (row.clock.received_at, digest(row)), default=None)


def _select_news_revision(
    rows: list[NewsItem], previous: EventFinding | None
) -> tuple[str | None, NewsItem | None]:
    clocks: dict[str, SourceClock] = {}
    copies: dict[str, NewsItem] = {}
    orders: dict[str, int] = {}
    if previous is not None:
        clocks[previous.clock.revision] = previous.clock
        if previous.clock.revision_order is not None:
            orders[previous.clock.revision] = previous.clock.revision_order
    for row in sorted(rows, key=lambda item: (item.clock.received_at, digest(item))):
        clock = row.clock
        revision = clock.revision
        prior_clock = clocks.setdefault(revision, clock)
        first = copies.setdefault(revision, row)
        if (
            clock.published_at != prior_clock.published_at
            or clock.precision != prior_clock.precision
            or clock.first_eligible_at != prior_clock.first_eligible_at
            or (first.title, first.public_text) != (row.title, row.public_text)
        ):
            return None, None
        if previous and revision == previous.clock.revision and row.title != previous.title:
            return None, None
        order = clock.revision_order
        if order is not None and orders.setdefault(revision, order) != order:
            return None, None
    latest_revision = latest_published_revision(
        {key: (clock.published_at, orders.get(key)) for key, clock in clocks.items()}
    )
    selected = copies.get(latest_revision) if latest_revision is not None else None
    if selected is not None:
        selected = replace(
            selected,
            clock=replace(selected.clock, revision_order=orders.get(selected.clock.revision)),
        )
    return latest_revision, selected


def _news_cases(
    inp: TriggerInput,
    policy: Policy,
    fingerprints: list[Fingerprint],
    issues: set[tuple[str, str]],
    known: dict[tuple[str, str], EventFinding],
) -> tuple[tuple[_NewsCase, ...], set[tuple[str, str]]]:
    groups: dict[tuple[str, str], list[NewsItem]] = {}
    for row in inp.news:
        if not nonblank(row.item_id):
            issues.add(("NEWS", "NEWS_MALFORMED"))
            continue
        key = (row.clock.source_id, row.item_id)
        clock_issue = row.clock.check(inp.cutoff)
        if clock_issue == "NOT_YET_VISIBLE":
            continue
        if clock_issue or not isinstance(row.title, str) or not isinstance(row.public_text, str):
            issues.add((row.item_id, clock_issue or "NEWS_MALFORMED"))
        else:
            groups.setdefault(key, []).append(row)
    qualified = []
    conflicts: set[tuple[str, str]] = set()
    for key, rows in groups.items():
        previous = known.get(key)
        revision, selected = _select_news_revision(rows, previous)
        if revision is None:
            issues.add((key[1], "NEWS_VERSION_CONFLICT"))
            conflicts.add(key)
            continue
        if selected is None:
            continue
        if previous is not None and revision == previous.clock.revision:
            if inp.trigger is not Trigger.OVERNIGHT or not _retryable(previous.status):
                continue
            selected = replace(selected, clock=previous.clock)
        qualified.append(selected)
    cases = []
    for row in sorted(
        qualified, key=lambda item: (item.clock.published_at, item.clock.source_id, item.item_id)
    ):
        clean = _texts(row.title, row.public_text, policy)
        clusters = _cluster_ids(clean, policy)
        fp = fingerprint(
            "news", f"{row.clock.source_id}:{row.item_id}", row.title, row.public_text, row.clock
        )
        key = (row.clock.source_id, row.item_id)
        if not clusters or is_duplicate(fp, fingerprints, policy):
            known[key] = EventFinding(
                row.item_id,
                row.title,
                row.clock,
                row.source_url,
                clusters,
                "DUPLICATE" if clusters else "NO_EVENT_SHORT_CIRCUIT",
            )
        else:
            cases.append(_NewsCase(row, PublicCase("news", clean, clusters)))
            fingerprints.append(fp)
    return tuple(cases), conflicts


def _known_disclosure_clocks(finding: DisclosureFinding) -> tuple[SourceClock, ...]:
    if finding.pending_review is None or finding.pending_review.clock == finding.clock:
        return (finding.clock,)
    return (finding.clock, finding.pending_review.clock)


def _carry_disclosure_order_evidence(
    prior: Receipt | None,
    known: dict[_DisclosureKey, DisclosureFinding],
) -> list[DisclosureOrderEvidence]:
    if prior is None:
        return []
    carried = []
    for entry in prior.disclosure_order_evidence:
        observed, proof = entry.observed_clock, entry.order_clock
        finding = known.get((entry.security, observed.source_id, entry.item_id))
        if (
            finding is not None
            and observed in _known_disclosure_clocks(finding)
            and proof.source_id == observed.source_id
            and proof.revision == observed.revision
            and proof.revision_order is not None
            and aware(entry.checked_at)
            and entry.checked_at <= prior.cutoff
            and observed.check(entry.checked_at) is None
            and proof.check(entry.checked_at) is None
        ):
            carried.append(entry)
    return list(dict.fromkeys(carried))


def _disclosure_cases(
    inp: TriggerInput,
    policy: Policy,
    fingerprints: list[Fingerprint],
    issues: set[tuple[str, str]],
    known: dict[_DisclosureKey, DisclosureFinding],
    prior_cutoff: datetime | None,
    conflicts: list[DisclosureVersionConflict],
    order_evidence: list[DisclosureOrderEvidence],
) -> tuple[_DisclosureCase, ...]:
    watches = {row.security: row for row in inp.envelope.rows}
    measurements: dict[SecurityKey, SecurityMeasurements | None] = {}
    for measurement in inp.measurements:
        sec = measurement.security
        measurements[sec] = None if sec in measurements else measurement
    qualified: dict[_DisclosureKey, list[Disclosure]] = {}
    for row in inp.disclosures:
        if row.security not in watches:
            continue
        clock_issue = row.clock.check(inp.cutoff)
        if clock_issue == "NOT_YET_VISIBLE":
            continue
        if clock_issue or not disclosure_valid(row):
            issues.add((row.security.security_id, clock_issue or "DISCLOSURE_MALFORMED"))
            continue
        key = (row.security, row.clock.source_id, row.item_id)
        qualified.setdefault(key, []).append(row)

    carried_clocks: dict[tuple[_DisclosureKey, SourceClock], set[SourceClock]] = {}
    for entry in order_evidence:
        key = (entry.security, entry.observed_clock.source_id, entry.item_id)
        carried_clocks.setdefault((key, entry.observed_clock), set()).add(entry.order_clock)

    cases = []
    latest = {}
    for key, rows in sorted(qualified.items()):
        previous = known.get(key)
        attempt = previous.pending_review if previous else None
        observed = _known_disclosure_clocks(previous) if previous else ()
        seen_revisions = {clock.revision for clock in observed}
        needs_order = any(
            row.clock.revision not in seen_revisions and row.clock.revision_order is not None
            for row in rows
        )
        comparisons = []
        possible_enrichments = []
        order_clocks = set(observed)
        contradictory_order = False
        for clock in observed:
            supplied = {
                row.clock
                for row in rows
                if row.clock.revision == clock.revision and row.clock.revision_order is not None
            }
            supplied.update(carried_clocks.get((key, clock), ()))
            order_clocks.update(supplied)
            if clock.revision_order is not None:
                supplied.add(clock)
            orders = {proof.revision_order for proof in supplied}
            contradictory_order |= len(orders) > 1
            if clock.revision_order is None and len(orders) == 1 and needs_order:
                proof = min(supplied, key=lambda item: (item.received_at, digest(item)))
                comparisons.append(replace(clock, revision_order=proof.revision_order))
                if (key, clock) not in carried_clocks:
                    possible_enrichments.append(
                        DisclosureOrderEvidence(key[0], key[2], inp.cutoff, clock, proof)
                    )
            else:
                comparisons.append(clock)

        if not contradictory_order:
            order_evidence.extend(possible_enrichments)
        candidates = []
        for row in rows:
            retry = (
                inp.trigger is Trigger.OVERNIGHT
                and attempt is not None
                and row.clock == attempt.clock
                and _retryable(attempt.reason)
            )
            # An effective-version resend remains a resend even with a newer review pending.
            if row.clock.revision in seen_revisions and not retry:
                continue
            if any(_revision_relation(row.clock, clock) == -1 for clock in comparisons):
                continue
            if inp.trigger is Trigger.PREOPEN and prior_cutoff is not None:
                visible_at = max(
                    row.clock.received_at, row.clock.first_eligible_at or row.clock.received_at
                )
                if visible_at <= prior_cutoff:
                    issues.add((row.security.security_id, "PREOPEN_MISSING_FROM_OVERNIGHT"))
            candidates.append(row)
        if not contradictory_order:
            if not candidates:
                continue
            selected = _select_disclosure_version(candidates, tuple(comparisons))
            if selected is not None:
                latest[key] = selected
                continue
        clocks = {candidate.clock for candidate in candidates} | order_clocks
        issues.add((key[0].security_id, _VERSION_CONFLICT))
        conflicts.append(
            DisclosureVersionConflict(key[0], key[2], inp.cutoff, tuple(sorted(clocks, key=digest)))
        )

    for row in sorted(
        latest.values(), key=lambda item: (item.clock.published_at, item.security, item.item_id)
    ):
        watch = watches[row.security]
        key = (row.security, row.clock.source_id, row.item_id)
        previous = known.get(key)
        prior_hazard = previous is not None and previous.status in _HARD_HAZARDS
        if statutory_hazard(row.title, row.public_text):
            _record_disclosure(
                known, issues, _finding(row, watch, "STATUTORY_HARD_HAZARD"), inp.cutoff
            )
            continue
        if row.suspension:
            _record_disclosure(known, issues, _finding(row, watch, "SUSPENSION"), inp.cutoff)
            continue
        if inp.trigger is Trigger.PREOPEN:
            _record_disclosure(
                known, issues, _finding(row, watch, "PREOPEN_HARD_CHECK_ONLY"), inp.cutoff
            )
            continue
        fp = fingerprint(
            f"disclosure:{row.security.security_id}",
            row.item_id,
            row.title,
            row.public_text,
            row.clock,
        )
        if not prior_hazard and is_duplicate(fp, fingerprints, policy):
            # A duplicate is an evaluated quiet result for records without a prior finding.
            if previous is None:
                known[key] = replace(_finding(row, watch, "DUPLICATE"), evaluated_at=inp.cutoff)
            else:
                _record_disclosure(known, issues, _finding(row, watch, "DUPLICATE"), inp.cutoff)
            continue
        if not prior_hazard and routine_disclosure(row.title, row.public_text):
            _record_disclosure(known, issues, _finding(row, watch, "ROUTINE_QUIET"), inp.cutoff)
            fingerprints.append(fp)
            continue
        clean = _texts(row.title, row.public_text, policy)
        if not clean:
            _record_disclosure(
                known, issues, _finding(row, watch, "NO_QUALIFIED_PUBLIC_TEXT"), inp.cutoff
            )
            continue
        measure = measurements.get(row.security)
        amount, cap = _amount(measure, row.item_id, inp.cutoff, policy)
        cases.append(
            _DisclosureCase(
                row,
                watch,
                PublicCase("disclosure", clean, amount_band=amount),
                _runup(measure, row.clock.published_at, policy),
                cap,
            )
        )
        fingerprints.append(fp)
    return tuple(cases)


_ModelCase = _NewsCase | _DisclosureCase


def _wants_review(case: _ModelCase, opinion: Opinion, policy: Policy, exterior: Gauge) -> bool:
    t = policy.t
    if isinstance(case, _NewsCase):
        if exterior.state == "EXT_QUIET" and opinion.level == 0:
            return False
        return (
            opinion.probability >= t("shock_min")
            and opinion.level >= 2
            and (
                opinion.probability <= t("shock_gray_max")
                or opinion.confidence < t("model_confidence")
            )
        )
    return case.watch.is_empty and t("hazard_gray_min") <= opinion.probability <= t("hazard_high")


def _model_outcomes(
    cases: tuple[_ModelCase, ...],
    inp: TriggerInput,
    lane: DecisionLane | None,
    policy: Policy,
    exterior: Gauge,
) -> tuple[tuple[DecisionResult, DecisionResult | None], ...]:
    if lane is None:
        return tuple((DecisionResult(None, "MODEL_NOT_EVALUATED"), None) for _ in cases)
    night = inp.trigger is Trigger.OVERNIGHT
    groups = (
        (cases,)
        if night
        else (
            tuple(case for case in cases if isinstance(case, _NewsCase)),
            tuple(case for case in cases if isinstance(case, _DisclosureCase)),
        )
    )
    primary = tuple(
        result
        for group in groups
        for result in lane.classify(
            tuple(case.payload for case in group),
            policy,
            inp.batch.trade_date,
            night=night,
            window_deadline=inp.window_deadline,
        )
    )
    review_slots = {
        index: case.payload
        for index, (case, decision) in enumerate(zip(cases, primary, strict=True))
        if decision.opinion is not None and _wants_review(case, decision.opinion, policy, exterior)
    }
    secondary = lane.classify(
        tuple(review_slots.values()),
        policy,
        inp.batch.trade_date,
        review=True,
        night=night,
        window_deadline=inp.window_deadline,
    )
    reviews = dict(zip(review_slots, secondary, strict=True))
    return tuple((decision, reviews.get(index)) for index, decision in enumerate(primary))


def _event(
    case: _NewsCase,
    main: DecisionResult,
    review: DecisionResult | None,
    policy: Policy,
    exterior: Gauge,
) -> EventFinding:
    row, clusters = case.row, case.payload.topics
    one = main.opinion
    if one is not None and one.impact_scope == "MACRO_OR_MARKET":
        clusters = ()
    args = (row.item_id, row.title, row.clock, row.source_url, clusters)
    if one is None:
        return EventFinding(*args, main.reason)
    refs: tuple[str, ...] = (one.request_sha256,)
    t = policy.t
    status = "ACCEPTED"
    if one.probability < t("shock_min") or exterior.state == "EXT_QUIET" and one.level == 0:
        status = "DROP_AS_NOISE"
    elif review is not None:
        two = review.opinion
        if two is None:
            status = review.reason
        else:
            refs += (two.request_sha256,)
            if (
                abs(one.probability - two.probability) > t("model_disagreement")
                or two.probability < t("shock_min")
                or one.direction != two.direction
                or one.impact_scope != two.impact_scope
                or one.choice != two.choice
            ):
                status = "EVENT_CONTESTED_BY_MODELS"
            elif min(one.confidence, two.confidence) < t("model_confidence"):
                status = "MODEL_LOW_CONFIDENCE"
    elif one.confidence < t("model_confidence"):
        status = "MODEL_LOW_CONFIDENCE"
    direction = "CHAIN_SPLIT" if one.direction is not None and len(clusters) > 1 else one.direction
    return EventFinding(*args, status, direction, one.choice, one.probability, one.level, refs)


def _evaluate_disclosure(
    case: _DisclosureCase,
    main: DecisionResult,
    review: DecisionResult | None,
    policy: Policy,
    sector_warning: str | None,
    previous: DisclosureFinding | None,
) -> DisclosureFinding:
    one, t = main.opinion, policy.t
    refs: tuple[str, ...] = () if one is None else (one.request_sha256,)
    status = main.reason
    if one is not None:
        high = (
            one.probability >= t("hazard_high")
            and one.level >= 2
            and one.confidence >= t("model_confidence")
        )
        two = review.opinion if review else None
        contested = review is not None and (
            two is None
            or abs(one.probability - two.probability) > t("model_disagreement")
            or (one.probability >= t("hazard_gray_min") > two.probability)
        )
        if two is not None:
            refs += (two.request_sha256,)
            high = (
                one.probability >= t("hazard_gray_min")
                and two.probability >= t("hazard_high")
                and min(one.level, two.level) >= 2
                and min(one.confidence, two.confidence) >= t("model_confidence")
            )
        if contested:
            assert review is not None
            status = review.reason if two is None else "DISCLOSURE_CONTESTED_BY_MODELS"
        elif high:
            status = "HIDDEN_HARD_HAZARD"
        elif one.confidence < t("model_confidence"):
            status = "MODEL_LOW_CONFIDENCE"
        elif one.choice == "NON_BINDING" and (two is None or two.choice == one.choice):
            status = "NON_BINDING_AGREEMENT"
        elif case.runup == "RUNUP_OVER_15PCT" and one.choice == "BINDING" and one.level >= 2:
            status = "RUNUP_WARNING"
        elif sector_warning is not None and one.choice == "BINDING":
            status = sector_warning
        else:
            status = "NO_DISCLOSURE_ALERT"
        if previous and not _retryable(status) and status not in _UNRESOLVED_DISCLOSURES:
            if previous.status == "STATUTORY_HARD_HAZARD":
                # Only statutory evidence has the authority to supersede this finding.
                status = "STATUTORY_REVIEW_REQUIRED"
            elif previous.status == "HIDDEN_HARD_HAZARD" and status != "HIDDEN_HARD_HAZARD":
                confidently_clear = one.probability < t("hazard_gray_min") and (
                    review is None
                    or (
                        two is not None
                        and two.probability < t("hazard_gray_min")
                        and two.confidence >= t("model_confidence")
                    )
                )
                if not confidently_clear:
                    status = "HAZARD_NOT_RESOLVED"
    return _finding(
        case.row,
        case.watch,
        status,
        case.payload.amount_band,
        case.runup,
        case.cap,
        refs,
        one.choice if one is not None else None,
    )


def run_trigger(
    inp: TriggerInput,
    policy: Policy,
    *,
    prior: Receipt | None = None,
    lane: DecisionLane | None = None,
    history: tuple[Fingerprint, ...] = (),
) -> Receipt:
    """Run one sidecar trigger. PREOPEN cannot reach the decision lane."""
    preopen = inp.trigger is Trigger.PREOPEN
    if not preopen and isinstance(lane, DecisionLane) and lane.online is not None:
        inp = replace(inp, window_deadline=lane.online.deadline(inp.window_deadline))
    _validate(inp, prior, policy)
    cutoff = inp.cutoff
    parent = prior.sha256 if prior else None
    events = {(item.clock.source_id, item.item_id): item for item in prior.events} if prior else {}
    disclosures = (
        {(item.security, item.clock.source_id, item.item_id): item for item in prior.disclosures}
        if prior
        else {}
    )
    before = disclosures.copy()
    issues = set(inp.envelope.rejected)
    fingerprints = list(
        dict.fromkeys(
            item
            for item in (*history, *(prior.fingerprints if prior else ()))
            if aware(item.published_at)
            and timedelta(0) <= cutoff - item.published_at <= timedelta(days=7)
        )
    )
    exterior = prior.external if preopen and prior else external_gauge(inp.metrics, cutoff, policy)
    interior = prior.internal if prior else internal_gauge(inp.metrics, cutoff, policy)
    pulse = preopen_gauge(inp.metrics, cutoff, policy) if preopen else None
    sectors = prior.sectors if preopen and prior else ()
    news_cases, news_conflicts = (
        ((), set()) if preopen else _news_cases(inp, policy, fingerprints, issues, events)
    )
    version_conflicts: list[DisclosureVersionConflict] = []
    order_evidence = _carry_disclosure_order_evidence(prior, disclosures)
    individual_cases = _disclosure_cases(
        inp,
        policy,
        fingerprints,
        issues,
        disclosures,
        prior.cutoff if prior else None,
        version_conflicts,
        order_evidence,
    )
    decision_refs = set()
    if not preopen:
        outcomes = _model_outcomes((*news_cases, *individual_cases), inp, lane, policy, exterior)
        for news_case, (main, review) in zip(news_cases, outcomes[: len(news_cases)], strict=True):
            event = _event(news_case, main, review, policy, exterior)
            events[(news_case.row.clock.source_id, news_case.row.item_id)] = event
        if inp.trigger is Trigger.OVERNIGHT:
            sectors = tuple(
                price_tree(
                    event,
                    cluster,
                    inp.anchors,
                    cutoff,
                    interior,
                    policy,
                    sessions=inp.anchor_sessions,
                )
                for key, event in sorted(events.items())
                if event.status == "ACCEPTED" and key not in news_conflicts
                for cluster in event.clusters
                if policy.clusters[cluster][0]
            )
        sector_warnings = {
            sector.cluster_id: "MARKET_HEAT_WARNING"
            for sector in sectors
            if sector.entry_risk == MARKET_HEAT
        }
        sector_warnings.update(
            (sector.cluster_id, "GAP_AND_FADE_WARNING")
            for sector in sectors
            if sector.entry_risk == "GAP_AND_FADE_TRAP"
        )
        for case, (main, review) in zip(individual_cases, outcomes[len(news_cases) :], strict=True):
            cluster = case.watch.cluster
            row = case.row
            key = (row.security, row.clock.source_id, row.item_id)
            candidate = _evaluate_disclosure(
                case,
                main,
                review,
                policy,
                sector_warnings.get(cluster.cluster_id) if cluster else None,
                disclosures.get(key),
            )
            _record_disclosure(disclosures, issues, candidate, cutoff)
        if sector_warnings:
            watch_clusters = {row.security: row.cluster for row in inp.envelope.rows}
            for key, item in disclosures.items():
                cluster = watch_clusters.get(item.security)
                warning = sector_warnings.get(cluster.cluster_id) if cluster else None
                if (
                    item.status == "NO_DISCLOSURE_ALERT"
                    and item.binding_force == "BINDING"
                    and warning is not None
                ):
                    disclosures[key] = replace(item, status=warning)
        for main, review in outcomes:
            for result in (main, review):
                if result is not None:
                    if result.opinion is None:
                        issues.add(("DECISION", result.reason))
                    if result.batch_receipt_id is not None:
                        decision_refs.add(("DECISION_BATCH_RECEIPT", result.batch_receipt_id))
        if inp.trigger is Trigger.WARMUP and ("DECISION", "ONLINE_DECISION_TIMEOUT") in issues:
            issues.add(("TRG-1", "WARMUP_PARTIAL"))
    coverage = inp.coverage
    if inp.envelope.scan_status == "NOT_EVALUATED":
        coverage = "NOT_EVALUATED"
    elif (issues or (prior and prior.coverage != "COMPLETE")) and coverage == "COMPLETE":
        coverage = "PARTIAL_COVERAGE"
    delta = tuple(
        value
        for key, value in sorted(disclosures.items())
        if before.get(key) != value and (not preopen or value.alert)
    )
    return Receipt(
        inp.batch,
        inp.trigger,
        cutoff,
        policy.policy_digest,
        digest(inp.envelope),
        coverage,
        interior,
        exterior,
        pulse,
        tuple(value for _, value in sorted(events.items())),
        sectors,
        tuple(value for _, value in sorted(disclosures.items())),
        tuple(sorted(issues | decision_refs)),
        tuple(
            sorted(
                fingerprints,
                key=lambda item: (item.published_at, item.scope, item.item_id, item.text_digest),
            )
        ),
        delta,
        parent,
        digest(
            (
                inp.batch,
                inp.envelope,
                inp.trigger.value,
                cutoff,
                inp.coverage,
                inp.metrics,
                inp.news if not preopen else (),
                inp.disclosures,
                inp.anchors if not preopen else (),
                inp.anchor_sessions if inp.trigger is Trigger.OVERNIGHT else (),
                inp.measurements if not preopen else (),
                parent,
                policy.policy_digest,
                history,
            )
        ),
        disclosure_version_conflicts=tuple(version_conflicts),
        disclosure_order_evidence=tuple(order_evidence),
    )

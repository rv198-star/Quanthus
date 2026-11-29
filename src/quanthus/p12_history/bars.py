"""Bounded 1d-bar projection for the history reader (issue #749).

Delivers, per listing, the last 61 venue open sessions' 1d bars through
T (price_basis=none/UNADJUSTED, currency=CNY, OHLC + volume shares +
turnover CNY kept as separate columns).  Sources: the pinned Base
``dwd_security_bar/interval_size=1d`` month partitions plus each OPEN
daily-core ``dwd_security_bar`` member for the November tail.

Bars are joined to a security through the row's own ``listing_id`` - the
same key the identity chain binds.  Each emitted bar carries the owning
``security_id`` so the P11 adapter's bars[].security_id matches the
identity verbatim.  A session with no row simply has no bar - the reader
never substitutes an earlier non-contiguous record, never fills, and
never shrinks the 61-session window.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal

from quanthus.p12_history.calendar_listing import _date, _rows
from quanthus.p12_history.clocks import parse_ts
from quanthus.p12_history.source_pins import SourceMap

ADMITTED_PRICE_BASIS = {"UNADJUSTED", "none", "NONE"}
ADMITTED_CURRENCY = {"CNY"}
BAR_SESSIONS = 61

# Versioned consumed-bar-field contract (audit R4 seg-A hardgate closeout):
# one authoritative declaration of every source-row field the consumer
# actually reads off an admitted bar record, mapped to the consumer-side
# key or admission role it feeds.  This is the single checklist the
# contract test binds against the REAL consumed set - the test runs the
# consumer over a recording Mapping and asserts the set of keys the
# consumer code physically reads equals this declared set, never two
# fixed literals compared to each other.  A consumer change that reads a
# new field, stops reading a declared field, or reads a field under a
# different name (volume -> volume_adjusted) changes the observed set and
# MUST fail the contract test until the contract is re-versioned.
#
# Shape: {source_key: {"role": ..., "produces": emitted_key_or_None}}
#   role "gate"    - read to ADMIT/DROP the row (predicate field)
#   role "fact"    - read into the emitted bar's business fact tuple
#   role "lineage" - read for source/member provenance on the bar
BAR_FIELD_CONTRACT = {
    # gate fields - read to admit or drop the row before it projects
    "price_basis":    {"role": "gate", "produces": None},
    "currency":       {"role": "gate", "produces": None},
    "interval_size":  {"role": "gate", "produces": None},
    "observation_end":{"role": "gate", "produces": "observation_end"},
    "listing_id":     {"role": "gate", "produces": None},
    # business fact fields - read into the emitted bar's OHLCVA fact
    "open":   {"role": "fact", "produces": "open_price"},
    "high":   {"role": "fact", "produces": "high_price"},
    "low":    {"role": "fact", "produces": "low_price"},
    "close":  {"role": "fact", "produces": "close_price"},
    "volume": {"role": "fact", "produces": "volume"},
    "turnover": {"role": "fact", "produces": "amount"},
    # lineage fields - read for per-row source/member provenance
    "source_record_id": {"role": "lineage", "produces": "source_record_id"},
    "source_revision":  {"role": "lineage", "produces": "source_revision"},
    "record_source":    {"role": "lineage", "produces": "record_source"},
    "knowledge_from":   {"role": "lineage", "produces": "knowledge_from"},
    "knowledge_to":     {"role": "lineage", "produces": "knowledge_to"},
}

# The set of source-row keys the consumer reads - derived from the single
# contract above, never a second literal.  The contract test asserts the
# observed consumed set equals THIS set.
BAR_CONSUMED_SOURCE_KEYS = frozenset(BAR_FIELD_CONTRACT)

# The produced business-fact fields - the emitted keys the consumer's
# same-clock equivalence/conflict check reads (_bar_fact).  Derived from
# the contract so the produced set and the consumed set stay bound to one
# declaration.
BAR_PRODUCED_FACT_KEYS = frozenset(
    v["produces"] for v in BAR_FIELD_CONTRACT.values()
    if v["role"] == "fact" and v["produces"] is not None
)

_COLUMNS = [
    "source_record_id", "observation_end", "listing_id", "calendar_session_id",
    "interval_size", "price_basis", "currency",
    "open", "high", "low", "close", "volume", "turnover",
    "source_revision", "record_source", "knowledge_from", "knowledge_to",
]


def _session_day(value):
    if value is None:
        return None
    try:
        # The wire carries ISO-8601 with a Z suffix; parse_ts accepts it
        # (and every other source clock shape) instead of a bare
        # fromisoformat that rejects Z on older runtimes.
        end = value if isinstance(value, datetime) else parse_ts(value)
    except (ValueError, TypeError):
        return None
    if end.tzinfo is None:
        end = end.replace(tzinfo=timezone.utc)
    return end.astimezone(timezone.utc).date()


def _project_member(member, sessions_set, needed_listings, security_by_listing, out, reads, source_map=None):
    """Admit qualified 1d rows from one member into out[listing_id][date]."""
    if source_map is not None:
        verify = source_map.verify_member(member)
        if not verify["matches"]:
            reads.append({
                "member_id": member.member_id, "member_key": f"{member.package_id}::{member.member_id}", "status": "SHA_MISMATCH",
                "declared_sha256": verify["declared_sha256"],
                "actual_sha256": verify["actual_sha256"], "verified_at": verify.get("verified_at"), "hash_started_at": verify.get("hash_started_at"), "hash_finished_at": verify.get("hash_finished_at"),
            })
            return
    try:
        recs = _rows(member.abs_path, _COLUMNS)
    except Exception as exc:  # noqa: BLE001
        reads.append({"member_id": member.member_id, "member_key": f"{member.package_id}::{member.member_id}", "status": "UNREADABLE", "error": str(exc)})
        return
    scanned = admitted = 0
    for rec in recs:
        scanned += 1
        if str(rec.get("price_basis") or "") not in ADMITTED_PRICE_BASIS:
            continue
        if str(rec.get("currency") or "") not in ADMITTED_CURRENCY:
            continue
        if str(rec.get("interval_size") or "") != "1d":
            continue
        session = _session_day(rec.get("observation_end"))
        if session is None or session not in sessions_set:
            continue
        listing_id = str(rec.get("listing_id") or "")
        if listing_id not in needed_listings:
            continue
        security_id = security_by_listing.get(listing_id, listing_id)
        try:
            bar = {
                "security_id": security_id,
                "session_date": session.isoformat(),
                "open_price": str(rec.get("open")),
                "high_price": str(rec.get("high")),
                "low_price": str(rec.get("low")),
                "close_price": str(rec.get("close")),
                "volume": str(rec.get("volume")),
                "amount": str(rec.get("turnover")),
                "is_tradable": None,
                # Native per-bar business clock verbatim (P11 裁定): the
                # observation_end names the session close-side fact.  The
                # session's own close_at / member knowledge_from are joined
                # downstream per venue/date - never derived into the bar.
                "observation_end": rec.get("observation_end"),
                # Per-row provenance (audit 749-04): the member that
                # produced this bar, its package version, and the source
                # row's own business key + knowledge clock - so every
                # price line traces back to a unique member version and
                # source revision, never an anonymous row.
                # v2 envelope identity: composite package::member key
                # everywhere (ruling 46a504f2 D1-a) - daily-core packages
                # share relative member paths across days.
                "member_id": f"{member.package_id}::{member.member_id}", "member_key": f"{member.package_id}::{member.member_id}",
                "package_id": member.package_id,
                "package_kind": member.package_kind,
                "source_record_id": str(rec.get("source_record_id") or ""),
                "source_revision": str(rec.get("source_revision") or ""),
                "record_source": str(rec.get("record_source") or ""),
                "knowledge_from": rec.get("knowledge_from"),
                "knowledge_to": rec.get("knowledge_to"),
            }
        except Exception:  # noqa: BLE001
            continue
        key = (listing_id, session)
        revs = out.setdefault(listing_id, {}).setdefault(session, [])
        revs.append(bar)
        admitted += 1
    reads.append({"member_id": member.member_id, "member_key": f"{member.package_id}::{member.member_id}", "status": "READ", "rows": scanned, "admitted": admitted, "sha256": member.sha256, "sha_match": True, "verified_at": verify.get("verified_at"), "hash_started_at": verify.get("hash_started_at"), "hash_finished_at": verify.get("hash_finished_at")})


def read_bars(source_map: SourceMap, sessions, security_by_listing):
    """Project 1d bars for ``sessions`` onto {listing_id: {date: bar}}.

    ``security_by_listing`` maps listing_id -> security_id so each bar
    carries the owning security_id.  Returns (bars_by_listing, coverage).
    """
    sessions_set = set(sessions)
    needed_listings = set(security_by_listing.keys())
    out = {}
    reads = []

    months_needed = {(s.year, s.month) for s in sessions}
    for member in source_map.base_members("dwd_security_bar"):
        if "interval_size=1d" not in member.member_id:
            continue
        ym = re.search(r"observation_start_year=(\d{4})/observation_start_month=(\d+)", member.member_id)
        if ym and (int(ym.group(1)), int(ym.group(2))) not in months_needed:
            continue
        _project_member(member, sessions_set, needed_listings, security_by_listing, out, reads, source_map)

    for day in source_map.daily_open_days():
        d = _date(day)
        if d is None or d not in sessions_set:
            continue
        member = source_map.daily_member(day, "dwd_security_bar")
        if member is None:
            reads.append({"date": day, "status": "MISSING_MEMBER", "member": "dwd_security_bar"})
            continue
        _project_member(member, sessions_set, needed_listings, security_by_listing, out, reads, source_map)

    return out, {"reads": reads}

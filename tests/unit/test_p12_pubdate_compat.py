# --- oct09-pubdate-compat-dev1-succ6-r1 test matrix:
# (1) positive: publication-day fields carried verbatim at construction and
#     normalized into the consumer slot; (2) missing-day isolation unchanged;
# (3) malformed ordering (publication >= ex_date, incl. same-day) rejected by
#     the existing strict-earlier consumption; (4) precision honesty: nulls
#     stay null, never back-filled.  Consumer logic itself is untouched. ---
from __future__ import annotations

import hashlib
import json

import pytest

from quanthus.product_daily.recommendation.paper_replay import (
    build_replay_envelope,
    build_signed_action_authority,
    load_replay_request,
)
from tests.unit.test_p11_paper_replay import T1, _request
from tests.unit.test_p11_paper_replay_r5 import (
    _bind_artifacts,
    _r5_event,
    _r5_action,
    _returns_window,
)
# Embedded synthetic-batch helpers (adapted from the october anchor-readback file
# by value - the november lineage has no anchor test file; byte-identical helper
# semantics, no behavioural change).  The v2-batch real-evidence tests are NOT
# carried: november reads back its own real batch in this round instead.
ANCHOR_IDENTITY = dict(
    security_code="000060",
    listing_code="000060",
    stock_code="sz.000060",
    security_id="security_1044221eda072bcf5f736b710f8f406a",
    listing_id="listing_e02e7ef53fa04265ca6f2f528e6efd7f",
    venue_id="venue_8c0bd9088a0dc88f28e5e7fa8efdce87",
)
ANCHOR_SIGNAL_DATE = "2026-10-09"
# The real window: 61 sessions 2026-07-09..2026-10-09, scan 10-08/10-09.
# The synthetic batch mirrors the v2 member shapes byte-for-byte in structure.
RETURNS_SESSIONS = ["2026-07-09"] + ["2026-07-%02d" % d for d in range(10, 32)] + [
    "2026-08-%02d" % d for d in range(1, 32)
] + ["2026-09-%02d" % d for d in range(1, 31)] + ["2026-10-09"]
RETURNS_SESSIONS = RETURNS_SESSIONS[:60] + ["2026-10-09"]
assert len(RETURNS_SESSIONS) == 61
SCAN_SESSIONS = ["2026-10-08", "2026-10-09"]


def _hex(ch: str) -> str:
    return ch * 64


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _syn_event(
    ex_date,
    *,
    register_row=1,
    cash="0.055000",
    notice="1225403323",
    impl=None,
):
    """One events.json row in the real v2 member shape."""
    return {
        "security_code": "000060",
        "security_id": ANCHOR_IDENTITY["security_id"],
        "listing_id": ANCHOR_IDENTITY["listing_id"],
        "venue_id": ANCHOR_IDENTITY["venue_id"],
        "register_row": register_row,
        "ex_date": ex_date,
        "notice": notice,
        "notice_id": notice,
        "implementation_sha256": impl or hashlib.sha256(
            ("impl-" + str(ex_date) + "-" + str(register_row)).encode()
        ).hexdigest(),
        "cash_dividend_per_share_gross": cash,
        "bonus_share_ratio": "0",
        "transfer_share_ratio": "0",
        "currency": "CNY",
        "event_state": "implemented",
    }


def _syn_batch(events, *, effective_dates, returns_sessions=RETURNS_SESSIONS):
    """Build a synthetic signed batch mirroring the real v2 member shapes.

    Returns (manifest, manifest_sha256, members) ready for
    build_signed_action_authority; every member digest is computed from the
    actual bytes so _resolve's substitution checks pass genuinely.
    """
    events_doc = {"schema": "syn.events.v1", "events": events}
    scan_row = {
        "use": "scan_previous_and_T",
        "event_state": "verified_none",
        "T": ANCHOR_SIGNAL_DATE,
        "security_code": "000060",
        "security_id": ANCHOR_IDENTITY["security_id"],
        "listing_id": ANCHOR_IDENTITY["listing_id"],
        "venue_id": ANCHOR_IDENTITY["venue_id"],
        "session_states": [
            {"session": d, "event_state": "verified_none"} for d in SCAN_SESSIONS
        ],
        "sessions": list(SCAN_SESSIONS),
    }
    returns_row = {
        "use": "61_session_total_return_and_exceptions",
        "event_state": "verified_event",
        "T": ANCHOR_SIGNAL_DATE,
        "security_code": "000060",
        "security_id": ANCHOR_IDENTITY["security_id"],
        "listing_id": ANCHOR_IDENTITY["listing_id"],
        "venue_id": ANCHOR_IDENTITY["venue_id"],
        "sessions": list(returns_sessions),
        "effective_dates_in_60_return_intervals": list(effective_dates),
        "events": [
            {
                "ex_date": e["ex_date"],
                "notice": e["notice"],
                "implementation_sha256": e["implementation_sha256"],
                "cash_gross_per_share": e["cash_dividend_per_share_gross"],
                "bonus_share_ratio": e["bonus_share_ratio"],
                "transfer_share_ratio": e["transfer_share_ratio"],
                "currency": e["currency"],
            }
            for e in events
        ],
    }
    windows_doc = {"schema": "syn.windows.v1", "windows": [scan_row, returns_row]}
    coverage_doc = {
        "schema": "syn.coverage.v1",
        "coverage_id": "syn-xshe-000060-coverage",
        "register": {"venue": "XSHE"},
        "members": [],
    }

    def _jb(obj):
        return json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")

    events_b = _jb(events_doc)
    windows_b = _jb(windows_doc)
    coverage_b = _jb(coverage_doc)
    pointer = {
        "schema": "syn.batch-result.v1",
        "batch": "syn-batch-anchor",
        "id": "syn-batch-anchor",
        "status": "sealed",
        "members": [
            {"path": "events.json", "sha256": _sha(events_b), "bytes": len(events_b)},
            {
                "path": "security-windows.json",
                "sha256": _sha(windows_b),
                "bytes": len(windows_b),
            },
            {"path": "coverage.json", "sha256": _sha(coverage_b), "bytes": len(coverage_b)},
        ],
        "events": {"path": "events.json", "sha256": _sha(events_b)},
        "security-windows": {"path": "security-windows.json", "sha256": _sha(windows_b)},
        "coverage": {"path": "coverage.json", "sha256": _sha(coverage_b)},
    }
    pointer_b = _jb(pointer)
    accepted = {
        "schema": "syn.accepted.v1",
        "status": "SIGNED",
        "purpose": "ENGINEERING_REPLAY_AS_OBSERVED",
        "accepted_codes_by_date": {ANCHOR_SIGNAL_DATE: ["000060"]},
        "required_uses": ["scan_two_session", "returns_61_session"],
        "source_members_sha256": _hex("ab")[0:64],
        "windows_file": "security-windows.json",
        "windows_sha256": _sha(windows_b),
    }
    accepted_b = _jb(accepted)
    member_files = {
        "events.json": events_b,
        "security-windows.json": windows_b,
        "coverage.json": coverage_b,
        "batch-RESULT.json": pointer_b,
        "ACCEPTED.json": accepted_b,
    }
    manifest_members = {
        rel: {"path": rel, "sha256": _sha(b), "bytes": len(b)}
        for rel, b in member_files.items()
    }
    manifest = {
        "schema": "quanthus.p10.action-evidence-reader-map.v1",
        "batch": "syn-batch-anchor",
        "members": manifest_members,
    }
    manifest_b = _jb(manifest)
    return manifest, "sha256:" + _sha(manifest_b), member_files


def _authority_with_event(event):
    manifest, manifest_sha, members = _syn_batch(
        [event], effective_dates=[event["ex_date"]]
    )
    return build_signed_action_authority(
        manifest=manifest,
        manifest_sha256=manifest_sha,
        accepted_member="ACCEPTED.json",
        result_member="batch-RESULT.json",
        members=members,
        signal_date=ANCHOR_SIGNAL_DATE,
        **ANCHOR_IDENTITY,
    )


def _cat_rows(authority):
    return [r for art in authority["verified_artifacts"] for r in art["rows"]]


# --- group 1: positive verbatim carry + consumer-slot normalization ----------


def test_disclosure_date_label_carried_and_normalized():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    ev["disclosure_date_label"] = "2026-08-20"
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert row["disclosure_date_label"] == "2026-08-20"
    assert row["source_publication_date"] == "2026-08-20"
    assert row["_source_publication_date_normalized_from"] == "disclosure_date_label"


def test_business_date_label_normalized_when_only_key():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    ev["business_date_label"] = "2026-08-06"
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert row["business_date_label"] == "2026-08-06"
    assert row["source_publication_date"] == "2026-08-06"
    assert row["_source_publication_date_normalized_from"] == "business_date_label"


def test_explicit_source_publication_date_wins_over_labels():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    ev["source_publication_date"] = "2026-08-19"
    ev["disclosure_date_label"] = "2026-08-20"
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert row["source_publication_date"] == "2026-08-19"
    assert "_source_publication_date_normalized_from" not in row


def test_announce_date_blocks_normalization():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    ev["announce_date"] = "2026-08-18"
    ev["disclosure_date_label"] = "2026-08-20"
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert row["announce_date"] == "2026-08-18"
    assert "source_publication_date" not in row
    assert "_source_publication_date_normalized_from" not in row


def test_original_clocks_carried_verbatim():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    ev["original_clocks"] = {"source_publication_date": "2026-08-20", "observed_at": "2026-11-28T21:03:33Z"}
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert row["original_clocks"] == {
        "source_publication_date": "2026-08-20",
        "observed_at": "2026-11-28T21:03:33Z",
    }


def test_missing_publication_fields_not_invented():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    for key in (
        "source_publication_date",
        "announce_date",
        "disclosure_date_label",
        "business_date_label",
        "original_clocks",
    ):
        assert key not in row


# --- group 4: precision honesty ----------------------------------------------


def test_null_precise_time_stays_null():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    ev["original_clocks"] = {"source_publication_date": "2026-08-20", "precise_publication_time": None}
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert row["original_clocks"]["precise_publication_time"] is None
    # nothing back-fills the minute precision anywhere downstream of the carry
    assert "precise_publication_time" not in row or row.get("precise_publication_time") is None


# --- envelope-level groups 2/3: admission behaviour through the real chain ----


def _envelope_req(ex_day, artifact_extra, actions):
    events = [_r5_event(ex_day, cash="0.116")]
    req = _request(market_dates=(T1,), coverage="verified")
    for ev in req["action_coverage"]["window_evidence"]:
        if ev["purpose"] == "returns_61_session":
            ev["event_state"] = "verified_event"
            ev["events"] = events
    if actions:
        req["securities"][0]["actions"] = actions
    req = _bind_artifacts(req)
    for art in req["action_coverage"]["verified_artifacts"]:
        for row in art["rows"]:
            row.update(artifact_extra)
    return req


def _isolation_count(req):
    request = load_replay_request(req)
    _, _, window_info, exclusions = build_replay_envelope(request, T1)
    return window_info, exclusions


def test_positive_signed_publication_date_admits():
    win = _returns_window()
    ex_day = win[30]
    # publication strictly before ex_date: the signed row's day-level date
    # feeds known_at; the strict-earlier check passes and the security is
    # admitted - the leak is closed through the consumer verbatim.
    pub = win[29]
    req = _envelope_req(
        ex_day,
        {"source_publication_date": pub},
        [_action_no_fallback("600000", ex_day, cash="0.116")],
    )
    window_info, _ = _isolation_count(req)
    assert window_info["coverage_isolated"] == 0
    assert window_info["delivered"]["600000"]["entry_eligible"] is True


def _raw_impl_action(code, ex_date, cash="0.116", announced_at=None):
    # Raw H1 IMPLEMENTED action row in the real envelope shape.  Rows in this
    # shape go through the SIGNED projection path (terms + known_at derived
    # from the verified catalogue first, raw announced_at as the unsigned
    # fallback); the feature-shape rows of the r5 fixtures pass through
    # verbatim and cannot exercise the publication-date seam at all.
    return {
        "security_code": code,
        "action_status": "IMPLEMENTED",
        "action_type": "CASH_DIVIDEND",
        "ex_date": ex_date,
        "announced_at": announced_at,
        "terms": {
            "CASH_AMOUNT_PER_SHARE": {"amount_per_share": cash},
        },
    }


def _action_no_fallback(code, ex_date, cash="0.116"):
    # The real-data cut-off shape: the corrected IMPLEMENTED raw row carries
    # announced_at null - the unsigned fallback chain cannot supply a
    # business day either (000060 corrected row + the two xshe admission-hold
    # rows all share this shape in the sealed evidence).
    return _raw_impl_action(code, ex_date, cash=cash, announced_at=None)


def test_missing_day_isolation_not_weakened():
    win = _returns_window()
    ex_day = win[30]
    # no publication field anywhere and the raw fallback cut off
    # (announced_at null): the strict-earlier check cannot prove knowledge -
    # the security isolates exactly as before the fix.
    req = _envelope_req(ex_day, {}, [_action_no_fallback("600000", ex_day, cash="0.116")])
    window_info, exclusions = _isolation_count(req)
    assert window_info["coverage_isolated"] == 1
    assert any(e["reason"] == "replay_action_coverage_unknown" for e in exclusions)


def test_same_day_publication_rejected_strictly():
    win = _returns_window()
    ex_day = win[30]
    # publication ON the ex date is not strictly before it - reject.
    req = _envelope_req(
        ex_day,
        {"source_publication_date": ex_day},
        [_action_no_fallback("600000", ex_day, cash="0.116")],
    )
    window_info, _ = _isolation_count(req)
    assert window_info["coverage_isolated"] == 1


def test_later_publication_rejected():
    win = _returns_window()
    ex_day = win[30]
    pub_later = win[31]
    req = _envelope_req(
        ex_day,
        {"source_publication_date": pub_later},
        [_action_no_fallback("600000", ex_day, cash="0.116")],
    )
    window_info, _ = _isolation_count(req)
    assert window_info["coverage_isolated"] == 1


# --- fullpool-evaluation-dev1-r1: notice_day (the P10 v3 terms-fixed wire key,
# mapped verbatim onto the consumer slot exactly as the formal consumption
# layer coverage_admission.load_v2_records already does) -----------------------


def test_notice_day_carried_and_normalized():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    ev["notice_day"] = "2026-08-20"
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert row["notice_day"] == "2026-08-20"
    assert row["source_publication_date"] == "2026-08-20"
    assert row["_source_publication_date_normalized_from"] == "notice_day"


def test_notice_day_yields_to_explicit_keys():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    ev["notice_day"] = "2026-08-20"
    ev["source_publication_date"] = "2026-08-19"
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert row["notice_day"] == "2026-08-20"
    assert row["source_publication_date"] == "2026-08-19"
    assert "_source_publication_date_normalized_from" not in row


def test_missing_day_still_not_invented_with_notice_day_key():
    ev = _syn_event(RETURNS_SESSIONS[30], cash="0.030000")
    out = _authority_with_event(ev)
    (row,) = _cat_rows(out)
    assert "notice_day" not in row
    assert "source_publication_date" not in row


def test_positive_notice_day_admits_through_envelope():
    win = _returns_window()
    ex_day = win[30]
    # the v3 wire shape: the ONLY publication evidence rides notice_day on
    # the signed artifact row.  Publication strictly before ex_date admits
    # the security - before this fix the whole security isolated.
    pub = win[29]
    req = _envelope_req(
        ex_day,
        {"notice_day": pub},
        [_action_no_fallback("600000", ex_day, cash="0.116")],
    )
    window_info, _ = _isolation_count(req)
    assert window_info["coverage_isolated"] == 0
    assert window_info["delivered"]["600000"]["entry_eligible"] is True


def test_same_day_notice_day_rejected_strictly():
    win = _returns_window()
    ex_day = win[30]
    # notice_day ON the ex date is not strictly before it: the strict
    # consumption judgment is unchanged and the security isolates.
    req = _envelope_req(
        ex_day,
        {"notice_day": ex_day},
        [_action_no_fallback("600000", ex_day, cash="0.116")],
    )
    window_info, _ = _isolation_count(req)
    assert window_info["coverage_isolated"] == 1


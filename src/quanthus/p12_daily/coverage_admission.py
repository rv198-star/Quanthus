"""Formal action-coverage admission: the versioned signed coverage input and
the consumption-layer derivation gate (round coverage-admission-fix-dev1-succ6-r1).

Authority chain: product ruling FORMAL-COVERAGE-ADMISSION-RULING.md (sha256
a4703401) + P11 consumption convention FORMAL-COVERAGE-CONSUMPTION-v1.md
(sha256 5fc6fba9 - the implementation caliber; where the start-report shape
and this convention differ, the convention wins and differences are registered).

The H1 fact envelope and its action rows are transported byte-verbatim and are
NEVER annotated or neutralized in this seam.  The formal evaluation entry
separately consumes a versioned signed coverage input.  Inside the P11
consumption layer the verified coverage DERIVES per-security admission and
input exclusions BEFORE CandidateDailyInput.adjustment_effective is generated,
repairing the daily_runner.py:763 inversion (raw-row presence can never prove
a negative - an empty action list, a B10 zero-hit and a factor value 1 all lack
the fields authoritative negative coverage requires).

event_state semantics fixed by the convention:
  verified_none  - authoritative negative coverage over the window; ONLY then
                   may the boundary-session adjustment flags derive False and
                   the 61-session raw-price returns compute;
  verified_event - a verified adjustment effective in the window: the original
                   corporate_action_boundary rule excludes the new entry (still
                   counted as coverage fact); terms project into the affected
                   returns segments per the original panel contract;
  unknown        - coverage or material absent;
  unresolved     - validity/time/version/three-key/window alignment failed.
Both unknown and unresolved derive new-entry non-admission with per-security
input_exclusions carrying the owed window/sessions and the original reason.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Mapping

from quanthus.shared.fact_contracts import FactError

COVERAGE_INPUT_SCHEMA = "p12.formal-coverage-input.v1"
COVERAGE_UNAVAILABLE = "coverage_input_unavailable"

# Venue identity dual-shape map (the warehouse venue_id hash <-> the exchange
# short name the H1 calendar rows carry).  The same canonical pairs the replay
# chain consumes via paper_replay._OCTOBER_VENUES - venue identity is a
# fixed warehouse fact, never derived.  The coverage artifact signs rows by
# warehouse hash; the H1 envelope calendar and securities carry the exchange
# short name; both name the same trading venue.
VENUE_EXCHANGE_TO_WAREHOUSE = {
    "SSE": "venue_bec59e31eb6bb28111a10d7e6d2c689f",
    "SZSE": "venue_8c0bd9088a0dc88f28e5e7fa8efdce87",
}
VENUE_WAREHOUSE_TO_EXCHANGE = {
    v: k for k, v in VENUE_EXCHANGE_TO_WAREHOUSE.items()
}


def venue_aliases(venue_id: str) -> frozenset:
    """Every admitted identity form of one venue (warehouse hash and exchange
    short name); an unknown venue aliases only itself, never widened."""
    out = {str(venue_id)}
    for short, warehouse in VENUE_EXCHANGE_TO_WAREHOUSE.items():
        if str(venue_id) in (short, warehouse):
            out.add(short)
            out.add(warehouse)
    return frozenset(out)


WINDOW_SCAN = "scan_two_session"
WINDOW_RETURNS = "returns_61_session"
VALID_WINDOWS = (WINDOW_SCAN, WINDOW_RETURNS)
STATE_VERIFIED_NONE = "verified_none"
STATE_VERIFIED_EVENT = "verified_event"
STATE_UNKNOWN = "unknown"
STATE_UNRESOLVED = "unresolved"
VERIFIED_STATES = {STATE_VERIFIED_NONE, STATE_VERIFIED_EVENT}
VALID_STATES = VERIFIED_STATES | {STATE_UNKNOWN, STATE_UNRESOLVED}

VERDICT_ADMITTED = "admitted"
VERDICT_ISOLATED = "isolated"

# input_exclusions reason family per the consumption convention: unknown for
# absent coverage/material, unresolved for alignment failures.  Each keeps the
# owed window/sessions and the original cause in detail.
REASON_UNKNOWN = "formal_action_coverage_unknown"
REASON_UNRESOLVED = "formal_action_coverage_unresolved"


def _fail(message: str) -> None:
    raise FactError(COVERAGE_UNAVAILABLE, message)


def _text(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail(label + " must be a non-empty string")
    return value


def _sha256(value: Any, label: str) -> str:
    body = _text(value, label)
    if body.startswith("sha256:"):
        body = body[7:]
    if len(body) != 64 or any(c not in "0123456789abcdef" for c in body.lower()):
        _fail(label + " is not a sha256 digest")
    return "sha256:" + body.lower()


def _isodate(value: Any, label: str) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    _fail(label + " must be an ISO date")
    raise AssertionError("unreachable")


def _isoinstant(value: Any, label: str) -> datetime:
    if isinstance(value, datetime):
        out = value
    elif isinstance(value, str):
        raw = value[:-1] + "+00:00" if value.endswith("Z") else value
        try:
            out = datetime.fromisoformat(raw)
        except ValueError:
            _fail(label + " must be an ISO datetime")
            raise AssertionError("unreachable")
    else:
        _fail(label + " must be an ISO datetime")
        raise AssertionError("unreachable")
    if out.tzinfo is None or out.tzinfo.utcoffset(out) is None:
        _fail(label + " must be timezone-aware")
    return out


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def canonical_digest(obj: Any) -> str:
    body = json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(body.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class WindowCoverage:
    """One security's coverage state for one purpose window."""

    window: str
    event_state: str  # verified_none | verified_event | unknown | unresolved
    sessions: tuple[dict[str, str], ...]  # ordered [{session_id, date}]
    events: tuple[dict[str, Any], ...]
    refs: tuple[dict[str, Any], ...]
    proven_at: datetime | None
    register_id: str
    negative_closure: Mapping[str, Any] | None
    pending: Mapping[str, Any] | None
    raw: Mapping[str, Any]


@dataclass(frozen=True)
class SecurityCoverage:
    security_code: str
    security_id: str
    listing_id: str
    venue_id: str
    windows: Mapping[str, WindowCoverage]


@dataclass(frozen=True)
class CoverageInput:
    schema_version: str
    signed_original: Mapping[str, Any]
    batch_binding: Mapping[str, Any]
    pool: Mapping[str, SecurityCoverage]
    input_sha256: str
    path: Path | None

    @property
    def batch_id(self) -> str:
        return str(self.batch_binding.get("batch_id") or "")

    @property
    def market_date(self) -> date:
        return self.batch_binding["market_date"]

    @property
    def decision_cutoff(self) -> datetime:
        return self.batch_binding["decision_cutoff"]


def load_coverage_input(path: Path) -> CoverageInput:
    """Strict-load one versioned coverage input artifact; fail-closed on any defect."""
    path = Path(path)
    if not path.is_file():
        _fail("coverage input file does not exist: " + str(path))
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        _fail("coverage input is not parseable JSON: " + str(exc))
    return parse_coverage_input(doc, path=path, input_sha256=sha256_file(path))


def parse_coverage_input(
    doc: Mapping[str, Any], *, path: Path | None, input_sha256: str
) -> CoverageInput:
    """Validate the artifact structure per the consumption convention v1."""
    if not isinstance(doc, Mapping):
        _fail("coverage input root must be an object")
    if doc.get("schema_version") != COVERAGE_INPUT_SCHEMA:
        _fail(
            "schema_version must be " + COVERAGE_INPUT_SCHEMA + ", got "
            + repr(doc.get("schema_version"))
        )
    signed = doc.get("signed_original")
    if not isinstance(signed, Mapping):
        _fail("signed_original must be an object")
    for key in ("coverage_id", "signer", "signed_version", "original_sha256"):
        _text(signed.get(key), "signed_original." + key)
    _sha256(signed["original_sha256"], "signed_original.original_sha256")
    binding_raw = doc.get("batch_binding")
    if not isinstance(binding_raw, Mapping):
        _fail("batch_binding must be an object")
    binding = dict(binding_raw)
    binding["batch_id"] = _text(binding.get("batch_id"), "batch_binding.batch_id")
    binding["market_date"] = _isodate(
        binding.get("market_date"), "batch_binding.market_date"
    )
    binding["decision_cutoff"] = _isoinstant(
        binding.get("decision_cutoff"), "batch_binding.decision_cutoff"
    )
    _sha256(binding.get("pool_sha256"), "batch_binding.pool_sha256")
    h1 = binding.get("h1")
    if not isinstance(h1, Mapping):
        _fail("batch_binding.h1 must be an object")
    # The run-time verifiable H1 input identity: the core manifest the runner
    # actually qualifies (snapshot.core_manifest_sha256).  A deeper parent-base
    # identity rides informational-only when supplied.
    _sha256(h1.get("core_manifest_sha256"), "batch_binding.h1.core_manifest_sha256")
    for key in ("source_id", "source_version"):
        _text(h1.get(key), "batch_binding.h1." + key)
    raw_pool = doc.get("pool")
    if not isinstance(raw_pool, list):
        _fail("pool must be a list of per-security coverage records")
    pool: dict[str, SecurityCoverage] = {}
    for index, row in enumerate(raw_pool):
        label = "pool[%d]" % index
        if not isinstance(row, Mapping):
            _fail(label + " must be an object")
        code = _text(row.get("security_code"), label + ".security_code")
        sid = _text(row.get("security_id"), label + ".security_id")
        lid = _text(row.get("listing_id"), label + ".listing_id")
        vid = _text(row.get("venue_id"), label + ".venue_id")
        raw_windows = row.get("windows")
        if not isinstance(raw_windows, Mapping):
            _fail(label + ".windows must be an object keyed by window name")
        windows: dict[str, WindowCoverage] = {}
        for wname in VALID_WINDOWS:
            wdoc = raw_windows.get(wname)
            # An absent window record is legitimate unknown coverage - the
            # derivation isolates; it is never a parse failure.
            if wdoc is None:
                continue
            wl = label + ".windows." + wname
            if not isinstance(wdoc, Mapping):
                _fail(wl + " must be an object")
            state = _text(wdoc.get("event_state"), wl + ".event_state")
            if state not in VALID_STATES:
                _fail(wl + ".event_state " + repr(state) + " is not a valid state")
            sessions = []
            for si, srow in enumerate(wdoc.get("sessions") or ()):
                if isinstance(srow, Mapping):
                    sessions.append(
                        {
                            "session_id": str(srow.get("session_id") or ""),
                            "date": str(srow.get("date") or ""),
                        }
                    )
                else:
                    _fail(wl + ".sessions[%d] must be an object" % si)
            events = tuple(
                dict(e) for e in (wdoc.get("events") or ()) if isinstance(e, Mapping)
            )
            refs = tuple(
                dict(r) for r in (wdoc.get("refs") or ()) if isinstance(r, Mapping)
            )
            if state == STATE_VERIFIED_NONE and events:
                _fail(wl + " declares verified_none but carries events")
            proven_raw = wdoc.get("proven_at")
            proven_at = (
                _isoinstant(proven_raw, wl + ".proven_at")
                if proven_raw is not None
                else None
            )
            if state in VERIFIED_STATES and proven_at is None:
                _fail(wl + " verified state requires proven_at evidence")
            register_id = str(wdoc.get("register_id") or "")
            if state in VERIFIED_STATES and not register_id:
                _fail(wl + " verified state requires register_id")
            windows[wname] = WindowCoverage(
                window=wname,
                event_state=state,
                sessions=tuple(sessions),
                events=events,
                refs=refs,
                proven_at=proven_at,
                register_id=register_id,
                negative_closure=(
                    dict(wdoc["negative_closure"])
                    if isinstance(wdoc.get("negative_closure"), Mapping)
                    else None
                ),
                pending=(
                    dict(wdoc["pending"])
                    if isinstance(wdoc.get("pending"), Mapping)
                    else None
                ),
                raw=dict(wdoc),
            )
        if code in pool:
            _fail(label + " duplicates security_code " + code)
        pool[code] = SecurityCoverage(
            security_code=code,
            security_id=sid,
            listing_id=lid,
            venue_id=vid,
            windows=windows,
        )
    if not pool:
        _fail("pool must carry at least one security coverage record")
    return CoverageInput(
        schema_version=COVERAGE_INPUT_SCHEMA,
        signed_original=dict(signed),
        batch_binding=binding,
        pool=pool,
        input_sha256=input_sha256,
        path=path,
    )


def _sessions_iso(win: WindowCoverage) -> tuple[str, ...]:
    return tuple(s["date"] for s in win.sessions)


def window_cause_text(win: WindowCoverage) -> str:
    """Typed per-security cause text for one unknown/unresolved window.

    Launch-intervention coverage v2 (P11 delivery b83c1d50): the unknown
    state carries ITS distinct causes verbatim - factor gaps or caliber
    conflicts, undecidable P1 exceptions, roster/warehouse conflicts and
    missing terms/time material are NEVER flattened into one opaque
    'material absent'.  The v1 parse layer already preserves the window's
    ``pending`` object verbatim; this helper renders the typed problem list
    the P10 v2 records carry under pending.problems[] (and falls back to the
    v1 missing/pending text when the artifact supplies no typed entries).
    """
    pending = win.pending if isinstance(win.pending, Mapping) else {}
    problems = pending.get("problems")
    parts: list[str] = []
    if isinstance(problems, (list, tuple)):
        for item in problems:
            if not isinstance(item, Mapping):
                continue
            ptype = str(item.get("type") or "").strip()
            pdetail = str(item.get("detail") or "").strip()
            if ptype:
                parts.append(ptype + (": " + pdetail if pdetail else ""))
    if parts:
        return "; ".join(parts)
    missing = str(pending.get("missing") or "").strip()
    if missing:
        return missing
    return "material absent"

# --- H1 raw action-row normalization (original-clause route) ----------------
#
# ---------------------------------------------------------------------------
# Round fullpool-evaluation-dev1-r1 / SMOKE-F11-DECISION (sha256 6e433cfb):
# the F11 corporate-action input is projected FROM the same signed coverage
# artifact the admission layer consumes - one source, two shapes, so the
# coverage admission and the F11 gate can never disagree.  P10 daily coverage
# feeds both consumption points after the 8790 first release (handover
# semantics frozen here).  The projection never derives an
# effective_adjustment_factor: reconstituting the factor is a consumer-side
# computation the ruling explicitly forbids - the factor path stays
# manifest-verbatim only.


def project_corporate_actions_from_coverage(cov: "CoverageInput") -> dict:
    """Project the per-security F11 corporate-action facts out of one parsed
    signed coverage input.

    Returns a dict with key per_security mapping each pool security code to
    its field shape, plus the provenance binding.  Per security:

    * verified_event (either window): the declared terms map onto the
      per-field shape verbatim - cash_dividend_per_share is the event
      pre-tax per-share cash, bonus_share_ratio is bonus+transfer combined
      once (the gate single dilution ratio), exceptions stays empty (the
      signed v3 artifact carries no exception rows - absent evidence is
      never invented).  Multiple events or two windows carrying the same
      event dedupe on identical terms; conflicting numeric terms make the
      security projection unknown (never a silent pick);
    * verified_none on both windows: explicit zero-event shape
      (0.00/0.00/[]) - the signed negative is evidence, not a default;
    * unknown/unresolved/absent windows: the security carries state unknown
      and NO fields - the F11 gate refuses it exactly as the original gate
      refused unqualified input.
    """
    from decimal import Decimal

    def _dec_text(value):
        if value is None:
            return None
        try:
            parsed = Decimal(str(value))
        except Exception:
            return None
        return format(parsed, "f")

    per_security: dict = {}
    unmapped_unknown = 0
    unmapped_conflict = 0
    for code, entry in sorted(cov.pool.items()):
        states = {
            wname: (
                entry.windows.get(wname).event_state
                if entry.windows.get(wname) is not None
                else STATE_UNKNOWN
            )
            for wname in VALID_WINDOWS
        }
        if any(s not in VERIFIED_STATES for s in states.values()):
            # SMOKE-F11-DECISION verbatim: unknown is NOT MAPPED (不映射) -
            # its refusal rides the admission layer's per-security isolation
            # (formal_action_coverage_unknown) exactly as before the projection
            # existed (照拒).  Unmapped securities are counted, never listed
            # with fabricated zero-event shapes.
            unmapped_unknown += 1
            continue
        cash_values: set = set()
        bonus_values: set = set()
        saw_event = False
        corrupt = False
        for wname in VALID_WINDOWS:
            win = entry.windows.get(wname)
            if win is None or win.event_state != STATE_VERIFIED_EVENT:
                continue
            for event in win.events:
                saw_event = True
                cash = None
                for key in (
                    "cash_gross_per_share",
                    "cash_dividend_per_share_gross",
                    "cash_dividend_per_share",
                ):
                    if event.get(key) is not None:
                        cash = _dec_text(event.get(key))
                        break
                bonus = _dec_text(event.get("bonus_share_ratio"))
                transfer = _dec_text(event.get("transfer_share_ratio"))
                if cash is None or bonus is None or transfer is None:
                    corrupt = True
                    continue
                combined = format(Decimal(bonus) + Decimal(transfer), "f")
                cash_values.add(cash)
                bonus_values.add(combined)
        if corrupt or len(cash_values) > 1 or len(bonus_values) > 1:
            # Conflicting or unparseable signed terms are a corrupt input -
            # never silently picked AND never projected as fact.  Like the
            # unknown case the security stays unmapped (the admission layer
            # owns its refusal); the count surfaces in provenance stats.
            unmapped_conflict += 1
            continue
        if not saw_event:
            per_security[code] = {
                "state": "verified_none",
                "windows": states,
                "cash_dividend_per_share": "0.00",
                "bonus_share_ratio": "0.00",
                "exceptions": [],
            }
            continue
        per_security[code] = {
            "state": "verified_event",
            "windows": states,
            "cash_dividend_per_share": sorted(cash_values)[0],
            "bonus_share_ratio": sorted(bonus_values)[0],
            "exceptions": [],
        }
    return {
        "per_security": per_security,
        "provenance": "d2_signed_coverage_projection",
        "batch_id": cov.batch_id,
        "input_sha256": cov.input_sha256,
        "projection_stats": {
            "pool_size": len(cov.pool),
            "mapped": len(per_security),
            "unmapped_unknown": unmapped_unknown,
            "unmapped_conflict": unmapped_conflict,
        },
    }


# The H1 envelope transports the warehouse dwd_corporate_action rows verbatim
# (ruling a4703401: original rows pass byte-identical, never annotated or
# neutralized).  The P11 consumption layer owns the panel-only projection of
# those rows into the normalized feature-action shape
# (security_code/effective_date/cash_dividend_per_share/bonus_share_ratio/
# known_at) - the consumption convention v1 internal view explicitly carries
# "verified action projection for this panel only".  This module owns the
# single shared normalization the derivation layer (window conflict and event
# matching) and the parse-level projection both consume; the semantics mirror
# the October as-observed projection's original-clause mechanics
# (project_signed_actions) without its replay-scoped signed-register lookup.


def row_effective_date(row: Mapping[str, Any]) -> str | None:
    """The effective (ex) date of one H1 raw action row as an ISO string."""
    if not isinstance(row, Mapping):
        return None
    value = row.get("ex_date")
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()[:10]
    return None


def is_implemented(row: Mapping[str, Any]) -> bool:
    return str(row.get("action_status") or "") == "IMPLEMENTED"


def _term_decimal(term: Any) -> Any:
    """Numeric content of one raw term cell (amount first, else ratio)."""
    from decimal import Decimal, InvalidOperation

    if not isinstance(term, Mapping):
        return None
    value = term.get("amount_per_share")
    if value is not None and str(value) != "":
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
    num, den = term.get("ratio_numerator"), term.get("ratio_denominator")
    if num is None or den is None or str(num) == "" or str(den) == "":
        return None
    try:
        d = Decimal(str(den))
        if d == 0:
            return None
        return Decimal(str(num)) / d
    except (InvalidOperation, ValueError):
        return None


def raw_row_terms(row: Mapping[str, Any]) -> tuple[Any, Any]:
    """(cash_per_share, bonus_share_ratio_incl_transfer) for one raw row.

    Original-clause semantics (consumption convention v1): pre-tax cash per
    share, bonus and transfer shares per original share summed once; no unit
    recomputation, no per-10 conversion - the warehouse row's own typed terms
    carry the original precision verbatim.
    """
    terms = row.get("terms")
    if not isinstance(terms, Mapping):
        return None, None
    cash = _term_decimal(terms.get("CASH_AMOUNT_PER_SHARE"))
    shares = [x for x in (
        _term_decimal(terms.get("BONUS_SHARES_PER_SHARE")),
        _term_decimal(terms.get("TRANSFER_SHARES_PER_SHARE")),
    ) if x is not None]
    bonus = sum(shares) if shares else None
    return cash, bonus


def _signed_event_publication(event: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """(iso-day, source key) of one signed coverage event's day-level publication.

    Round oct09-r4-pubdate-wiring-dev1-succ6-r1 (product ruling 66490ea4): the
    admitted publication carriers are the member's ``source_publication_date``
    or an original-artifact-bound ``disclosure_date_label`` - day precision
    only, normalized verbatim to the ISO day.  Anything else (minute-bearing
    content, a malformed day, an absent key) is NOT a signed publication date
    and yields (None, None) so the caller treats the event as unsigned for
    this purpose.  Minute-precision clocks are never synthesized.
    """
    if not isinstance(event, Mapping):
        return None, None
    for key in ("source_publication_date", "disclosure_date_label"):
        value = event.get(key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        day = text[:10]
        if len(day) != 10 or day[4] != "-" or day[7] != "-":
            continue
        try:
            date.fromisoformat(day)
        except ValueError:
            continue
        tail = text[10:].strip()
        if tail and tail not in ("00:00:00", "T00:00:00", "T00:00:00Z", "00:00:00Z"):
            continue
        return day, key
    return None, None


def _signed_event_effective(event: Mapping[str, Any]) -> str | None:
    """Effective day of one signed coverage event (effective_date first, then ex_date)."""
    if not isinstance(event, Mapping):
        return None
    for key in ("effective_date", "ex_date"):
        value = event.get(key)
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str) and value.strip():
            return value.strip()[:10]
    return None


def _event_terms_match(event: Mapping[str, Any], cash, bonus) -> bool:
    """Same implementation terms: signed gross-cash/bonus/transfer vs the row's
    original typed terms.  An event declaring no comparable term keys is not a
    terms contradiction - binding uniqueness then rides on the effective date
    (already matched one-to-one by derive_admission)."""
    if not isinstance(event, Mapping):
        return False
    from decimal import Decimal, InvalidOperation

    signed_cash = None
    for key in ("cash_gross_per_share", "cash_dividend_per_share_gross", "cash_dividend_per_share"):
        if event.get(key) is not None:
            try:
                signed_cash = Decimal(str(event.get(key)))
            except (InvalidOperation, ValueError):
                signed_cash = None
            break
    signed_bonus_total = None
    for key in ("bonus_share_ratio", "transfer_share_ratio"):
        if event.get(key) is not None:
            try:
                part = Decimal(str(event.get(key)))
            except (InvalidOperation, ValueError):
                continue
            signed_bonus_total = part if signed_bonus_total is None else signed_bonus_total + part
    checked = False
    if signed_cash is not None and cash is not None:
        checked = True
        if signed_cash != Decimal(str(cash)):
            return False
    if signed_bonus_total is not None and bonus is not None:
        checked = True
        if signed_bonus_total != Decimal(str(bonus)):
            return False
    return checked or (signed_cash is None and signed_bonus_total is None)


def signed_publication_override_map(
    cov_input,
    verdicts: Mapping[str, Any],
) -> dict[tuple[str, str], dict]:
    """(security_code, effective_date) -> signed day-level publication evidence.

    Round oct09-r4-pubdate-wiring-dev1-succ6-r1 (ruling 66490ea4 verbatim
    constraints): the override exists ONLY for a security whose coverage
    derivation ADMITTED it under the unchanged original gates, and only where
    exactly one verified event independently corresponds to the same
    implemented row - matched on the (security, effective_date) binding seam
    derive_admission already verifies.  A candidate event without a signed
    day-level publication date, several distinct candidates for one effective
    date, or a publication not strictly before the effective day all yield NO
    override for that date - the row then keeps the original projection and
    its own honest downstream failure (the ruling's refusal families are
    discharged here as absent overrides: the projection layer must never
    downgrade an admitted security into a wrong adjustment).
    """
    out: dict[tuple[str, str], dict] = {}
    if cov_input is None or not isinstance(verdicts, Mapping):
        return out
    for code, verdict in verdicts.items():
        if not isinstance(verdict, Mapping) or verdict.get("verdict") != VERDICT_ADMITTED:
            continue
        entry = cov_input.pool.get(str(code))
        if entry is None:
            continue
        candidates: dict[str, list] = {}
        for wname in VALID_WINDOWS:
            win = entry.windows.get(wname)
            if win is None or win.event_state != STATE_VERIFIED_EVENT:
                continue
            for event in win.events:
                eff = _signed_event_effective(event)
                if not eff:
                    continue
                pub, source_key = _signed_event_publication(event)
                candidates.setdefault(eff, []).append(
                    {
                        "publication_date": pub,
                        "source_key": source_key,
                        "event": event,
                        "window": wname,
                    }
                )
        for eff, items in candidates.items():
            usable = []
            seen_pub: set[str] = set()
            invalid = False
            for item in items:
                if item["publication_date"] is None:
                    continue
                if item["publication_date"] >= eff:
                    invalid = True
                    continue
                if item["publication_date"] in seen_pub:
                    continue
                seen_pub.add(item["publication_date"])
                usable.append(item)
            if invalid or len(usable) != 1:
                continue
            chosen = usable[0]
            out[(str(code), eff)] = {
                "publication_date": chosen["publication_date"],
                "source_key": chosen["source_key"],
                "window": chosen["window"],
                "event": chosen["event"],
                "provenance": "signed_coverage_publication",
            }
    return out


def raw_row_known_date(row: Mapping[str, Any]) -> str | None:
    """The day-level source knowledge date of one raw row (announcement first,
    else the row's own knowledge_from); never a back-filled instant."""
    for key in ("announced_at", "knowledge_from"):
        value = row.get(key)
        if isinstance(value, datetime):
            return value.date().isoformat()
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str) and value.strip():
            return value.strip()[:10]
    return None


def raw_row_owner_conflicts(row: Mapping[str, Any], identity: Mapping[str, Any]) -> list[str]:
    """Named owner contradictions between one raw row and the envelope identity.

    A field the row leaves empty is unconstraining; a filled field that
    disagrees with the envelope security's identity is a contradiction (the
    read groups rows by security_id, so any contrary value is corrupt input).
    """
    conflicts = []
    for row_key, id_key in (("security_id", "security_id"), ("listing_id", "listing_id")):
        row_value, id_value = row.get(row_key), identity.get(id_key)
        if row_value is not None and id_value is not None and str(row_value) != str(id_value):
            conflicts.append(row_key)
    return conflicts


def action_rows_projectable(
    rows,
    *,
    identity: Mapping[str, Any],
    effective_window: frozenset[str] | None = None,
) -> str | None:
    """Fail-closed projectability check over a security's raw action rows.

    Returns None when every IMPLEMENTED row can honestly project into the
    panel feature shape, else the first named defect.  Only IMPLEMENTED rows
    are adjustments; NO_DISTRIBUTION/PROPOSED rows never project (they are
    consumed by the coverage semantics, not the panel).

    Round fullpool-evaluation-dev1-r1 fix1 (P11 disposition 1beaa95b item 1):
    when effective_window is supplied (ISO session strings of the security's
    signed scan/returns consumption windows), only rows whose effective date
    lies INSIDE the window are validated.  Rows certainly outside both
    windows - and therefore unable to affect the first-anchor baseline or any
    in-window adjacent return - stay in the H1 original verbatim and are
    excluded from consumption validation (002294's 2026-05-26 dividend rows
    are the canonical example).  Rows that cannot be located in or out of the
    window (missing/unparseable effective date) are NOT excludable and keep
    the original full validation; in-window conflicts stay hard refusals.
    """
    implemented = [r for r in rows or () if isinstance(r, Mapping) and is_implemented(r)]
    by_date: dict[str, int] = {}
    for row in implemented:
        eff = row_effective_date(row)
        if eff is not None and effective_window is not None and eff not in effective_window:
            # Certainly out-of-window: excluded from consumption validation
            # (and projection) - the original row is preserved in the H1
            # closure verbatim and never reaches the panel.
            continue
        if eff is None:
            return "implemented row %s lacks ex_date" % str(row.get("corporate_action_id") or "?")
        conflicts = raw_row_owner_conflicts(row, identity)
        if conflicts:
            return (
                "implemented row %s contradicts the envelope identity on %s"
                % (str(row.get("corporate_action_id") or "?"), ",".join(conflicts))
            )
        cash, bonus = raw_row_terms(row)
        if cash is None and bonus is None:
            return (
                "implemented row %s carries no resolvable original terms"
                % str(row.get("corporate_action_id") or "?")
            )
        if raw_row_known_date(row) is None:
            return (
                "implemented row %s carries no source knowledge date"
                % str(row.get("corporate_action_id") or "?")
            )
        by_date[eff] = by_date.get(eff, 0) + 1
    for eff, count in sorted(by_date.items()):
        if count > 1:
            return (
                "multiple distinct implemented rows share effective date %s - "
                "the multiplicity conflict cannot merge original terms" % eff
            )
    return None


def project_raw_action_rows(
    rows,
    *,
    identity: Mapping[str, Any],
    signed_publication: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
    effective_window: frozenset[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Panel-only projection of one security's H1 raw action rows.

    Row-level rules (original-clause route):
      * already feature-shaped rows pass through verbatim;
      * non-IMPLEMENTED raw rows never project (not adjustments);
      * each IMPLEMENTED raw row projects one feature row per ex_date with
        the row's own original terms at source precision; known_at is the
        day-level source knowledge date (announcement first);
      * projectability is checked by the caller first - rows reaching this
        projection have already passed action_rows_projectable.

    Round fullpool-evaluation-dev1-r1 fix1 (P11 disposition 1beaa95b item 1):
    when effective_window is supplied, IMPLEMENTED rows certainly outside the
    window are not projected at all (they cannot affect in-window adjacent
    returns and stay H1-verbatim).  Feature-shaped passthrough rows are
    already consumption-projected and keep their existing downstream
    filtering; they are never window-filtered here.
    """
    out: list[dict[str, Any]] = []
    feature_seen: set[tuple] = set()
    implemented: list[Mapping[str, Any]] = []
    for row in rows or ():
        if not isinstance(row, Mapping):
            continue
        if row.get("effective_date") is not None and row.get("action_status") is None:
            key = (
                str(row.get("security_code") or ""),
                str(row.get("effective_date") or ""),
                str(row.get("cash_dividend_per_share") or ""),
                str(row.get("bonus_share_ratio") or ""),
                str(row.get("known_at") or ""),
            )
            if key not in feature_seen:
                feature_seen.add(key)
                out.append(dict(row))
            continue
        if is_implemented(row):
            eff_pre = row_effective_date(row)
            if (
                eff_pre is not None
                and effective_window is not None
                and eff_pre not in effective_window
            ):
                continue
            implemented.append(row)
    implemented.sort(
        key=lambda r: (row_effective_date(r) or "", str(r.get("corporate_action_id") or ""))
    )
    code = str(identity.get("stock_code") or identity.get("listing_code") or "")
    for row in implemented:
        eff = row_effective_date(row)
        cash, bonus = raw_row_terms(row)
        known_at = raw_row_known_date(row)
        provenance = "h1_original_terms"
        signed_evidence = None
        # Round oct09-r4-pubdate-wiring-dev1-succ6-r1 (ruling 66490ea4): inside
        # the admitted historical context only, an IMPLEMENTED row whose own
        # announced_at is absent takes the signed day-level publication date
        # of the uniquely-corresponding verified event as its projection
        # known_at - the evidence was pre-verified against the coverage gates
        # (admission, unique binding and the strictly-before rule discharged
        # in signed_publication_override_map), and the implementation terms
        # are checked here when the event declares them.  A row carrying its
        # own announced_at is never overridden; a row without signed evidence
        # keeps the original extraction unchanged.
        if (
            signed_publication
            and not row.get("announced_at")
            and eff is not None
        ):
            candidate = signed_publication.get((code, eff))
            if (
                candidate is not None
                and _event_terms_match(candidate.get("event") or {}, cash, bonus)
            ):
                known_at = candidate["publication_date"]
                provenance = "signed_coverage_publication"
                signed_evidence = candidate
        projected = {
            "security_code": code,
            "effective_date": eff,
            "cash_dividend_per_share": str(cash) if cash is not None else "0",
            "bonus_share_ratio": str(bonus) if bonus is not None else "0",
            "known_at": known_at,
            "projection_provenance": provenance,
            "corporate_action_id": str(row.get("corporate_action_id") or ""),
            "action_status": "IMPLEMENTED",
        }
        if signed_evidence is not None:
            projected["signed_publication_evidence"] = {
                "publication_date": signed_evidence["publication_date"],
                "source_key": signed_evidence["source_key"],
                "window": signed_evidence["window"],
            }
        out.append(projected)
    return tuple(out)


def verify_binding(
    cov: CoverageInput,
    *,
    market_date: date,
    decision_cutoff: datetime,
    core_manifest_sha256: str,
    venue_open_sessions: Mapping[str, tuple[date, ...]],
) -> dict[str, list[str]]:
    """Bind the input to THIS run context; shared defects refuse fail-closed.

    venue_open_sessions maps venue_id -> the authoritative open-session tuple
    the same H1 calendar rows carry.  The scan window must be exactly [T-1, T]
    and the returns window exactly the contiguous 61 open sessions ending at T
    for each security's own venue.

    Addendum-1 item 2 (P11 disposition 098b9888 item 5, consumption
    convention v1): SHARED binding defects (batch identity, cutoff, Core
    manifest, venue calendar authority absent or T not an open session for a
    covered venue) keep the whole-batch refusal unchanged.  A window content
    mismatch that IS attributable to one pool security (the mismatching
    verified record's three keys resolve to a determined pool member and the
    rest of the binding is intact) is NOT a batch defect - it is returned
    here as a per-security window defect list, and derive_admission isolates
    that security as formal_action_coverage_unresolved while qualified
    neighbours and independent qualified holdings keep the original path.
    An unattributable window anomaly (defects that cannot be ascribed to one
    security or a structural calendar inconsistency) stays a batch refusal.
    """
    if cov.market_date != market_date:
        _fail(
            "coverage input market_date " + cov.market_date.isoformat()
            + " != run market_date " + market_date.isoformat()
        )
    if cov.decision_cutoff != decision_cutoff:
        _fail(
            "coverage input decision_cutoff " + cov.decision_cutoff.isoformat()
            + " != run decision_cutoff " + decision_cutoff.isoformat()
        )
    declared = str(cov.batch_binding["h1"].get("core_manifest_sha256") or "")
    if declared != str(core_manifest_sha256):
        _fail(
            "coverage input h1 core_manifest_sha256 mismatch: "
            + declared[:26] + "… != run snapshot " + str(core_manifest_sha256)[:26] + "…"
        )
    window_defects: dict[str, list[str]] = {}
    for code, sec in cov.pool.items():
        opens = ()
        for alias in venue_aliases(sec.venue_id):
            cand = tuple(venue_open_sessions.get(alias) or ())
            if cand:
                opens = cand
                break
        if market_date not in opens:
            _fail(
                "run market_date " + market_date.isoformat()
                + " is not an authoritative open session for venue " + sec.venue_id
                + " (security " + code + ")"
            )
        idx = opens.index(market_date)
        scan = sec.windows.get(WINDOW_SCAN)
        if scan is not None and scan.event_state in VERIFIED_STATES:
            if idx < 1:
                # No T-1 session exists at all for this venue: a structural
                # calendar anomaly the window cannot honestly compare
                # against - unattributable ambiguity, batch refusal.
                _fail("no T-1 open session exists for " + code)
            expected = (opens[idx - 1].isoformat(), market_date.isoformat())
            if _sessions_iso(scan) != expected:
                # Attributable per-security window mismatch: the verified
                # scan window for THIS pool security disagrees with the
                # authoritative calendar - degrade to a per-security
                # unresolved isolation downstream, never a batch block.
                window_defects.setdefault(code, []).append(
                    code + " scan window " + repr(_sessions_iso(scan))
                    + " != authoritative " + repr(expected)
                )
        returns = sec.windows.get(WINDOW_RETURNS)
        if returns is not None and returns.event_state in VERIFIED_STATES:
            start = max(0, idx - 60)
            expected_r = tuple(d.isoformat() for d in opens[start : idx + 1])
            if _sessions_iso(returns) != expected_r:
                window_defects.setdefault(code, []).append(
                    code + " returns window does not match the authoritative "
                    "contiguous 61 open sessions ending at T"
                )
    return window_defects


def derive_admission(
    cov: CoverageInput,
    *,
    envelope_securities,
    market_date: date,
    window_defects: Mapping[str, list[str]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Per-security consumption verdicts: admitted or isolated(reason, detail).

    Derivation per the consumption convention v1:

    * absent pool membership, absent window record, unknown/unresolved state,
      or proven_at after the decision cutoff all derive non-admission with
      formal_action_coverage_unknown (absent material) or
      formal_action_coverage_unresolved (alignment failure) respectively;
    * verified_none windows whose window contains an H1 raw action row with
      an effective date inside that same window are a conflict - the signed
      negative and the raw positive disagree, so the security isolates as
      unresolved (evidence preserved verbatim, never silently resolved);
    * verified_event windows need each verified effective event matched by an
      H1 raw row on the same effective date; a mismatch isolates as
      unresolved.  Matching rows keep the security ADMITTED - the original
      corporate_action_boundary scan rule then fires on the real rows, per
      the ruling's behavior semantics;
    * three-key identity mismatch against the envelope security isolates as
      unresolved;
    * admission requires BOTH windows verified (scan_two_session and
      returns_61_session): unproven returns coverage silently corrupts the
      total_return_index the panel consumes, so it gates identically.
    """
    out: dict[str, dict[str, Any]] = {}
    cutoff = cov.decision_cutoff
    for sec in envelope_securities:
        ident = sec.get("identity") if isinstance(sec, Mapping) else None
        if not isinstance(ident, Mapping):
            continue
        code = str(ident.get("listing_code") or ident.get("security_code") or "")
        if not code:
            continue
        entry = cov.pool.get(code)
        verdict_base = {
            "security_code": code,
            "three_keys": {
                "security_id": str(ident.get("security_id") or ""),
                "listing_id": str(ident.get("listing_id") or ""),
                "venue_id": str(ident.get("venue_id") or ""),
            },
            "route": "terms",
        }
        if entry is None:
            out[code] = {
                **verdict_base,
                "verdict": VERDICT_ISOLATED,
                "reason": REASON_UNKNOWN,
                "detail": "security absent from the signed coverage pool",
                "windows": {},
                "scope": "per_security",
            }
            continue
        mismatch = [
            key for key in ("security_id", "listing_id")
            if str(getattr(entry, key)) != str(ident.get(key) or "")
        ]
        # venue identity admits both warehouse forms verbatim (hash and
        # exchange short name) - same trading venue, dual-keyed evidence.
        if str(entry.venue_id) != str(ident.get("venue_id") or "") and not (
            venue_aliases(str(entry.venue_id)) & venue_aliases(str(ident.get("venue_id") or ""))
        ):
            mismatch.append("venue_id")
        window_reports: dict[str, dict[str, Any]] = {}
        isolation = None
        # Addendum-1 item 2: an attributable verified-window mismatch found
        # at binding isolates THIS security (its three keys already recorded
        # on the verdict for the receipt trace) - the qualified neighbours
        # keep the original path; only unattributable anomalies stayed batch.
        # The binding-layer defect is the more precise cause, so it takes
        # precedence over per-window state-level isolation reasons.
        if window_defects and code in window_defects:
            isolation = (
                REASON_UNRESOLVED,
                "verified window mismatch against the authoritative calendar: "
                + " | ".join(window_defects[code]),
            )
        for wname in VALID_WINDOWS:
            win = entry.windows.get(wname)
            if win is None:
                window_reports[wname] = {"event_state": STATE_UNKNOWN, "refs": ()}
                if isolation is None:
                    isolation = (REASON_UNKNOWN, wname + " coverage record absent")
                continue
            report = {
                "event_state": win.event_state,
                "register_id": win.register_id,
                "refs": [
                    {
                        "member": str(r.get("member") or ""),
                        "row_ref": str(r.get("row_ref") or ""),
                        "sha256": str(r.get("sha256") or ""),
                    }
                    for r in win.refs
                ],
            }
            window_reports[wname] = report
            if win.event_state in (STATE_UNKNOWN, STATE_UNRESOLVED):
                if isolation is None:
                    isolation = (
                        REASON_UNKNOWN
                        if win.event_state == STATE_UNKNOWN
                        else REASON_UNRESOLVED,
                        wname + " event_state " + win.event_state
                        + " (" + window_cause_text(win) + ")",
                    )
                continue
            if win.proven_at is not None and win.proven_at > cutoff:
                if isolation is None:
                    isolation = (
                        REASON_UNKNOWN,
                        wname + " proven_at " + win.proven_at.isoformat()
                        + " after decision_cutoff " + cutoff.isoformat()
                        + " - unusable at this cutoff",
                    )
                continue
            raw_actions = sec.get("actions") or ()
            window_dates = set(_sessions_iso(win))
            # Raw-row effective dates: implemented rows key on ex_date (the
            # original adjustment date); already feature-shaped rows key on
            # effective_date.  Both normalize here - a bare actions[] list,
            # a B10 zero-hit and a factor value 1 never produce either.
            def _row_eff(a):
                if not isinstance(a, Mapping):
                    return ""
                if a.get("effective_date") is not None:
                    value = a.get("effective_date")
                    if isinstance(value, datetime):
                        value = value.date()
                    if isinstance(value, date):
                        return value.isoformat()
                    return str(value)[:10]
                if is_implemented(a):
                    return row_effective_date(a) or ""
                return ""

            if win.event_state == STATE_VERIFIED_NONE:
                conflicting = [
                    _row_eff(a)
                    for a in raw_actions
                    if _row_eff(a) and _row_eff(a) in window_dates
                ]
                if conflicting and isolation is None:
                    isolation = (
                        REASON_UNRESOLVED,
                        wname + " verified_none conflicts with H1 raw action rows effective in-window: "
                        + ",".join(sorted(set(conflicting))[:3]),
                    )
            elif win.event_state == STATE_VERIFIED_EVENT:
                for event in win.events:
                    eff = str(event.get("effective_date") or "")
                    matched = any(
                        _row_eff(a) == eff and eff
                        for a in raw_actions
                    )
                    if (not eff or not matched) and isolation is None:
                        isolation = (
                            REASON_UNRESOLVED,
                            wname + " verified event effective " + (eff or "?")
                            + " has no matching H1 raw action row",
                        )
                    elif eff and eff not in window_dates and isolation is None:
                        isolation = (
                            REASON_UNRESOLVED,
                            wname + " verified event effective " + eff
                            + " lies outside the declared window sessions",
                        )
        if isolation is None:
            # Projectability is verified for ADMITTED securities only: an
            # isolated security never reaches construction, so its raw rows
            # need no shape judgment here.  An admitted security whose
            # implemented rows cannot honestly project (missing ex_date or
            # terms, owner contradiction, same-date multiplicity) would
            # corrupt the returns or lose the boundary evidence - isolate it
            # as unresolved with the exact defect, never a silent drop.
            defect = action_rows_projectable(raw_actions, identity=ident)
            if defect is not None:
                isolation = (
                    REASON_UNRESOLVED,
                    "H1 raw action rows cannot project to the original-clause terms: " + defect,
                )
        if mismatch and isolation is None:
            isolation = (
                REASON_UNRESOLVED,
                "coverage three-key identity mismatch on " + ",".join(mismatch),
            )
        if isolation is not None:
            out[code] = {
                **verdict_base,
                "verdict": VERDICT_ISOLATED,
                "reason": isolation[0],
                "detail": isolation[1],
                "windows": window_reports,
                "scope": "per_security",
            }
        else:
            out[code] = {
                **verdict_base,
                "verdict": VERDICT_ADMITTED,
                "reason": None,
                "detail": None,
                "windows": window_reports,
                "scope": None,
            }
    return out


def coverage_closure_evidence(
    cov: CoverageInput,
    verdicts: Mapping[str, Any],
    *,
    h1_envelope_sha256: str | None = None,
    h1_injection_coverage_sha256: str | None = None,
    run_id: str = "",
) -> dict[str, Any]:
    """The consumption-evidence block bound inside source_closure: the actual
    coverage adopted this run plus per-security two-window verdicts."""
    counts: dict[str, int] = {}
    for verdict in verdicts.values():
        key = str(verdict.get("verdict") or "?") + ":" + str(verdict.get("reason") or "none")
        counts[key] = counts.get(key, 0) + 1
    return {
        "schema_version": cov.schema_version,
        "coverage_id": str(cov.signed_original.get("coverage_id") or ""),
        "signed_version": str(cov.signed_original.get("signed_version") or ""),
        "input_sha256": cov.input_sha256,
        "original_sha256": str(cov.signed_original.get("original_sha256") or ""),
        "pool_sha256": str(cov.batch_binding.get("pool_sha256") or ""),
        "batch_id": cov.batch_id,
        "market_date": cov.market_date.isoformat(),
        "decision_cutoff": cov.decision_cutoff.isoformat(),
        "h1_envelope_sha256": h1_envelope_sha256,
        "h1_injection_coverage_sha256": h1_injection_coverage_sha256,
        "run_id": run_id,
        "pool_size": len(cov.pool),
        "verdict_counts": counts,
        "verdicts": {
            code: {
                "verdict": v.get("verdict"),
                "reason": v.get("reason"),
                "detail": v.get("detail"),
                "three_keys": v.get("three_keys"),
                "route": v.get("route"),
                "windows": v.get("windows"),
                "entered_scan": v.get("entered_scan"),
            }
            for code, v in sorted(verdicts.items())
        },
        "verdicts_digest": canonical_digest(
            {
                code: {
                    "verdict": v.get("verdict"),
                    "reason": v.get("reason"),
                    "detail": v.get("detail"),
                }
                for code, v in sorted(verdicts.items())
            }
        ),
    }


# --- P10 v2 simulation-coverage consumption seam (launch-wiring round) -------
#
# Field-by-field authority: P11 launch-intervention delivery (sha256 b83c1d50,
# coverage convention v2) against the actual signed artifact
# D2-SIMULATION-COVERAGE-SIGNED.json (schema quanthus.p10.724.d2-simulation-
# coverage.signed.v1).  The v2 family is NOT byte-consumable as a v1 input:
# per-day records are separate gzip arrays with edge-compressed returns
# windows, the code key is `code` not `security_code`, unknown causes ride
# typed detail.problems[] entries, and no per-window proven clock exists.
# Per the dispatch the adaptation stays on the P10-outward binding shape:
# this composer turns the v2 records into the unchanged v1 artifact document
# the strict parse/registration/consumption chain already governs - the
# consumer semantics (verify_binding/derive_admission) are NOT modified.
#
# Honest-binding rules:
# * proven_at is a REQUIRED explicit parameter.  The v2 records carry no
#   per-window knowledge clock; the composing authority (P10-side binding)
#   must supply the evidence-derived clock it signs for.  The composer never
#   invents one and never copies the real signing instant into a historical
#   window - the derivation layer judges the value against the cutoff.
# * returns_window_edges are expanded against the authoritative venue open
#   sessions supplied by the caller (P10 signed frozen calendar or the same
#   H1 calendar rows); the consumer then re-verifies the expanded list
#   against its own envelope calendar authority - expansion that cannot be
#   made honestly (malformed edges, missing venue authority, end edge not
#   the market date) fails closed here.
# * rows flagged in_consumable_roster=False are the roster authority own
#   exclusion (warehouse-only rows outside the signed pool) and are dropped
#   from the composed pool with the count recorded in composition_stats;
#   rows without the flag compose verbatim.
# * notice_day maps to source_publication_date verbatim when present (the
#   strictly-before-effective judgment stays in the consumption layer, per
#   the oct09-r4 ruling); minute clocks are never synthesized.

V2_RECORD_SCHEMA_FAMILY = "quanthus.p10.724.d2-simulation-coverage"


def load_v2_records(path) -> list:
    """Read one P10 v2 per-day coverage record array (.json or .json.gz)."""
    import gzip
    path = Path(path)
    if not path.is_file():
        _fail("v2 coverage records file does not exist: " + str(path))
    try:
        if str(path).endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                text = fh.read()
        else:
            text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        _fail("v2 coverage records are not readable: " + str(exc))
    try:
        rows = json.loads(text)
    except json.JSONDecodeError as exc:
        _fail("v2 coverage records are not parseable JSON: " + str(exc))
    if not isinstance(rows, list):
        _fail("v2 coverage records must be a JSON array of per-security rows")
    return rows


def _v2_window_sessions(dates_iso):
    return [{"session_id": "ses-" + d, "date": d} for d in dates_iso]


def compose_v2_coverage_input(
    records,
    *,
    market_date: date,
    decision_cutoff: datetime,
    core_manifest_sha256: str,
    batch_id: str,
    venue_open_sessions,
    proven_at,
    coverage_id: str,
    signer: str,
    signed_version: str,
    original_sha256: str,
    original_location: str = "",
    pool_sha256: str | None = None,
    h1_source_id: str = "p10-daily-core-base24",
    h1_source_version: str = "daily-core-v1",
) -> dict:
    """Compose one v1 coverage-input artifact document from P10 v2 records.

    records: the per-day row array (load_v2_records output) for market_date.
    venue_open_sessions: venue_id -> authoritative open-session date tuple
    (the signed frozen calendar or the H1 envelope calendar rows) used ONLY
    to expand the edge-compressed returns windows; the consumer re-verifies
    the expansion against its own envelope authority at binding.
    Returns the v1 document; validate it through parse_coverage_input before
    registration (the strict schema stays the single gate).
    """
    if proven_at is None:
        _fail(
            "compose_v2_coverage_input requires an explicit evidence-derived "
            "proven_at - the v2 records carry no per-window knowledge clock "
            "and the composer never invents one",
        )
    proven_iso = (
        proven_at.isoformat() if isinstance(proven_at, datetime) else str(proven_at)
    )
    market_iso = market_date.isoformat()
    pool_rows: list = []
    dropped_roster = 0
    seen_codes: set = set()
    for index, rec in enumerate(records):
        label = f"v2.records[{index}]"
        if not isinstance(rec, Mapping):
            _fail(label + " must be an object")
        if str(rec.get("T") or "") != market_iso:
            _fail(
                label + " carries T " + repr(rec.get("T"))
                + " != the composed market_date " + market_iso
                + " - a mixed-day record file is a corrupt input",
            )
        if rec.get("in_consumable_roster") is False:
            dropped_roster += 1
            continue
        code = str(rec.get("code") or "").strip()
        if not code:
            _fail(label + " carries no security code")
        if code in seen_codes:
            _fail(label + " duplicates security code " + code)
        seen_codes.add(code)
        venue = str(rec.get("venue_id") or "")
        opens = tuple(venue_open_sessions.get(venue) or ())
        windows: dict = {}
        for wname, state_key, detail_key in (
            (WINDOW_SCAN, "scan_state", "scan_detail"),
            (WINDOW_RETURNS, "returns_state", "returns_detail"),
        ):
            state = str(rec.get(state_key) or "").strip()
            if not state:
                continue  # absent record = legitimate unknown coverage
            if state not in (STATE_VERIFIED_NONE, STATE_VERIFIED_EVENT, STATE_UNKNOWN):
                _fail(
                    label + "." + state_key + " " + repr(state)
                    + " is not a consumable v2 state",
                )
            detail = rec.get(detail_key)
            detail = dict(detail) if isinstance(detail, Mapping) else {}
            if wname == WINDOW_SCAN:
                scan_edges = rec.get("scan_window")
                if (
                    not isinstance(scan_edges, list)
                    or len(scan_edges) != 2
                    or any(not isinstance(x, str) for x in scan_edges)
                ):
                    _fail(label + ".scan_window must be a two-date list")
                sessions = _v2_window_sessions(scan_edges)
            else:
                edges = rec.get("returns_window_edges")
                if (
                    not isinstance(edges, list)
                    or len(edges) != 2
                    or any(not isinstance(x, str) for x in edges)
                ):
                    _fail(label + ".returns_window_edges must be a two-date list")
                if edges[1] != market_iso:
                    _fail(
                        label + ".returns_window_edges end " + repr(edges[1])
                        + " != the market date " + market_iso,
                    )
                if not opens:
                    _fail(
                        label + " venue " + repr(venue)
                        + " has no authoritative open sessions supplied - the "
                        "edge-compressed returns window cannot be expanded honestly",
                    )
                expanded = [
                    d.isoformat() for d in opens
                    if edges[0] <= d.isoformat() <= edges[1]
                ]
                if not expanded or expanded[0] != edges[0]:
                    _fail(
                        label + ".returns_window_edges start " + repr(edges[0])
                        + " is not an authoritative open session for venue " + venue,
                    )
                sessions = _v2_window_sessions(expanded)
            events_out = []
            for event in detail.get("events") or ():
                if not isinstance(event, Mapping):
                    continue
                mapped = dict(event)
                ex = str(event.get("ex_date") or "").strip()
                if ex and "effective_date" not in mapped:
                    mapped["effective_date"] = ex
                notice = event.get("notice_day")
                if isinstance(notice, str) and len(notice.strip()) >= 10:
                    day = notice.strip()[:10]
                    try:
                        date.fromisoformat(day)
                    except ValueError:
                        day = ""
                    if day and "source_publication_date" not in mapped:
                        mapped["source_publication_date"] = day
                # v3 terms-fixed shape: the event's consumption terms ride a
                # JSON-encoded string labeled 'b10 fields verbatim'.  The
                # consumption layer reads typed keys at the event level
                # (_event_terms_match), so the string is unpacked verbatim
                # onto event-level keys it does not already carry - never
                # recomputed.  An unparseable terms string on a verified
                # event is a corrupt input and fails closed.
                raw_terms = event.get("terms")
                if isinstance(raw_terms, str) and raw_terms.strip():
                    try:
                        unpacked = json.loads(raw_terms)
                    except json.JSONDecodeError as exc:
                        _fail(
                            label + " event terms string is not parseable JSON: "
                            + str(exc) + " - the verbatim consumption terms "
                            "cannot be unpacked honestly",
                        )
                    if isinstance(unpacked, Mapping):
                        for tkey, tvalue in unpacked.items():
                            if tkey not in mapped:
                                mapped[tkey] = tvalue
                events_out.append(mapped)
            win_doc: dict = {
                "event_state": state,
                "sessions": sessions,
                "events": events_out,
                "refs": [
                    {
                        "member": "v2/" + coverage_id + "/" + market_iso + "/" + code + "/" + wname,
                        "row_ref": wname + ":" + code + ":" + market_iso,
                        "sha256": str(original_sha256),
                    }
                ],
            }
            if state in VERIFIED_STATES:
                win_doc["register_id"] = coverage_id + "/" + market_iso + "/" + wname
                win_doc["proven_at"] = proven_iso
            else:
                pending: dict = {}
                problems = detail.get("problems")
                if isinstance(problems, list) and problems:
                    pending["problems"] = [
                        dict(p) for p in problems if isinstance(p, Mapping)
                    ]
                reason = str(detail.get("reason") or "").strip()
                if reason:
                    pending["missing"] = reason
                if not pending:
                    pending["missing"] = "coverage material absent (v2 record carries no detail)"
                win_doc["pending"] = pending
            windows[wname] = win_doc
        pool_rows.append(
            {
                "security_code": code,
                "security_id": str(rec.get("security_id") or ""),
                "listing_id": str(rec.get("listing_id") or ""),
                "venue_id": venue,
                "windows": windows,
            }
        )
    if not pool_rows:
        _fail("no consumable v2 records remain after roster filtering")
    doc = {
        "schema_version": COVERAGE_INPUT_SCHEMA,
        "signed_original": {
            "coverage_id": coverage_id,
            "signer": signer,
            "signed_version": signed_version,
            "original_location": original_location or ("v2://" + coverage_id + "/" + market_iso),
            "original_sha256": original_sha256,
            "member_register_version": signed_version,
            "revision_basis": "p10 v2 simulation-grade signed batch (as-observed)",
            "method_and_version": coverage_id,
            "v2_batch_family": V2_RECORD_SCHEMA_FAMILY,
        },
        "batch_binding": {
            "batch_id": batch_id,
            "market_date": market_iso,
            "decision_cutoff": decision_cutoff.isoformat()
            if isinstance(decision_cutoff, datetime) else str(decision_cutoff),
            "pool_sha256": pool_sha256 or canonical_digest(
                [r["security_code"] for r in pool_rows]
            ),
            "h1": {
                "core_manifest_sha256": core_manifest_sha256,
                "source_id": h1_source_id,
                "source_version": h1_source_version,
            },
        },
        "pool": pool_rows,
        "composition_stats": {
            "v2_record_count": len(records),
            "roster_excluded_count": dropped_roster,
            "pool_count": len(pool_rows),
        },
    }
    return doc

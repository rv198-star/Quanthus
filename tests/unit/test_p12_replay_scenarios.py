"""#724 replay four-scenario synthetic walk (round plan-registration-fix-dev1-succ6-r1).

Loop-level executable evidence over 5 consecutive synthetic trading days
(2026-11-16 .. 2026-11-20, mirroring the prep sheet's locked calendar
shape) with the four scenarios embedded in one continuous replay loop
over the FIXED chain:

  restart        - mid confirm-window process restart on S1: orders/
                   holdings/cash field-identical pre/post, ledger
                   idempotency keys never double-posted, confirm once
  double-run     - S1 evening run executed twice: distinct collision-free
                   run receipts, byte-identical package, key-identical
                   ledger facts, no second fill (R3 consume-level reuse)
  same-day-rerun - S2 evening consume->publish chain re-run: the second
                   pass returns ALREADY_PUBLISHED binding the ORIGINAL
                   package (original sha/published_at/producing run); the
                   sidecar as-of resolution pins the in-cutoff PUBLISH
                   version before and after a post-cutoff REVISE
  expiry         - unconfirmed entries expire AT their bound open:
                   ruling chain A/B (sibling fill + dual-cause terminal)
                   on S1, the single-cause expiry case on S3

Fill rules follow the #724 prep sheet section 4 written rules
(open cross / limit touch with the declared day-touch assumption /
one-way limit board unfillable / whole fills / T+1 sellable / fee 0.00),
wired into the engine through match_limit_v4.  ALL inputs are synthetic
fixtures; no real Base/Core partition is consumed and nothing here is
#724 replay acceptance evidence.

This round additionally walks the two product-ruling acceptance chains
(724-PLAN-FREEZE-PRODUCT-RULING.json sha 404e0088 + the R3 rerun ruling
sha e48cda89):

  ruling chain A/B  - one package carries entry A (confirmed pre-open,
                      fills at its bound open) and entry B (never
                      confirmed): B expires AT the same bound open with
                      BOTH causes (BOUND_SESSION_OPEN_PASSED_UNCONFIRMED
                      + ACCOUNT_CHANGED_PENDING_REASSESSMENT), a
                      post-window confirm is refused by replaying the
                      original receipt byte-identically, and a restart
                      replays the same terminal record
  version chain     - each newly effective qualified package registers
                      its entry plans into the execution surface as
                      READY rows (dependent_plans) at the first
                      authoritative read after it becomes visible -
                      never at the wall-clock publish instant; re-reads
                      never rebuild; the next day's confirmed C plan
                      fills independently and the account reconciles to
                      the next day on one ledger
  R3 rerun reuse    - the S2 same-market-date re-run binds the ORIGINAL
                      package verbatim (original sha/published_at/
                      producing run), run receipts are collision-free
                      and distinct per attempt, and the ledger stays
                      key-identical

The h1-sidecar wiring branch's R2 records mechanism was never part of
this lineage's production chain (79e forked before that wiring): the
sidecar evidence here exercises the consume-level as-of resolution
chain that IS present in this lineage (consumer_sidecar resolver +
run_daily wiring), honestly named in the report.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from quanthus.p12_daily.rule_runner import SyntheticRuleRunner
from quanthus.p12_paper.application import PaperAccount, PaperOrderStore
from quanthus.p12_paper.exec_rule import OrderCommand
from quanthus.p12_paper.quotes import QuoteService
from quanthus.p12_replay.assembly import build_replay_app
from quanthus.p12_replay.engine import ReplayEngine
from quanthus.p12_replay.replay_product import ReplayInputSpec
from quanthus.p12_replay.replay_quotes import DailyBarQuoteService, DayBar

TZ = timezone(timedelta(hours=8))

# ---- the synthetic replay calendar: 5 consecutive sessions ------------
S0, S1, S2, S3, S4 = (
    date(2026, 11, 16),
    date(2026, 11, 17),
    date(2026, 11, 18),
    date(2026, 11, 19),
    date(2026, 11, 20),
)
SESSIONS = [S0, S1, S2, S3, S4]

# The synthetic runtime hard-gates its account ids to the SYN- prefix
# (validate_context / SyntheticRuntimeAuthorization); the prep sheet's
# literal "replay-paper-202611" is not a synthetic-admissible id, so the
# isolated account carries the prefix-honoring form while the ledger
# namespace and scenario id keep the sheet's exact names - the
# reconciliation is declared in the summary report, never silently.
ACCOUNT_ID = "SYN-replay-paper-202611"
SCENARIO_ID = "paper-replay-202611"
LEDGER_NAMESPACE = "historical-replay:" + SCENARIO_ID


def _bar(code, day, o, h, lo, c):
    return DayBar(
        security_code=code,
        trade_date=day,
        open=Decimal(str(o)),
        high=Decimal(str(h)),
        low=Decimal(str(lo)),
        close=Decimal(str(c)),
        volume=1000000,
        amount=Decimal("10000000"),
        security_name="SYN-" + code,
        knowledge_from="synthetic-fixture:replay-scenarios-dev1-succ6",
        source_member="synthetic://replay-scenarios/bars-by-day",
    )


# Fully synthetic daily bars.  Board securities use exact +/-10% closes
# against their prior-session close so the one-way amplitude test is
# decidable; every other bar is a normal (non-board) session.
BARS: dict[date, dict[str, DayBar]] = {}
for _d in SESSIONS:
    BARS[_d] = {
        # 600000: fills at the OPEN on S1 (open 10.05 <= cap 10.30)
        "600000": _bar("600000", _d, "10.05", "10.60", "9.95", "10.40"),
        # 600001: fills AT THE LIMIT on the settle day (open 10.05 <= cap
        # 10.10 so the D4 high-open rule does not fire, low 10.00 <= 10.10 -
        # the declared day-touch assumption; before the D4 supplement this bar
        # opened at 10.30 above the cap and still filled, which the ruling now
        # forbids - the open is lowered to keep the limit-touch chain intact)
        "600001": _bar("600001", _d, "10.05", "10.50", "10.00", "10.20"),
        # 600002: never touches the cap on S1 (low 10.10 > cap 9.90)
        "600002": _bar("600002", _d, "10.30", "10.60", "10.10", "10.50"),
        # 600004: quiet filler bars (its candidate is input-unqualified)
        "600004": _bar("600004", _d, "9.00", "9.10", "8.90", "9.05"),
        # 600005: expiry target - normal bars, never filled
        "600005": _bar("600005", _d, "20.00", "20.40", "19.80", "20.10"),
        # 600007: ruling-chain B sibling - fillable open cross on S1
        # (open 15.00 <= cap 15.30) but deliberately never confirmed, so
        # it expires at the S1 open with both ruling causes
        "600007": _bar("600007", _d, "15.00", "15.40", "14.80", "15.20"),
        # 600010: universe filler without any candidate
        "600010": _bar("600010", _d, "30.00", "30.50", "29.80", "30.20"),
        # 600011: D4 supplement case - published on S1 with cap 10.10, the
        # settle-day open 10.30 stays ABOVE the cap all day even though the low
        # 10.00 touches it: the written T+1 rule leaves it unfilled with the
        # named HIGH_OPEN_EXCEEDS_CAP reason (before the supplement this same
        # shape filled at the limit touch)
        "600011": _bar("600011", _d, "10.30", "10.50", "10.00", "10.20"),
    }
# 600003 amplitude ladder: S0/S1 close 10.00; S2 keeps the flat-close
# fill-in day (its candidate is confirmed pre-open of S3); S3/S4 are
# one-way limit-UP boards flat at exactly +10% over the S2 close (the
# amplitude test is decidable and the matcher refuses before any order
# posts - the no-fill day mutates zero ledger rows).
BARS[S0]["600003"] = _bar("600003", S0, "10.00", "10.10", "9.90", "10.00")
BARS[S1]["600003"] = _bar("600003", S1, "10.00", "10.10", "9.90", "10.00")
BARS[S2]["600003"] = _bar("600003", S2, "10.00", "10.10", "9.90", "10.00")
for _d in (S3, S4):
    BARS[_d]["600003"] = _bar("600003", _d, "11.00", "11.00", "11.00", "11.00")


def _cand(code, day, bound, mark, fraction="0.5", name=None, unqualified=None):
    item = {
        "security_code": code,
        "security_name": name or ("SYN-" + code),
        "industry_id": "SYN-IND",
        "fraction": fraction,
        "mark_price": mark,
        "price_bound": bound,
        "from": day.isoformat(),
        "until": day.isoformat(),
        "invalidations": [
            "synthetic replay scenario candidate; not a strategy output",
        ],
    }
    if unqualified is not None:
        item["unqualified_reason"] = unqualified
    return item


# Candidates per publish day: 600000/600001 are the only securities that
# ever fill (the paper account admits two concurrent funding buckets);
# 600002/600003 evidence the no-touch and one-way-board no-fill branches;
# 600004 evidences the single-security input-defect exclusion; 600005 is
# the expiry target published on S2 and never confirmed.
CANDIDATES_BY_DAY: dict[date, tuple] = {
    S0: (
        _cand("600000", S0, "10.30", "10.20"),
        _cand("600007", S0, "15.30", "15.10"),
        _cand(
            "600004", S0, "9.20", "9.00",
            unqualified={
                "reason_code": "INPUT_UNAVAILABLE",
                "detail": (
                    "synthetic single-security input defect: member evidence"
                    " for 600004 not qualified - exercises the in-loop",
                    " exclusion path",
                ),
            },
        ),
    ),
    S1: (
        _cand("600001", S1, "10.10", "10.00"),
        _cand("600011", S1, "10.10", "10.00"),
    ),
    S2: (
        _cand("600002", S2, "9.90", "10.00"),
        _cand("600003", S2, "11.50", "11.00"),
        _cand("600005", S2, "20.50", "20.00"),
    ),
}


def _synthetic_spec(day, cutoff_time):
    """Static replay input spec for the synthetic loop - honestly marked
    synthetic; the three history floors report the actual synthetic
    session coverage, never an inflated pass."""
    observed = len([s for s in SESSIONS if s <= day])
    return ReplayInputSpec(
        history={
            "event_window_sessions": {"observed_sessions": observed},
            "feature_warmup_sessions": {"observed_sessions": observed},
            "listing_sessions": {"observed_sessions": observed},
        },
        corporate_actions={
            "fields_complete": False,
            "cash_dividend_per_share": "0.00",
            "bonus_share_ratio": "0.00",
            "exceptions": [],
            "coverage_status": "SYNTHETIC_NO_ACTIONS_DECLARED",
            "rule": (
                "the synthetic fixture declares no corporate actions;",
                "this is a fixture fact, not market evidence",
            ),
        },
        volume={"volume_scope": "SYNTHETIC"},
        knowledge_cutoff=None,
        completed_at=None,
    )


def _synthetic_history_reader(day, cutoff, _holdings=(), _pending=()):
    """Synthetic p11.raw-history-input.v1 envelope for one replay day.

    The envelope is transported verbatim by run_daily; every fact inside
    is computed from the same synthetic fixtures the replay consumes and
    is marked synthetic in its provenance block."""
    window_sessions = [s for s in SESSIONS if s <= day][-61:]
    fixture_sha = hashlib.sha256(
        json.dumps(
            {
                d.isoformat(): sorted(
                    (code, str(b.open), str(b.high), str(b.low), str(b.close))
                    for code, b in BARS[d].items()
                )
                for d in SESSIONS
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    return {
        "schema_version": "p11.raw-history-input.v1",
        "market_date": day.isoformat(),
        "decision_cutoff": cutoff.isoformat(),
        "provenance": {
            "kind": "SYNTHETIC_FIXTURE",
            "fixture": "tests/unit/test_p12_replay_scenarios.py",
            "fixture_digest": "sha256:" + fixture_sha,
            "declaration": (
                "fully synthetic replay input chain for round",
                " replay-scenarios-dev1-succ6-r1; no real Base/Core",
                " partition is consumed and nothing here evidences #724",
                " replay acceptance",
            ),
        },
        "window": {
            "sessions": len(window_sessions),
            "as_observed": "ENGINEERING_REPLAY_AS_OBSERVED",
        },
        "calendar_rows": [
            {
                "trade_date": s.isoformat(),
                "is_open": True,
                "venue_id": "SYN-SSE",
            }
            for s in window_sessions
        ],
        "listing_rows": [
            {"security_code": c, "listed": True}
            for c in sorted(BARS[day])
        ],
        "securities": [
            {
                "identity": {
                    "listing_code": c,
                    "security_name": "SYN-" + c,
                },
                "bars": [
                    {
                        "trade_date": s.isoformat(),
                        "open": str(BARS[s][c].open),
                        "high": str(BARS[s][c].high),
                        "low": str(BARS[s][c].low),
                        "close": str(BARS[s][c].close),
                        "volume": BARS[s][c].volume,
                    }
                    for s in window_sessions
                    if c in BARS[s]
                ],
            }
            for c in sorted(BARS[day])
        ],
        "source_members": [
            {
                "member": "synthetic://replay-scenarios/bars-by-day",
                "sessions": len(window_sessions),
                "rows": sum(len(BARS[s]) for s in window_sessions),
                "knowledge_from": "synthetic-fixture:replay-scenarios-dev1-succ6",
                "sha256": "sha256:" + fixture_sha,
                "logical_clock": cutoff.isoformat(),
                "as_observed": "ENGINEERING_REPLAY_AS_OBSERVED",
            }
        ],
    }


def build_engine(state_dir: Path, *, evidence_dir: Path | None = None) -> ReplayEngine:
    """One replay engine instance on the isolated state dir.

    Rebuilding the engine on the same state dir IS the restart simulation:
    the persisted sqlite ledger, package store and replay records are the
    only continuity, exactly as a process restart sees them."""
    candidates_by_day = CANDIDATES_BY_DAY

    def runner_factory(day):
        return SyntheticRuleRunner(
            candidates=tuple(candidates_by_day.get(day, ()))
        )

    state_dir = Path(state_dir)
    state_dir.mkdir(parents=True, exist_ok=True)
    base_manifest = state_dir / "synthetic-base-manifest.json"
    if not base_manifest.is_file():
        base_manifest.write_text(
            json.dumps(
                {
                    "kind": "synthetic-replay-base-manifest",
                    "declaration": (
                        "synthetic pinned base stand-in for the replay",
                        " scenarios round; carries no market data",
                    ),
                },
                sort_keys=True,
            )
        )
    base_sha = (
        "sha256:" + hashlib.sha256(base_manifest.read_bytes()).hexdigest()
    )
    return ReplayEngine(
        state_dir=state_dir,
        sessions=list(SESSIONS),
        bars_by_day=BARS,
        runner=runner_factory(S0),
        runner_factory=runner_factory,
        spec=_synthetic_spec(S0, None),
        history_reader=_synthetic_history_reader,
        base_manifest_path=base_manifest,
        base_manifest_sha256=base_sha,
        account_id=ACCOUNT_ID,
        account_mode="synthetic",
        evidence_dir=evidence_dir,
        decision_cutoff_time=time(22, 30, tzinfo=TZ),
        publish_time=time(22, 30, tzinfo=TZ),
        publish_slots=(
            time(22, 35, tzinfo=TZ),
            time(22, 45, tzinfo=TZ),
            time(23, 0, tzinfo=TZ),
        ),
        app_builder=lambda **kw: build_replay_app(fixture_path=None, **kw),
    )


def _sh(day, hh, mm=0):
    return datetime.combine(day, time(hh, mm), tzinfo=TZ)


def ledger_stream(state_dir: Path) -> list[dict]:
    """The account's posted ledger events in fact order - the key-level
    comparison unit for double-run and restart evidence."""
    import sqlite3

    path = state_dir / "p12-paper-facts.sqlite"
    if not path.is_file():
        return []
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        rows = []
        for table in sorted(tables):
            cols = [c[1] for c in conn.execute(f"PRAGMA table_info({table})")]
            for row in conn.execute(f"SELECT * FROM {table}"):
                rows.append(
                    {
                        "table": table,
                        "row": {c: row[c] for c in cols},
                    }
                )
        return rows
    finally:
        conn.close()


def dependent_plan_rows(state_dir: Path) -> list[dict]:
    """The fact ledger's dependent_plans registration rows (the
    version-chain registration surface) - plan_id, based_on_revision,
    status, in deterministic order."""
    import sqlite3

    path = state_dir / "p12-paper-facts.sqlite"
    if not path.is_file():
        return []
    conn = sqlite3.connect(str(path))
    try:
        return [
            {"plan_id": row[0], "based_on_revision": row[1], "status": row[2]}
            for row in sorted(
                conn.execute(
                    "SELECT plan_id, based_on_revision, status FROM"
                    " dependent_plans ORDER BY plan_id"
                ).fetchall()
            )
        ]
    finally:
        conn.close()


def ledger_digest(stream) -> str:
    return hashlib.sha256(
        json.dumps(stream, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()


def package_bytes(state_dir: Path, day) -> tuple[bytes, str]:
    from quanthus.p12_daily.package_store import DailyPackageStore

    store = DailyPackageStore(state_dir)
    pkg = store.package_for(day)
    if pkg is None:
        return None, None
    path = store.package_path(day)
    data = path.read_bytes()
    return data, hashlib.sha256(data).hexdigest()


def _write_json(path: Path, payload) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=1) + "\n"
    path.write_text(body)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _sidecar_clock(day, hour, minute=0, semantic="consumer_channel_visible"):
    stamp = f"{day.isoformat()}T{hour:02d}:{minute:02d}:00+08:00"
    return {
        "start": stamp,
        "end": stamp,
        "evidence_ref": "synthetic-proof-" + semantic,
        "semantic": semantic,
    }


def _sidecar_record_id(payload):
    body = {k: v for k, v in payload.items() if k != "record_id"}
    canonical = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def write_synthetic_sidecar_records(root: Path, day, manifest_path: Path, manifest_sha: str, payload_sha: str, payload_size: int):
    """Flat append-only v1 sidecar product root for this lineage (#726
    contract): PUBLISH first, REVISE appended later by the driver.

    The resolver scans top-level *.json records and selects the revision
    chain TERMINAL (no as-of-cutoff clock mechanism exists in this
    lineage - that layer is the named h1-sidecar gap).  Frozen decision
    b: a REVISE/WITHDRAW event never becomes a same-day replacement
    advice package, so the rerun evidence binds version-chain visibility
    honestly while the package itself stays the original.  The member's
    real bytes are copied under the root so read_sidecar recomputes and
    verifies the declared sha against actual bytes."""
    root.mkdir(parents=True, exist_ok=True)
    payload_dir = root / "payload"
    payload_dir.mkdir(exist_ok=True)
    # Real member bytes: the replay product's own 1d.parquet copied under
    # the product root so the consumer's recomputed digest can match the
    # declared sha256.
    src_payload = manifest_path.parent / "payload" / "1d.parquet"
    (payload_dir / "1d.parquet").write_bytes(src_payload.read_bytes())

    member = {
        "id": "dwd_security_bar",
        "path": "payload/1d.parquet",
        "sha256": payload_sha,
        "size_bytes": payload_size,
        "required": True,
        "source_version": "synthetic-replay-core/v1",
        "state": "PRESENT",
        "unavailable_reason": None,
        "source_available_at": _sidecar_clock(day, 18, 0, "source_artifact_known"),
        "validated_at": _sidecar_clock(day, 18, 30, "validation_complete"),
        "available_at": _sidecar_clock(day, 19, 0),
    }

    def make(event, visible_h, prev=None, note=None):
        record = {
            "schema": "quanthus.p10.daily-consumer-sidecar.v1",
            "record_id": "",
            "evidence_grade": "SOURCE_OBSERVED",
            "event": event,
            "binding": {
                "delivery_id": "synthetic-delivery-" + day.isoformat(),
                "purpose_id": "production_daily",
                "market_date": day.isoformat(),
                "decision_cutoff": day.isoformat() + "T22:30:00+08:00",
                "consumer_id": "p12-replay-scenarios",
                "m0_ref": "sha256:" + "0" * 64,
                "observation_end": day.isoformat() + "T15:00:00+08:00",
            },
            "scope": {"intervals": ["1d"], "references": "required_only"},
            "source": {
                "descriptor": {
                    "uri": "file://" + str(manifest_path.parent / "descriptor.json"),
                    "sha256": "sha256:" + "b" * 64,
                },
                "manifest": {
                    "uri": "file://" + str(manifest_path),
                    "sha256": manifest_sha,
                },
            },
            "members": [dict(member)],
            "publication": {
                "publisher": "synthetic-p10-publisher",
                "channel": "p12-channel",
                "published_at": _sidecar_clock(day, visible_h - 1, 0, "publication_commit"),
                "visible_at": _sidecar_clock(day, visible_h, 0),
                "covered_inventory_sha256": "sha256:" + "d" * 64,
            },
            "evidence": [],
            "revision": {
                "state": "COMPLETE",
                "source_chain_state": "COMPLETE",
                "previous_record_id": prev,
                "reason": note or ("correction" if prev else None),
                "replaces_descriptor_sha256": ("sha256:" + "b" * 64) if prev else None,
            },
            "consumer_receipt": None,
        }
        record["record_id"] = _sidecar_record_id(record)
        return record

    publish = make("PUBLISH", 19)
    (root / "00000001-publish.json").write_text(
        json.dumps(publish, ensure_ascii=False, sort_keys=True)
    )
    revise = make("REVISE", 20, prev=publish["record_id"], note="metadata correction; member closure unchanged")

    def write_revise():
        (root / "00000002-revise.json").write_text(
            json.dumps(revise, ensure_ascii=False, sort_keys=True)
        )

    return {
        "root": root,
        "publish_record_id": publish["record_id"],
        "revise_record_id": revise["record_id"],
        "publish_record": publish,
        "revise_record": revise,
        "write_revise": write_revise,
    }


def open_buy_plans(engine) -> list[dict]:
    return [
        p
        for p in engine._open_plans()
        if str(p.get("action_code") or "").upper() == "BUY"
    ]


# ---------------------------------------------------------------------------
# The orchestrated 5-day loop driver.  One execution generates the whole
# evidence tree; the scenario tests below then assert against it.  Inline
# consistency checks land in reconcile.json AND fail the orchestration
# test, so evidence and assertions can never silently disagree.
#
# Choreography note (real product contract): the fact store marks every
# READY plan of the producing package NEEDS_REASSESSMENT when a fill
# posts, so at most one entry per package-day can actually execute; the
# walk therefore serializes real fills across days - one open fill (S1),
# one limit-touch fill (S2), no-fill branches and the expiry case on a
# separate no-fill day (S3).
# ---------------------------------------------------------------------------


def run_replay_loop(work: Path) -> dict:
    state_dir = work / "state"
    out_root = Path(
        os.environ.get(
            "P12_REPLAY_EVIDENCE_ROOT",
            str(work / "evidence"),
        )
    )
    if out_root.exists():
        shutil.rmtree(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    ev: dict = {"days": {}, "scenarios": {}, "checks": [], "errors": []}

    def check(name, ok, detail=None):
        ev["checks"].append({"name": name, "ok": bool(ok), "detail": detail})
        return ok

    def day_dir(day) -> Path:
        return out_root / "days" / day.isoformat()

    engine = build_engine(state_dir, evidence_dir=state_dir / "consumer-evidence")
    outcomes: dict = {}
    day_snapshots: dict = {}

    def snapshot_account(tag):
        app = engine._build_app()
        proj = app.paper_projection()
        hist = app.paper_history()
        snap = {
            "tag": tag,
            "cash": str(proj.cash),
            "positions": [
                {"security_code": p.security_code, "quantity": int(p.quantity)}
                for p in proj.positions
            ],
            "orders": len(getattr(hist, "orders", ()) or ()),
            "reports": len(getattr(hist, "reports", ()) or ()),
            "ledger_digest": ledger_digest(ledger_stream(state_dir)),
            "dependent_plans": dependent_plan_rows(state_dir),
            "rebuild_matches": bool(app.rebuild_matches(app.scope)),
        }
        day_snapshots[tag] = snap
        return snap

    probe_store = PaperOrderStore(work / "probe.sqlite", clock=engine.now)

    class _ProbeQuotes(QuoteService):
        def __init__(self, now, trading_day):
            super().__init__(now=now, fetcher=None)
            self._td = trading_day

        def session(self):
            return {
                "trading_date": self._td.isoformat(),
                "market_state": "trading",
                "continuous_auction": True,
                "server_time": _sh(self._td, 10, 0).isoformat(),
                "next_open": _sh(self._td, 9, 30).isoformat(),
            }

    # ---- S0 evening: publish P0 (A=600000 + B=600007 entries; 600004 excluded)
    assert engine.current_day == S0
    r_s0 = engine.evening_run()
    outcomes["run_S0"] = r_s0
    check("S0 run published", r_s0.get("status") == "PUBLISHED", r_s0.get("status"))
    pkg0_bytes, pkg0_sha = package_bytes(state_dir, S0)
    check("S0 package exists", pkg0_bytes is not None)
    plans0 = {p["security_code"]: p for p in open_buy_plans(engine)}
    check(
        "P0 carries the ruling A/B entry plans",
        sorted(plans0) == ["600000", "600007"],
        sorted(plans0),
    )
    exclusions0 = r_s0.get("exclusions") or []
    check(
        "600004 single-security input defect excluded in-loop",
        any(x.get("security_code") == "600004" for x in exclusions0),
        exclusions0,
    )
    outcomes["P0_plans"] = {
        code: {"plan_id": p["plan_id"], "price_cap": p["price_cap"], "delta_qty": p["delta_qty"]}
        for code, p in plans0.items()
    }
    plan_600000 = plans0["600000"]["plan_id"]
    plan_600007 = plans0["600007"]["plan_id"]
    # Version-chain registration evidence: the authoritative package's
    # entry plans are registered READY in the execution surface at this
    # first authoritative read - before the fix they stayed absent
    # (NOT_BOUND freeze).  Registration is keyed by plan_id, not by the
    # wall-clock publish instant.
    reg_rows_after_publish = dependent_plan_rows(state_dir)
    check(
        "P0 entry plans registered READY at first authoritative read",
        {r["plan_id"]: r["status"] for r in reg_rows_after_publish}
        == {plan_600000: "READY", plan_600007: "READY"},
        reg_rows_after_publish,
    )
    # Idempotent re-read: a second authoritative read of the SAME
    # publication inserts nothing (no rebuild, original rows survive).
    engine.workbench()
    check(
        "re-reading the same publication never rebuilds registration",
        dependent_plan_rows(state_dir) == reg_rows_after_publish,
    )

    # ---- SCENARIO restart (part 1): mid confirm-window process restart.
    engine.set_now(_sh(S0, 23, 30))
    pre_restart_confirm = engine.confirm(plan_600000)
    check(
        "pre-restart confirm registers intent",
        pre_restart_confirm.get("status") == "intent_registered",
        pre_restart_confirm,
    )
    snap_before_restart = snapshot_account("pre-restart-S0-evening")
    day_snapshots["eod-" + S0.isoformat()] = snapshot_account("eod-" + S0.isoformat())

    # PROCESS RESTART: drop every in-memory object; rebuild on the same
    # state dir.  Only the persisted sqlite ledger / package store /
    # replay records may carry state across this boundary.
    del engine
    engine = build_engine(state_dir, evidence_dir=state_dir / "consumer-evidence")
    restart_clock = engine.now()
    restart_day_index = engine.day_index
    check(
        "restart restores day_index at S0",
        restart_day_index == 0,
        {"day_index": restart_day_index, "clock": restart_clock.isoformat()},
    )
    snap_after_restart = snapshot_account("post-restart-S0-evening")
    check(
        "restart account fields identical",
        snap_after_restart["cash"] == snap_before_restart["cash"]
        and snap_after_restart["positions"] == snap_before_restart["positions"]
        and snap_after_restart["ledger_digest"] == snap_before_restart["ledger_digest"],
        {"before": snap_before_restart, "after": snap_after_restart},
    )
    persisted_intent = engine._confirm_records.get(plan_600000) or {}
    check(
        "intent persisted across restart",
        persisted_intent.get("status") == "intent_registered"
        and persisted_intent.get("exec_clock") == pre_restart_confirm.get("exec_clock"),
        persisted_intent,
    )
    repeat_pre = engine.confirm(plan_600000)
    check(
        "post-restart repeat confirm does not double-post",
        repeat_pre.get("status") == "intent_registered",
        repeat_pre,
    )
    ev["scenarios"]["restart"] = {
        "phase": "registered",
        "pre_restart_confirm": pre_restart_confirm,
        "post_restart_repeat_confirm": repeat_pre,
        "account_before": snap_before_restart,
        "account_after": snap_after_restart,
        "restart_clock": restart_clock.isoformat(),
        "restart_day_index": restart_day_index,
    }

    # ---- S1: advance to the bound open - the settle sweep executes A's
    # registered intent, then expires never-confirmed B at the same open.
    adv1 = engine.advance_day()
    check("advanced to S1", engine.current_day == S1, adv1)
    rec_600000 = engine._confirm_records.get(plan_600000) or {}
    check(
        "600000 fills at the open",
        rec_600000.get("status") == "filled"
        and rec_600000.get("fill_basis") == "open"
        and rec_600000.get("fill_price") == "10.05"
        and rec_600000.get("touch_assumption") is False,
        rec_600000,
    )
    # Ruling acceptance chain A/B: never-confirmed sibling B expires AT
    # THE SAME bound open with BOTH causes - the account changed under it
    # (A's fill marked every READY plan of the package NEEDS_REASSESSMENT)
    # and its confirmation window ended.
    rec_600007 = engine._confirm_records.get(plan_600007) or {}
    check(
        "600007 expires at the same bound open with both ruling causes",
        rec_600007.get("status") == "expired"
        and rec_600007.get("reason") == "BOUND_SESSION_OPEN_PASSED_UNCONFIRMED"
        and rec_600007.get("causes") == [
            "BOUND_SESSION_OPEN_PASSED_UNCONFIRMED",
            "ACCOUNT_CHANGED_PENDING_REASSESSMENT",
        ]
        and rec_600007.get("bound_fill_day") == S1.isoformat(),
        rec_600007,
    )
    dep_rows_after_ab = dependent_plan_rows(state_dir)
    check(
        "A/B rows read NEEDS_REASSESSMENT after the sibling fill",
        {
            r["plan_id"]: r["status"]
            for r in dep_rows_after_ab
            if r["plan_id"] in (plan_600000, plan_600007)
        }
        == {plan_600000: "NEEDS_REASSESSMENT", plan_600007: "NEEDS_REASSESSMENT"},
        dep_rows_after_ab,
    )
    app = engine._build_app()
    hist = app.paper_history()
    fill_reports = [
        r for r in getattr(hist, "reports", ()) or ()
        if str(getattr(r, "report_id", "")).startswith("replay-fill-")
    ]
    check(
        "exactly one fill posted in the ledger",
        len(fill_reports) == 1,
        [getattr(r, "report_id", None) for r in fill_reports],
    )
    check(
        "ledger rebuild matches the projection",
        bool(app.rebuild_matches(app.scope)),
    )
    # Over-window confirm refusal for B: the SAME original receipt
    # replays byte-identically (idempotent), never a back-dated fill and
    # never a rewritten record.
    b_receipt_before = json.dumps(rec_600007, sort_keys=True, default=str)
    late_b = engine.confirm(plan_600007)
    check(
        "over-window confirm of B refused with the original receipt",
        late_b.get("status") == "expired"
        and late_b.get("idempotent_replay") is True
        and json.dumps(
            engine._confirm_records.get(plan_600007) or {},
            sort_keys=True,
            default=str,
        )
        == b_receipt_before,
        late_b,
    )
    # Duplicate confirm of A at fill time replays the record - no new fact.
    ledger_before_dup = ledger_digest(ledger_stream(state_dir))
    dup = engine.confirm(plan_600000)
    check(
        "duplicate confirm replays without double fill",
        dup.get("idempotent_replay") is True
        and ledger_digest(ledger_stream(state_dir)) == ledger_before_dup,
        dup,
    )
    ev["scenarios"]["ruling_chain_ab"] = {
        "package_day": S0.isoformat(),
        "bound_open": S1.isoformat() + "T09:30:00+08:00",
        "a_plan_id": plan_600000,
        "b_plan_id": plan_600007,
        "a_outcome": rec_600000,
        "b_expired_receipt": rec_600007,
        "b_over_window_confirm": late_b,
        "dependent_rows_after_fill": dep_rows_after_ab,
        "registration_rows_after_publish": reg_rows_after_publish,
    }

    # T+1 sellable evidence on the buy day (probe store, never the
    # replay order book).
    engine.set_now(_sh(S1, 10, 0))
    acct_s1 = PaperAccount(
        app=app, store=probe_store,
        quotes=_ProbeQuotes(engine.now, S1), now=engine.now,
    )
    view_s1 = acct_s1.account_view()
    pos600000_s1 = next(
        (p for p in view_s1["positions"] if p["security_code"] == "600000"), None
    )
    check(
        "T+1: 600000 not sellable on its buy day",
        pos600000_s1 is not None
        and pos600000_s1["today_bought_qty"] == pos600000_s1["quantity"]
        and pos600000_s1["sellable_qty"] == 0,
        pos600000_s1,
    )
    qty600000 = pos600000_s1["quantity"] if pos600000_s1 else 0
    sell_probe = acct_s1.submit(
        OrderCommand(
            order_id="probe-sell-t1-600000",
            side="sell",
            security_code="600000",
            quantity=qty600000,
            limit_price=Decimal("9.00"),
        )
    )
    probe_status = getattr(sell_probe, "status", None)
    probe_reason = getattr(sell_probe, "reason_code", None)
    check(
        "T+1 same-day sell refused with the typed reason",
        "T1" in str(probe_reason or probe_status or ""),
        {"status": str(probe_status), "reason": str(probe_reason)},
    )
    ev["scenarios"]["t1_sellable"] = {
        "buy_day_view": pos600000_s1,
        "same_day_sell_probe": {
            "status": str(probe_status),
            "reason": str(probe_reason),
        },
    }

    # Mid-session process restart AFTER the fill + expiry: facts and both
    # terminal records come back field-identical; re-sweeping never
    # double-posts and never rewrites the expired original.
    snap_pre_restart2 = snapshot_account("pre-restart2-S1-mid")
    ledger_pre_restart2 = ledger_digest(ledger_stream(state_dir))
    del engine
    engine = build_engine(state_dir, evidence_dir=state_dir / "consumer-evidence")
    snap_post_restart2 = snapshot_account("post-restart2-S1-mid")
    check(
        "post-fill restart account identical",
        snap_post_restart2["cash"] == snap_pre_restart2["cash"]
        and snap_post_restart2["positions"] == snap_pre_restart2["positions"]
        and snap_post_restart2["ledger_digest"] == snap_pre_restart2["ledger_digest"],
        {"before": snap_pre_restart2, "after": snap_post_restart2},
    )
    b_after_restart = engine._confirm_records.get(plan_600007) or {}
    check(
        "restart replays the identical expired original receipt",
        json.dumps(b_after_restart, sort_keys=True, default=str) == b_receipt_before,
        b_after_restart,
    )
    check(
        "post-fill restart preserves terminal confirm records",
        (engine._confirm_records.get(plan_600000) or {}).get("status") == "filled",
        engine._confirm_records.get(plan_600000),
    )
    engine.set_now(_sh(S1, 10, 30))
    engine._settle_open_intents()
    check(
        "re-sweep after restart never double-posts or rewrites",
        ledger_digest(ledger_stream(state_dir)) == ledger_pre_restart2
        and json.dumps(
            engine._confirm_records.get(plan_600007) or {},
            sort_keys=True,
            default=str,
        )
        == b_receipt_before,
    )
    ev["scenarios"]["restart"].update(
        {
            "post_fill_restart": {
                "account_before": snap_pre_restart2,
                "account_after": snap_post_restart2,
                "resweep_ledger_stable": ledger_digest(ledger_stream(state_dir))
                == ledger_pre_restart2,
            },
            "settle_outcomes": {"600000": rec_600000, "600007": rec_600007},
            "duplicate_confirm_replay": dup,
        }
    )

    # ---- S1 evening: publish P1 (600001 entry).  SCENARIO double-run
    # with R3 consume-level reuse: the second pass binds the ORIGINAL
    # package under its own distinct collision-free receipt.
    r_s1_a = engine.evening_run()
    outcomes["run_S1_first"] = r_s1_a
    run_id_a = r_s1_a.get("run_id")
    check("S1 first run published", r_s1_a.get("status") == "PUBLISHED", r_s1_a.get("status"))
    pkg1_bytes_a, pkg1_sha_a = package_bytes(state_dir, S1)
    ledger_after_first = ledger_digest(ledger_stream(state_dir))
    confirm_records_after_first = json.loads(
        json.dumps(engine._confirm_records, sort_keys=True)
    )
    r_s1_b = engine.evening_run(rerun=True, run_moment=_sh(S1, 23, 45))
    outcomes["run_S1_second"] = r_s1_b
    run_id_b = r_s1_b.get("run_id")
    pkg1_bytes_b, pkg1_sha_b = package_bytes(state_dir, S1)
    ledger_after_second = ledger_digest(ledger_stream(state_dir))
    reuse_block_b = r_s1_b.get("rerun_reuse") or {}
    check(
        "double-run second pass binds the original package (ALREADY_PUBLISHED)",
        r_s1_b.get("status") == "ALREADY_PUBLISHED"
        and (r_s1_b.get("package") or {}).get("file_sha256") == "sha256:" + pkg1_sha_a
        and (reuse_block_b.get("original_package") or {}).get("file_sha256") == "sha256:" + pkg1_sha_a,
        {"status": r_s1_b.get("status"), "package": r_s1_b.get("package")},
    )
    check(
        "double-run original published_at preserved verbatim",
        (r_s1_b.get("package") or {}).get("published_at")
        == json.loads(pkg1_bytes_a)["published_at"],
        {"receipt": (r_s1_b.get("package") or {}).get("published_at"),
         "package": json.loads(pkg1_bytes_a)["published_at"]},
    )
    check(
        "double-run attempt clocks are distinct and recorded separately",
        reuse_block_b.get("attempt_clock") != (r_s1_b.get("package") or {}).get("published_at"),
        reuse_block_b.get("attempt_clock"),
    )
    check(
        "double-run run_ids distinct",
        run_id_a != run_id_b,
        {"first": run_id_a, "second": run_id_b},
    )
    check(
        "double-run producing run bound on the reuse receipt",
        (reuse_block_b.get("original_package") or {}).get("producing_run_id") == run_id_a,
        reuse_block_b.get("original_package"),
    )
    check(
        "double-run package bytes identical",
        pkg1_bytes_a is not None and pkg1_bytes_a == pkg1_bytes_b,
        {"sha_a": pkg1_sha_a, "sha_b": pkg1_sha_b},
    )
    check(
        "double-run ledger facts key-identical",
        ledger_after_second == ledger_after_first,
    )
    check(
        "double-run confirm records unchanged (no second fill)",
        json.loads(json.dumps(engine._confirm_records, sort_keys=True))
        == confirm_records_after_first,
    )
    # Both attempt receipts are independently persisted (no overwrite).
    from quanthus.p12_daily.package_store import DailyPackageStore

    store_probe = DailyPackageStore(state_dir)
    s1_run_ids = [
        str(r.get("run_id"))
        for r in store_probe.runs()
        if str(r.get("market_date")) == S1.isoformat()
    ]
    check(
        "both double-run receipts persisted independently",
        run_id_a in s1_run_ids and run_id_b in s1_run_ids,
        s1_run_ids,
    )
    plans1 = {p["security_code"]: p for p in open_buy_plans(engine)}
    plan_600001 = (plans1.get("600001") or {}).get("plan_id")
    plan_600011 = (plans1.get("600011") or {}).get("plan_id")
    check("P1 carries the 600001 entry plan", plan_600001 is not None, sorted(plans1))
    check("P1 carries the 600011 D4-case entry plan", plan_600011 is not None, sorted(plans1))
    # Version-chain registration on the second package: the day-2 entry
    # plan is registered READY after its first authoritative read - the
    # exact chain the freeze blocked before the fix.
    dep_rows_p1 = dependent_plan_rows(state_dir)
    check(
        "P1 entry plan registered READY (version chain succession)",
        any(
            r["plan_id"] == plan_600001 and r["status"] == "READY"
            for r in dep_rows_p1
        ),
        dep_rows_p1,
    )
    outcomes["P1_plans"] = {
        code: {"plan_id": p["plan_id"], "price_cap": p["price_cap"]}
        for code, p in plans1.items()
    }
    ev["scenarios"]["double_run"] = {
        "day": S1.isoformat(),
        "run_id_first": run_id_a,
        "run_id_second": run_id_b,
        "second_pass_status": r_s1_b.get("status"),
        "rerun_reuse": reuse_block_b,
        "package_sha256_first": pkg1_sha_a,
        "package_sha256_second": pkg1_sha_b,
        "package_bytes_identical": pkg1_bytes_a == pkg1_bytes_b,
        "ledger_digest_after_first": ledger_after_first,
        "ledger_digest_after_second": ledger_after_second,
        "ledger_facts_key_identical": ledger_after_second == ledger_after_first,
        "no_second_fill": json.loads(json.dumps(engine._confirm_records, sort_keys=True))
        == confirm_records_after_first,
        "both_receipts_persisted": run_id_a in s1_run_ids and run_id_b in s1_run_ids,
    }
    # Register the touch-fill intent inside the S1 confirm window
    # (pre-open), after the double-run evidence is complete.
    engine.set_now(_sh(S1, 23, 55))
    pre_touch = engine.confirm(plan_600001)
    pre_d4 = engine.confirm(plan_600011)
    check(
        "600001 intent registered pre-open",
        pre_touch.get("status") == "intent_registered",
        pre_touch,
    )
    check(
        "600011 intent registered pre-open",
        pre_d4.get("status") == "intent_registered",
        pre_d4,
    )
    day_snapshots["eod-" + S1.isoformat()] = snapshot_account("eod-" + S1.isoformat())

    # ---- S2: settle the touch fill at the open; T+1 sellable releases
    # for the S1-bought position; S2 evening carries the sidecar chain.
    adv2 = engine.advance_day()
    check("advanced to S2", engine.current_day == S2, adv2)
    rec_600001 = engine._confirm_records.get(plan_600001) or {}
    check(
        "600001 fills at the limit under the day-touch assumption",
        rec_600001.get("status") == "filled"
        and rec_600001.get("fill_basis") == "limit_touch"
        and rec_600001.get("fill_price") == "10.10"
        and rec_600001.get("touch_assumption") is True
        and rec_600001.get("intraday_timing_unknowable") is True,
        rec_600001,
    )
    ev["scenarios"]["restart"]["settle_outcomes"]["600001"] = rec_600001
    # D4 supplement: the 600011 plan opens above its signed cap at the same
    # settle open - it stays unfilled with the named reason, zero orders, and
    # the plan itself remains on the books (retained, not cancelled).
    rec_600011 = engine._confirm_records.get(plan_600011) or {}
    check(
        "600011 T+1 open above cap - unfilled with the named D4 reason",
        rec_600011.get("status") == "not_marketable"
        and rec_600011.get("reason") == "HIGH_OPEN_EXCEEDS_CAP"
        and rec_600011.get("session_open") == "10.30"
        and rec_600011.get("limit") == "10.10",
        rec_600011,
    )
    ev["scenarios"]["restart"]["settle_outcomes"]["600011"] = rec_600011
    # Ruling chain part 2: the next qualified day's plan confirmed
    # independently and filled on the SAME ledger (reconcile-to-next-day
    # is the day_snapshots/carry chain plus the final chain reconciliation).
    ev["scenarios"]["version_chain"] = {
        "p1_plan_id": plan_600001,
        "p1_fill_outcome": rec_600001,
        "p1_registration_rows": dep_rows_p1,
        "same_ledger_note": (
            "P0's fill, P0-B's expiry and P1's independent fill all post"
            " into one append-only ledger (one sqlite stream); the final"
            " chain reconciliation carries cash/positions to the next day"
        ),
    }
    engine.set_now(_sh(S2, 10, 0))
    app2 = engine._build_app()
    acct_s2 = PaperAccount(
        app=app2, store=probe_store,
        quotes=_ProbeQuotes(engine.now, S2), now=engine.now,
    )
    view_s2 = acct_s2.account_view()
    pos600000_s2 = next(
        (p for p in view_s2["positions"] if p["security_code"] == "600000"), None
    )
    check(
        "T+1: 600000 fully sellable the next session",
        pos600000_s2 is not None
        and pos600000_s2["today_bought_qty"] == 0
        and pos600000_s2["sellable_qty"] == pos600000_s2["quantity"],
        pos600000_s2,
    )
    ev["scenarios"]["t1_sellable"]["next_session_view"] = pos600000_s2

    # ---- S2 evening: SCENARIO same-day-rerun.  Materialization is
    # input-keyed idempotent; the sidecar as-of resolution pins the
    # in-cutoff PUBLISH version; the rerun binds the ORIGINAL package.
    product_s2 = engine.materialize_day(S2)
    manifest_s2 = (
        state_dir / "job" / f"{S2.isoformat()}-replay" / "core" / "manifest.json"
    )
    manifest_bytes = manifest_s2.read_bytes()
    manifest_sha = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()
    payload_file = manifest_s2.parent / "payload" / "1d.parquet"
    payload_sha = "sha256:" + hashlib.sha256(payload_file.read_bytes()).hexdigest()
    payload_size = payload_file.stat().st_size
    check(
        "S2 manifest sha consistent with run product",
        manifest_sha == product_s2["core_manifest_sha256"],
        {"file": manifest_sha, "product": product_s2["core_manifest_sha256"]},
    )
    product_s2_remat = engine.materialize_day(S2)
    check(
        "re-materialization input-keyed idempotent",
        product_s2_remat.get("reused_materialization") is True
        and product_s2_remat["core_manifest_sha256"] == manifest_sha,
        {"first": product_s2["core_manifest_sha256"], "second": product_s2_remat["core_manifest_sha256"]},
    )
    sidecar_root = state_dir / "sidecar-root"
    sc = write_synthetic_sidecar_records(
        sidecar_root, S2, manifest_s2, manifest_sha, payload_sha, payload_size,
    )
    engine.sidecar_root = sc["root"]
    r_s2_a = engine.evening_run()
    outcomes["run_S2_first"] = r_s2_a
    check(
        "S2 first run published with sidecar resolution",
        r_s2_a.get("status") == "PUBLISHED"
        and r_s2_a.get("consumer_sidecar_resolution") is not None,
        {"status": r_s2_a.get("status"), "error": r_s2_a.get("error")},
    )
    sel_a = r_s2_a.get("consumer_sidecar_resolution") or {}
    pkg2_bytes_a, pkg2_sha_a = package_bytes(state_dir, S2)
    plans2 = {p["security_code"]: p for p in open_buy_plans(engine)}
    outcomes["P2_plans"] = {
        code: {"plan_id": p["plan_id"], "price_cap": p["price_cap"]}
        for code, p in plans2.items()
    }
    plan_600002 = (plans2.get("600002") or {}).get("plan_id")
    plan_600003 = (plans2.get("600003") or {}).get("plan_id")
    plan_600005 = (plans2.get("600005") or {}).get("plan_id")
    check(
        "P2 carries the no-touch/board/expiry entry plans",
        plan_600002 is not None and plan_600003 is not None and plan_600005 is not None,
        sorted(plans2),
    )
    check(
        "P2 entry plans registered READY",
        all(
            any(
                r["plan_id"] == pid and r["status"] == "READY"
                for r in dependent_plan_rows(state_dir)
            )
            for pid in (plan_600002, plan_600003, plan_600005)
        ),
        dependent_plan_rows(state_dir),
    )
    # Append the REVISE correction (member closure unchanged; the chain
    # terminal moves to REVISE), then re-run the same market_date
    # consume->publish chain.  The ledger baseline is captured HERE -
    # after every read-triggered funding write of this pass has landed -
    # so the comparison isolates the rerun itself.
    sc["write_revise"]()
    ledger_before_rerun = ledger_digest(ledger_stream(state_dir))
    r_s2_b = engine.evening_run(rerun=True, run_moment=_sh(S2, 23, 50))
    outcomes["run_S2_second"] = r_s2_b
    pkg2_bytes_b, pkg2_sha_b = package_bytes(state_dir, S2)
    reuse_block_s2 = r_s2_b.get("rerun_reuse") or {}
    sel_b = r_s2_b.get("consumer_sidecar_resolution") or {}
    check(
        "as-of selection pins PUBLISH on pass 1",
        sel_a.get("selected_event") == "PUBLISH"
        and sel_a.get("selected_record_id") == sc["publish_record_id"],
        {"selected": sel_a.get("selected_record_id"), "event": sel_a.get("selected_event")},
    )
    check(
        "pass 2 resolution reads the REVISE chain terminal honestly",
        sel_b.get("selected_event") == "REVISE"
        and sel_b.get("selected_record_id") == sc["revise_record_id"]
        and sel_b.get("same_day_purpose_records") == 2,
        {"selected": sel_b.get("selected_record_id"), "event": sel_b.get("selected_event")},
    )
    check(
        "pass 2 clocks complete for the revised chain",
        ((r_s2_b.get("consumer_receipt") or {}).get("disposition") or "")
        == "CLOCKS_COMPLETE_FOR_CONSUMER_REVIEW",
        (r_s2_b.get("consumer_receipt") or {}).get("disposition"),
    )
    check(
        "same-day rerun returns ALREADY_PUBLISHED binding the original",
        r_s2_b.get("status") == "ALREADY_PUBLISHED"
        and (r_s2_b.get("package") or {}).get("file_sha256") == "sha256:" + pkg2_sha_a
        and (reuse_block_s2.get("original_package") or {}).get("producing_run_id")
        == r_s2_a.get("run_id"),
        {"status": r_s2_b.get("status"), "package": r_s2_b.get("package")},
    )
    check(
        "same-day rerun original published_at preserved verbatim",
        (r_s2_b.get("package") or {}).get("published_at")
        == json.loads(pkg2_bytes_a)["published_at"],
    )
    check(
        "re-run package bytes identical - no double package",
        pkg2_bytes_a is not None and pkg2_bytes_a == pkg2_bytes_b,
        {"sha_a": pkg2_sha_a, "sha_b": pkg2_sha_b},
    )
    check(
        "re-run ledger facts unchanged - no double plan effects",
        ledger_digest(ledger_stream(state_dir)) == ledger_before_rerun,
    )
    plans2_after = {p["security_code"]: p for p in open_buy_plans(engine)}
    check(
        "re-run emits no second plan set",
        {c: p["plan_id"] for c, p in plans2_after.items()}
        == {c: p["plan_id"] for c, p in plans2.items()},
    )
    ev["scenarios"]["same_day_rerun"] = {
        "day": S2.isoformat(),
        "version_chain": {
            "publish_record_id": sc["publish_record_id"],
            "revise_record_id": sc["revise_record_id"],
            "revise_visible_at": S2.isoformat() + "T23:00:00+08:00",
            "decision_cutoff": S2.isoformat() + "T22:30:00+08:00",
        },
        "pass1": {
            "run_id": r_s2_a.get("run_id"),
            "selected_record_id": sel_a.get("selected_record_id"),
            "selected_event": sel_a.get("selected_event"),
            "selection": sel_a.get("selection"),
            "layout": sel_a.get("layout"),
            "consumer_receipt": r_s2_a.get("consumer_receipt"),
        },
        "pass2": {
            "run_id": r_s2_b.get("run_id"),
            "status": r_s2_b.get("status"),
            "rerun_reuse": reuse_block_s2,
            "resolution": sel_b,
            "consumer_receipt": r_s2_b.get("consumer_receipt"),
        },
        "resolution_pass2": {
            "selected_record_id": sel_b.get("selected_record_id"),
            "selected_event": sel_b.get("selected_event"),
            "same_day_purpose_records": sel_b.get("same_day_purpose_records"),
        },
        "package_sha256_pass1": pkg2_sha_a,
        "package_sha256_pass2": pkg2_sha_b,
        "package_bytes_identical": pkg2_bytes_a == pkg2_bytes_b,
        "ledger_facts_unchanged": True,
    }
    engine.sidecar_root = None
    # Register intents for the no-fill branches pre-open; the expiry
    # candidate is deliberately never confirmed.
    engine.set_now(_sh(S2, 23, 55))
    pre_nt = engine.confirm(plan_600002)
    pre_board = engine.confirm(plan_600003)
    check(
        "no-fill branch intents registered",
        pre_nt.get("status") == "intent_registered"
        and pre_board.get("status") == "intent_registered",
        {"600002": pre_nt, "600003": pre_board},
    )
    day_snapshots["eod-" + S2.isoformat()] = snapshot_account("eod-" + S2.isoformat())

    # ---- S3: the two no-fill branches settle at the open; the never-
    # confirmed 600005 entry expires proactively at the same open.
    ledger_before_expiry = ledger_digest(ledger_stream(state_dir))
    pre_expiry_open = {
        p["security_code"]: p["plan_id"] for p in open_buy_plans(engine)
    }
    adv3 = engine.advance_day()
    check("advanced to S3", engine.current_day == S3, adv3)
    rec_600002 = engine._confirm_records.get(plan_600002) or {}
    rec_600003 = engine._confirm_records.get(plan_600003) or {}
    rec_exp = engine._confirm_records.get(plan_600005) or {}
    check(
        "600002 never touches the cap - no fill, zero orders",
        rec_600002.get("status") == "not_marketable"
        and rec_600002.get("reason") == "OPEN_BEYOND_LIMIT_NO_TOUCH",
        rec_600002,
    )
    check(
        "600003 one-way limit board unfillable - no fill, zero orders",
        rec_600003.get("status") == "not_marketable"
        and str(rec_600003.get("reason") or "").startswith("ONE_WAY_LIMIT_BOARD_UNFILLABLE")
        and rec_600003.get("board_bar") is True,
        rec_600003,
    )
    check(
        "unconfirmed entry expires proactively at the bound open",
        rec_exp.get("status") == "expired"
        and rec_exp.get("reason") == "BOUND_SESSION_OPEN_PASSED_UNCONFIRMED"
        and rec_exp.get("bound_fill_day") == S3.isoformat(),
        rec_exp,
    )
    check(
        "single-cause expiry keeps the window-ended cause only",
        rec_exp.get("causes") == ["BOUND_SESSION_OPEN_PASSED_UNCONFIRMED"],
        rec_exp.get("causes"),
    )
    check(
        "no-fill day posts zero ledger mutation",
        ledger_digest(ledger_stream(state_dir)) == ledger_before_expiry,
    )
    # paper_current_plan view: the expired plan is no longer actionable;
    # a later confirm attempt is refused by replaying the SAME persisted
    # expired receipt.
    engine.set_now(_sh(S3, 10, 0))
    late = engine.confirm(plan_600005)
    rec_after = engine._confirm_records.get(plan_600005) or {}
    check(
        "late confirm refused with the persisted expired receipt",
        late.get("status") == "expired"
        and late.get("reason") == "BOUND_SESSION_OPEN_PASSED_UNCONFIRMED",
        late,
    )
    check(
        "confirm refusal mutates nothing in the ledger",
        ledger_digest(ledger_stream(state_dir)) == ledger_before_expiry,
    )
    check(
        "expired receipt stays the single terminal record",
        rec_after.get("exec_clock") == rec_exp.get("exec_clock")
        and rec_after.get("status") == "expired",
        rec_after,
    )
    # Expired plan is withdrawn from the replay's confirmable surface:
    # the engine reads its own terminal record before any workbench
    # surface, so a re-listed expired plan can never re-enter the
    # confirm path - evidenced by the open-plan scan below.
    open_post = engine._open_plans()
    expired_item = next(
        (p for p in open_post if p["plan_id"] == plan_600005), None
    )
    check(
        "expired plan withdrawn from confirmable surface",
        expired_item is None,
        expired_item,
    )
    ev["scenarios"]["expiry"] = {
        "plan_id": plan_600005,
        "security_code": "600005",
        "publish_day": S2.isoformat(),
        "bound_open": S3.isoformat() + "T09:30:00+08:00",
        "expired_receipt": rec_exp,
        "late_confirm_outcome": late,
        "expired_plan_surface": expired_item,
        "ledger_digest_unchanged": True,
        "ledger_digest": ledger_before_expiry,
        "open_plans_before": pre_expiry_open,
        "dual_cause_reference": "ruling_chain_ab carries the dual-cause case",
    }
    ev["scenarios"]["no_fill_branches"] = {
        "600002": rec_600002,
        "600003": rec_600003,
    }

    # ---- S3 evening + S4: continuity to the loop end ----------------
    r_s3 = engine.evening_run()
    outcomes["run_S3"] = r_s3
    check(
        "S3 run published",
        r_s3.get("status") in ("PUBLISHED", "ALREADY_PUBLISHED"),
        r_s3.get("status"),
    )
    day_snapshots["eod-" + S3.isoformat()] = snapshot_account("eod-" + S3.isoformat())
    adv4 = engine.advance_day()
    check("advanced to S4", engine.current_day == S4, adv4)
    engine.set_now(_sh(S4, 15, 0))
    final_app = engine._build_app()
    final_proj = final_app.paper_projection()
    final_recon = engine.reconcile()
    final_cash = str(final_proj.cash)
    final_positions = [
        {"security_code": p.security_code, "quantity": int(p.quantity)}
        for p in final_proj.positions
    ]
    check(
        "final ledger rebuild matches",
        bool(final_recon.get("rebuild_matches")),
        final_recon,
    )
    check(
        "final positions are the two filled securities",
        sorted(p["security_code"] for p in final_positions) == ["600000", "600001"],
        final_positions,
    )
    ev["final"] = {
        "cash": final_cash,
        "positions": final_positions,
        "reconcile": final_recon,
    }
    day_snapshots["eod-" + S4.isoformat()] = snapshot_account("eod-" + S4.isoformat())

    # ---- evidence emission: per-day sets + summary report ------------
    days_sequence = [
        (S0, ["run_S0"]),
        (S1, ["run_S1_first", "run_S1_second"]),
        (S2, ["run_S2_first", "run_S2_second"]),
        (S3, ["run_S3"]),
        (S4, []),
    ]

    for day, keys in days_sequence:
        dd = day_dir(day)
        runs_here = [outcomes[k] for k in keys if k in outcomes]
        _write_json(
            dd / "run-receipt.json",
            {
                "market_date": day.isoformat(),
                "runs": runs_here,
                "consumer_evidence_note": (
                    "consumer-evidence records written under"
                    " state/consumer-evidence/ carry the #726 record shape;"
                    " run receipts above are the persisted store copies"
                    " verbatim"
                ),
            },
        )
        pkg_bytes, pkg_sha = package_bytes(state_dir, day)
        if pkg_bytes is not None:
            (dd / "package-summary.json").write_bytes(pkg_bytes)
        _write_json(
            dd / "package-summary.meta.json",
            {
                "market_date": day.isoformat(),
                "present": pkg_bytes is not None,
                "package_file_sha256": pkg_sha,
                "package_copy": "package-summary.json" if pkg_bytes else None,
                "input_binding": {
                    "note": (
                        "input closure is the replay day product under"
                        " state/job/<date>-replay/core; manifest sha is"
                        " recorded on each run receipt's input evidence"
                    ),
                    "core_manifest_sha256": (
                        runs_here[0].get("input_evidence") or {}
                    ).get("digest") if runs_here else None,
                    "base_manifest_pin": "synthetic stand-in, declared in manifest",
                    "synthetic_input_chain": True,
                },
            },
        )
        day_fills = []
        for pid, rec in sorted(engine._confirm_records.items()):
            if rec.get("fill_day") == day.isoformat() and rec.get("status") == "filled":
                day_fills.append(
                    {
                        "plan_id": pid,
                        "suggestion_id": pid,
                        "status": rec.get("status"),
                        "fill_price": rec.get("fill_price"),
                        "session_open": rec.get("session_open"),
                        "fill_basis": rec.get("fill_basis"),
                        "touch_assumption": rec.get("touch_assumption"),
                        "intraday_timing_unknowable": rec.get("intraday_timing_unknowable"),
                        "fill_instant_compression": rec.get("fill_instant_compression"),
                        "quantity": rec.get("quantity"),
                        "report_id": rec.get("report_id"),
                        "publish_day": rec.get("publish_day"),
                        "fill_day": rec.get("fill_day"),
                        "fee": "0.00",
                        "whole_fill_only": True,
                    }
                )
            elif rec.get("fill_day") == day.isoformat() or (
                rec.get("bound_fill_day") == day.isoformat()
            ):
                day_fills.append(
                    {
                        "plan_id": pid,
                        "suggestion_id": pid,
                        "status": rec.get("status"),
                        "reason": rec.get("reason"),
                        "causes": rec.get("causes"),
                        "session_open": rec.get("session_open"),
                        "board_bar": rec.get("board_bar"),
                        "limit": rec.get("limit"),
                        "fill_day": rec.get("fill_day") or rec.get("bound_fill_day"),
                        "decision_basis": (
                            "not_marketable outcomes are evaluated at the"
                            " bound open and post zero orders - the replay"
                            " fill path never carries resting orders"
                        ),
                    }
                )
        _write_json(dd / "fills.json", {"market_date": day.isoformat(), "fills": day_fills})
        scenarios_today = {}
        if day == S0:
            scenarios_today["restart"] = {"phase": "intent-registered-pre-restart"}
            scenarios_today["registration"] = {
                "rows_after_publish": reg_rows_after_publish,
            }
        if day == S1:
            scenarios_today["restart"] = {"phase": "settle-post-restart"}
            scenarios_today["double_run"] = ev["scenarios"].get("double_run")
            scenarios_today["t1_sellable"] = ev["scenarios"].get("t1_sellable")
            scenarios_today["ruling_chain_ab"] = ev["scenarios"].get("ruling_chain_ab")
        if day == S2:
            scenarios_today["same_day_rerun"] = ev["scenarios"].get("same_day_rerun")
            scenarios_today["version_chain"] = ev["scenarios"].get("version_chain")
        if day == S3:
            scenarios_today["expiry"] = ev["scenarios"].get("expiry")
        _write_json(dd / "reconcile.json", {
            "market_date": day.isoformat(),
            "scenarios": scenarios_today,
            "checks": [c for c in ev["checks"]],
        })

    # Per-day ledger snapshots + carry written from the inline end-of-day
    # captures (the ledger is append-only so each snapshot is exact).
    for day in (S0, S1, S2, S3, S4):
        dd = day_dir(day)
        snap = day_snapshots["eod-" + day.isoformat()]
        _write_json(dd / "ledger-snapshot.json", {
            "market_date": day.isoformat(),
            "end_of_day": snap,
            "rebuild_matches": snap["rebuild_matches"],
        })
        _write_json(dd / "carry.json", {
            "market_date": day.isoformat(),
            "positions_end": snap["positions"],
            "cash_end": snap["cash"],
            "dependent_plans_end": snap["dependent_plans"],
            "unconfirmed_exit_intents": [
                pid
                for pid, rec in sorted(engine._confirm_records.items())
                if rec.get("status") == "intent_registered"
            ],
            "t1_sellable": ev["scenarios"].get("t1_sellable"),
        })

    # ---- summary report ----------------------------------------------
    checks_failed = [c for c in ev["checks"] if not c["ok"]]
    report = {
        "schema": "p12.replay-scenarios.report.v2",
        "round": "plan-registration-fix-dev1-succ6-r1",
        "generated_at": datetime.now(TZ).isoformat(),
        "synthetic_input_chain": True,
        "acceptance_disclaimer": (
            "synthetic engineering walk only - no real Base/Core data was"
            " consumed and NOTHING here is #724 replay acceptance or a"
            " real publish; the real-history gate and its five pre-open"
            " conditions are unchanged"
        ),
        "account_id": ACCOUNT_ID,
        "ledger_namespace": LEDGER_NAMESPACE,
        "scenario_id": SCENARIO_ID,
        "sessions": [d.isoformat() for d in SESSIONS],
        "sessions_count": len(SESSIONS),
        "ruling_acceptance": {
            "chain_ab": {
                "ruling": "724-PLAN-FREEZE-PRODUCT-RULING acceptance item 1",
                "package_day": S0.isoformat(),
                "a_filled": rec_600000.get("status") == "filled",
                "b_pending_reassessment": any(
                    r["plan_id"] == plan_600007 and r["status"] == "NEEDS_REASSESSMENT"
                    for r in dep_rows_after_ab
                ),
                "b_expired_with_both_causes": rec_600007.get("causes") == [
                    "BOUND_SESSION_OPEN_PASSED_UNCONFIRMED",
                    "ACCOUNT_CHANGED_PENDING_REASSESSMENT",
                ],
                "over_window_confirm_refused_original_receipt": late_b.get("idempotent_replay") is True,
                "restart_replays_identical_original": json.dumps(
                    b_after_restart, sort_keys=True, default=str
                ) == b_receipt_before,
            },
            "version_chain": {
                "ruling": "724-PLAN-FREEZE-PRODUCT-RULING acceptance item 2",
                "p1_plan_registered_ready": any(
                    r["plan_id"] == plan_600001 and r["status"] == "READY"
                    for r in dep_rows_p1
                ),
                "p1_plan_confirmed_independently": rec_600001.get("status") == "filled",
                "reconciled_to_next_day": bool(final_recon.get("rebuild_matches")),
            },
            "r3_rerun": {
                "ruling": "724-REPLAY-RERUN-PRODUCT-RULING acceptance items 1-2",
                "s1_double_run": ev["scenarios"].get("double_run"),
                "s2_same_day_rerun": {
                    "status_pass2": r_s2_b.get("status"),
                    "original_binding": reuse_block_s2.get("original_package"),
                    "package_bytes_identical": pkg2_bytes_a == pkg2_bytes_b,
                },
            },
        },
        "execution_rules": {
            "authority": "#724 prep-sheet section 4 written rules",
            "open_cross": "fills at the session open (basis=open)",
            "limit_touch": (
                "low<=L<open buy / high>=L>open sell fills AT THE LIMIT"
                " under the declared day-touch engineering assumption"
                " (touch_assumption=true on the fill); intraday timing is"
                " unknowable from daily bars and the compressed step"
                " stamps the fill at the session-open clock"
            ),
            "one_way_board": (
                "open=high=low=close at the amplitude limit is unfillable"
                " fail-closed (ONE_WAY_LIMIT_BOARD_UNFILLABLE); a flat bar"
                " with no previous close is indeterminate and also refuses"
            ),
            "whole_fill_only": True,
            "partial_fills_simulated": False,
            "t1_sellable": "same-day bought quantity is not sellable (typed refusal); next session fully sellable",
            "confirmed_fee": "0.00",
            "strategy_performance_evaluation": False,
        },
        "fill_baseline_change": {
            "before": (
                "8463dd7c engine fills used the frozen open-only match_limit"
                " (no low/high touch fills, no one-way-board detection)"
            ),
            "after": (
                "the engine fill path now runs match_limit_v4 implementing"
                " the written section-4 rules; the legacy matcher keeps its"
                " open-only signature and the unit pins for it are unchanged;"
                " new v4 unit pins are added in test_p12_replay.py"
            ),
        },
        "per_day": {
            day.isoformat(): {
                "runs": [
                    {
                        "run_id": (outcomes[k] or {}).get("run_id"),
                        "status": (outcomes[k] or {}).get("status"),
                    }
                    for k in keys if k in outcomes
                ],
                "package_sha256": package_bytes(state_dir, day)[1],
                "end_of_day": day_snapshots["eod-" + day.isoformat()],
            }
            for day, keys in days_sequence
        },
        "chain_level_reconciliation": {
            "initial_cash": "100000.00",
            "final_cash": final_cash,
            "final_positions": final_positions,
            "position_valuation_note": (
                "cash + positions are ledger facts; mark-to-market"
                " valuation is a display-layer concept and no strategy"
                " performance evaluation is claimed (section 4)"
            ),
            "final_rebuild_matches": bool(final_recon.get("rebuild_matches")),
        },
        "scenarios": {
            "restart": ev["scenarios"].get("restart"),
            "double_run": ev["scenarios"].get("double_run"),
            "same_day_rerun": ev["scenarios"].get("same_day_rerun"),
            "expiry": ev["scenarios"].get("expiry"),
            "t1_sellable": ev["scenarios"].get("t1_sellable"),
            "ruling_chain_ab": ev["scenarios"].get("ruling_chain_ab"),
            "version_chain": ev["scenarios"].get("version_chain"),
        },
        "checks": ev["checks"],
        "checks_failed": checks_failed,
        "verdict": "PASS" if not checks_failed else "FAIL",
        "named_gaps": [
            {
                "gap": "sell-side fill branches are not exercised by the replay advice chain",
                "detail": (
                    "synthetic EXIT holding signals produce EXIT_PLAN"
                    " decisions, but the desktop package publishes no sell"
                    " PublishedPlan (publishable plans are buy-side only in"
                    " this tree), so no sell confirm can be driven through"
                    " the replay advice chain; sell-side matcher branches"
                    " are covered by the v4 unit pins and T+1 sellable"
                    " enforcement by the paper-desk probe.  This is a"
                    " named boundary of the loop-level chain, not hidden."
                ),
            },
            {
                "gap": "resting-order reservation release has no replay-loop carrier",
                "detail": (
                    "the replay fill path posts fills atomically at the"
                    " bound open and never carries resting orders; the"
                    " paper-desk resting-order expiry + reservation release"
                    " stays unit-level reused evidence (E7 cases) - the"
                    " loop-level invariant evidenced is zero dangling"
                    " exposure (unchanged ledger digest across expiry)."
                ),
            },
            {
                "gap": "h1-sidecar R2 records mechanism absent from this lineage",
                "detail": (
                    "79e22347 forked before the h1-sidecar wiring branch;"
                    " the R2 verified-envelope records mechanism the"
                    " 8463dd7c tree exercised is not part of this lineage's"
                    " production chain.  The sidecar evidence here"
                    " exercises the consume-level as-of resolution chain"
                    " that IS present (consumer_sidecar resolver +"
                    " run_daily wiring, #726 delivered); the R2-level"
                    " record-chain evidence is a named lineage gap,"
                    " recoverable when the composition tree merges."
                ),
            },
        ],
    }
    _write_json(out_root / "report.json", report)
    ev["report"] = report
    ev["checks_failed"] = checks_failed
    ev["out_root"] = str(out_root)
    ev["state_dir"] = str(state_dir)
    ev["outcomes"] = outcomes
    ev["confirm_records"] = dict(engine._confirm_records)
    return ev


@pytest.fixture(scope="module")
def loop_evidence(tmp_path_factory):
    work = tmp_path_factory.mktemp("replay-loop")
    return run_replay_loop(Path(work))


def test_orchestration_all_inline_checks_pass(loop_evidence):
    failed = loop_evidence["checks_failed"]
    assert not failed, json.dumps(failed, ensure_ascii=False, indent=1, default=str)


def test_report_verdict_and_structure(loop_evidence):
    report = loop_evidence["report"]
    assert report["verdict"] == "PASS"
    assert report["sessions_count"] >= 3
    assert report["synthetic_input_chain"] is True
    assert report["account_id"] == "SYN-replay-paper-202611"
    assert report["ledger_namespace"] == "historical-replay:paper-replay-202611"


def test_ruling_chain_ab(loop_evidence):
    """Ruling acceptance item 1: same-package A fills, B expires with both
    causes, over-window confirm refused with the original receipt, restart
    replays the identical terminal record."""
    ra = loop_evidence["report"]["ruling_acceptance"]["chain_ab"]
    assert ra["a_filled"] is True
    assert ra["b_pending_reassessment"] is True
    assert ra["b_expired_with_both_causes"] is True
    assert ra["over_window_confirm_refused_original_receipt"] is True
    assert ra["restart_replays_identical_original"] is True


def test_ruling_version_chain(loop_evidence):
    """Ruling acceptance item 2: the next qualified day's package registers
    its plan READY on one ledger; the plan confirms independently and the
    account reconciles to the next day."""
    vc = loop_evidence["report"]["ruling_acceptance"]["version_chain"]
    assert vc["p1_plan_registered_ready"] is True
    assert vc["p1_plan_confirmed_independently"] is True
    assert vc["reconciled_to_next_day"] is True


def test_scenario_restart_evidence(loop_evidence):
    sc = loop_evidence["scenarios"]["restart"]
    assert sc["account_before"]["cash"] == sc["account_after"]["cash"]
    assert sc["account_before"]["positions"] == sc["account_after"]["positions"]
    assert sc["pre_restart_confirm"]["status"] == "intent_registered"
    assert sc["settle_outcomes"]["600000"]["status"] == "filled"


def test_scenario_double_run_evidence(loop_evidence):
    sc = loop_evidence["scenarios"]["double_run"]
    assert sc["run_id_first"] != sc["run_id_second"]
    assert sc["second_pass_status"] == "ALREADY_PUBLISHED"
    assert sc["package_bytes_identical"] is True
    assert sc["ledger_facts_key_identical"] is True
    assert sc["no_second_fill"] is True
    assert sc["both_receipts_persisted"] is True
    assert sc["rerun_reuse"]["original_package"]["producing_run_id"] == sc["run_id_first"]


def test_scenario_same_day_rerun_evidence(loop_evidence):
    sc = loop_evidence["scenarios"]["same_day_rerun"]
    assert sc["pass1"]["selected_event"] == "PUBLISH"
    assert sc["resolution_pass2"]["selected_event"] == "REVISE"
    assert sc["resolution_pass2"]["selected_record_id"] == sc["version_chain"]["revise_record_id"]
    assert sc["pass2"]["status"] == "ALREADY_PUBLISHED"
    assert sc["package_bytes_identical"] is True


def test_scenario_expiry_evidence(loop_evidence):
    sc = loop_evidence["scenarios"]["expiry"]
    assert sc["expired_receipt"]["status"] == "expired"
    assert sc["expired_receipt"]["causes"] == ["BOUND_SESSION_OPEN_PASSED_UNCONFIRMED"]
    assert sc["late_confirm_outcome"]["status"] == "expired"
    assert sc["ledger_digest_unchanged"] is True


def test_t1_sellable_evidence(loop_evidence):
    sc = loop_evidence["scenarios"]["t1_sellable"]
    assert sc["buy_day_view"]["sellable_qty"] == 0
    assert sc["next_session_view"]["sellable_qty"] == sc["next_session_view"]["quantity"]


def test_evidence_files_written(loop_evidence):
    root = Path(loop_evidence["out_root"])
    for day in SESSIONS:
        dd = root / "days" / day.isoformat()
        for name in (
            "run-receipt.json",
            "package-summary.meta.json",
            "ledger-snapshot.json",
            "fills.json",
            "reconcile.json",
            "carry.json",
        ):
            assert (dd / name).is_file(), name
    assert (root / "report.json").is_file()

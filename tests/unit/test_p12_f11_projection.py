# --- fullpool-evaluation-dev1-r1 / SMOKE-F11-DECISION (sha256 6e433cfb):
# F11 corporate-action input projects per security from the SAME signed
# coverage input the admission layer consumes.  Matrix:
# (1) verified_event security maps terms verbatim and passes the gate;
# (2) verified_none gets the explicit zero-event shape;
# (3) unknown/unresolved securities are refused, never defaulted;
# (4) manifest-verbatim corporate_actions is never overridden (flat legacy
#     path byte-identical);
# (5) no projection without the formal resolution (strict callers unchanged);
# (6) the consumer never derives effective adjustment factors.
from __future__ import annotations

import json

import pytest

from quanthus.p12_daily.coverage_admission import (
    CoverageInput,
    SecurityCoverage,
    WindowCoverage,
    project_corporate_actions_from_coverage,
)


def _win(state, events=(), window="scan_two_session"):
    return WindowCoverage(
        window=window,
        event_state=state,
        sessions=(),
        events=tuple(events),
        refs=(),
        proven_at=None,
        register_id="r1",
        negative_closure=None,
        pending=None,
        raw={},
    )


def _entry(code, scan, ret):
    return SecurityCoverage(
        security_code=code,
        security_id="sid-" + code,
        listing_id="lid-" + code,
        venue_id="vid",
        windows={"scan_two_session": scan, "returns_61_session": ret},
    )


def _cov(pool):
    return CoverageInput(
        schema_version="x",
        signed_original={},
        batch_binding={"batch_id": "b1", "market_date": None, "decision_cutoff": None},
        pool=pool,
        input_sha256="sha256:test",
        path=None,
    )


_EVENT = {
    "ex_date": "2026-10-19",
    "cash_gross_per_share": "0.20",
    "bonus_share_ratio": "0.01",
    "transfer_share_ratio": "0.02",
    "notice_day": "2026-10-09",
    "implementation_sha256": "x",
}


def test_verified_event_maps_terms_verbatim():
    pool = {
        "601799": _entry(
            "601799",
            _win("verified_none"),
            _win("verified_event", [_EVENT], "returns_61_session"),
        ),
    }
    out = project_corporate_actions_from_coverage(_cov(pool))
    row = out["per_security"]["601799"]
    assert row["state"] == "verified_event"
    # cash verbatim; bonus = bonus + transfer combined once (never double)
    assert row["cash_dividend_per_share"] == "0.20"
    assert row["bonus_share_ratio"] == "0.03"
    assert row["exceptions"] == []


def test_verified_none_zero_event_shape():
    pool = {
        "000001": _entry(
            "000001",
            _win("verified_none"),
            _win("verified_none", window="returns_61_session"),
        ),
    }
    out = project_corporate_actions_from_coverage(_cov(pool))
    row = out["per_security"]["000001"]
    assert row["state"] == "verified_none"
    assert row["cash_dividend_per_share"] == "0.00"
    assert row["bonus_share_ratio"] == "0.00"
    assert row["exceptions"] == []


def test_unknown_security_unmapped_and_counted():
    pool = {
        "600136": _entry(
            "600136",
            _win("unknown"),
            _win("verified_none", window="returns_61_session"),
        ),
    }
    out = project_corporate_actions_from_coverage(_cov(pool))
    # SMOKE-F11-DECISION: unknown is not mapped - its refusal rides the
    # admission layer per-security isolation, the projection never carries
    # it (no fabricated zero-event shape either).
    assert "600136" not in out["per_security"]
    assert out["projection_stats"]["unmapped_unknown"] == 1
    assert out["projection_stats"]["mapped"] == 0


def test_conflicting_terms_never_silently_pick():
    ev2 = dict(_EVENT, cash_gross_per_share="0.40")
    pool = {
        "600000": _entry(
            "600000",
            _win("verified_event", [_EVENT]),
            _win("verified_event", [ev2], "returns_61_session"),
        ),
    }
    out = project_corporate_actions_from_coverage(_cov(pool))
    assert "600000" not in out["per_security"]
    assert out["projection_stats"]["unmapped_conflict"] == 1


def test_no_factor_derivation_anywhere():
    pool = {
        "601799": _entry(
            "601799",
            _win("verified_none"),
            _win("verified_event", [_EVENT], "returns_61_session"),
        ),
    }
    out = project_corporate_actions_from_coverage(_cov(pool))
    blob = json.dumps(out)
    assert "effective_adjustment_factor" not in blob
    assert out["provenance"] == "d2_signed_coverage_projection"


def test_event_terms_dedupe_across_windows():
    # the same event riding both windows dedupes on identical terms
    pool = {
        "601799": _entry(
            "601799",
            _win("verified_event", [_EVENT]),
            _win("verified_event", [dict(_EVENT)], "returns_61_session"),
        ),
    }
    out = project_corporate_actions_from_coverage(_cov(pool))
    row = out["per_security"]["601799"]
    assert row["state"] == "verified_event"
    assert row["cash_dividend_per_share"] == "0.20"


# --- gate-level: run_daily consumes the projection shape ----------------------
# These drive the REAL H1 injection + production adapter through run_daily
# (same fixture family as the coverage adapter e2e).  The projection kwarg is
# passed directly - exactly what the CLI formal branch does after resolving
# coverage.

from datetime import datetime, time
from pathlib import Path

from quanthus.p12_daily.daily_job import run_daily, _injection_input_evidence
from tests.unit.test_p12_daily_runtime import make_product
from tests.unit.test_p12_formal_runner_smoke import MD, TZ, make_injection


def _strip_manifest_ca(prod):
    core = next(prod.glob("*/core"))
    manifest_path = core / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest.pop("corporate_actions", None)
    manifest_path.write_text(json.dumps(manifest, sort_keys=True))
    import hashlib as _hl

    msha = "sha256:" + _hl.sha256(manifest_path.read_bytes()).hexdigest()
    index = json.loads((prod / "DATES.json").read_text())
    index["dates"][MD.isoformat()]["core_manifest_sha256"] = msha
    (prod / "DATES.json").write_text(json.dumps(index, sort_keys=True))
    pointer = json.loads((prod / "CURRENT_DAILY_CORE_BASE24.json").read_text())
    pointer["entry"]["core_manifest_sha256"] = msha
    pointer["index_sha256"] = "sha256:" + _hl.sha256((prod / "DATES.json").read_bytes()).hexdigest()
    (prod / "CURRENT_DAILY_CORE_BASE24.json").write_text(json.dumps(pointer))


def _projection(rows):
    return {
        "per_security": rows,
        "provenance": "d2_signed_coverage_projection",
        "batch_id": "b1",
        "input_sha256": "sha256:test",
    }


def _drive(tmp_path, projection, *, strip_manifest=True):
    built = make_injection(tmp_path, MD, trend=False)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    make_product(prod, MD.isoformat())
    if strip_manifest:
        _strip_manifest_ca(prod)
    from quanthus.p12_daily.p11_formal_runner import (
        assemble_formal_runner,
        load_formal_runner_config,
    )
    from tests.unit.p12_coverage_fixtures import write_coverage_registration, registration_cfg_fragment
    from tests.unit.test_p12_coverage_v2_adapter import CONFIG_PATH
    cutoff = datetime.combine(MD, time(22, 30), TZ)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=cutoff,
        core_sha256="sha256:" + "0" * 64, securities=None, batch_id="syn-b1",
    )
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg = dict(cfg)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
    runner = assemble_formal_runner(
        cfg, injection_evidence=injection,
        repo_root=Path(__file__).resolve().parents[2],
    )
    return run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=cutoff + __import__("datetime").timedelta(minutes=1),
        decision_cutoff=cutoff,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=_injection_input_evidence(injection),
        corporate_actions_projection=projection,
    )


def test_gate_projection_verified_event_passes_f11(tmp_path):
    proj = _projection(
        {
            "600000": {
                "state": "verified_event",
                "windows": {},
                "cash_dividend_per_share": "0.20",
                "bonus_share_ratio": "0.03",
                "exceptions": [],
            },
        }
    )
    receipt = _drive(tmp_path, proj)
    block = receipt.get("input_block") or {}
    # F11 no longer the blocker: the run either proceeds or stops at a
    # different, honest gate - never at corporate_actions.
    assert "corporate_actions" not in (block.get("missing_members") or []), json.dumps(block)[:400]


def test_gate_empty_projection_blocks_f11(tmp_path):
    # zero qualified scope: nothing mapped at all -> the original day-level
    # refusal stands verbatim (consumption convention v1).
    proj = _projection({})
    receipt = _drive(tmp_path, proj)
    assert receipt["status"] == "INPUT_BLOCKED"
    assert "corporate_actions" in receipt["input_block"]["missing_members"]


def test_gate_unknown_entries_defensively_refused(tmp_path):
    # defensive: a caller-injected unknown entry is refused per security,
    # never defaulted to zero events (unknown securities never arise from the
    # real projection - they are unmapped upstream).
    proj = _projection({"600000": {"state": "unknown", "windows": {}}})
    receipt = _drive(tmp_path, proj)
    assert receipt["status"] == "INPUT_BLOCKED"
    assert "corporate_actions" in receipt["input_block"]["missing_members"]
    assert "coverage unknown for securities" in receipt["input_block"]["detail"]


def test_gate_manifest_key_never_overridden(tmp_path):
    # manifest keeps its verbatim corporate_actions: an all-unknown projection
    # must NOT block - the byte-faithful manifest attestation wins.
    proj = _projection({"600000": {"state": "unknown", "windows": {}}})
    receipt = _drive(tmp_path, proj, strip_manifest=False)
    block = receipt.get("input_block") or {}
    assert "corporate_actions" not in (block.get("missing_members") or [])


def test_gate_no_projection_still_blocks(tmp_path):
    receipt = _drive(tmp_path, None)
    assert receipt["status"] == "INPUT_BLOCKED"
    assert "corporate_actions" in receipt["input_block"]["missing_members"]

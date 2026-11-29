"""FR-IR-B4 wire/display-layer verification (formal-runner-rework-dev1-succ6-r1).

Reproduces the DISPLAY-LAYER-PROBE against the reworked transport: the
three outcome layers reach the desktop wire with the signed-closure
exclusion originals server-side projected; qualified results and
price-bound exclusions coexist; missing originals / reference mismatch /
old receipts each keep their named or additive-compatible shape.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from quanthus.platform.p12.transport import _run_receipt

TZ = timezone(timedelta(hours=8))
MD = date(2026, 11, 20)


def _drive(tmp_path, trend):
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T
    return T.run_formal_day(tmp_path, trend=trend)


# ---------------------------------------------------------------------------
# outcome 1: clean evaluated-no-action
# ---------------------------------------------------------------------------


def test_wire_clean_no_action_layer(tmp_path):
    """A qualified no-candidate evaluation projects evaluated_no_action with
    the evaluation block: batch/run/scope/package identity present, zero
    exclusions, verified evidence state."""
    result = _drive(tmp_path / "flat", trend=False)
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED"
    wire = _run_receipt(receipt)
    evaluation = wire["evaluation"]
    assert evaluation is not None
    assert evaluation["outcome"] == "evaluated_no_action"
    assert evaluation["schema_version"] == "p12.run-evaluation.v1"
    assert evaluation["evaluated_count"] >= 1
    assert evaluation["excluded_count"] == 0
    assert evaluation["excluded_security_codes"] == []
    assert evaluation["producer_id"] == "p11.fixed-rule-day"
    assert evaluation["run_id"] == receipt["evaluation_receipt"]["run_id"]
    assert evaluation["batch_id"]
    assert evaluation["package_id"]
    assert evaluation["source_closure_digest"]
    assert evaluation["evidence_state"] == "verified"
    assert wire["exclusions"] == []
    # no wire leakage of the internal mapping key
    assert "_closure_originals" not in evaluation


# ---------------------------------------------------------------------------
# outcome 2: candidates excluded pre-expert, qualified results coexistent
# ---------------------------------------------------------------------------


def test_wire_pre_expert_exclusion_layer_with_coexisting_qualified(tmp_path):
    """The trend shape qualifies the scan and the candidate is excluded pre-expert.

    BEFORE (pre launch-wiring-dev1-r1): missing price_bound excluded every
    scan-qualified candidate unconditionally.  AFTER: the cap derives from the
    same-batch T close, so the pre-expert exclusion layer reproduces only when
    the T close cannot honestly derive - here the fixture scales all closes to
    a sub-tick level (close_scale=0.00005 floors the T close below the 0.01
    tick - 0.0005 only reaches 0.05 which still derives a valid bound),
    the documented missing-value family.  The wire still distinguishes
    candidates_excluded_pre_expert from a clean empty day, carries the
    per-security originals verbatim, and the qualified evaluation scope
    still includes the excluded security.
    """
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T
    result = T.run_formal_day(tmp_path / "trend", trend=True, close_scale=0.00005)
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED"
    wire = _run_receipt(receipt)
    evaluation = wire["evaluation"]
    assert evaluation["outcome"] == "candidates_excluded_pre_expert"
    assert evaluation["price_bound_excluded_count"] >= 1
    assert evaluation["excluded_count"] >= 1
    assert "600000" in evaluation["excluded_security_codes"]
    # the qualified evaluation scope coexists: the excluded security is
    # counted inside the evaluated universe (C03 actual step coverage)
    evaluation_receipt = receipt["evaluation_receipt"]
    assert "600000" in (evaluation_receipt.get("evaluated_universe") or ())
    assert evaluation["evaluated_count"] >= 1
    # the wire exclusion rows carry the verbatim closure original fields
    rows = [r for r in wire["exclusions"] if r["security_code"] == "600000"]
    assert rows, "wire must project the per-security exclusion rows"
    row = rows[0]
    assert row["reason_code"] == "feature_projection_invalid"
    # the projection-issues contract names every genuinely-invalid field
    # verbatim: a sub-tick close invalidates mark_price AND the derived
    # price_bound together, so the member field is the combined list.
    assert "price_bound" in str(row["member_or_field"]).split("|")
    assert row["scope"] == "new_entry"
    assert row["at"]
    # the receipt-level exclusions now transport the same evidence end to end
    assert receipt["exclusions"], "runner exclusions reach the stored receipt"

# ---------------------------------------------------------------------------
# outcome 3: evaluation incomplete
# ---------------------------------------------------------------------------


def test_wire_evaluation_incomplete_layer(tmp_path):
    """A run whose evaluation cannot complete (runner blocked inside its seam
    with no decision_set) surfaces evaluation_incomplete - never a fake
    complete evaluation; the input block reason remains the display source."""
    import sys
    sys.path.insert(0, "tests/unit")
    from tests.unit import test_p12_formal_runner_smoke as T
    from tests.unit.test_p12_daily_runtime import make_product
    from quanthus.p12_daily.daily_job import run_daily
    from quanthus.p12_daily.rule_runner import RunnerOutput

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, T.MD.isoformat())
    state = tmp_path / "state"
    cfg = T.load_formal_runner_config(T.CONFIG_PATH)
    runner = T.assemble_formal_runner(cfg, injection_evidence=None, repo_root=Path(__file__).resolve().parents[2])
    receipt = run_daily(
        state_dir=state, job_root=prod, runner=runner,
        market_date=T.MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=T.RUN_MOMENT,
        decision_cutoff=T.CUTOFF,
        holdings=(),
        account_mode="simulation",
    )
    assert receipt["status"] == "INPUT_BLOCKED"
    wire = _run_receipt(receipt)
    evaluation = wire["evaluation"]
    assert evaluation is not None
    assert evaluation["outcome"] == "evaluation_incomplete"
    assert evaluation["evidence_state"] == "originals_missing"
    # the input block reason remains the primary display source
    assert wire["input_block"]["missing_members"] == ["history_inputs"]


def test_wire_incomplete_with_present_closure_not_missing():
    """A gate-blocked run that DOES carry evaluation evidence projects
    evaluation_incomplete with verified originals - distinct from missing
    originals (the run blocked despite evidence existing)."""
    receipt = {
        "schema_version": "quanthus.p12.daily-run.v1",
        "run_id": "gate-blocked-1",
        "market_date": "2026-11-20",
        "status": "INPUT_BLOCKED",
        "started_at": "2026-11-20T22:31:00+08:00",
        "runner": {"ref_id": "x", "version": "1", "digest": "d"},
        "input_block": {"reason_code": "INPUT_UNAVAILABLE", "detail": "gate", "affected_scope": "new_entries", "missing_members": ["evaluation_receipt"], "recovery_condition": "fix"},
        "package": None,
        "exclusions": [],
        "evaluation_receipt": {"producer_id": "p11.fixed-rule-day", "run_id": "gate-blocked-1", "evaluated_count": 1, "qualified_count": 0, "evaluated_universe": ["600000"], "source_closure_digest": "sha256:x"},
        "source_closure": {"batch_id": "b1", "exclusions": [], "p12_core": {"package_id": "core-1"}},
    }
    wire = _run_receipt(receipt)
    evaluation = wire["evaluation"]
    assert evaluation is not None
    assert evaluation["outcome"] == "evaluation_incomplete"


# ---------------------------------------------------------------------------
# evidence integrity: mismatch and old-receipt compatibility
# ---------------------------------------------------------------------------


def test_wire_reference_mismatch_named(tmp_path):
    """A closure whose bytes no longer match the declared digest is named
    reference_mismatch - never presented as verified evidence."""
    result = _drive(tmp_path / "flat", trend=False)
    receipt = result["receipt"]
    assert receipt["status"] == "PUBLISHED"
    # tamper the SIGNED closure bytes after the digest was issued: the
    # digest binds the nested p11_closure bytes, so corrupt those.
    tampered = dict(receipt)
    closure = dict(receipt["source_closure"])
    inner = dict(closure["p11_closure"])
    inner["batch_id"] = "tampered-batch"
    closure["p11_closure"] = inner
    tampered["source_closure"] = closure
    wire = _run_receipt(tampered)
    evaluation = wire["evaluation"]
    assert evaluation["evidence_state"] == "reference_mismatch"


def test_wire_old_receipt_additive_compatibility():
    """An old stored receipt without closure/evaluation keys projects the
    original wire shape with evaluation absent - older consumers keep the
    historical reading surface intact."""
    old = {
        "schema_version": "quanthus.p12.daily-run.v1",
        "run_id": "old-run-1",
        "market_date": "2026-11-19",
        "status": "PUBLISHED",
        "started_at": "2026-11-19T22:31:00+08:00",
        "elapsed_ms": 10,
        "runner": {"ref_id": "legacy", "version": "1", "digest": "d"},
        "package": {"package_id": "legacy-pkg", "admission_disposition": "empty_advice"},
        "input_block": None,
        "exclusions": [],
    }
    wire = _run_receipt(old)
    assert wire["evaluation"] is None
    assert wire["run_id"] == "old-run-1"
    assert wire["package"]["package_id"] == "legacy-pkg"
    assert wire["exclusions"] == []
    assert wire["input_block"] is None


# ---------------------------------------------------------------------------
# desktop rendering surface: the three display artifacts exist on the page
# ---------------------------------------------------------------------------


def test_vue_template_carries_three_layer_artifacts():
    """The desktop workbench template renders each outcome layer distinctly:
    the pre-expert exclusion banner, the evaluation-incomplete banner and
    the split empty-advice headline."""
    vue = (Path(__file__).resolve().parents[2] / "product-web/src/p12/views/P12Workbench.vue").read_text()
    assert "p12-pre-expert-exclusion-" in vue
    assert "缺买入价格上限，未形成买入建议" in vue
    assert "p12-evaluation-incomplete" in vue
    assert "本次未完成评估" in vue
    assert "本次评估无操作" in vue
    assert "evaluationOutcome" in vue
    assert "candidates_excluded_pre_expert" in vue


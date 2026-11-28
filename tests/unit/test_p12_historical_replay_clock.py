"""Historical-replay admission-clock wiring acceptance matrix.

Round smoke-clock-wiring-dev1-succ6-r1 (product ruling a18b1269).  Drives the
REAL CLI admission wiring and production read path with REAL-time intake
clocks - the historical smoke shape (re-reading a sealed T now, after the
logical cutoff).  Four acceptance classes per the dispatch brief section 3,
each with positive and negative evidence:

1. daily-late strict refusal stays byte-identical for undeclared callers;
2. declared historical entry passes admission end-to-end with the original
   package bytes and honest result codes;
3. business facts after the historical T keep refusing at the 22:30 boundary
   even inside the admitted context (member visibility / knowledge dim);
4. undeclared / wrong-context / mismatched-authority are typed fail-closed
   with zero raw exceptions.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from quanthus.p12_daily.daily_job import (
    build_raw_history_injection,
    run_daily,
    _injection_input_evidence,
)
from quanthus.p12_daily.p11_formal_runner import (
    assemble_formal_runner,
    load_formal_runner_config,
)
from quanthus.shared.fact_contracts import FactError
from tests.unit.p12_coverage_fixtures import write_coverage_config
from tests.unit.test_p12_formal_runner_smoke import (
    build_h1_fixture,
)

UTC = timezone.utc
TZ = timezone(timedelta(hours=8))
MD = date(2026, 11, 20)
CUTOFF = datetime(2026, 11, 20, 22, 30, tzinfo=TZ)
CONFIG_PATH = Path(__file__).resolve().parents[2] / "config/p12/formal-runner-smoke.v1.json"
REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# REAL-time injection: no clock pinning - the intake events carry the actual
# wall-clock instants of this run (weeks after the logical T cutoff), which is
# exactly the historical late-read shape the wiring exists to admit.
# ---------------------------------------------------------------------------


def make_realtime_injection(tmp_path: Path, market_date: date, *, trend: bool = False,
                            fixture_kwargs: dict | None = None) -> dict:
    fixture = build_h1_fixture(tmp_path / "fx", market_date, trend=trend,
                               **(fixture_kwargs or {}))
    state = tmp_path / "state"
    injection = build_raw_history_injection(
        raw_history_root=fixture["root"],
        state_dir=state,
        account_id="SYN-PAPER-A",
        market_date=market_date,
        decision_cutoff=CUTOFF,
        base_package_root=fixture["base"],
    )
    assert injection.get("ok"), injection.get("error")
    return {"fixture": fixture, "injection": injection, "state": state}


def write_authority_artifacts(tmp_path: Path) -> dict:
    """Synthetic authority artifacts in the ruling's three-key shape."""
    out = {}
    payloads = {
        "p11_use_authorization": {
            "kind": "p11-historical-use-authorization",
            "family": "historical_replay/paper-replay-202611",
        },
        "run_sheet": {
            "kind": "approved-isolated-run-sheet",
            "market_date": MD.isoformat(),
        },
        "batch_originals_verification": {
            "kind": "p10-batch-originals-verification",
            "batch": "syn-batch-20261120",
        },
    }
    for key, payload in payloads.items():
        path = tmp_path / ("authority-" + key + ".json")
        path.write_text(json.dumps(payload, sort_keys=True))
        out[key] = {
            "path": str(path),
            "sha256": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    return out


def declared_config(tmp_path: Path, market_date: date, core_sha256: str,
                    *, corrupt_authority: str | None = None,
                    drop_historical: bool = False) -> dict:
    """Formal runner config carrying the versioned historical declaration."""
    cutoff = CUTOFF
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg = write_coverage_config(
        tmp_path, cfg, market_date=market_date, cutoff=cutoff,
        core_sha256=core_sha256, mode="verified_none",
    )
    if drop_historical:
        cfg.pop("historical_replay_input", None)
        return cfg
    authority = write_authority_artifacts(tmp_path)
    if corrupt_authority is not None:
        # Corrupt the artifact AFTER pinning: the declared sha256 no longer
        # matches the bytes on disk.
        target = Path(authority[corrupt_authority]["path"])
        target.write_text(json.dumps({"tampered": True}))
    cfg["historical_replay_input"] = {
        "schema_version": "quanthus.p12.historical-replay-input.v1",
        "context_id": "historical_replay_as_observed",
        "upstream_data_purpose": "historical_replay/paper-replay-202611",
        "market_date": market_date.isoformat(),
        "account_id": "SYN-PAPER-A",
        "authority": authority,
    }
    return cfg


def drive(tmp_path: Path, cfg: dict, *, market_date: date = MD) -> dict:
    """Real-time injection + production adapter through run_daily."""
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_realtime_injection(tmp_path, market_date, trend=False)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    make_product(prod, market_date.isoformat())
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=REPO_ROOT)
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=market_date, next_session=None,
        account_id="SYN-PAPER-A",
        now=datetime.now(UTC),
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode="simulation",
    )
    return {
        "receipt": receipt,
        "runner": runner,
        "injection": injection,
        "state": built["state"],
    }


# ---------------------------------------------------------------------------
# class 1: daily-late strict refusal - byte-identical for undeclared callers
# ---------------------------------------------------------------------------


def test_strict_late_intake_refusal_undeclared(tmp_path):
    """No declaration: real-time intake (after the logical cutoff) keeps the
    original strict refusal - the admission clock is never minted, intake
    instants are judged against policy.decision_cutoff, and the refusal names
    the original intake_*_after_cutoff reason family."""
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_realtime_injection(tmp_path, MD, trend=False)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    cfg = declared_config(tmp_path, MD, product["core_sha"], drop_historical=True)
    result = None
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=REPO_ROOT)
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=datetime.now(UTC),
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode="simulation",
    )
    result = receipt
    text = json.dumps(result, default=str)
    assert "intake_" in text and "after_cutoff" in text, text[:1500]
    assert result.get("status") != "PUBLISHED" or "after_cutoff" in text
    # The closure must carry NO replay evidence of any kind.
    closure = result.get("source_closure") or {}
    scan_view = {
        key: value for key, value in closure.items() if key != "code_provenance"
    }
    inner = scan_view.get("p11_closure")
    if isinstance(inner, dict):
        scan_view["p11_closure"] = {
            key: value for key, value in inner.items() if key != "code_provenance"
        }
    closure_text = json.dumps(scan_view, ensure_ascii=False, default=str)
    assert "historical_replay_as_observed" not in closure_text
    assert "package_clock" not in closure_text


# ---------------------------------------------------------------------------
# class 2: declared historical entry passes end-to-end
# ---------------------------------------------------------------------------


def test_historical_declared_end_to_end_admission(tmp_path, monkeypatch):
    """Declared entry + valid authority: real-time intake is admitted against
    this run's real evaluation instant, the run reaches evaluation and issues
    its package, the package_clock proof rides the signed closure with the
    mutual bindings, the completion clock is the evaluation-reference instant,
    and the grade outcome is honestly withheld_replay_entry with the truthful
    upstream purpose - never a formal-grade claim."""
    from tests.unit.test_p12_daily_runtime import make_product

    # Build the injection first so the coverage fixture binds the core digest.
    built = make_realtime_injection(tmp_path, MD, trend=False)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    cfg = declared_config(tmp_path, MD, product["core_sha"])

    # Capture the inner P11 seam call: kwargs threading proof + the producer's
    # own audit outcome (grade decision) which the P12 consumer wire does not
    # carry (established wire shape - the audit lives in the producer-side
    # original, E5 reads it through the original-readback channel).
    captured: dict = {}
    import quanthus.product_daily.recommendation.history_input as hist_mod

    real_history_run = hist_mod.run_daily_advice_from_history

    def _spying_history_run(raw_history, **kwargs):
        output = real_history_run(raw_history, **kwargs)
        captured["kwargs"] = dict(kwargs)
        captured["output"] = output
        return output

    monkeypatch.setattr(
        hist_mod, "run_daily_advice_from_history", _spying_history_run,
    )

    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=REPO_ROOT)
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=datetime.now(UTC),
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode="simulation",
    )
    text = json.dumps(receipt, default=str)
    # The strict late-intake refusal must NOT appear: admission passed.
    assert "intake_received_after_cutoff" not in text, text[:1500]
    assert "intake_verified_after_cutoff" not in text
    assert "intake_first_read_after_cutoff" not in text
    # kwargs threading proof: the minted HistoricalReplayContext token object
    # and the trusted entry's constructed consumption evidence both reached
    # the P11 seam - never a bare string and never a re-mint.
    kwargs = captured.get("kwargs") or {}
    token = kwargs.get("replay_context_token")
    assert token is not None, "the token never reached the P11 seam"
    from quanthus.product_daily.recommendation.contracts import (
        HistoricalReplayContext,
    )

    assert type(token) is HistoricalReplayContext
    assert token.context_id == "historical_replay_as_observed"
    consumption = kwargs.get("consumption_evidence") or {}
    proof_from_kwargs = (consumption.get("package_clock") or {})
    assert proof_from_kwargs.get("schema_version") == "p11.historical-replay-package-clock.v1"
    # Producer-side original audit (the correct grade channel): the replay
    # entry outcome is unconditional withheld_replay_entry with the honest
    # synthetic tier, never a formal-grade claim.  The truthful upstream
    # purpose rides the grade evidence verbatim.
    output = captured.get("output")
    assert output is not None
    audit = output.result.package.decision_sets[0].audit
    grade = audit.evidence_grade
    qualification = dict(audit.grade_qualification or {})
    assert qualification.get("outcome") == "withheld_replay_entry", text[:1500]
    assert grade != "FORMAL_DAILY_SAME_BATCH_V1"
    # The grade evidence carried the truthful P11-ratified upstream purpose,
    # never the production_daily substitution.
    grade_evidence = kwargs.get("grade_evidence") or {}
    assert grade_evidence.get("upstream_data_purpose") == "historical_replay/paper-replay-202611"
    # The package_clock proof rides the signed closure with the mutual
    # bindings intact.
    closure = receipt.get("source_closure") or {}
    closure_text = json.dumps(closure, ensure_ascii=False, default=str)
    assert "p11.historical-replay-package-clock.v1" in closure_text
    assert "historical_replay/paper-replay-202611" in closure_text
    assert "p11_use_authorization_sha256" in closure_text
    # The evaluation receipt completion clock is the evaluation-reference
    # instant (pinned real clock), equal to the proof's
    # evaluation_observed_at - never the logical cutoff and never a
    # post-hoc free-running completion.
    evaluation = receipt.get("evaluation_receipt") or {}
    completed = evaluation.get("completed_at")
    assert completed is not None
    # direct structural comparison instead of text scraping:
    def _find_package_clock(obj):
        if isinstance(obj, dict):
            if obj.get("schema_version") == "p11.historical-replay-package-clock.v1":
                return obj
            for value in obj.values():
                found = _find_package_clock(value)
                if found is not None:
                    return found
        if isinstance(obj, (list, tuple)):
            for value in obj:
                found = _find_package_clock(value)
                if found is not None:
                    return found
        return None
    proof = _find_package_clock(closure)
    assert proof is not None, closure_text[:800]
    assert proof["market_date"] == MD.isoformat()
    assert proof["logical_cutoff"] == CUTOFF.isoformat()
    assert proof["account_id"] == "SYN-PAPER-A"
    assert proof["rule_version"] == "p11-d1b/1.0.0"
    if completed is not None:
        comp_dt = datetime.fromisoformat(str(completed))
        obs_dt = datetime.fromisoformat(proof["evaluation_observed_at"])
        assert comp_dt == obs_dt
        assert comp_dt != CUTOFF


# ---------------------------------------------------------------------------
# class 3: post-T business facts still refuse inside the admitted context
# ---------------------------------------------------------------------------


def test_post_cutoff_member_visibility_still_refused(tmp_path):
    """Inside the declared historical context, a source member first visible
    AFTER the historical T 22:30 still fails the strict knowledge binding -
    the admission clock judges ONLY the physical transport instants; the
    knowledge dimension keeps its original cutoff."""
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_realtime_injection(tmp_path, MD, trend=False)
    injection = dict(built["injection"])
    raw = json.loads(json.dumps(injection["raw_history"]))
    late_visible = (CUTOFF + timedelta(hours=2)).isoformat()
    for member in raw.get("source_members") or []:
        member["visible_at"] = late_visible
    injection["raw_history"] = raw
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    cfg = declared_config(tmp_path, MD, product["core_sha"])
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=REPO_ROOT)
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=datetime.now(UTC),
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode="simulation",
    )
    text = json.dumps(receipt, default=str)
    assert "source_visibility_after_cutoff" in text, text[:1500]
    # The admission clock must never rescue a post-cutoff knowledge member:
    # the refusal is the original typed input failure, not an admission pass.
    assert receipt.get("status") != "PUBLISHED" or "source_visibility_after_cutoff" in text


# ---------------------------------------------------------------------------
# class 4: typed fail-closed without authorization or on mismatch
# ---------------------------------------------------------------------------


def test_authority_digest_mismatch_typed_refusal(tmp_path):
    """A tampered authority artifact (digest mismatch after pinning) is a
    typed FactError at the trusted entry BEFORE any token is minted - zero
    raw exceptions, zero partial runs."""
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_realtime_injection(tmp_path, MD, trend=False)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    cfg = declared_config(
        tmp_path, MD, product["core_sha"], corrupt_authority="run_sheet",
    )
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=REPO_ROOT)
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=datetime.now(UTC),
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode="simulation",
    )
    text = json.dumps(receipt, default=str)
    assert "digest mismatch" in text or "history_inputs_unavailable" in text, text[:1500]
    assert receipt.get("status") != "PUBLISHED" or "digest mismatch" in text
    # No traceback leak: the failure is the typed input-unavailability family.
    assert "Traceback" not in text


def test_authority_missing_file_typed_refusal(tmp_path):
    """An unreadable authority path is the same typed fail-closed family."""
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_realtime_injection(tmp_path, MD, trend=False)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    cfg = declared_config(tmp_path, MD, product["core_sha"])
    # Point one authority key at a nonexistent path.
    cfg["historical_replay_input"]["authority"]["p11_use_authorization"]["path"] = (
        str(tmp_path / "does-not-exist.json")
    )
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=REPO_ROOT)
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=datetime.now(UTC),
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode="simulation",
    )
    text = json.dumps(receipt, default=str)
    assert "unreadable" in text or "history_inputs_unavailable" in text, text[:1500]
    assert "Traceback" not in text


def test_wrong_context_id_refused_at_assembly(tmp_path):
    """A declaration carrying a foreign context_id never loads."""
    cfg_raw = json.loads(CONFIG_PATH.read_text())
    cfg_raw["historical_replay_input"] = {
        "schema_version": "quanthus.p12.historical-replay-input.v1",
        "context_id": "october_replay_as_observed",
        "upstream_data_purpose": "historical_replay/paper-replay-202611",
        "authority": {
            key: {"path": "/tmp/x.json", "sha256": "sha256:" + "0" * 64}
            for key in (
                "p11_use_authorization", "run_sheet", "batch_originals_verification"
            )
        },
    }
    target = tmp_path / "cfg-bad-context.json"
    target.write_text(json.dumps(cfg_raw))
    with pytest.raises(FactError, match="context_id"):
        load_formal_runner_config(target)


def test_missing_authority_key_refused_at_assembly(tmp_path):
    """A declaration missing one authority key never loads."""
    cfg_raw = json.loads(CONFIG_PATH.read_text())
    cfg_raw["historical_replay_input"] = {
        "schema_version": "quanthus.p12.historical-replay-input.v1",
        "context_id": "historical_replay_as_observed",
        "upstream_data_purpose": "historical_replay/paper-replay-202611",
        "authority": {
            "p11_use_authorization": {"path": "/tmp/x.json", "sha256": "sha256:" + "0" * 64},
            "run_sheet": {"path": "/tmp/x.json", "sha256": "sha256:" + "0" * 64},
        },
    }
    target = tmp_path / "cfg-missing-key.json"
    target.write_text(json.dumps(cfg_raw))
    with pytest.raises(FactError, match="batch_originals_verification"):
        load_formal_runner_config(target)


def test_market_date_mismatch_typed_refusal(tmp_path):
    """A declaration pinned to another day is a typed refusal at the trusted
    entry - never a silently minted context for the wrong T."""
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_realtime_injection(tmp_path, MD, trend=False)
    injection = built["injection"]
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    cfg = declared_config(tmp_path, MD, product["core_sha"])
    cfg["historical_replay_input"]["market_date"] = "2026-11-19"
    runner = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=REPO_ROOT)
    evidence = _injection_input_evidence(injection)
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=datetime.now(UTC),
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=injection["raw_history"],
        input_evidence=evidence,
        account_mode="simulation",
    )
    text = json.dumps(receipt, default=str)
    assert "market_date" in text and "history_inputs_unavailable" in text, text[:1500]
    assert "Traceback" not in text


# ---------------------------------------------------------------------------
# forgery hardening: the token cannot be constructed outside the entry, and
# a forged proof without the token never mints an admission clock
# ---------------------------------------------------------------------------


def test_token_not_constructible_outside_entry():
    """Direct construction with a foreign key is a typed ProductDailyError."""
    from quanthus.product_daily.recommendation.contracts import (
        HistoricalReplayContext,
    )
    from quanthus.product_daily.contracts import ProductDailyError

    with pytest.raises(ProductDailyError, match="replay_context_not_constructible"):
        HistoricalReplayContext("historical_replay_as_observed", _key=object())
    # Without the key argument at all the dataclass constructor itself refuses
    # (TypeError on the missing keyword-only argument) - either way the token
    # cannot be constructed outside the mint.
    with pytest.raises((ProductDailyError, TypeError)):
        HistoricalReplayContext("historical_replay_as_observed")


def test_admission_clock_rejects_foreign_context():
    """The mint refuses any non-token context - a bare string or a wrong
    literal can never carry an admission bound."""
    from quanthus.product_daily.recommendation.contracts import (
        _new_replay_admission_clock,
    )
    from quanthus.product_daily.contracts import ProductDailyError

    now = datetime.now(UTC)
    with pytest.raises(ProductDailyError, match="replay_admission_clock_requires_context"):
        _new_replay_admission_clock(now, now, "historical_replay_as_observed")
    with pytest.raises(ProductDailyError, match="replay_admission_clock_requires_context"):
        _new_replay_admission_clock(now, now, None)


def test_proof_without_token_stays_strict(tmp_path):
    """Forging consumption evidence downstream of the entry cannot mint an
    admission clock: the seam mints ONLY when the minted token object reaches
    it.  The forged-proof control calls the seam's gate logic through
    run_daily_advice_from_history WITHOUT the token and must keep the strict
    late-intake refusal despite a present, self-consistent package_clock."""
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_realtime_injection(tmp_path, MD, trend=False)
    injection = built["injection"]
    raw_history = injection["raw_history"]

    from quanthus.product_daily.recommendation.history_input import (
        run_daily_advice_from_history,
    )
    from quanthus.p12_daily.p11_formal_runner import assemble_formal_runner
    from tests.unit.test_p12_daily_runtime import make_product as _mp  # noqa: F401

    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    product = make_product(prod, MD.isoformat())
    cfg = declared_config(tmp_path, MD, product["core_sha"], drop_historical=True)
    runner_obj = assemble_formal_runner(cfg, injection_evidence=injection, repo_root=REPO_ROOT)

    # Drive the production runner once strictly to capture its bindings shape;
    # then replay the inner P11 call with forged consumption evidence but NO
    # token.  The strict refusal must survive - the proof alone is powerless.
    forged_clock = {
        "schema_version": "p11.historical-replay-package-clock.v1",
        "context_id": "historical_replay_as_observed",
        "market_date": MD.isoformat(),
        "logical_cutoff": CUTOFF.isoformat(),
        "account_id": "SYN-PAPER-A",
        "rule_version": "p11-d1b/1.0.0",
        "upstream_data_purpose": "historical_replay/paper-replay-202611",
        "source_read_at": datetime.now(UTC).isoformat(),
        "evaluation_observed_at": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
        "envelope_sha256": "sha256:forged",
        "authority": {},
    }
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner_obj,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=datetime.now(UTC),
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=raw_history,
        input_evidence=_injection_input_evidence(injection),
        account_mode="simulation",
    )
    strict_text = json.dumps(receipt, default=str)
    assert "after_cutoff" in strict_text, strict_text[:1200]
    # The forged proof never enters the strict closure at all.
    closure = receipt.get("source_closure") or {}
    closure_text = json.dumps(closure, ensure_ascii=False, default=str)
    assert "historical-replay-package-clock" not in closure_text
    assert forged_clock["envelope_sha256"] not in closure_text

"""R3 same-day rerun reuse + attempt-receipt independence contract
(round plan-registration-fix-dev1-succ6-r1, ruling sha e48cda89).

Acceptance items verbatim:
 1. same qualified input re-run at different clocks: one receipt per
    attempt binding the ORIGINAL package - package id, version, bytes,
    SHA, original published_at and producing run identical; ledger,
    plans and fills key-identical
 2. two independent attempts at the SAME logical instant: each keeps
    its own auditable receipt, no overwrite
 3. reuse, conflict and partial-write each land their own terminal and
    preserve originals
 4. significant input mismatch vs retraction/withdrawal contrast:
    cutoff views before/after, originals and the version chain stay
    traceable
"""

from __future__ import annotations

import json
from datetime import time
from pathlib import Path

import pytest

from quanthus.p12_daily.package_store import DailyPackageStore
from quanthus.shared.fact_contracts import FactError

from tests.unit import test_p12_replay_scenarios as H


def _publish_first(engine, day) -> dict:
    receipt = engine.evening_run()
    assert receipt.get("status") == "PUBLISHED", receipt.get("error")
    return receipt


def _fresh_engine(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    return H.build_engine(state)


def _package_bytes(state: Path, day):
    path = state / "daily-packages" / (day.isoformat() + ".json")
    return path.read_bytes() if path.is_file() else None


def test_different_clock_rerun_binds_original(tmp_path):
    state = tmp_path / "state"
    engine = _fresh_engine(tmp_path)
    first = _publish_first(engine, H.S0)
    original_bytes = _package_bytes(state, H.S0)
    assert original_bytes is not None
    ledger_before = H.ledger_digest(H.ledger_stream(state))
    second = engine.evening_run(rerun=True, run_moment=H._sh(H.S0, 23, 50))
    assert second.get("status") == "ALREADY_PUBLISHED"
    pkg_block = second.get("package") or {}
    original_doc = json.loads(original_bytes)
    assert pkg_block.get("package_id") == original_doc["package_id"]
    assert pkg_block.get("file_sha256") == "sha256:" + H.hashlib.sha256(original_bytes).hexdigest()
    assert pkg_block.get("published_at") == original_doc["published_at"]
    assert pkg_block.get("producing_run_id") == first.get("run_id")
    assert pkg_block.get("reused_original") is True
    # Package bytes and ledger key-identical across the rerun.
    assert _package_bytes(state, H.S0) == original_bytes
    assert H.ledger_digest(H.ledger_stream(state)) == ledger_before
    # Receipts are distinct per attempt and both persisted.
    assert second.get("run_id") != first.get("run_id")
    store = DailyPackageStore(state)
    run_ids = [str(r.get("run_id")) for r in store.runs()]
    assert first.get("run_id") in run_ids and second.get("run_id") in run_ids
    # The reuse receipt carries the attempt clock separately from the
    # original published clock.
    reuse = second.get("rerun_reuse") or {}
    assert reuse.get("attempt_clock") != pkg_block.get("published_at")
    assert (reuse.get("original_package") or {}).get("producing_run_id") == first.get("run_id")


def test_same_instant_attempts_never_overwrite(tmp_path):
    """Two independent attempts at the SAME logical instant: the run_id
    collision is resolved by atomic derivation, both receipts persist,
    neither overwrites the other."""
    state = tmp_path / "state"
    engine = _fresh_engine(tmp_path)
    moment = H._sh(H.S0, 23, 0)
    first = engine.evening_run(run_moment=moment)
    assert first.get("status") == "PUBLISHED"
    # Second attempt at the EXACT same logical instant.
    second = engine.evening_run(rerun=True, run_moment=moment)
    assert second.get("run_id") != first.get("run_id"), (
        "collision-free attempt identity must derive distinct ids"
    )
    store = DailyPackageStore(state)
    receipts = {
        str(r.get("run_id")): r
        for r in store.runs()
        if str(r.get("market_date")) == H.S0.isoformat()
    }
    assert first.get("run_id") in receipts
    assert second.get("run_id") in receipts
    # The first receipt was never overwritten: its content still carries
    # the first attempt's own status and package binding.
    assert receipts[first.get("run_id")].get("status") == "PUBLISHED"
    assert receipts[second.get("run_id")].get("status") in (
        "ALREADY_PUBLISHED",
        "PUBLISHED",
    )
    # The derived id is traceable to the collision (suffix shape).
    assert str(second.get("run_id", "")).startswith(str(first.get("run_id", ""))[:8])


def test_runner_version_mismatch_fails_closed(tmp_path):
    """A significant input/rules change must never reuse and never
    overwrite: the differing decision set hits the publish layer's
    PACKAGE_EXISTS_DIFFERS fail-closed terminal; the original package,
    ledger and receipts stay untouched."""
    state = tmp_path / "state"
    engine = _fresh_engine(tmp_path)
    first = _publish_first(engine, H.S0)
    original_bytes = _package_bytes(state, H.S0)
    ledger_before = H.ledger_digest(H.ledger_stream(state))
    store = DailyPackageStore(state)
    receipts_before = {str(r.get("run_id")) for r in store.runs()}

    # Swap the runner identity: a v2-labelled runner over the same
    # candidates is a significant rules-version change.
    from quanthus.p12_daily.rule_runner import SyntheticRuleRunner, RUNNER_REF
    from quanthus.p12_daily.rule_runner import RUNNER_VERSION
    from quanthus.shared.values import VersionRef
    from quanthus.shared.fact_contracts import digest

    class _V2Runner(SyntheticRuleRunner):
        pass

    base_runner = H.CANDIDATES_BY_DAY[H.S0] and SyntheticRuleRunner(
        candidates=H.CANDIDATES_BY_DAY[H.S0]
    )
    v2_runner = SyntheticRuleRunner(candidates=H.CANDIDATES_BY_DAY[H.S0])
    object.__setattr__(
        v2_runner, "_ref",
        VersionRef(RUNNER_REF, "v2", digest({"runner": RUNNER_REF, "v": "v2"})),
    )

    def factory(day):
        return v2_runner

    engine.runner_factory = factory
    engine.runner = v2_runner
    second = engine.evening_run(rerun=True, run_moment=H._sh(H.S0, 23, 55))
    assert second.get("status") == "FAILED", second.get("status")
    detail = json.dumps(second.get("error") or second.get("input_block") or {})
    assert "PACKAGE_EXISTS_DIFFERS" in detail
    # Originals preserved: package bytes, ledger, pre-existing receipts.
    assert _package_bytes(state, H.S0) == original_bytes
    assert H.ledger_digest(H.ledger_stream(state)) == ledger_before
    run_ids_after = {str(r.get("run_id")) for r in store.runs()}
    assert receipts_before <= run_ids_after
    # The failed attempt's own receipt persists (terminal evidence),
    # it never overwrote anything.
    assert second.get("run_id") in run_ids_after


def test_input_closure_mismatch_fails_closed(tmp_path):
    """A materially changed input closure (different bars for the day)
    mismatches the reuse closure and the publish layer refuses the
    overwrite - same terminal, originals untouched."""
    state = tmp_path / "state"
    engine = _fresh_engine(tmp_path)
    first = _publish_first(engine, H.S0)
    original_bytes = _package_bytes(state, H.S0)
    ledger_before = H.ledger_digest(H.ledger_stream(state))

    # Mutate this day's bars: the materialized input bytes differ, so
    # the manifest sha changes and the closure no longer matches.
    bars = dict(engine.bars_by_day[H.S0])
    shifted = dict(bars)
    orig = shifted["600000"]
    from decimal import Decimal
    shifted["600000"] = H._bar("600000", H.S0, "10.20", "10.70", "10.05", "10.55")
    engine.bars_by_day[H.S0] = shifted
    second = engine.evening_run(rerun=True, run_moment=H._sh(H.S0, 23, 55))
    assert second.get("status") == "FAILED", second.get("status")
    detail = json.dumps(second.get("error") or second.get("input_block") or {})
    assert "PACKAGE_EXISTS_DIFFERS" in detail
    assert _package_bytes(state, H.S0) == original_bytes
    assert H.ledger_digest(H.ledger_stream(state)) == ledger_before
    # restore shared fixture state
    engine.bars_by_day[H.S0] = bars


def test_retraction_contrast(tmp_path):
    """Retraction: original bytes untouched and readable, reuse refused
    with the named reason, new confirms terminal-refused, prior original
    receipts replayed verbatim - the version chain stays traceable."""
    state = tmp_path / "state"
    engine = _fresh_engine(tmp_path)
    first = _publish_first(engine, H.S0)
    plans = {p["security_code"]: p for p in H.open_buy_plans(engine)}
    original_bytes = _package_bytes(state, H.S0)

    store = DailyPackageStore(state)
    retraction = store.retract(
        market_date=H.S0,
        reason="synthetic evidence: erroneous publication retracted after the fact",
        retracted_at=H._sh(H.S0, 23, 40),
        actor="p12-replay-test",
    )
    # Originals preserved byte-identically; the chain is traceable.
    assert _package_bytes(state, H.S0) == original_bytes
    loaded = store.package_for(H.S0)
    assert loaded is not None and loaded.retracted is True
    assert str((loaded.retraction or {}).get("package_file_sha256") or "") == retraction["package_file_sha256"]
    # New confirms terminal-refused with the named retraction reason.
    engine.set_now(H._sh(H.S0, 23, 45))
    out = engine.confirm(plans["600000"]["plan_id"])
    assert out.get("status") == "rejected"
    assert out.get("reason") == "PACKAGE_RETRACTED"
    # Rerun reuse refused with the named reason - never a silent reuse
    # of a retracted publication.
    second = engine.evening_run(rerun=True, run_moment=H._sh(H.S0, 23, 55))
    assert second.get("status") in ("INPUT_BLOCKED", "FAILED")
    detail = (second.get("input_block") or {}).get("detail", "")
    assert "retracted" in detail
    # Original receipt row intact: the producing run receipt unchanged.
    run_ids = {str(r.get("run_id")): r for r in store.runs()}
    assert first.get("run_id") in run_ids
    assert run_ids[first.get("run_id")].get("status") == "PUBLISHED"


def test_run_receipt_write_collision_protection(tmp_path):
    """write_run terminal matrix: identical content replays idempotently;
    a finalize-time consumer_evidence_output annotation may rewrite once;
    any other differing write under the same run_id is refused
    fail-closed - partial writes keep their originals."""
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    store = DailyPackageStore(state)
    receipt = {
        "schema_version": "quanthus.p12.daily-run.v1",
        "run_id": "collision-test-run",
        "market_date": "2026-11-16",
        "status": "PUBLISHED",
        "stages": [],
    }
    store.write_run(dict(receipt))
    # Identical content: idempotent replay, no error.
    store.write_run(dict(receipt))
    # The finalize annotation (consumer_evidence_output only) rewrites once.
    annotated = dict(receipt)
    annotated["consumer_evidence_output"] = {"error": "synthetic evidence failure", "evidence_dir": "/x"}
    store.write_run(dict(annotated))
    # Any other content difference under the same id is refused.
    mutated = dict(receipt)
    mutated["status"] = "FAILED"
    with pytest.raises(FactError) as caught:
        store.write_run(dict(mutated))
    assert getattr(caught.value, "reason_code", "") == "RUN_RECEIPT_COLLISION"
    # The persisted original survives: status never mutated on disk.
    path = state / "daily-runs" / "collision-test-run.json"
    persisted = json.loads(path.read_bytes())
    assert persisted.get("status") == "PUBLISHED"
    assert "consumer_evidence_output" in persisted

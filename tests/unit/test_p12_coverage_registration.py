"""Combined acceptance matrix: registration carrier + as-of semantics.

Round coverage-admission-fix-dev1-succ6-r1, combined acceptance checklist
84aabc65 (ruling lines 97-99 merged).  Four combined items, each driven
against the REAL production chain with synthetic registration carriers:

  1. member root same-batch identity (manifest anchor, root containment);
  2. 22:30 pre/post-cutoff revise/withdraw as-of selection (sidecar-verbatim
     semantics, positive + negative chain integrity and ordinal violations);
  3. consumer independent read-verify clocks + coverage/witness digest
     separation;
  4. broken chain / receipt-anchor mismatch / unknown authoritative state
     refused by name at the input gate.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from quanthus.p12_daily.daily_job import run_daily, _injection_input_evidence
from quanthus.p12_daily.p11_formal_runner import (
    assemble_formal_runner,
    load_formal_runner_config,
)
from tests.unit.p12_coverage_fixtures import (
    DEFAULT_SECURITY,
    registration_cfg_fragment,
    write_coverage_registration,
)
from tests.unit.test_p12_formal_runner_smoke import (
    CONFIG_PATH,
    CUTOFF,
    MD,
    RUN_MOMENT,
    make_injection,
)


def _drive(tmp_path: Path, reg: dict, *, trend: bool = False):
    """Drive run_daily with a pre-built registration carrier."""
    from tests.unit.test_p12_daily_runtime import make_product

    built = make_injection(tmp_path, MD, trend=trend)
    prod = tmp_path / "job"
    prod.mkdir(exist_ok=True)
    make_product(prod, MD.isoformat())
    cfg = load_formal_runner_config(CONFIG_PATH)
    cfg["coverage_input"] = registration_cfg_fragment(reg)
    runner = assemble_formal_runner(
        cfg, injection_evidence=built["injection"],
        repo_root=Path(__file__).resolve().parents[2],
    )
    receipt = run_daily(
        state_dir=built["state"], job_root=prod, runner=runner,
        market_date=MD, next_session=None,
        account_id="SYN-PAPER-A",
        now=RUN_MOMENT,
        decision_cutoff=CUTOFF,
        holdings=(),
        raw_history=built["injection"]["raw_history"],
        input_evidence=_injection_input_evidence(built["injection"]),
        account_mode="simulation",
    )
    return {"receipt": receipt, "built": built}


def _registration_block(receipt):
    closure = receipt.get("source_closure") or {}
    p11 = closure.get("p11_closure") or closure
    consumption = p11.get("consumption_evidence") or closure.get("consumption_evidence") or {}
    cov = consumption.get("formal_action_coverage") or {}
    return cov.get("registration") or {}


def _error_text(receipt) -> str:
    return json.dumps(receipt.get("error") or {}, ensure_ascii=False)


def _rewrite_index(reg: dict):
    body = (json.dumps(reg["index_doc"], ensure_ascii=False, indent=1, sort_keys=True) + chr(10)).encode()
    reg["index_path"].write_bytes(body)


def _rewrite_receipt(reg: dict):
    reg["receipt_path"].write_text(json.dumps(reg["receipt_doc"], indent=1) + chr(10))


# ---------------------------------------------------------------------------
# Item 1: member root same-batch identity
# ---------------------------------------------------------------------------


def _core(tmp_path):
    from tests.unit.test_p12_daily_runtime import make_product
    prod = tmp_path / "job-probe"
    prod.mkdir(exist_ok=True)
    return make_product(prod, MD.isoformat())["core_sha"]


def test_manifest_inventory_tampering_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    # Tamper the manifest bytes AFTER pinning: the inventory digest no longer
    # matches the registration-declared pin.
    reg["manifest_path"].write_bytes(b"{}")
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "inventory anchor" in _error_text(result["receipt"]) or "manifest" in _error_text(result["receipt"])


def test_member_root_escape_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    # Point the original location OUTSIDE the member root: containment refusal.
    outside = tmp_path / "escaped-original.json"
    outside.write_bytes((reg["root"] / "coverage-input.json").read_bytes())
    entries = reg["index_doc"]["entries"]
    entries[0]["version"]["original_location"] = str(outside)
    reg["index_doc"]["entries"] = entries
    _rewrite_index(reg)
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "escapes" in _error_text(result["receipt"]) or "root" in _error_text(result["receipt"])


def test_core_identity_mismatch_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    reg["index_doc"]["batch"]["h1"]["core_manifest_sha256"] = "sha256:" + "0" * 64
    _rewrite_index(reg)
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "core_manifest_sha256" in _error_text(result["receipt"])


# ---------------------------------------------------------------------------
# Item 2: as-of version selection across the 22:30 cutoff
# ---------------------------------------------------------------------------


def test_late_revise_never_replaces_in_cutoff_version(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
        extra_versions=[
            {
                "visibility": "visible_late",
                "mutate_doc": lambda d: d["pool"][0]["windows"]["scan_two_session"].update(
                    event_state="unknown"
                ),
            },
        ],
        receipt_overrides={"authoritative_version": "1.0.0"},
    )
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "PUBLISHED", json.dumps(result["receipt"], default=str)[:800]
    block = _registration_block(result["receipt"])
    assert block["selection"]["selected_event"] == "PUBLISH"
    assert block["selection"]["selected_signed_version"] == "1.0.0"
    verdicts = block["selection"]["visibility_verdicts"]
    assert any(v["verdict"] == "not_yet" for v in verdicts), json.dumps(verdicts)


def test_visible_revise_replaces_in_cutoff_version(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
        extra_versions=[{"visibility": "visible", "signed_version": "1.0.1"}],
        receipt_overrides={"authoritative_version": "1.0.1"},
    )
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "PUBLISHED", json.dumps(result["receipt"], default=str)[:800]
    block = _registration_block(result["receipt"])
    assert block["selection"]["selected_event"] == "REVISE"
    assert block["selection"]["selected_signed_version"] == "1.0.1"


def test_visible_withdraw_refused_withdrawn_version(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
        extra_versions=[{"event": "WITHDRAW", "visibility": "visible"}],
    )
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "WITHDRAWN_VERSION" in _error_text(result["receipt"])


def test_late_withdraw_does_not_suppress_in_cutoff_publish(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
        extra_versions=[{"event": "WITHDRAW", "visibility": "visible_late"}],
        receipt_overrides={"authoritative_version": "1.0.0"},
    )
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "PUBLISHED", json.dumps(result["receipt"], default=str)[:800]
    block = _registration_block(result["receipt"])
    assert block["selection"]["selected_event"] == "PUBLISH"


def test_crossing_visibility_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
        visibility="crossing",
    )
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    err = _error_text(result["receipt"])
    assert "crossing" in err or "visibility" in err


def test_ordinal_violation_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    entries = reg["index_doc"]["entries"]
    entries[0]["ordinal"] = 0
    _rewrite_index(reg)
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "positive integer" in _error_text(result["receipt"]) or "ordinal" in _error_text(result["receipt"])


def test_broken_chain_missing_predecessor_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
        extra_versions=[{"visibility": "visible"}],
        receipt_overrides={"authoritative_version": "1.0.1"},
    )
    entries = reg["index_doc"]["entries"]
    entries[1]["previous_ordinal"] = 99
    _rewrite_index(reg)
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "broken" in _error_text(result["receipt"]) or "predecessor" in _error_text(result["receipt"])


# ---------------------------------------------------------------------------
# Item 3: consumer independent read-verify clocks + digest separation
# ---------------------------------------------------------------------------


def test_consumer_read_verify_clocks_ordered(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "PUBLISHED"
    block = _registration_block(result["receipt"])
    clocks = block.get("clocks") or {}
    for key in ("received_at", "first_read_at", "verified_at"):
        assert clocks.get(key), "missing read-verify clock " + key + " in " + json.dumps(block)[:400]
    order = [datetime.fromisoformat(clocks[k]) for k in ("received_at", "first_read_at", "verified_at")]
    assert order[0] <= order[1] <= order[2], "read-verify clocks must be ordered: " + json.dumps(clocks)


def test_coverage_and_witness_digests_separate(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "PUBLISHED"
    closure = result["receipt"].get("source_closure") or {}
    p11 = closure.get("p11_closure") or closure
    consumption = p11.get("consumption_evidence") or {}
    cov = consumption.get("formal_action_coverage") or {}
    block = cov.get("registration") or {}
    # Each family pins its OWN digest: the coverage input sha, the H1 envelope
    # sha and the registration original sha are distinct values in distinct
    # slots - a cross-bound pin is impossible by construction here.
    assert cov.get("input_sha256") == block.get("original_sha256")
    assert cov.get("h1_envelope_sha256") != cov.get("input_sha256")
    assert block.get("index_sha256") != cov.get("input_sha256")


def test_g5_witness_artifact_refused_as_coverage_original(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    # Substitute the registered bytes with a witness-shaped artifact honestly
    # pinned: the schema identity refuses the cross-family read.
    witness = {
        "schema": "channel-read-credential.v1",
        "witness": "g5",
        "members": [],
    }
    wbody = json.dumps(witness).encode()
    (reg["root"] / "coverage-input.json").write_bytes(wbody)
    wsha = "sha256:" + hashlib.sha256(wbody).hexdigest()
    entries = reg["index_doc"]["entries"]
    entries[0]["version"]["original_sha256"] = wsha
    _rewrite_index(reg)
    manifest = json.loads(reg["manifest_path"].read_text())
    manifest["files"][0]["sha256"] = wsha
    manifest["files"][0]["size_bytes"] = len(wbody)
    mbody = (json.dumps(manifest, sort_keys=True) + chr(10)).encode()
    reg["manifest_path"].write_bytes(mbody)
    msha = "sha256:" + hashlib.sha256(mbody).hexdigest()
    reg["index_doc"]["batch"]["member_root"]["manifest"]["sha256"] = msha
    _rewrite_index(reg)
    # Re-anchor the receipt head honestly: only the byte family substitution
    # remains as the adversary under test.
    head = "sha256:" + hashlib.sha256(
        json.dumps(entries[0], sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    reg["receipt_doc"]["index_head_sha256"] = head
    _rewrite_receipt(reg)
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "schema_version" in _error_text(result["receipt"])


# ---------------------------------------------------------------------------
# Item 4: authoritative-state unverifiable / receipt-anchor mismatches
# ---------------------------------------------------------------------------


def test_index_head_mismatch_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    reg["receipt_doc"]["index_head_sha256"] = "sha256:" + "0" * 64
    _rewrite_receipt(reg)
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "head" in _error_text(result["receipt"])


def test_receipt_authoritative_version_mismatch_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    reg["receipt_doc"]["authoritative_version"] = "9.9.9"
    _rewrite_receipt(reg)
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    assert "authoritative_version" in _error_text(result["receipt"])


def test_receipt_absent_refused(tmp_path):
    core = _core(tmp_path)
    reg = write_coverage_registration(
        tmp_path, MD, cutoff=CUTOFF, core_sha256=core, securities=[dict(DEFAULT_SECURITY)],
    )
    reg["receipt_path"].unlink()
    result = _drive(tmp_path, reg)
    assert result["receipt"]["status"] == "FAILED"
    err = _error_text(result["receipt"])
    assert "publication receipt" in err or "receipt" in err


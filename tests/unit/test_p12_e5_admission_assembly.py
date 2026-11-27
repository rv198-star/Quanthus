"""Synthetic verification for the E5 admission assembly faces.

Round run-preparation-succ6-r1.  Everything runs on synthetic fixtures -
no real issuance is connected anywhere.  The positive path builds the
environment first from the real verified release closure plus synthetic
batch-provenance inputs, then constructs the receipt binding exactly those
values: the test proves the assembly machinery end to end, and the
production issuance must bind the same quantities when it is issued.

Coverage:
  default-off          undeclared input wires nothing; the paper service
                       keeps its byte-identical fail-closed behavior
  input face           malformed registry / sequence violation / tampered
                       receipt bytes / missing pinned bytes all fail closed
  environment          strict assembly, omitted keys refuse BINDING_MISMATCH
  per-action scoping   new_entry admitted while exit unregistered refuses
  cutoff supplier      evaluation happens at the supplied service clock
  wiring face          declared valid config produces admissions, declared
                       broken config refuses everything fail-closed
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from quanthus.p12_paper.application import PaperAccount, PaperOrderStore
from quanthus.p12_paper.e5_admission_assembly import (
    CONFIG_ENV,
    AdmissionInputError,
    ActionScopedAdmissionGate,
    assemble_admission_gate,
    build_admission_environment,
    read_admission_config,
    read_admission_inputs,
    wire_use_admission_if_declared,
)
from quanthus.p12_paper.exec_rule import OrderCommand
from quanthus.p12_paper.quotes import SHANGHAI, Quote, QuoteService
from quanthus.platform.adapters.p12_synthetic_fixture import load_synthetic_fixture
from quanthus.platform.p12.assembly import synthetic_applications
from quanthus.product_daily.recommendation.release_contract import load_verified_release

from tests.unit.test_p12_e5_use_receipt import (
    make_receipt_doc,
    make_register,
)

FIXTURE = Path("config/p12/synthetic-desktop.v1.json")
PLAN_ID = "plan-OPP-SYN-600000-2026-11-18"
CONFIRM_ID = f"plan:{PLAN_ID}"
TZ = timezone(timedelta(hours=8))
PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_ID = "p11-d1b-fixed-rule-20261124-v2"

SYNTHETIC_BATCH = {
    "batch_id": "syn-batch-20261118",
    "source_version": "syn-src-v1",
    "intake_receipt_id": "syn-intake-1",
    "source_closure_digest": "sha256:" + "ab" * 32,
    "market_date": "2026-11-18",
    "p11_run_id": "syn-p11-run-1",
    "p12_job_run_id": "syn-p12-job-1",
    "evaluation_binding_digest": "sha256:" + "cd" * 32,
    "decision_cutoff": "2026-11-18T22:30:00+08:00",
}
SYNTHETIC_ACCOUNT = {
    "account_id": "SYN-P12-A",
    "account_mode": "simulation",
    "ledger_namespace": "formal-daily:primary",
}
SYNTHETIC_ISSUANCE = {
    "policy_digest": "sha256:" + "11" * 32,
    "candidate_rule_digest": "sha256:" + "22" * 32,
    "evidence_grade": "SYNTHETIC_FIXED_RUNNER",
}


@pytest.fixture(scope="module")
def verified():
    return load_verified_release(PROJECT_ROOT, MANIFEST_ID)


def _inputs():
    return {
        "registry_records": [],
        "receipt_bytes_by_sha": {},
        "batch_provenance": dict(SYNTHETIC_BATCH),
        "account": dict(SYNTHETIC_ACCOUNT),
        "manifest_id": MANIFEST_ID,
        "project_root": str(PROJECT_ROOT),
        "purpose_mode": "formal_daily",
        "permitted_account_use": "personal_simulation",
        "issuance_digests": dict(SYNTHETIC_ISSUANCE),
    }


def _environment(verified, action="new_entry"):
    inputs = _inputs()
    return build_admission_environment(
        inputs=inputs, verified=verified, project_root=PROJECT_ROOT, action=action,
    )


def _bound_receipt_doc(env, *, action="new_entry"):
    """A synthetic receipt binding exactly the assembled environment values."""
    doc = make_receipt_doc()
    doc["use_action"]["action"] = action
    doc["issuance"]["receipt_id"] = f"P11-E5-{action.upper()}-SYN-1"
    ua = doc["use_action"]
    rc = doc["rule_consumer"]
    sr = doc["source_run"]
    ua["purpose_mode"] = env["purpose_mode"]
    ua["permitted_account_use"] = env["permitted_account_use"]
    ua["account_id"] = env["account_id"]
    ua["account_mode"] = env["account_mode"]
    ua["ledger_namespace"] = env["ledger_namespace"]
    rc["manifest_id"] = env["manifest_id"]
    rc["manifest_sha256"] = env["manifest_sha256"]
    rc["code_commit"] = env["code_commit"]
    rc["code_tree"] = env["code_tree"]
    rc["machine_policy_digest"] = env["machine_policy_digest"]
    rc["action_receipts_digest"] = env["action_receipts_digest"]
    rc["policy_digest"] = env["policy_digest"]
    rc["candidate_rule_digest"] = env["candidate_rule_digest"]
    rc["evidence_grade"] = env["evidence_grade"]
    rc["consumer_ref"]["pin_sha256"] = env["consumer_pin_sha256"]
    rc["consumer_ref"]["source_commit"] = env["consumer_source_commit"]
    rc["consumer_ref"]["source_tree"] = env["consumer_source_tree"]
    for key in (
        "batch_id", "source_version", "intake_receipt_id", "source_closure_digest",
        "market_date", "p11_run_id", "p12_job_run_id", "evaluation_binding_digest",
        "decision_cutoff",
    ):
        sr[key] = env[key]
    return doc


def _scope(action="new_entry", account="SYN-P12-A"):
    return {
        "purpose_mode": "formal_daily", "action": action,
        "account_id": account, "run_scope": "syn-p11-run-1/syn-p12-job-1",
    }


def _write_input_tree(root: Path, doc, *, action="new_entry", tamper=False, drop_bytes=False):
    """Write a synthetic registry snapshot + receipt byte store + config."""
    root.mkdir(parents=True, exist_ok=True)
    register, raw = make_register(doc, sequence=1, scope=_scope(action))
    if tamper:
        raw = raw.replace(b"adopted", b"adoptee", 1)
    reg_dir = root / "registry"
    reg_dir.mkdir(exist_ok=True)
    (reg_dir / "snapshot.json").write_text(json.dumps([register]))
    bytes_dir = root / "receipts"
    bytes_dir.mkdir(exist_ok=True)
    if not drop_bytes:
        hexpart = register["receipt_sha256"].split(":", 1)[-1]
        (bytes_dir / hexpart).write_bytes(raw)
    config = {
        "schema_version": "quanthus.p12.e5-admission-config.v1",
        "registry_snapshot_path": str(reg_dir / "snapshot.json"),
        "receipt_bytes_dir": str(bytes_dir),
        "batch_provenance": dict(SYNTHETIC_BATCH),
        "account": dict(SYNTHETIC_ACCOUNT),
        "manifest_id": MANIFEST_ID,
        "project_root": str(PROJECT_ROOT),
        "purpose_mode": "formal_daily",
        "issuance_digests": dict(SYNTHETIC_ISSUANCE),
    }
    cfg_path = root / "admission-config.json"
    cfg_path.write_text(json.dumps(config, indent=1))
    return cfg_path, register


# ---------------------------------------------------------------------------
# input face
# ---------------------------------------------------------------------------


def test_undeclared_input_wires_nothing(monkeypatch):
    monkeypatch.delenv(CONFIG_ENV, raising=False)
    assert read_admission_config() is None
    clock = lambda: datetime(2026, 11, 19, 14, 0, tzinfo=TZ)  # noqa: E731
    assert wire_use_admission_if_declared(clock) is None


def test_declared_malformed_config_fails_closed(tmp_path, monkeypatch):
    bad = tmp_path / "bad.json"
    bad.write_text("{ not json")
    monkeypatch.setenv(CONFIG_ENV, str(bad))
    with pytest.raises(AdmissionInputError):
        read_admission_config()
    clock = lambda: datetime(2026, 11, 19, 14, 0, tzinfo=TZ)  # noqa: E731
    assert wire_use_admission_if_declared(clock) is None


def test_registry_sequence_violation_fails_closed(tmp_path, verified):
    env = _environment(verified)
    doc = _bound_receipt_doc(env)
    cfg_path, register = _write_input_tree(tmp_path / "seq", doc)
    # corrupt the snapshot: duplicated/out-of-order sequence
    reg_dir = tmp_path / "seq" / "registry"
    records = json.loads((reg_dir / "snapshot.json").read_text())
    records.append(dict(records[0]))
    (reg_dir / "snapshot.json").write_text(json.dumps(records))
    config = json.loads(cfg_path.read_text())
    with pytest.raises(AdmissionInputError):
        read_admission_inputs(config)


def test_registry_valid_snapshot_loads(tmp_path, verified):
    env = _environment(verified)
    doc = _bound_receipt_doc(env)
    cfg_path, register = _write_input_tree(tmp_path / "ok", doc)
    inputs = read_admission_inputs(json.loads(cfg_path.read_text()))
    assert len(inputs["registry_records"]) == 1
    assert inputs["receipt_bytes_by_sha"][register["receipt_sha256"]]


# ---------------------------------------------------------------------------
# admission evaluation through the assembled gate
# ---------------------------------------------------------------------------


def _assembled(tmp_path, verified, *, tamper=False, drop_bytes=False, doc=None):
    env = _environment(verified)
    doc = doc or _bound_receipt_doc(env)
    cfg_path, register = _write_input_tree(tmp_path, doc, tamper=tamper, drop_bytes=drop_bytes)
    clock = lambda: datetime(2026, 11, 19, 14, 0, tzinfo=TZ)  # noqa: E731
    gate = assemble_admission_gate(json.loads(cfg_path.read_text()), cutoff=clock)
    return gate, register


def test_compliant_snapshot_positive_admission(tmp_path, verified):
    gate, register = _assembled(tmp_path / "pos", verified)
    outcome = gate.evaluate(action="new_entry", account_id="SYN-P12-A")
    assert outcome.status == "ADMITTED_FOR_PURPOSE", outcome.to_dict()
    assert outcome.receipt_sha256 == register["receipt_sha256"]


def test_tampered_receipt_bytes_refused(tmp_path, verified):
    gate, register = _assembled(tmp_path / "tamp", verified, tamper=True)
    outcome = gate.evaluate(action="new_entry", account_id="SYN-P12-A")
    assert outcome.status == "RECEIPT_EVIDENCE_ERROR"
    assert outcome.verification == "receipt_sha_mismatch"


def test_missing_pinned_bytes_refused(tmp_path, verified):
    gate, register = _assembled(tmp_path / "drop", verified, drop_bytes=True)
    outcome = gate.evaluate(action="new_entry", account_id="SYN-P12-A")
    assert outcome.status == "RECEIPT_EVIDENCE_ERROR"
    assert outcome.verification == "receipt_bytes_missing"


def test_binding_mismatch_refused(tmp_path, verified):
    gate, register = _assembled(tmp_path / "mm", verified)
    # mutate the environment by changing the declared batch provenance so the
    # assembled truth no longer matches the receipt binding
    gate._inputs["batch_provenance"]["batch_id"] = "different-batch"
    outcome = gate.evaluate(action="new_entry", account_id="SYN-P12-A")
    assert outcome.status == "BINDING_MISMATCH"
    assert any("batch_id" in item for item in outcome.mismatches)


def test_omitted_key_is_unverifiable_not_inferred(tmp_path, verified):
    inputs = _inputs()
    del inputs["batch_provenance"]["market_date"]
    env = build_admission_environment(
        inputs=inputs, verified=verified, project_root=PROJECT_ROOT, action="new_entry",
    )
    assert "market_date" not in env
    gate, register = _assembled(tmp_path / "omit", verified)
    gate._inputs["batch_provenance"] = dict(inputs["batch_provenance"])
    outcome = gate.evaluate(action="new_entry", account_id="SYN-P12-A")
    assert outcome.status == "BINDING_MISMATCH"
    assert any("market_date" in item for item in outcome.missing)


def test_expired_receipt_refused_at_cutoff(tmp_path, verified):
    env = _environment(verified)
    doc = _bound_receipt_doc(env)
    doc["validity"]["expires_at"] = "2026-11-19T10:00:00+08:00"
    gate, register = _assembled(tmp_path / "exp", verified, doc=doc)
    outcome = gate.evaluate(action="new_entry", account_id="SYN-P12-A")
    assert outcome.status == "EXPIRED"


def test_revoked_receipt_refused(tmp_path, verified):
    from tests.unit.test_p12_e5_use_receipt import make_revoke

    env = _environment(verified)
    doc = _bound_receipt_doc(env)
    cfg_path, register = _write_input_tree(tmp_path / "rev", doc)
    revoke = make_revoke(
        register, sequence=2,
        issued_at=datetime(2026, 11, 19, 9, 0, tzinfo=TZ),
        effective_at=datetime(2026, 11, 19, 9, 0, tzinfo=TZ),
        visible_at=datetime(2026, 11, 19, 10, 0, tzinfo=TZ),
    )
    snap = tmp_path / "rev" / "registry" / "snapshot.json"
    records = json.loads(snap.read_text())
    records.append(revoke)
    snap.write_text(json.dumps(records))
    clock = lambda: datetime(2026, 11, 19, 14, 0, tzinfo=TZ)  # noqa: E731
    gate = assemble_admission_gate(json.loads(cfg_path.read_text()), cutoff=clock)
    outcome = gate.evaluate(action="new_entry", account_id="SYN-P12-A")
    assert outcome.status == "REVOKED"


def test_per_action_scoping(tmp_path, verified):
    # registered for new_entry only: the exit evaluation has no registration
    gate, register = _assembled(tmp_path / "act", verified)
    entry = gate.evaluate(action="new_entry", account_id="SYN-P12-A")
    exitq = gate.evaluate(action="exit", account_id="SYN-P12-A")
    assert entry.status == "ADMITTED_FOR_PURPOSE"
    assert exitq.status == "NO_REGISTRATION"


def test_cutoff_supplier_governs_effectiveness(tmp_path, verified):
    env = _environment(verified)
    doc = _bound_receipt_doc(env)
    cfg_path, register = _write_input_tree(tmp_path / "cut", doc)
    # before effective_from: NOT_EFFECTIVE; inside window: admitted
    before = lambda: datetime(2026, 11, 18, 20, 0, tzinfo=TZ)  # noqa: E731
    inside = lambda: datetime(2026, 11, 19, 14, 0, tzinfo=TZ)  # noqa: E731
    config = json.loads(cfg_path.read_text())
    gate_before = assemble_admission_gate(config, cutoff=before)
    gate_inside = assemble_admission_gate(config, cutoff=inside)
    assert gate_before.evaluate(action="new_entry", account_id="SYN-P12-A").status == "NOT_EFFECTIVE"
    assert gate_inside.evaluate(action="new_entry", account_id="SYN-P12-A").status == "ADMITTED_FOR_PURPOSE"


# ---------------------------------------------------------------------------
# wiring face end-to-end through the paper desk
# ---------------------------------------------------------------------------


def _paper_env(root: Path):
    root.mkdir(parents=True, exist_ok=True)
    box = [datetime(2026, 11, 19, 14, 0, 0, tzinfo=SHANGHAI)]
    now = lambda: box[0].astimezone(SHANGHAI)  # noqa: E731
    fixture = load_synthetic_fixture(FIXTURE)
    apps = synthetic_applications(state_dir=root / "st", fixture=fixture, clock=now)
    quote = Quote(
        security_code="600000", security_name="浦发银行", exchange="上交所",
        status="live", last_price=Decimal("11.60"), previous_close=Decimal("12.00"),
        open=Decimal("11.90"), high=Decimal("12.10"), low=Decimal("11.80"),
        volume_lots=900000, quote_time=box[0], received_at=box[0],
        source="tencent", market_state="trading", stale=False,
    )

    class _StubFetcher:
        def fetch_raw(self, code):
            return None, None

    svc = QuoteService(now=now, fetcher=_StubFetcher())
    svc.quote = lambda code: quote
    store = PaperOrderStore(root / "paper.sqlite", clock=now)
    return apps["SYN-P12-A"], store, svc, now


def test_paper_desk_default_off_unchanged(tmp_path, monkeypatch):
    monkeypatch.delenv(CONFIG_ENV, raising=False)
    app, store, svc, now = _paper_env(tmp_path / "desk")
    gate = wire_use_admission_if_declared(now)
    assert gate is None
    account = PaperAccount(app=app, store=store, quotes=svc, now=now, use_admission=gate)
    out = account.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.status == "rejected"
    assert out.reason_code == "E5_GATE_UNBOUND"


def test_paper_desk_wired_admission_flow(tmp_path, monkeypatch, verified):
    env = _environment(verified)
    doc = _bound_receipt_doc(env)
    cfg_path, register = _write_input_tree(tmp_path / "flow", doc)
    monkeypatch.setenv(CONFIG_ENV, str(cfg_path))
    app, store, svc, now = _paper_env(tmp_path / "desk2")
    gate = wire_use_admission_if_declared(now)
    assert isinstance(gate, ActionScopedAdmissionGate)
    account = PaperAccount(app=app, store=store, quotes=svc, now=now, use_admission=gate)
    out = account.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.status == "filled", out.reason_code


def test_paper_desk_broken_declaration_still_fail_closed(tmp_path, monkeypatch):
    bad = tmp_path / "broken.json"
    bad.write_text(json.dumps({"schema_version": "quanthus.p12.e5-admission-config.v1"}))
    monkeypatch.setenv(CONFIG_ENV, str(bad))
    app, store, svc, now = _paper_env(tmp_path / "desk3")
    gate = wire_use_admission_if_declared(now)
    assert gate is None
    account = PaperAccount(app=app, store=store, quotes=svc, now=now, use_admission=gate)
    out = account.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.reason_code == "E5_GATE_UNBOUND"

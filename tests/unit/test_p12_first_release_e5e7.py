"""P12 first-release acceptance cases: E5 use-adoption and E7 confirm gate.

Round first-release-prep-dev1-succ5-r1.  These cases pin the current tree's
executable behaviour against the E5/E7 contract in issue #723 and the D1-B
runtime sheet.  Branches whose implementation seam does not yet exist are
recorded as strict xfail with a named gap - they are evidence of the missing
seam, not a pass.  Nothing here claims first-release acceptance: same-tree
final acceptance still waits for the combined tree and the P11 signed scope.
"""

from __future__ import annotations

import inspect
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest

from quanthus.p12_paper.application import PaperAccount, PaperOrderStore
from quanthus.p12_paper.exec_rule import REJECT, OrderCommand
from quanthus.p12_paper.quotes import SHANGHAI, Quote, QuoteService
from quanthus.platform.adapters.p12_synthetic_fixture import load_synthetic_fixture
from quanthus.platform.p12.assembly import synthetic_applications
from quanthus.policy import find_project_root
from quanthus.product_daily.application.desktop.policy import AdoptionBinding, DesktopPolicyBundle
from quanthus.product_daily.contracts import ProductDailyError
from quanthus.product_daily.recommendation.paper_replay_use import (
    activate_use_receipt,
    load_use_receipt,
    load_use_receipt_file,
)
from quanthus.shared.fact_contracts import FactError

FIXTURE = find_project_root() / "config/p12/synthetic-desktop.v1.json"
PROD_USE_RECEIPT = (
    find_project_root()
    / "config/research/r11/d1b-20261124/personal-paper-replay-use-receipt.v1.json"
)
PLAN_ID = "plan-OPP-SYN-600000-2026-11-18"
CONFIRM_ID = f"plan:{PLAN_ID}"

# Rejection vocabulary the unified E7 confirm gate must be able to emit once
# adoption / package-version / account-version checks exist at one seam.
UNIFIED_GATE_VOCABULARY = {
    "ADOPTION_NOT_ADOPTED",
    "PLAN_VERSION_CHANGED",
    "ACCOUNT_VERSION_CHANGED",
    "DUPLICATE_CONFIRM",
}


def _clock(box):
    return lambda: box[0].astimezone(SHANGHAI)


def _quote(price, moment, prev="12.00"):
    # prev=12.00 keeps the +/-10% band (10.80-13.20) wide enough for the
    # fixture plan's server-side price cap of 12.40.
    return Quote(
        security_code="600000", security_name="浦发银行", exchange="上交所",
        status="live", last_price=Decimal(price), previous_close=Decimal(prev),
        open=Decimal("11.90"), high=Decimal("12.10"), low=Decimal("11.80"),
        volume_lots=900000, quote_time=moment, received_at=moment,
        source="tencent", market_state="trading", stale=False,
    )


class _StubFetcher:
    def fetch_raw(self, code):
        return None, None


def _quotes(now, box):
    svc = QuoteService(now=now, fetcher=_StubFetcher())
    svc.quote = lambda code: box[0]
    return svc


@pytest.fixture()
def env(tmp_path):
    """Real synthetic desktop app (fixture plan 600000 target/delta 400)."""
    box = [datetime(2026, 11, 19, 14, 0, 0, tzinfo=SHANGHAI)]
    now = _clock(box)
    fixture = load_synthetic_fixture(FIXTURE)
    apps = synthetic_applications(state_dir=tmp_path / "st", fixture=fixture, clock=now)
    qbox = [_quote("11.60", box[0])]
    store = PaperOrderStore(tmp_path / "paper.sqlite", clock=now)
    app = apps["SYN-P12-A"]
    from tests.unit.e5_gate_fixtures import make_compliant_gate

    gate, _reg, _doc = make_compliant_gate(cutoff=lambda: box[0])
    account = PaperAccount(app=app, store=store, quotes=_quotes(now, qbox), now=now, use_admission=gate)
    return account, app, box, qbox, now


# ---------------------------------------------------------------------------
# E5 use-adoption (forged / expired / unadopted / registry contract shape)
# ---------------------------------------------------------------------------


def _receipt(**over):
    doc = json.loads(PROD_USE_RECEIPT.read_text())
    doc["adoption_state"] = "adopted"
    doc["replay_scope"]["open_sessions_manifest_sha256"] = "sha256:" + "a" * 64
    doc["replay_scope"]["protected_exclusions_manifest_sha256"] = "sha256:" + "b" * 64
    doc["source_binding"]["member_set_sha256"] = "sha256:" + "c" * 64
    doc["rule_binding"].update(
        code_commit="abc123",
        code_tree="def456",
        rule_card_sha256="sha256:" + "d" * 64,
        expert_topology_sha256="sha256:" + "e" * 64,
        feature_registry_sha256="sha256:" + "f" * 64,
    )
    doc["consumer_binding"].update(
        source_commit="aaa", source_tree="bbb", pin_sha256="sha256:" + "9" * 64
    )
    doc["execution_binding"]["new_entry"] = "execute"
    doc["execution_binding"]["holding"] = "execute"
    doc.update(over)
    return doc


def _expected(doc):
    return {
        "expected_source": doc["source_binding"],
        "expected_rule": doc["rule_binding"],
        "expected_consumer": doc["consumer_binding"],
        "expected_execution": {
            k: v
            for k, v in doc["execution_binding"].items()
            if k in ("ledger_namespace_rule", "model_id", "model_version", "logical_clock_separate_from_actual_time")
        },
        "expected_scope": {
            k: doc["replay_scope"][k]
            for k in (
                "market_date_from", "market_date_through", "daily_bar_context_sessions",
                "open_sessions_manifest_sha256", "protected_exclusions_manifest_sha256",
            )
        },
        "expected_replay_run": {
            k: doc["replay_run"][k] for k in ("scenario_id", "account_id", "ledger_namespace")
        } if "replay_run" in doc else {"scenario_id": "paper-replay-202610",
                                       "account_id": "replay-paper-202610",
                                       "ledger_namespace": "historical-replay:paper-replay-202610"},
    }


def test_e5_forged_receipt_refused_by_pin_mismatch():
    """A forged receipt is one that claims adoption with attacker-controlled
    pins: activation against the independently verified pin set refuses it."""
    forged = _receipt()
    forged["rule_binding"]["rule_card_sha256"] = "sha256:" + "0" * 64
    forged["consumer_binding"]["pin_sha256"] = "sha256:" + "0" * 64
    expected = _expected(_receipt())
    with pytest.raises(ProductDailyError) as err:
        activate_use_receipt(forged, **expected)
    assert "pin_mismatch" in str(err.value)


def test_e5_forged_adoption_upgrade_of_proposed_receipt_refused():
    """Re-signing the real proposed production receipt as adopted still
    refuses: its required pins stay null, and null pins fail closed."""
    doc = json.loads(PROD_USE_RECEIPT.read_text())
    doc["adoption_state"] = "adopted"
    with pytest.raises(ProductDailyError) as err:
        load_use_receipt(doc)
    assert "pin_missing" in str(err.value)


def test_e5_proposed_production_receipt_not_activatable_as_is():
    """Current-state evidence: the shipped production use receipt is proposed
    with null pins, so it cannot activate anything today."""
    with pytest.raises(ProductDailyError):
        load_use_receipt_file(PROD_USE_RECEIPT)


@pytest.mark.xfail(
    strict=True,
    reason="E5-EXPIRY-SEAM-ABSENT-LEGACY: the legacy v1 replay use-receipt schema carries no validity window; the new e5-use-receipt.v1 schema enforces expiry at parse and as-of query (covered in test_p12_e5_use_receipt.py), so this xfail now tracks only the legacy seam until P11 reissues or supersedes it",
)
def test_e5_expired_receipt_refused():
    """Contract: an expired use receipt must refuse activation.  The legacy
    v1 schema carries no expiry field; the new-schema enforcement is proven
    by passing cases in test_p12_e5_use_receipt.py."""
    doc = _receipt()
    assert "not_after" in doc, "no validity-window field exists in the legacy v1 schema"


def test_e5_adoption_registry_derives_from_use_receipt():
    """BEFORE/AFTER for E5-REGISTRY-STATIC-WIRING.

    BEFORE (first-release prep): the registry was static policy wiring and
    no loader derived admission from the P11 use receipt; this case was a
    strict xfail probing the absent seam.

    AFTER (round e5-use-receipt-dev1-succ6-r1): the trusted append-only
    adoption registry in quanthus.product_daily.recommendation.e5_use_receipt
    derives action admission from P11 use receipts plus P12 registration
    records.  The full separation proof lives in
    tests/unit/test_p12_e5_use_receipt.py::test_registry_driven_admission_replaces_static_bindings;
    here we assert the seam exists and is registry-driven.  The legacy
    static ACTION_BINDINGS wiring remains only as the display-only
    dependency state per the contract.
    """
    from quanthus.product_daily.recommendation import e5_use_receipt

    assert callable(e5_use_receipt.query_admission)
    assert callable(e5_use_receipt.validate_registry_snapshot)
    assert callable(e5_use_receipt.parse_use_receipt)
    import quanthus.product_daily.application.desktop.policy as policy_mod

    # the static policy module still carries no receipt-driven builder: the
    # mechanism lives in the trusted registry, not in policy.py wiring
    assert not hasattr(policy_mod, "adoption_registry_from_use_receipt")


def test_e5_unadopted_actions_surface_as_display_only_blockers():
    """Positive contract shape: unadopted bindings block their mode's actions
    (the workbench layer renders them display-only via missing_for_action)."""
    fixture = load_synthetic_fixture(FIXTURE)
    missing_simulation = fixture.policy.missing_for_action("simulation")
    assert missing_simulation == ("A01", "A02", "A03", "A04", "A05", "A06")
    # Synthetic mode admits configured bindings; formal/simulation modes do not.
    assert fixture.policy.missing_for_action("synthetic") == ()
    unadopted = [b for b in fixture.policy.adoption if b.mode == "simulation"]
    assert unadopted and all(not b.admits_action("simulation") for b in unadopted)


def test_e5_adopted_binding_constructor_requires_digest_and_no_gaps():
    """The binding model enforces the E5 adoption invariant at construction:
    an adopted status with a missing digest or open gaps is invalid policy."""
    base = dict(
        binding_id="A01", title="t", consumer="c", mode="simulation",
        version="v1", digest="sha256:" + "1" * 64, source_ref="s",
        allowed_uses=(), dependencies=(), status="adopted",
        missing_fields=(), owner="o", acceptance_ref=None,
    )
    AdoptionBinding(**base)  # well-formed adopted binding constructs
    with pytest.raises(FactError):
        AdoptionBinding(**{**base, "digest": None})
    with pytest.raises(FactError):
        AdoptionBinding(**{**base, "missing_fields": ("rule_card",)})


# ---------------------------------------------------------------------------
# E7 confirm gate
# ---------------------------------------------------------------------------


def _confirm(account, qty=400, cap="12.40", order_id=CONFIRM_ID):
    return account.submit(
        OrderCommand(order_id, "buy", "600000", qty, Decimal(cap))
    )


def test_e7_confirm_before_window_refused(env):
    account, app, box, qbox, now = env
    box[0] = datetime(2026, 11, 19, 9, 20, 0, tzinfo=SHANGHAI)  # before 09:30 eligible
    qbox[0] = _quote("11.60", box[0])
    out = _confirm(account)
    assert out.status == "rejected" and out.reason_code == "PLAN_NOT_FOUND"


def test_e7_confirm_after_window_expiry_refused(env):
    account, app, box, qbox, now = env
    box[0] = datetime(2026, 11, 19, 15, 1, 0, tzinfo=SHANGHAI)  # after 15:00 expiry
    qbox[0] = _quote("11.60", box[0])
    out = _confirm(account)
    assert out.status == "rejected" and out.reason_code == "PLAN_NOT_FOUND"


def test_e7_oversize_client_quantity_rewritten_to_plan_delta(env):
    """The server-side plan delta is authoritative: an inflated client
    quantity never enters the book; the order carries the plan's delta."""
    account, app, box, qbox, now = env
    out = _confirm(account, qty=40000)
    assert out.status in ("filled", "open")
    stored = account.order(CONFIRM_ID)
    assert stored["quantity"] == 400  # plan delta, not the client echo
    assert stored["limit_price"] == "12.40"  # plan price cap, not client price


def test_e7_spent_plan_refuses_reconfirm(env):
    """After the confirm fill reaches the plan target, the remaining
    executable delta is zero: the resolver withdraws the plan, so nothing
    executable remains behind any repeated confirm."""
    account, app, box, qbox, now = env
    out = _confirm(account)
    assert out.status == "filled"
    assert app.paper_projection().quantity("600000") == 400
    assert app.paper_current_plan(PLAN_ID) is None


def test_e7_position_at_target_refuses_confirm(env):
    """Oversize protection at the resolver: an account already holding the
    plan target quantity has zero remaining delta, so the plan is not
    visible and the confirm refuses before any cash commits."""
    account, app, box, qbox, now = env
    direct = account.submit(OrderCommand("sd1", "buy", "600000", 400, Decimal("12.40")))
    assert direct.status == "filled"
    assert app.paper_projection().quantity("600000") == 400
    out = _confirm(account)
    assert out.status == "rejected" and out.reason_code == "PLAN_NOT_FOUND"


def test_e7_remaining_delta_recomputed_against_position(env):
    """A partial position shrinks the confirmable delta: target 400 with 100
    already held leaves 300, and the confirm order carries exactly 300."""
    account, app, box, qbox, now = env
    direct = account.submit(OrderCommand("sd1", "buy", "600000", 100, Decimal("12.40")))
    assert direct.status == "filled"
    out = _confirm(account)
    assert out.status in ("filled", "open")
    stored = account.order(CONFIRM_ID)
    assert stored["quantity"] == 300


def test_e7_fill_carries_suggestion_id_backlink(env):
    """A fill from a plan confirm posts an ExecutionReport whose suggestion_id
    links back to the published plan that authorized it."""
    account, app, box, qbox, now = env
    out = _confirm(account)
    assert out.status == "filled"
    reports = list(app.paper_history().reports)
    linked = [r for r in reports if getattr(r, "order_id", None) == CONFIRM_ID]
    assert linked, "no fill posted for the confirm order"
    assert all(getattr(r, "suggestion_id", None) == PLAN_ID for r in linked)


def test_e7_post_window_unfilled_order_expired_and_reservation_released(env):
    """An unfilled confirm does not carry past the close: the day-close sweep
    expires it and the open-buy hold is released back to available cash."""
    account, app, box, qbox, now = env
    qbox[0] = _quote("12.80", box[0])  # above the 12.40 cap: not marketable, stays open
    out = _confirm(account)
    assert out.status == "open"
    view_before = account.account_view()
    held_before = Decimal(view_before["cash_held_open_buys"])
    assert held_before == Decimal("4960.00")  # 400 x 12.40
    avail_before = Decimal(view_before["cash_available"])

    box[0] = datetime(2026, 11, 19, 15, 10, 0, tzinfo=SHANGHAI)  # session closed
    qbox[0] = _quote("12.80", box[0])
    account.poll()
    stored = account.order(CONFIRM_ID)
    assert stored["status"] == "expired"
    view_after = account.account_view()
    assert Decimal(view_after["cash_held_open_buys"]) == Decimal("0.00")
    assert Decimal(view_after["cash_available"]) == avail_before + held_before

    # The stale order never fills on a later session even if marketable.
    box[0] = datetime(2026, 11, 20, 10, 0, 0, tzinfo=SHANGHAI)
    qbox[0] = _quote("11.60", box[0])
    account.poll()
    assert account.order(CONFIRM_ID)["status"] == "expired"
    reports = [r for r in app.paper_history().reports if getattr(r, "order_id", None) == CONFIRM_ID]
    assert reports == []


def test_e7_duplicate_confirm_never_double_executes(env):
    """Resubmitting the same confirm id returns the stored terminal state
    verbatim - one fill total, identical receipt - so a repeated confirm can
    never double-execute the plan."""
    account, app, box, qbox, now = env
    out = _confirm(account)
    assert out.status == "filled"
    again = _confirm(account)
    assert again.status == "filled"
    assert again.receipt_id == out.receipt_id
    assert again.filled_qty == out.filled_qty == 400
    reports = [r for r in app.paper_history().reports if getattr(r, "order_id", None) == CONFIRM_ID]
    assert len(reports) == 1
    assert app.paper_projection().quantity("600000") == 400


@pytest.mark.xfail(
    strict=True,
    reason="E7-DUPLICATE-SEMANTIC: the contract text lists duplicate-confirm "
    "REJECTION; the current seam implements idempotent acceptance (same "
    "terminal state echoed). Whether the contract means reject-the-repeat or "
    "reject-the-double-execution needs adjudication; the literal rejection is "
    "absent",
)
def test_e7_duplicate_confirm_rejected_per_contract_wording(env):
    account, app, box, qbox, now = env
    out = _confirm(account)
    assert out.status == "filled"
    again = _confirm(account)
    assert again.status == "rejected" and again.reason_code == "DUPLICATE_ORDER"


def test_e7_unadopted_action_refused_at_confirm_gate():

    """BEFORE/AFTER for E7-ADOPTION-GATE-ABSENT.



    BEFORE: the confirm path never consulted adoption state.  AFTER

    (final-acceptance wiring): the use-admission gate is consulted for

    every plan confirm before the version tokens, and the rejection

    vocabulary carries typed E5 codes.  Adoption-state enforcement is no

    longer absent at the seam; the remaining unified-gate residuals are

    risk-policy consultation and legacy tokenless versioning."""

    assert "E5_NOT_ADMITTED" in REJECT

    assert "E5_REVOKED" in REJECT

    assert "E5_EXPIRED" in REJECT

    assert "E5_BINDING_MISMATCH" in REJECT

    import quanthus.p12_paper.application as paper_app

    import inspect as _inspect



    source = _inspect.getsource(paper_app.PaperAccount.submit)

    assert "use_admission" in source





@pytest.mark.xfail(
    strict=True,
    reason="E7-UNIFIED-GATE-SEAM-ABSENT: package/account version, window, "
    "funding and bucket capacity are checked in one ordered confirm path, "
    "but risk is not consulted at the seam; there is no single "
    "six-facet implementation point and legacy tokenless confirms stay unversioned",
)
def test_e7_unified_preconfirmation_checkpoint_exists():
    import quanthus.p12_paper.application as paper_app

    source = inspect.getsource(paper_app.PaperAccount.submit)
    adoption_checked = "use_admission" in source
    risk_checked = "risk_check" in source
    assert adoption_checked and risk_checked, (
        "submit() checks use-admission/versions/window/funding but not risk: "
        "the unified six-facet pre-confirmation checkpoint is absent"
    )


# ---------------------------------------------------------------------------
# round e7-confirm-receipt-dev1-succ6-r1 additions
# ---------------------------------------------------------------------------


def _versioned_confirm(account, app, qty=400, cap="12.40", order_id=CONFIRM_ID,
                       digest="USE_CURRENT", revision="USE_CURRENT"):
    version = app.paper_package_version()
    return account.submit(
        OrderCommand(
            order_id, "buy", "600000", qty, Decimal(cap),
            plan_package_digest=(
                version["package_digest"] if digest == "USE_CURRENT" else digest
            ),
            account_revision=(
                version["account_revision"] if revision == "USE_CURRENT" else revision
            ),
        )
    )


def test_e7_retry_echo_marks_already_processed_and_replays_receipt(env):
    """Product adoption 2026-11-27: a retry of the same accepted confirm
    returns the stored terminal state and the original receipt, explicitly
    marked as previously processed; order, fill and ledger each happen once."""
    account, app, box, qbox, now = env
    first = _confirm(account)
    assert first.status == "filled"
    assert first.already_processed is False
    first_dict = first.to_dict()
    assert first_dict["already_processed"] is False

    retry = _confirm(account)
    assert retry.already_processed is True
    assert retry.status == first.status == "filled"
    assert retry.receipt_id == first.receipt_id
    assert retry.filled_qty == first.filled_qty == 400
    assert retry.avg_price == first.avg_price
    assert retry.rule_version == first.rule_version
    retry_dict = retry.to_dict()
    assert retry_dict["already_processed"] is True
    assert retry_dict["receipt_id"] == first_dict["receipt_id"]

    # a third retry is still the same replayed answer
    third = _confirm(account)
    assert third.already_processed is True
    assert third.receipt_id == first.receipt_id

    # ledger exactly once: one fill, one order row, position unchanged
    reports = [r for r in app.paper_history().reports if getattr(r, "order_id", None) == CONFIRM_ID]
    assert len(reports) == 1
    assert len(account.orders()) == 1
    assert app.paper_projection().quantity("600000") == 400


def test_e7_version_rejection_is_ephemeral_and_retryable(env):
    """A version-mismatch refusal is a property of the submission instant,
    not an accepted instruction: it stores no order row, so refreshing the
    token and retrying the same confirm id succeeds.  (Ledger persistence
    starts at acceptance; persisted terminal states still echo with the
    already-processed marker.)"""
    account, app, box, qbox, now = env
    out = _versioned_confirm(account, app, digest="sha256:" + "0" * 64)
    assert out.status == "rejected" and out.reason_code == "PLAN_VERSION_CHANGED"
    assert out.already_processed is False
    assert account.orders() == []  # nothing persisted
    retry = _versioned_confirm(account, app)  # fresh correct tokens
    assert retry.status in ("filled", "open")
    assert retry.already_processed is False
    assert len(account.orders()) == 1


def test_e7_correct_version_tokens_pass(env):
    """A confirm carrying the currently effective package digest and account
    revision passes the version gates and fills normally."""
    account, app, box, qbox, now = env
    version = app.paper_package_version()
    assert version["package_digest"].startswith("sha256:")
    out = _versioned_confirm(account, app)
    assert out.status == "filled"
    assert app.paper_projection().quantity("600000") == 400


def test_e7_wrong_package_digest_rejected(env):
    """A confirm issued against a superseded package digest is refused
    before any cash commits; nothing fills."""
    account, app, box, qbox, now = env
    out = _versioned_confirm(account, app, digest="sha256:" + "f" * 64)
    assert out.status == "rejected"
    assert out.reason_code == "PLAN_VERSION_CHANGED"
    assert app.paper_projection().quantity("600000") == 0
    assert Decimal(account.account_view()["cash_held_open_buys"]) == Decimal("0.00")


def test_e7_wrong_account_revision_rejected(env):
    """A confirm issued against a stale account revision is refused with the
    typed account-version reason."""
    account, app, box, qbox, now = env
    current = app.paper_package_version()["account_revision"]
    out = _versioned_confirm(account, app, revision=current + 7)
    assert out.status == "rejected"
    assert out.reason_code == "ACCOUNT_VERSION_CHANGED"
    assert app.paper_projection().quantity("600000") == 0


def test_e7_revision_stale_after_intervening_fill_rejected(env):
    """Account version moves with the ledger: a revision captured before an
    intervening self-directed fill no longer matches, so the confirm is
    refused; re-reading the version and confirming afresh passes."""
    account, app, box, qbox, now = env
    stale = app.paper_package_version()
    direct = account.submit(OrderCommand("sd1", "buy", "600000", 100, Decimal("12.40")))
    assert direct.status == "filled"
    fresh = app.paper_package_version()
    assert fresh["account_revision"] != stale["account_revision"]
    out = _versioned_confirm(account, app, revision=stale["account_revision"])
    assert out.status == "rejected"
    assert out.reason_code == "ACCOUNT_VERSION_CHANGED"
    # confirming against the fresh version passes with the recomputed delta
    out2 = _versioned_confirm(account, app)
    assert out2.status in ("filled", "open")
    assert account.order(CONFIRM_ID)["quantity"] == 300


def test_e7_version_vocabulary_present():
    """The rejection vocabulary now carries both typed version codes."""
    assert "PLAN_VERSION_CHANGED" in REJECT
    assert "ACCOUNT_VERSION_CHANGED" in REJECT


def test_e7_legacy_tokenless_confirm_compatibility_documented(env):
    """CURRENT-STATE COMPATIBILITY RECORD, not version-gate satisfaction: a
    confirm carrying no version tokens is still admitted in the paper-desk
    slice for client compatibility.  This case documents that the legacy
    path bypasses version pinning; making tokens mandatory is part of the
    named unified-gate gap and must not be claimed as satisfied here."""
    account, app, box, qbox, now = env
    command = OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40"))
    assert command.plan_package_digest is None
    assert command.account_revision is None
    out = account.submit(command)
    assert out.status in ("filled", "open")
    assert account.order(CONFIRM_ID) is not None



# ---------------------------------------------------------------------------
# final-acceptance E5 wiring matrix (round final-acceptance-dev1-succ6-r1)
# ---------------------------------------------------------------------------


def _account_with_gate(env, gate):
    account, app, box, qbox, now = env
    return PaperAccount(app=app, store=account._store, quotes=account._quotes,
                        now=now, use_admission=gate), app, box, qbox, now


def test_e5_gate_unbound_refuses_fail_closed(env):
    """A desk with no gate wired refuses every plan confirm fail-closed -
    the production enablement consequence of the ruling."""
    account, app, box, qbox, now = env
    bare = PaperAccount(app=app, store=account._store.__class__(account._store._path, clock=now),
                        quotes=account._quotes, now=now)
    out = bare.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.status == "rejected" and out.reason_code == "E5_GATE_UNBOUND"


def test_e5_compliant_admission_passes_to_e7_layer(env):
    """Positive: compliant trusted registry -> admission -> E7 checks -> fill."""
    account, app, box, qbox, now = env  # env fixture binds the compliant gate
    out = _confirm(account)
    assert out.status == "filled"
    assert app.paper_projection().quantity("600000") == 400


def test_e5_no_registration_refuses_at_e5_layer(env):
    """Reverse: an empty trusted registry refuses the confirm before any
    version check runs (the probe-A2 violation is now closed)."""
    from quanthus.p12_paper.use_admission import UseAdmissionGate
    account, app, box, qbox, now = env
    gate = UseAdmissionGate(registry_records=[], receipt_bytes_by_sha={},
                            environment={}, cutoff=lambda: box[0], purpose_mode="formal_daily")
    gated, app2, box2, qbox2, now2 = _account_with_gate(env, gate)
    out = gated.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.status == "rejected"
    assert out.reason_code == "E5_NOT_ADMITTED"
    assert app.paper_projection().quantity("600000") == 0


def test_e5_binding_mismatch_refuses_with_status(env):
    """A receipt whose bindings diverge from the actual environment refuses
    with the typed binding-mismatch reason."""
    from tests.unit.e5_gate_fixtures import make_compliant_gate
    gate, register, doc = make_compliant_gate(
        cutoff=lambda: datetime(2026, 11, 19, 14, 0, 0, tzinfo=SHANGHAI),
        env_overrides={"p11_run_id": "different-run"},
    )
    # rebuild the environment so the receipt pins no longer match it
    gate._environment = dict(gate._environment, p11_run_id="different-run")
    account, app, box, qbox, now = env
    gated = PaperAccount(app=app, store=account._store, quotes=account._quotes,
                         now=now, use_admission=gate)
    out = gated.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.status == "rejected"
    assert out.reason_code == "E5_BINDING_MISMATCH"


def test_e5_expired_receipt_refuses_at_e5_layer(env):
    """A confirm evaluated after the receipt validity window refuses expired."""
    from tests.unit.e5_gate_fixtures import make_compliant_gate, T_EFFECTIVE
    account, app, box, qbox, now = env
    late = datetime(2026, 11, 20, 10, 0, 0, tzinfo=SHANGHAI)  # past expires_at
    gate, register, doc = make_compliant_gate(cutoff=lambda: late)
    gated = PaperAccount(app=app, store=account._store, quotes=account._quotes,
                         now=now, use_admission=gate)
    out = gated.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.status == "rejected"
    assert out.reason_code == "E5_EXPIRED"


def test_e5_revoked_receipt_refuses_at_e5_layer(env):
    """A revocation fully visible before the confirm cutoff refuses revoked."""
    from tests.unit.e5_gate_fixtures import make_compliant_gate
    from test_p12_e5_use_receipt import make_revoke, make_environment
    account, app, box, qbox, now = env
    gate, register, doc = make_compliant_gate(cutoff=lambda: box[0])
    t_rev = datetime(2026, 11, 18, 21, 30, 0, tzinfo=SHANGHAI)
    revoke = make_revoke(register, sequence=2, issued_at=t_rev, effective_at=t_rev,
                         visible_at=datetime(2026, 11, 18, 21, 45, 0, tzinfo=SHANGHAI))
    gate._records = list(gate._records) + [revoke]
    gated = PaperAccount(app=app, store=account._store, quotes=account._quotes,
                         now=now, use_admission=gate)
    out = gated.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.status == "rejected"
    assert out.reason_code == "E5_REVOKED"


def test_e5_refusal_is_ephemeral_and_retryable(env):
    """E5 outcomes are confirm-instant properties: nothing is stored, and a
    retry after the registry catches up may succeed."""
    from quanthus.p12_paper.use_admission import UseAdmissionGate
    from tests.unit.e5_gate_fixtures import make_compliant_gate
    account, app, box, qbox, now = env
    empty = UseAdmissionGate(registry_records=[], receipt_bytes_by_sha={},
                             environment={}, cutoff=lambda: box[0], purpose_mode="formal_daily")
    store = account._store
    gated = PaperAccount(app=app, store=store, quotes=account._quotes,
                         now=now, use_admission=empty)
    out = gated.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert out.status == "rejected" and out.reason_code == "E5_NOT_ADMITTED"
    assert gated.orders() == []
    # registry catches up: same order id now evaluates admitted and fills
    good, register, doc = make_compliant_gate(cutoff=lambda: box[0])
    gated._use_admission = good
    retry = gated.submit(OrderCommand(CONFIRM_ID, "buy", "600000", 400, Decimal("12.40")))
    assert retry.status in ("filled", "open")


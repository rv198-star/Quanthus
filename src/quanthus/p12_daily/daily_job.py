'''The T-evening daily advice job: input -> rule -> immutable package -> receipt.

Sequence per run:

1. Read the account's current holdings from the bound ledger (advisory only;
   the run never writes ledger facts).
2. Qualify the P10 daily-core descriptor for the target market date.
3. Run the bound strategy rule runner over the snapshot and holdings.
4. Publish the one immutable package for that market date (same-day reruns
   replay or refuse; corrections go through retraction).
5. Write the run receipt - including the INPUT_BLOCKED receipt with missing
   members, affected scope and recovery condition when input fails.

Every stage records elapsed time, row counts and reuse so the receipt shows
the work, and a failure before publication leaves the day publishable by a
later retry inside the job window.
'''

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import json
import math
import os
import sys
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any

from quanthus.capabilities.decision_access import OpportunityStage
from quanthus.p12_daily.consumer_sidecar import (
    DISPOSITION_INPUT_OR_CLOCK_BLOCKED,
    SidecarError,
    read_sidecar,
)
from quanthus.p12_daily.consumer_evidence import write_evidence_record
from quanthus.p12_daily.consumer_sidecar import (
    resolve_sidecar_record,
    validate_member_root_binding,
)
from quanthus.p12_daily.daily_core_input import (
    EXCHANGE_TZ,
    DailyCoreSnapshot,
    InputBlock,
    qualify_daily_input,
)
from quanthus.p12_daily.decision_loader import decision_set_to_dict
from quanthus.p12_daily.forward_calendar import (
    DEFAULT_CALENDAR_ROOT,
    load_forward_calendar,
)
from quanthus.p12_daily.forward_calendar import (
    next_session as calendar_next_session,
)
from quanthus.p12_daily.package_store import (
    RUN_SCHEMA,
    DailyPackageStore,
)
from quanthus.p12_daily.rule_runner import (
    SESSION_CLOSE,
    HeldPositionFact,
    PendingSecurity,
    RunnerOutput,
    RunnerRequest,
    StrategyRuleRunner,
    _candidate_sort_key,
)
from quanthus.shared.fact_contracts import FactError, digest

STATUS_PUBLISHED = "PUBLISHED"
STATUS_ALREADY_PUBLISHED = "ALREADY_PUBLISHED"
STATUS_INPUT_BLOCKED = "INPUT_BLOCKED"
STATUS_FAILED = "FAILED"
# A run before the configured decision cutoff is a readiness precheck only:
# it writes a run receipt, never a package (issue #719 publish-time note).
STATUS_PRECHECK = "PRECHECK"


def _runtime_environment() -> dict[str, Any]:
    """The interpreter identity persisted on every same-T run receipt.

    Owner freeze 2026-11-25: the receipt must let an auditor rebind the
    actual executable path, Python version and feature-panel DuckDB version
    that produced it, so a rerun on a different environment is visible
    instead of silently comparing outcomes.
    """

    env: dict[str, Any] = {
        "python_executable": sys.executable,
        "python_version": sys.version.split()[0],
    }
    try:
        import duckdb as _duckdb

        env["duckdb_version"] = getattr(_duckdb, "__version__", None)
    except ModuleNotFoundError:
        env["duckdb_version"] = None
        env["duckdb_unavailable"] = (
            "duckdb is not importable in this interpreter; the feature "
            "panel cannot compute, so scan-eligible securities fail closed"
        )
    return env


DEFAULT_JOB_ROOT = "/srv/quanthus-base22-data/jobs/cn02-standard-daily-base251-a5"
ZERO_QUALIFIED_TABLES = ("dwd_security_bar",)
PUBLISH_GATE_CONFIG = (
    Path(__file__).resolve().parents[3] / "config/p12/daily-publish-gate.v1.json"
)
# The P11 fixed-rule replay producer id.  It signs its evaluation receipt
# on its OWN four-field coverage algorithm (producer/version/run/universe);
# the daily-core manifest and package identity are bound on the same run's
# source_closure separately, never folded into that producer's digest.
P11_REPLAY_PRODUCER_ID = "p11.fixed-rule-day"


def _run_id(now: datetime) -> str:
    return now.astimezone(EXCHANGE_TZ).strftime("%Y%m%dT%H%M%S%f%z")


def _unique_run_id_in(store, receipt: dict) -> None:
    """Derive a collision-free run_id inside the store (724-REPLAY-RERUN).

    Independent attempts at the same logical instant must each keep their
    own receipt; the second never overwrites the first.  The derivation is
    recorded on the receipt so the identity chain stays auditable.
    """
    base = str(receipt["run_id"])
    candidate = base
    suffix = 1
    while (store._runs / (candidate + ".json")).is_file():
        suffix += 1
        candidate = base + "-r" + str(suffix)
    if candidate != base:
        receipt["run_id"] = candidate
        receipt["run_id_collision_derived"] = {
            "base_run_id": base,
            "derived_run_id": candidate,
            "note": (
                "an earlier attempt already holds a receipt under the base"
                " clock-derived id; this independent attempt keeps its own"
                " receipt under the derived id - never an overwrite"
            ),
        }


def _trusted_producer_ids(config_path: Path, account_mode: str) -> tuple[str, ...]:
    '''Trusted rule-producer ids bound to this account mode (issue #719 seam).

    The list comes from config, never code; a synthetic producer id is only
    admitted under the synthetic mode.  A mode with no entry, or a config that
    cannot be read, fails closed as an empty trusted set.'''

    try:
        raw = json.loads(Path(config_path).read_text(encoding="utf-8"))
        mapping = raw.get("trusted_producer_ids_by_mode") or {}
        value = mapping.get(account_mode) or ()
        return tuple(str(item) for item in value)
    except (OSError, json.JSONDecodeError, TypeError):
        return ()


def _publish_gate_block(
    output: RunnerOutput,
    *,
    trusted_ids: tuple[str, ...],
    expected_run_id: str,
    expected_manifest_sha256: str,
    market_date: date,
) -> tuple[str, dict] | None:
    '''Run-seam publish gate (issue #719): publish only when all three hold.

    1. coverage summary consistent with this run (receipt recomputes its own
       coverage digest over producer/run/evaluated-universe and this exact
       manifest scope, bound to the job-minted run_id);
    2. producer_id inside the account mode's trusted list;
    3. decisions correspond one-to-one with the receipt's evaluated candidates;
    4. the runner declares the run publishable and supplies a non-empty,
       matching source closure.

    Returns (reason_code, detail) on any breach, else None.'''

    # The runner's own publishable declaration leads: a non-publishable run
    # never reaches the package even when every other check holds (audit R11).
    if output.publishable is False:
        return (
            "run_not_publishable",
            {
                "disposition": output.disposition,
                "diagnostics": output.diagnostics,
            },
        )
    receipt = output.evaluation_receipt
    if not isinstance(receipt, dict):
        return ("evaluation_receipt_missing", {"detail": "runner produced no evaluation receipt"})
    # The receipt must echo the run identity this job minted; a receipt
    # minted by a prior or different run can never pass (audit R10).
    # The public P11 replay entry echoes the producer-side run id as
    # ``<P12 run_id>-<market_date>`` (paper_replay.run_replay_day mints the
    # inner run identity with the T suffix).  Both the bare job-minted id
    # and that same-T suffixed echo bind THIS run; a receipt minted by any
    # other run or date is refused.
    actual_run_id = receipt.get("run_id")
    acceptable = {expected_run_id, f"{expected_run_id}-{market_date.isoformat()}"}
    if actual_run_id not in acceptable:
        return (
            "candidate_evaluation_run_mismatch",
            {"expected_run_id": expected_run_id, "actual_run_id": actual_run_id},
        )
    closure = output.source_closure
    if not isinstance(closure, dict) or not closure:
        return ("source_closure_missing", {"detail": "runner produced no source closure"})
    # Same-run P12 daily-core identity.  The P11 replay producer signs its
    # OWN source_closure bytes (receipt.source_closure_digest); P12 carries
    # that signed object verbatim under ``p11_closure`` and keeps this run's
    # daily-core binding in a SEPARATE ``p12_core`` field so both identities
    # stay listed and the signed bytes are never rewritten.  A synthetic
    # runner still emits the flat closure shape, so the canonical key is
    # read with a flat-key fallback.
    p12_core = closure.get("p12_core")
    if not isinstance(p12_core, dict):
        p12_core = closure
    if p12_core.get("core_manifest_sha256") != expected_manifest_sha256:
        return (
            "source_closure_manifest_mismatch",
            {
                "expected": expected_manifest_sha256,
                "actual": p12_core.get("core_manifest_sha256"),
            },
        )
    # 2. trusted producer for this account mode.
    producer_id = receipt.get("producer_id")
    if not producer_id or (trusted_ids and producer_id not in trusted_ids):
        return (
            "untrusted_evaluation_producer",
            {"producer_id": producer_id, "trusted": sorted(trusted_ids)},
        )
    if not trusted_ids:
        # A mode with an empty trusted list trusts no producer at all.
        return (
            "untrusted_evaluation_producer",
            {"producer_id": producer_id, "trusted": sorted(trusted_ids)},
        )
    # 1. coverage digest consistent with this run: recompute the producer's
    #    own coverage identity and compare; a self-minted or stale digest fails.
    #    The P11 replay producer signs the same producer/run/evaluated-universe
    #    binding but on ITS OWN four-field algorithm
    #    (CandidateEvaluationReceipt.expected_coverage_digest); the synthetic
    #    producer additionally folds the manifest/package scope into the digest.
    #    The manifest/package identity is bound separately by the
    #    core_manifest_sha256 check above and the same-run package binding, so
    #    each producer's declared algorithm is what the gate recomputes.
    if producer_id == P11_REPLAY_PRODUCER_ID:
        from quanthus.product_daily.recommendation.producer import (
            _json_digest as _p11_json_digest,
        )
        coverage_payload = {
            "producer_id": producer_id,
            "producer_version": receipt.get("producer_version"),
            "run_id": receipt.get("run_id"),
            "evaluated_universe": sorted(receipt.get("evaluated_universe") or ()),
        }
        if receipt.get("coverage_digest") != _p11_json_digest(coverage_payload):
            return (
                "candidate_evaluation_coverage_mismatch",
                {
                    "expected": _p11_json_digest(coverage_payload),
                    "actual": receipt.get("coverage_digest"),
                },
            )
        # The P11 producer's signed source_closure is carried verbatim under
        # ``p11_closure``; recompute its digest and compare with the digest
        # the producer itself issued on the receipt.  A rewritten, stale or
        # mismatched closure refuses the day rather than passing silently.
        declared = receipt.get("source_closure_digest")
        p11_closure = closure.get("p11_closure")
        if isinstance(declared, str) and isinstance(p11_closure, dict):
            from quanthus.event_library.contracts import sha256_digest as _p11_sha
            actual_digest = _p11_sha(p11_closure)
            if actual_digest != declared:
                return (
                    "source_closure_digest_mismatch",
                    {
                        "expected": declared,
                        "actual": actual_digest,
                    },
                )
    else:
        coverage_payload = {
            "producer_id": producer_id,
            "producer_version": receipt.get("producer_version"),
            "run_id": receipt.get("run_id"),
            "evaluated_universe": sorted(receipt.get("evaluated_universe") or ()),
            "manifest_sha256": expected_manifest_sha256,
            "package_id": p12_core.get("package_id"),
        }
        if receipt.get("coverage_digest") != digest(coverage_payload):
            return (
                "candidate_evaluation_coverage_mismatch",
                {
                    "expected": digest(coverage_payload),
                    "actual": receipt.get("coverage_digest"),
                },
            )
    # 3. buy decisions correspond one-to-one with the receipt's qualified
    #    candidates; hold and exit decisions correspond one-to-one with the
    #    receipt's holding signals.  A holdings-only package has an empty
    #    candidate list but a real holding binding and still publishes
    #    (issue #723).  Audit r2: the receipt's COUNTS must agree with its
    #    own content too - qualified_count equals the buy-decision count,
    #    evaluated_count equals the evaluated-universe size; a fabricated
    #    count refuses the day even when the bindings themselves match.
    emitted_buys = sorted(
        ({
            "opportunity_id": d.opportunity_id,
            "security_code": d.security_code,
        }
        for d in output.decision_set.decisions
        if d.entry is not None),
        key=_candidate_sort_key,
    )
    if receipt.get("qualified_count") != len(emitted_buys):
        return (
            "evaluation_count_mismatch",
            {"field": "qualified_count",
             "claimed": receipt.get("qualified_count"),
             "actual": len(emitted_buys)},
        )
    if receipt.get("evaluated_count") != len(receipt.get("evaluated_universe") or ()):
        return (
            "evaluation_count_mismatch",
            {"field": "evaluated_count",
             "claimed": receipt.get("evaluated_count"),
             "actual": len(receipt.get("evaluated_universe") or ())},
        )
    claimed_candidates = sorted(
        ({
            "opportunity_id": c.get("opportunity_id"),
            "security_code": c.get("security_code"),
        }
        for c in (receipt.get("evaluated_candidates") or ())
        if isinstance(c, dict)),
        key=_candidate_sort_key,
    )
    if emitted_buys != claimed_candidates:
        return (
            "candidate_evaluation_binding_mismatch",
            {"emitted": emitted_buys, "claimed": claimed_candidates},
        )
    emitted_holds = sorted(
        ({
            "opportunity_id": d.opportunity_id,
            "security_code": d.security_code,
        }
        for d in output.decision_set.decisions
        if d.entry is None
        and d.stage is not OpportunityStage.ENDED),
        key=_candidate_sort_key,
    )
    claimed_signals = sorted(
        ({
            "opportunity_id": c.get("opportunity_id"),
            "security_code": c.get("security_code"),
        }
        for c in (receipt.get("holding_signals") or ())
        if isinstance(c, dict)),
        key=_candidate_sort_key,
    )
    if emitted_holds != claimed_signals:
        return (
            "holding_signal_binding_mismatch",
            {"emitted": emitted_holds, "claimed": claimed_signals},
        )
    # Issue #723 comment-7117663809: every package exit_plan must match one
    # held_signal by opportunity_id (a reduce and a full exit share the
    # exit_plan stage; the held_signal's action alone tells them apart).
    # A stray exit_plan, or a held_signal with no decision, refuses the day.
    signal_ids = {
        str(sig.opportunity_id)
        for sig in (output.held_signals or ())
    }
    emitted_exits = sorted(
        str(d.opportunity_id)
        for d in output.decision_set.decisions
        if d.stage is OpportunityStage.EXIT_PLAN
    )
    unmatched = [oid for oid in emitted_exits if oid not in signal_ids]
    if unmatched:
        return (
            "exit_plan_signal_mismatch",
            {"unmatched_exit_plans": unmatched},
        )
    decided_ids = {
        str(d.opportunity_id)
        for d in output.decision_set.decisions
        if d.stage is not OpportunityStage.ENDED
    }
    orphan_signals = [oid for oid in signal_ids if oid not in decided_ids]
    if orphan_signals:
        return (
            "exit_plan_signal_mismatch",
            {"orphan_held_signals": sorted(orphan_signals)},
        )
    return None


class AccountFactsUnavailable(FactError):
    '''Ledger read failed: the file exists but cannot be opened, a
    permission error or a FactError was raised while materializing the
    snapshot.  The run blocks the whole day - it never fabricates empty
    holdings from an unreadable ledger (issue #723 comment-7119006547).'''

    def __init__(self, detail: str):
        super().__init__("ACCOUNT_FACTS_UNAVAILABLE", detail)


def _account_facts(
    state_dir: Path, account_id: str, account_mode: str = "synthetic"
) -> tuple[
    tuple[HeldPositionFact, ...],
    tuple[PendingSecurity, ...],
    str,
    str,
]:
    '''Read account facts from the paper ledger (M2 F9 + #723 pending).

    Returns (holdings, pending_securities, account_state, snapshot_digest).

    A ledger file that exists but cannot be read (permission, corrupt store or
    a FactError during snapshot) is a whole-day block - it never fabricates
    holdings.  Only a ledger file that does not exist AND an account with no
    recorded baseline returns empty holdings, marked account_state=
    FRESH_NO_BASELINE on the receipt.  pending_securities are the in-flight
    commitments (open buy orders, RESERVED buckets, unconfirmed fills) read
    separately from holdings, never merged into them.
    '''

    store_path = Path(state_dir) / "p12-paper-facts.sqlite"
    try:
        store_exists = store_path.is_file()
    except OSError as exc:
        raise AccountFactsUnavailable(
            f"ledger store path unreadable: {exc}"
        ) from exc
    if not store_exists:
        # Issue #722 r3-7: a path that exists but is not a regular file (a
        # directory, a socket) is a READ FAILURE, never a fresh account -
        # only a genuinely absent file can be FRESH_NO_BASELINE.
        # Issue #722 r4-4: a dangling symlink has a path entry (exists() is
        # False because the target is gone, but is_symlink() is True) - it
        # is likewise a read failure, never a fresh account.
        if store_path.exists() or store_path.is_symlink():
            raise AccountFactsUnavailable(
                f"ledger path exists but is not a regular file: {store_path}"
            )
        # Fresh deployment before the first baseline: empty holdings are a
        # real account state, never a read failure.
        return (), (), "FRESH_NO_BASELINE", digest({"fresh": account_id})
    try:
        from quanthus.capabilities.execution import SyntheticContext
        from quanthus.platform.adapters.product_daily_facts_sqlite import (
            build_synthetic_fact_service,
        )
        from quanthus.product_daily.application.models import (
            IsolatedReplayRuntimeAuthorization,
            SyntheticRuntimeAuthorization,
        )

        # Runtime authorization family follows the run's account mode
        # (ruling REPLAY-WRITE-AUTH-DECISION sha256 a0b07b57): the
        # isolated replay ledger binds simulation contexts through the
        # versioned isolated-replay authority; synthetic accounts keep
        # the original synthetic authority byte-identical.  Any other
        # mode has no ledger read family and is refused.
        mode = account_mode or "synthetic"
        if mode == "simulation":
            authorization = IsolatedReplayRuntimeAuthorization(
                frozenset({account_id}),
                isolation_prefix="SYN-launch-replay-",
                state_root=state_dir,
            )
        elif mode == "synthetic":
            authorization = SyntheticRuntimeAuthorization(
                "local-paper:v1", frozenset({account_id})
            )
        else:
            raise FactError(
                "UNAUTHORIZED_CONTEXT",
                "account mode " + repr(mode) + " has no ledger read authorization family",
            )
        context = SyntheticContext(
            account_id, mode, "p12-daily-job", datetime.now(EXCHANGE_TZ),
            "complete-cash-only",
        )
        facts = build_synthetic_fact_service(
            store_path,
            context=context,
            authorization=authorization,
            clock=lambda: datetime.now(EXCHANGE_TZ),
        )
        snapshot = facts.snapshot(context)
    except FactError as exc:
        raise AccountFactsUnavailable(
            f"ledger snapshot refused: {exc}"
        ) from exc
    except Exception as exc:  # noqa: BLE001 - unreadable ledger is a hard block
        raise AccountFactsUnavailable(
            f"ledger store unreadable: {type(exc).__name__}: {exc}"
        ) from exc

    holdings = tuple(
        HeldPositionFact(
            security_code=p.security_code,
            quantity=int(p.quantity),
            unavailable_reason=(
                "ledger records security_code/quantity only; holding_sessions, "
                "marked_return and prior_strategy_reduction_count are not "
                "separately materialized for this account"
            ),
        )
        for p in snapshot.projection.positions
        if int(p.quantity) > 0
    )

    # In-flight commitments (issue #723): open buy orders, RESERVED funding
    # buckets and unconfirmed fills.  Each names its security and source kind;
    # quantities come straight from the order/bucket record.
    pending: list[PendingSecurity] = []
    history = snapshot.history
    for order in getattr(history, "orders", ()) or ():
        side = str(getattr(order, "side", "")).lower()
        status = str(getattr(order, "status", "")).lower()
        remaining = max(
            0,
            int(getattr(order, "accepted_total_qty", 0) or 0)
            - int(getattr(order, "known_fill_qty", 0) or 0),
        )
        if side == "buy" and status != "terminal" and remaining > 0:
            pending.append(
                PendingSecurity(
                    security_code=order.security_code,
                    kind="open_buy_order",
                    quantity=remaining,
                )
            )
        unreported = int(getattr(order, "unreported_fill_qty", 0) or 0)
        needs_recon = bool(getattr(order, "needs_reconciliation", False))
        if unreported > 0 or needs_recon:
            # The unconfirmed fill's quantity is its own unreported count,
            # never merged with the same order's open remainder.
            pending.append(
                PendingSecurity(
                    security_code=order.security_code,
                    kind="unconfirmed_fill",
                    quantity=unreported if unreported > 0 else None,
                )
            )
    # RESERVED funding buckets (issue #722 r3-7): a bucket only holds out its
    # security while its own phase is RESERVED - a settled or closed bucket's
    # binding no longer blocks new entries.  A funding read that FAILS is a
    # fact read failure (ACCOUNT_FACTS_UNAVAILABLE), never a quiet empty
    # binding.  An account with no bound partition reads as no buckets.  The
    # phase value is read by name (never the enum import - p12_daily's
    # admitted surface is quanthus.product_daily.application, not the funding
    # domain internals).
    try:
        binding = facts.funding_binding(context)
        funding_state_fn = getattr(facts, "funding_state", None)
        funding_row = (
            funding_state_fn(context) if callable(funding_state_fn) else None
        )
    except Exception as exc:  # noqa: BLE001 - a failed read blocks the day
        raise AccountFactsUnavailable(
            f"funding binding read failed: {type(exc).__name__}: {exc}"
        ) from exc
    if binding:
        # Issue #722 r4-4: a binding whose bucket phases cannot be read is a
        # fact-read failure, never "every bound security is reserved".
        # reserved_bucket names a security still being acquired only while
        # its own bucket's phase is explicitly RESERVED.
        if funding_row is None:
            raise AccountFactsUnavailable(
                "funding binding exists but the bucket phases could not be "
                "read; reserved_bucket cannot be verified"
            )
        state, _rev = funding_row
        reserved_bucket_ids = frozenset(
            item.bucket_id
            for item in state.buckets
            if getattr(item.phase, "value", item.phase) == "reserved"
        )
        # Issue #722 r3-7: the reserved-bucket pending only names a security
        # still being acquired.  A security already materialized as a settled
        # holding is served by the holding path, never double-listed as a
        # pending bucket - the RESERVED binding persists across the fill.
        held_codes = frozenset(fact.security_code for fact in holdings)
        securities = dict(binding.get("bucket_securities") or {})
        for _bucket_id, sec in securities.items():
            if sec:
                if _bucket_id not in reserved_bucket_ids:
                    # A bucket whose current phase is not RESERVED (settled,
                    # closed, or a binding on an unbound partition) does not
                    # hold the security out - it never enters the pending
                    # set, so a settled holding is not re-listed as reserved.
                    continue
                if str(sec) in held_codes:
                    continue
                # A RESERVED bucket holds out the security but does not fix a
                # share count: quantity stays None, never a fabricated 0.
                pending.append(
                    PendingSecurity(
                        security_code=str(sec),
                        kind="reserved_bucket",
                        quantity=None,
                    )
                )
    snapshot_digest = digest({
        "positions": [(p.security_code, int(p.quantity))
                      for p in snapshot.projection.positions],
        "pending": [(p.security_code, p.kind, p.quantity) for p in pending],
    })
    return holdings, tuple(pending), "OK", snapshot_digest


def _blocked_receipt(
    receipt: dict,
    block: InputBlock,
    *,
    market_date: date,
    missing_members: list[str],
) -> dict:
    receipt["status"] = STATUS_INPUT_BLOCKED
    receipt["input_block"] = {
        "reason_code": block.reason_code,
        "detail": block.detail,
        "checked_at": block.checked_at.isoformat(),
        "expected_market_date": (
            block.expected_market_date.isoformat() if block.expected_market_date else None
        ),
        "observed_market_date": (
            block.observed_market_date.isoformat() if block.observed_market_date else None
        ),
        # Affected scope and recovery condition the workbench renders
        # verbatim: no new entries are evaluated, holdings stay as they are.
        "affected_scope": "new_entries",
        "missing_members": missing_members,
        "recovery_condition": (
            "P10 daily-core publishes a qualified descriptor for "
            f"{market_date.isoformat()}; the next scheduled run then emits the day's package"
        ),
    }
    return receipt


def write_input_blocked_receipt(
    state_dir: Path,
    *,
    account_id: str,
    detail: str,
    runner_ref: tuple[str, str, str],
    market_date: date | None = None,
    missing_members: tuple[str, ...] = (),
    reason_code: str = "INPUT_UNAVAILABLE",
    now: datetime | None = None,
    evidence_dir: Path | None = None,
) -> dict:
    """Write one INPUT_BLOCKED run receipt for an input fault that never
    reached the daily job (issue #722 r8-2 / product directive).

    Every input-read failure that escapes before or outside ``run_daily`` -
    the wrapper's unreadable/unparseable DATES index, or the CLI's own
    argument rejection - lands here, in one shared writer, instead of
    exiting with no receipt.  ``runner_ref`` is a fixed
    ``(ref_id, version, sha256-digest)`` identity for the producing entry
    point (the wrapper file's own sha256, or the job module's code digest),
    so the workbench reads a contract-conformant receipt whose source is
    traceable.  Returns the written receipt dict.
    """

    ref_id, version, runner_digest = runner_ref
    if not (
        isinstance(runner_digest, str)
        and runner_digest.startswith("sha256:")
        and len(runner_digest) == len("sha256:") + 64
    ):
        raise FactError(
            "INVALID_PACKAGE",
            "runner_digest must be a sha256:<64-hex> digest, got "
            f"{runner_digest!r}",
        )
    moment = (now or datetime.now(EXCHANGE_TZ)).astimezone(EXCHANGE_TZ)
    md = market_date.isoformat() if market_date else moment.date().isoformat()
    receipt: dict[str, Any] = {
        "schema_version": RUN_SCHEMA,
        "run_id": _run_id(moment),
        "market_date": md,
        "next_session": None,
        "decision_cutoff": None,
        "account_id": account_id,
        "runner": {
            "ref_id": ref_id,
            "version": version,
            "digest": runner_digest,
        },
        "started_at": moment.isoformat(),
        "stages": [
            {
                "stage": "input",
                "elapsed_ms": 0,
                "result": "blocked",
                "reason_code": reason_code,
            }
        ],
        "status": STATUS_INPUT_BLOCKED,
        "input_block": {
            "reason_code": reason_code,
            "detail": detail,
            "checked_at": moment.isoformat(),
            "expected_market_date": (
                market_date.isoformat() if market_date else None
            ),
            "observed_market_date": None,
            "affected_scope": "new_entries",
            "missing_members": list(missing_members),
            "recovery_condition": (
                "restore a readable, qualified input; the next scheduled run "
                "then proceeds"
            ),
        },
        "elapsed_ms": 0,
    }
    _unique_run_id_in(DailyPackageStore(state_dir), receipt)
    run_path = DailyPackageStore(state_dir).write_run(receipt)
    if evidence_dir is not None:
        try:
            write_evidence_record(
                Path(evidence_dir),
                receipt=receipt,
                run_receipt_path=run_path,
                state_dir=Path(state_dir),
                purpose_id=None,
            )
        except Exception as exc:  # noqa: BLE001 - annotate, never lose the receipt
            receipt["consumer_evidence_output"] = {
                "error": type(exc).__name__ + ": " + str(exc),
                "evidence_dir": str(evidence_dir),
            }
            with contextlib.suppress(Exception):
                DailyPackageStore(state_dir).write_run(receipt)
    return receipt


def run_daily(
    *,
    state_dir: Path,
    job_root: Path,
    runner: StrategyRuleRunner,
    market_date: date,
    next_session: date | None,
    account_id: str,
    account_mode: str = "synthetic",
    now: datetime | None = None,
    holdings: tuple[HeldPositionFact, ...] | None = None,
    sidecar_path: Path | None = None,
    decision_cutoff: datetime | None = None,
    publish_gate_config: Path | None = None,
    calendar_root: Path | None = None,
    raw_history: dict | None = None,
    input_evidence: dict | None = None,
    sidecar_root: Path | None = None,
    sidecar_purpose: str | None = None,
    evidence_dir: Path | None = None,
    corporate_actions_projection: dict | None = None,
) -> dict:
    '''Public entry: run one daily job and ALWAYS land a run receipt.

    Issue #722 r7-5: every input-read or in-job exception that escaped the
    typed guards (an unreadable input byte/shape the loaders did not
    translate, or an unexpected failure) still lands as a FAIL-closed run
    receipt - the day never exits with no receipt and never fabricates a
    package.  A typed InputBlock already returns INPUT_BLOCKED inside
    _run_daily_inner; this wrapper is the last line, so the status stays
    FAILED with the real exception - the workbench flags the run instead of
    reading a routine missing-input day.'''

    moment = (now or datetime.now(EXCHANGE_TZ)).astimezone(EXCHANGE_TZ)
    try:
        return _run_daily_inner(
            state_dir=state_dir,
            job_root=job_root,
            runner=runner,
            market_date=market_date,
            next_session=next_session,
            account_id=account_id,
            account_mode=account_mode,
            now=now,
            holdings=holdings,
            sidecar_path=sidecar_path,
            decision_cutoff=decision_cutoff,
            publish_gate_config=publish_gate_config,
            calendar_root=calendar_root,
            raw_history=raw_history,
            input_evidence=input_evidence,
            sidecar_root=sidecar_root,
            sidecar_purpose=sidecar_purpose,
            evidence_dir=evidence_dir,
                    corporate_actions_projection=corporate_actions_projection,
        )
    except Exception as exc:  # noqa: BLE001 - last line: still leave a receipt
        receipt: dict[str, Any] = {
            "schema_version": RUN_SCHEMA,
            "run_id": _run_id(moment),
            "market_date": market_date.isoformat(),
            "next_session": next_session.isoformat() if next_session else None,
            "decision_cutoff": (
                decision_cutoff.isoformat() if decision_cutoff is not None else None
            ),
            "account_id": account_id,
            "runner": {
                "ref_id": runner.runner_ref.ref_id,
                "version": runner.runner_ref.version,
                "digest": runner.runner_ref.digest,
            },
            "started_at": moment.isoformat(),
            "stages": [
                {
                    "stage": "input",
                    "elapsed_ms": 0,
                    "result": "blocked",
                    "reason_code": "INPUT_UNAVAILABLE",
                }
            ],
            "status": STATUS_FAILED,
            "runtime_environment": _runtime_environment(),
            "error": {
                "reason_code": "INPUT_UNAVAILABLE",
                "detail": (
                    "daily run aborted on an unhandled input/step "
                    + type(exc).__name__ + ": " + str(exc)
                ),
            },
            "input_block": {
                "reason_code": "INPUT_UNAVAILABLE",
                "detail": (
                    "input read or step raised "
                    + type(exc).__name__ + ": " + str(exc)
                ),
                "checked_at": moment.isoformat(),
                "expected_market_date": market_date.isoformat(),
                "observed_market_date": None,
                "affected_scope": "new_entries",
                "missing_members": ["input_read"],
                "recovery_condition": (
                    "the failing input read/step is repaired; the next "
                    "scheduled run then re-qualifies and may publish"
                ),
            },
            "elapsed_ms": 0,
        }
        # Product directive 2026-11-25: this FAILED wrapper receipt carries
        # the SAME input evidence the caller bound for this attempt - the
        # materialized-envelope digest, or the verified entry binding plus
        # the honest unavailable reason.  One record, same run_id.
        if input_evidence is not None:
            receipt["input_evidence"] = input_evidence
        run_path = None
        with contextlib.suppress(Exception):  # nothing left to persist
            _unique_run_id_in(DailyPackageStore(state_dir), receipt)
            run_path = DailyPackageStore(state_dir).write_run(receipt)
        # Task #726: the failed run still emits its evidence record when an
        # evidence dir is bound - best-effort only; a missing receipt never
        # becomes an evidence write, and an evidence failure never masks the
        # original exception path.
        if evidence_dir is not None and run_path is not None:
            with contextlib.suppress(Exception):
                write_evidence_record(
                    Path(evidence_dir),
                    receipt=receipt,
                    run_receipt_path=run_path,
                    state_dir=Path(state_dir),
                    purpose_id=sidecar_purpose,
                )
        return receipt


def _run_daily_inner(
    *,
    state_dir: Path,
    job_root: Path,
    runner: StrategyRuleRunner,
    market_date: date,
    next_session: date | None,
    account_id: str,
    account_mode: str = "synthetic",
    now: datetime | None = None,
    holdings: tuple[HeldPositionFact, ...] | None = None,
    sidecar_path: Path | None = None,
    decision_cutoff: datetime | None = None,
    publish_gate_config: Path | None = None,
    calendar_root: Path | None = None,
    raw_history: dict | None = None,
    input_evidence: dict | None = None,
    sidecar_root: Path | None = None,
    sidecar_purpose: str | None = None,
    evidence_dir: Path | None = None,
    corporate_actions_projection: dict | None = None,
) -> dict:
    '''Execute one daily run and persist its receipt; returns the receipt.'''

    started = time.monotonic()
    moment = (now or datetime.now(EXCHANGE_TZ)).astimezone(EXCHANGE_TZ)
    store = DailyPackageStore(state_dir)
    receipt: dict[str, Any] = {
        "schema_version": RUN_SCHEMA,
        "run_id": _run_id(moment),
        "market_date": market_date.isoformat(),
        "next_session": next_session.isoformat() if next_session else None,
        "decision_cutoff": (
            decision_cutoff.isoformat() if decision_cutoff is not None else None
        ),
        "account_id": account_id,
        "runner": {
            "ref_id": runner.runner_ref.ref_id,
            "version": runner.runner_ref.version,
            "digest": runner.runner_ref.digest,
        },
        "started_at": moment.isoformat(),
        "stages": [],
        "status": STATUS_FAILED,
        "runtime_environment": _runtime_environment(),
    }
    # Collision-free attempt identity (724-REPLAY-RERUN ruling,
    # engineering carrier): run_id derives from the wall clock, so two
    # independent attempts at the same logical instant would collide and
    # the second receipt would overwrite the first.  Derive a unique
    # suffix upfront - BEFORE any day-receipt binding or finalize write -
    # so every independent attempt keeps its own receipt and every
    # downstream reference binds the final id.
    _unique_run_id_in(store, receipt)
    # Product directive 2026-11-25: whatever status this run lands, the
    # receipt carries the SAME input evidence the entry bound for this
    # attempt - the materialized-envelope digest, or the verified entry
    # binding plus the honest unavailable reason - under one run_id.
    if input_evidence is not None:
        receipt["input_evidence"] = input_evidence

    def stage(name: str, started_mono: float, **fields: Any) -> float:
        receipt["stages"].append(
            {
                "stage": name,
                "elapsed_ms": int((time.monotonic() - started_mono) * 1000),
                **fields,
            }
        )
        return time.monotonic()

    t = time.monotonic()

    def _bind_day_receipt() -> None:
        # Issue #748 unified carrier: when the runner produced a
        # p11.paper-replay-day.v1 day receipt inside this same run, persist
        # it as its own immutable file and record the binding on the run
        # record - the page and the workbench read ONLY the current run
        # binding (path + sha256 + scenario identity), never a
        # date-enumerated sidecar that could mis-bind an earlier run.
        payload = getattr(output, "p11_day_receipt", None) or getattr(
            output, "evaluation_receipt", None
        )
        if not isinstance(payload, dict):
            return
        if payload.get("schema_version") != "p11.paper-replay-day.v1":
            return
        ref = store.write_day_receipt(
            run_id=receipt["run_id"], payload=payload
        )
        receipt["p11_replay_day_receipt_ref"] = ref

    def finalize() -> None:
        # Task #726 single write tail: every status lands the run receipt
        # first; when an evidence dir is bound, the consumer-evidence record
        # follows atomically and binds the exact receipt file digest.  An
        # evidence write failure never loses or replaces the receipt - it is
        # annotated onto the receipt and the receipt is rewritten once so
        # the failure itself is auditable.
        run_path = store.write_run(receipt)
        if evidence_dir is None:
            return
        try:
            write_evidence_record(
                Path(evidence_dir),
                receipt=receipt,
                run_receipt_path=run_path,
                state_dir=Path(state_dir),
                purpose_id=sidecar_purpose,
            )
        except Exception as exc:  # noqa: BLE001 - annotate, never lose the receipt
            receipt["consumer_evidence_output"] = {
                "error": type(exc).__name__ + ": " + str(exc),
                "evidence_dir": str(evidence_dir),
            }
            with contextlib.suppress(Exception):
                store.write_run(receipt)

    # Both an explicit --sidecar record and a product root are never combined:
    # a silent precedence could bind the wrong publication.  The resolution
    # runs here, once, before any stage that may finalize early, so every
    # downstream blocked receipt carries the same resolution facts.
    resolved_sidecar = None
    sidecar_resolution_error = None
    if sidecar_purpose is None and sidecar_root is not None:
        # The P11/P12 first-release purpose id; the effective binding rides
        # every evidence record this run emits.
        sidecar_purpose = "production_daily"
    if sidecar_path is not None and sidecar_root is not None:
        sidecar_resolution_error = (
            "--sidecar and --sidecar-root are mutually exclusive; the "
            "record must come from exactly one binding"
        )
    # The decision cutoff is configured per use (e.g. forward-day-1 22:30+08),
    # carried with its timezone.  A run without it cannot fix the package
    # knowledge cutoff, so the whole day is blocked before any input read.
    if decision_cutoff is None or decision_cutoff.tzinfo is None:
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=(
                    "decision_cutoff is not configured with a timezone; the "
                    "package knowledge cutoff cannot be fixed"
                ),
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=None,
            ),
            market_date=market_date,
            missing_members=["decision_cutoff"],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt

    # Publish-time rule (issue #719 comment-7114915793, audit R2): a run before
    # the configured decision cutoff is a readiness precheck only.  It may
    # qualify the input and stage a receipt, but it never writes the publish
    # directory or produces a package.  Only a run at or after the cutoff
    # publishes; the package's published_at is the real publish moment, never
    # earlier than the cutoff.
    if moment < decision_cutoff:
        receipt["status"] = STATUS_PRECHECK
        receipt["precheck"] = {
            "reason": "run before configured decision cutoff; readiness only",
            "decision_cutoff": decision_cutoff.isoformat(),
            "earliest_publish_at": decision_cutoff.isoformat(),
        }
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt

    # Account facts (issue #723 comment-7119006547): an unreadable ledger is a
    # whole-day block, never an empty-holdings fabrication.  Only a missing
    # ledger file AND no recorded baseline returns empty holdings, marked
    # account_state=FRESH_NO_BASELINE.  pending_securities are the in-flight
    # commitments reported beside holdings, never merged into them.
    pending_securities: tuple[PendingSecurity, ...] = ()
    account_state = "OK"
    ledger_snapshot_digest = None
    if holdings is not None:
        resolved_holdings = holdings
    else:
        try:
            (
                resolved_holdings,
                pending_securities,
                account_state,
                ledger_snapshot_digest,
            ) = _account_facts(state_dir, account_id, account_mode)
        except AccountFactsUnavailable as exc:
            _blocked_receipt(
                receipt,
                InputBlock(
                    reason_code="ACCOUNT_FACTS_UNAVAILABLE",
                    detail=str(exc),
                    checked_at=moment,
                    expected_market_date=market_date,
                    observed_market_date=None,
                ),
                market_date=market_date,
                missing_members=["account_facts"],
            )
            receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            finalize()
            return receipt
    t = stage(
        "holdings",
        t,
        positions=len(resolved_holdings),
        pending_securities=len(pending_securities),
    )
    receipt["account_facts"] = {
        "account_state": account_state,
        "holdings_count": len(resolved_holdings),
        "pending_securities_count": len(pending_securities),
        "snapshot_digest": ledger_snapshot_digest,
    }

    pointer = (
        job_root / 'CURRENT_DAILY_CORE_BASE24.json'
        if job_root.is_dir()
        else job_root
    )
    try:
        qualified = qualify_daily_input(
            pointer, expected_market_date=market_date, checked_at=moment
        )
    except (FactError, OSError) as exc:
        # Issue #722 r6-5: an input read that raises (unreadable pointer,
        # manifest or member) still leaves a blocked run receipt - the day
        # never exits with no receipt.
        t = stage("input", t, result="blocked", reason_code="INPUT_UNAVAILABLE")
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail="daily input read failed: " + str(exc),
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=None,
            ),
            market_date=market_date,
            missing_members=["daily-core-base24"],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    if isinstance(qualified, InputBlock):
        t = stage(
            "input",
            t,
            result="blocked",
            reason_code=qualified.reason_code,
            detail=qualified.detail,
        )
        _blocked_receipt(
            receipt, qualified, market_date=market_date,
            missing_members=list(qualified.missing_members) or ["daily-core-base24"],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    snapshot: DailyCoreSnapshot = qualified
    # A qualified descriptor whose required market tables are empty is still a
    # blocked input: evaluating zero rows would read as "no advice", which is a
    # different claim from "input was absent".
    empty_tables = [
        name for name in ZERO_QUALIFIED_TABLES if snapshot.row_counts.get(name, 0) == 0
    ]
    if empty_tables:
        t = stage("input", t, result="blocked", empty_tables=empty_tables)
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail="daily-core required market tables are empty: {}".format(
                    ", ".join(empty_tables)
                ),
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=empty_tables,
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    # Audit R5 (r2): a verified 1d payload that reads but carries NO
    # security-code column cannot name a listing universe - the whole day
    # blocks here rather than letting the runner treat the absence as an
    # open universe.  UNREADABLE/ABSENT flow to the runner as fail-closed
    # evidence (the input was verified but the fact could not be read -
    # every new candidate is then an input breach).
    if snapshot.listed_securities_status == "NO_CODE_COLUMN":
        t = stage("input", t, result="blocked",
                  listed_status="NO_CODE_COLUMN")
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail="verified 1d payload carries no security-code column; "
                "the listing universe cannot be established",
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=["payload/1d.parquet"],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    t = stage(
        "input",
        t,
        result="qualified",
        package_id=snapshot.package_id,
        manifest_sha256=snapshot.core_manifest_sha256,
        row_counts=snapshot.row_counts,
    )
    # The job completion time and the source's own knowledge_cutoff are
    # carried verbatim on the receipt.  Neither is used as a cutoff; a missing
    # source cutoff stays null with its reason recorded.
    receipt["input_timing"] = {
        # Frozen receipt timing fields (issue #719 comment-7112514921,
        # task #726): the price-close anchor (15:00), the full-day
        # volume/amount end (15:30), the source's real clock and the
        # pre-configured consumer cutoff are separate values.  15:00 never
        # stands in for volume completeness, and no two volume sets are spliced.
        "price_close_anchor": datetime.combine(
            snapshot.market_date, SESSION_CLOSE, tzinfo=EXCHANGE_TZ
        ).isoformat(),
        # Audit R1: 15:30 is not asserted as a fact; only the supplier's own
        # declared observation_end counts.  Absent that declaration the end
        # stays null with its reason, never filled by the session anchor.
        "full_day_volume_amount_end": (
            snapshot.full_day_volume_amount_observation_end.isoformat()
            if snapshot.full_day_volume_amount_observation_end
            else None
        ),
        "full_day_volume_amount_end_note": (
            None
            if snapshot.full_day_volume_amount_observation_end
            else "supplier did not declare a full_day_volume_amount_observation_end"
        ),
        # M2 v3: the source-declared volume scope and observation end carried
        # verbatim; the 15:30 constant above is the session clock anchor, this
        # is what the input actually declared.  UNKNOWN stays UNKNOWN - it is
        # never promoted, and a missing end never becomes FULL_DAY.
        "volume_scope": snapshot.volume_scope,
        "full_day_volume_amount_observation_end": (
            snapshot.full_day_volume_amount_observation_end.isoformat()
            if snapshot.full_day_volume_amount_observation_end
            else None
        ),
        "volume_member_breach": snapshot.volume_member_breach,
        "completed_at": (
            snapshot.completed_at.isoformat() if snapshot.completed_at else None
        ),
        "source_knowledge_cutoff": (
            snapshot.knowledge_cutoff.isoformat()
            if snapshot.knowledge_cutoff
            else None
        ),
        "source_knowledge_cutoff_note": (
            None
            if snapshot.knowledge_cutoff
            else "source did not declare a tz-aware knowledge_cutoff"
        ),
    }

    # Publish-time rule (issue #719 comment-7114915793): a hard required
    # member whose source knowledge clock lands after the configured decision
    # cutoff was not visible at the cutoff - the whole day is blocked rather
    # than published with post-cutoff information.
    if (
        snapshot.knowledge_cutoff is not None
        and snapshot.knowledge_cutoff > decision_cutoff
    ):
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=(
                    "source knowledge_cutoff "
                    + snapshot.knowledge_cutoff.isoformat()
                    + " is after the configured decision cutoff "
                    + decision_cutoff.isoformat()
                    + "; input not visible at the cutoff"
                ),
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=["source_knowledge_cutoff"],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt

    # P11-P12-HISTORY-INPUT-v1 (issue #748/#749 seam): the three history floors
    # are no longer read from the daily-core manifest.  P12 carries the raw
    # history envelope to the runner and lets the runner compute per-security
    # gates; a missing or wrongly-versioned envelope blocks the day with
    # history_inputs_unavailable, never a fabricated manifest count.
    raw_history_marker = None
    if isinstance(raw_history, dict):
        raw_history_marker = raw_history.get("schema_version")
    # Record the declared marker on every receipt (merged contract field).
    receipt["history_input"] = {
        "declared_schema": raw_history_marker,
        "expected_schema": "p11.raw-history-input.v1",
        "present": isinstance(raw_history, dict),
    }
    if raw_history is None or raw_history_marker not in ("p11.raw-history-input.v1", "p11.raw-history-input.v2"):
        detail = (
            "raw history input unavailable: the H1 raw-history reader supplied "
            + (
                "no envelope"
                if raw_history is None
                else "an envelope with schema_version "
                + repr(raw_history_marker)
                + " (expected p11.raw-history-input.v1)"
            )
        )
        t = stage("history", t, result="blocked", reason_code="history_inputs_unavailable")
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=detail,
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=["history_inputs"],
        )
        receipt["history_inputs_unavailable"] = {
            "reason": detail,
            "expected_schema": "p11.raw-history-input.v1",
            "declared_schema": raw_history_marker,
        }
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    # Round h1-sidecar-wiring-dev1-succ6-r1 / addendum A1 clause 4: the
    # injected envelope, the sidecar resolution and the consumption receipt
    # all bind ONE market date.  An envelope declaring a different T than
    # this run is a named same-batch refusal, never a silent mismatch.
    envelope_day = raw_history.get("market_date")
    if envelope_day and str(envelope_day) != market_date.isoformat():
        t = stage("history", t, result="blocked", reason_code="history_inputs_unavailable")
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=(
                    "raw history envelope market_date " + str(envelope_day)
                    + " does not match this run's market_date "
                    + market_date.isoformat()
                    + "; the H1 envelope, sidecar resolution and consumption "
                    "receipt must bind one market date"
                ),
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=["history_inputs"],
        )
        receipt["history_inputs_unavailable"] = {
            "reason": "envelope market_date mismatch",
            "envelope_market_date": str(envelope_day),
            "run_market_date": market_date.isoformat(),
        }
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    t = stage("history", t, result="carried", schema=raw_history_marker)

    # M2 F11 / audit R7: each declared corporate-action / adjustment field is
    # checked individually against the input - never trusted by the
    # fields_complete flag alone.  Audit R7 (r2): each value must also be
    # VALID - a numeric field holding a non-numeric string, or exceptions
    # holding a non-list, blocks.  Two admitted input paths: the per-field
    # corporate-action fields, OR a valid effective_adjustment_factor alone.
    ca = snapshot.corporate_actions
    if ca is None and corporate_actions_projection is not None:
        # Round fullpool-evaluation-dev1-r1 / SMOKE-F11-DECISION (sha256
        # 6e433cfb): the F11 corporate-action input is projected per
        # security from the SAME signed coverage artifact the admission
        # layer consumes - one source, two shapes, so coverage admission
        # and this gate cannot disagree.  The projection only feeds this
        # gate when the core manifest carries no verbatim corporate_actions
        # key: the manifest attestation stays the preferred byte-faithful
        # supply and the flat-shape validation below keeps its exact legacy
        # semantics (the fixture/effective-factor paths included - the
        # consumer NEVER derives a factor).  A manifest key present is
        # never overridden.
        ca = corporate_actions_projection
    required_ca_fields = (
        "cash_dividend_per_share",
        "bonus_share_ratio",
        "exceptions",
    )

    def _ca_numeric(value) -> bool:
        if isinstance(value, bool):
            return False
        if isinstance(value, (int, float)):
            return True
        if isinstance(value, str):
            try:
                float(value)
            except ValueError:
                return False
            return True
        return False

    def _ca_positive_finite(value) -> bool:
        # Issue #722 r3-5: the effective adjustment factor must be a finite
        # positive number - NaN, Inf, 0 and negatives are invalid values
        # that block rather than pass through as a factor.
        if not _ca_numeric(value):
            return False
        try:
            parsed = float(value)
        except (TypeError, ValueError):
            return False
        return math.isfinite(parsed) and parsed > 0

    ca_invalid_fields: list[str] = []
    ca_missing_fields: list[str] = []
    ca_unknown_securities: list[str] = []
    per_security_ca: dict | None = None
    if isinstance(ca, dict) and "per_security" in ca and isinstance(
        ca.get("per_security"), dict
    ):
        per_security_ca = dict(ca["per_security"])
    if ca is None or (per_security_ca is not None and not per_security_ca):
        # zero qualified scope (empty projection): the shared unverifiable
        # coverage keeps the original blocked receipt verbatim.
        ca_missing_fields = list(required_ca_fields)
    elif per_security_ca is not None:
        # Coverage projection shape (SMOKE-F11-DECISION): per security the
        # same per-field validity the flat shape enforces; a security whose
        # coverage is unknown/unresolved carries state unknown and NO
        # fields - it is refused exactly like unqualified input (the
        # ruling: unknown stays refused), never defaulted to zero events.
        for code, entry in sorted(per_security_ca.items()):
            if not isinstance(entry, dict):
                ca_unknown_securities.append(str(code))
                continue
            state = entry.get("state")
            if state != "verified_event" and state != "verified_none":
                ca_unknown_securities.append(str(code))
                continue
            if state == "verified_none":
                continue
            for field in ("cash_dividend_per_share", "bonus_share_ratio"):
                value = entry.get(field)
                if field not in entry or value is None:
                    ca_unknown_securities.append(str(code))
                    break
                if not _ca_numeric(value):
                    ca_invalid_fields.append(field + "@" + str(code))
                    break
            exc = entry.get("exceptions")
            if "exceptions" not in entry or exc is None:
                if str(code) not in ca_unknown_securities:
                    ca_unknown_securities.append(str(code))
            elif not isinstance(exc, list):
                ca_invalid_fields.append("exceptions@" + str(code))
    else:
        # Path B: a valid effective_adjustment_factor alone satisfies F11.
        factor = ca.get("effective_adjustment_factor")
        factor_only_ok = factor is not None and _ca_positive_finite(factor)
        if factor is not None and not _ca_positive_finite(factor):
            ca_invalid_fields.append("effective_adjustment_factor")
        if not factor_only_ok:
            for field in ("cash_dividend_per_share", "bonus_share_ratio"):
                value = ca.get(field)
                if field not in ca or value is None:
                    ca_missing_fields.append(field)
                elif not _ca_numeric(value):
                    ca_invalid_fields.append(field)
            exc = ca.get("exceptions")
            if "exceptions" not in ca or exc is None:
                ca_missing_fields.append("exceptions")
            elif not isinstance(exc, list):
                ca_invalid_fields.append("exceptions")
        else:
            # The factor path still refuses declared-but-invalid siblings.
            for field in ("cash_dividend_per_share", "bonus_share_ratio"):
                value = ca.get(field)
                if value is not None and not _ca_numeric(value):
                    ca_invalid_fields.append(field)
            exc = ca.get("exceptions")
            if exc is not None and not isinstance(exc, list):
                ca_invalid_fields.append("exceptions")
        for field in ca.get("unmapped_fields") or ():
            ca_missing_fields.append(str(field))
    if ca_missing_fields or ca_invalid_fields or ca_unknown_securities:
        detail_parts = []
        if ca_unknown_securities:
            detail_parts.append(
                "coverage unknown for securities: "
                + ",".join(sorted(set(ca_unknown_securities))[:8])
                + (" (+%d more)" % (len(set(ca_unknown_securities)) - 8)
                   if len(set(ca_unknown_securities)) > 8 else "")
            )
        if ca_missing_fields:
            detail_parts.append(
                "absent: " + ", ".join(sorted(set(ca_missing_fields)))
            )
        if ca_invalid_fields:
            detail_parts.append(
                "invalid value: " + ", ".join(sorted(set(ca_invalid_fields)))
            )
        detail = (
            "corporate-action/adjustment fields unqualified in the daily "
            "input (" + "; ".join(detail_parts) + ")"
        )
        t = stage("corporate_actions", t, result="blocked")
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=detail,
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=["corporate_actions"],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    receipt["corporate_actions"] = {
        k: v for k, v in ca.items() if k != "fields_complete"
    }

    # Issue #743 / M2 F2 (r2): next_session comes ONLY from the P10 forward
    # calendar - the pointer at calendar_root (default: the CN02 product
    # root; a job_root-local "calendar/" replica when present, for replay).
    # SSE and SZSE must agree; null, out-of-coverage or post-cutoff versions
    # block the whole day.  The retired manifest calendar.next_session and
    # dwd_trading_calendar members are never consulted.
    if calendar_root is None:
        job_local = Path(job_root) / "calendar"
        calendar_root = (
            job_local if job_local.is_dir() else DEFAULT_CALENDAR_ROOT
        )
    cal, cal_block, cal_receipt = load_forward_calendar(
        calendar_root, decision_cutoff=decision_cutoff
    )
    receipt.update(cal_receipt)
    if cal is None:
        t = stage("calendar", t, result="blocked", detail=cal_block.detail)
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=cal_block.detail,
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=[cal_block.missing_member],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    nxt, cal_err = calendar_next_session(cal, market_date)
    if cal_err is not None:
        t = stage("calendar", t, result="blocked", detail=cal_err.detail)
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=cal_err.detail,
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=[cal_err.missing_member],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    if next_session is not None and next_session != nxt:
        t = stage("calendar", t, result="blocked", caller=next_session.isoformat())
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=(
                    "caller next_session "
                    + next_session.isoformat()
                    + " disagrees with the forward calendar next_session "
                    + nxt.isoformat()
                ),
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=["forward_calendar"],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    next_session = nxt
    receipt["next_session"] = next_session.isoformat()
    # BSE venue unavailability is a per-security fact the rule consumes -
    # it drops BSE-coded new candidates and alerts BSE holdings, never a
    # whole-day block.
    snapshot_bse_unavailable = (
        ("BSE forward calendar unavailable: " + str(cal.bse_reason))
        if cal.bse_status == "unavailable"
        else None
    )
    snapshot = dataclasses.replace(snapshot, bse_unavailable=snapshot_bse_unavailable)

    # Task #726: the product-root resolution runs here, at the sidecar stage,
    # so a readiness precheck still returns before any input scan - the
    # precheck receipt shape and evidence output stay exactly as before
    # this wiring.
    if sidecar_root is not None and sidecar_resolution_error is None:
        try:
            resolved_sidecar = resolve_sidecar_record(
                Path(sidecar_root),
                market_date=market_date.isoformat(),
                purpose_id=sidecar_purpose or "production_daily",
                # Round h1-sidecar-wiring-dev1-succ6-r1 / addendum A1:
                # the version is selected AS OF the configured consumer
                # cutoff - a later-visible REVISE/WITHDRAW never replaces
                # the in-cutoff version, a withdrawn-at-cutoff version is
                # refused, unknown/crossing visibility fails closed.
                decision_cutoff=decision_cutoff,
            )
            sidecar_path = resolved_sidecar.path
            receipt["consumer_sidecar_resolution"] = {
                **resolved_sidecar.diagnostics,
                "selected_record_path": str(resolved_sidecar.path),
                "selected_record_id": resolved_sidecar.record_id,
                "selected_event": resolved_sidecar.event,
                "selected_record_file_sha256": resolved_sidecar.record_file_sha256,
            }
        except SidecarError as exc:
            sidecar_resolution_error = (
                "consumer sidecar root resolution failed: " + str(exc)
            )
    if sidecar_resolution_error is not None:
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=sidecar_resolution_error,
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=None,
            ),
            market_date=market_date,
            missing_members=["consumer_sidecar"],
        )
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt


    # P10 consumer sidecar (task #726): when present, each consumed member's
    # clocks must order source<=validated<=published<=available<=cutoff.  A
    # missing sidecar leaves the package publish time null in the receipt; a
    # REVISE/WITHDRAW event never becomes a same-day replacement package.
    sidecar_read = None
    if sidecar_path is not None:
        # Round h1-sidecar-wiring-dev1-succ6-r1 / addendum A1 clause 2: the
        # record's declared manifest binds the member payload root inside
        # the entitled Core root of the SAME qualified input this run
        # consumes (same-batch binding), with per-member id/path/sha/size
        # re-verified against the bound manifest inventory.  The metadata
        # store root keeps its store role only.  A frozen v1-layout record
        # whose synthetic manifest reference cannot resolve locally keeps
        # the legacy metadata-root member resolution unchanged.
        member_files_root = (
            resolved_sidecar.member_files_root
            if resolved_sidecar is not None
            else (
                sidecar_path.parent.parent
                if sidecar_path.parent.name in ("synthetic", "fixtures")
                else sidecar_path.parent
            )
        )
        member_root_binding = None
        member_root_error = None
        try:
            # The binding layout comes from the product-root resolution when
            # present; an explicit --sidecar path self-declares through the
            # envelope schema it carries (an R2 envelope never falls back to
            # the v1 synthetic-manifest exception).
            explicit_layout = "v1_root"
            if resolved_sidecar is None:
                try:
                    _head = json.loads(sidecar_path.read_bytes().decode("utf-8"))
                    if isinstance(_head, dict) and _head.get("schema") == (
                        "quanthus.p10.sidecar-verified-event-envelope.v1"
                    ):
                        explicit_layout = "r2_records"
                except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                    explicit_layout = "v1_root"
            member_root_binding = validate_member_root_binding(
                sidecar_path,
                entitled_core_root=Path(snapshot.core_root),
                qualified_manifest_sha256=snapshot.core_manifest_sha256,
                layout=(
                    (resolved_sidecar.diagnostics or {}).get("layout")
                    if resolved_sidecar is not None else explicit_layout
                ) or "v1_root",
            )
        except SidecarError as exc:
            member_root_error = str(exc)
        if member_root_error is not None:
            t = stage("sidecar", t, result="blocked", detail=member_root_error)
            _blocked_receipt(
                receipt,
                InputBlock(
                    reason_code="INPUT_UNAVAILABLE",
                    detail="consumer sidecar member-root binding failed: "
                    + member_root_error,
                    checked_at=moment,
                    expected_market_date=market_date,
                    observed_market_date=snapshot.market_date,
                ),
                market_date=market_date,
                missing_members=["consumer_sidecar"],
            )
            receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            finalize()
            return receipt
        if member_root_binding is not None:
            member_files_root = member_root_binding.member_root
            receipt["consumer_sidecar_member_root"] = {
                "member_root": str(member_root_binding.member_root),
                "manifest_path": str(member_root_binding.manifest_path),
                "manifest_sha256": member_root_binding.manifest_sha256,
                "entitled_core_root": str(Path(snapshot.core_root)),
                "same_batch": True,
            }
        try:
            sidecar_read = read_sidecar(
                sidecar_path,
                consumer_now=moment,
                decision_cutoff=decision_cutoff,
                # Member paths resolve against the bound member payload root
                # (addendum A1) or the legacy metadata/fixture root when the
                # frozen v1 fixture layout binds no resolvable manifest.
                member_files_root=member_files_root,
            )
        except SidecarError as exc:
            t = stage("sidecar", t, result="blocked", detail=str(exc))
            _blocked_receipt(
                receipt,
                InputBlock(
                    reason_code="INPUT_UNAVAILABLE",
                    detail="consumer sidecar not consumable: " + str(exc),
                    checked_at=moment,
                    expected_market_date=market_date,
                    observed_market_date=snapshot.market_date,
                ),
                market_date=market_date,
                missing_members=["consumer_sidecar"],
            )
            receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            finalize()
            return receipt
        receipt["consumer_receipt"] = sidecar_read.to_dict()
        receipt["source_published_at"] = (
            sidecar_read.published_at[1] or sidecar_read.published_at[0]
        )
        if sidecar_read.event == "WITHDRAW":
            # A source withdraw is recorded on the receipt; the day's advice
            # still comes from the last qualified publish, never a same-day
            # replacement (frozen decision b).
            t = stage("sidecar", t, result="withdraw_recorded")
        elif sidecar_read.disposition == DISPOSITION_INPUT_OR_CLOCK_BLOCKED:
            t = stage(
                "sidecar", t, result="blocked",
                reasons=list(sidecar_read.blocked_reasons),
            )
            _blocked_receipt(
                receipt,
                InputBlock(
                    reason_code="INPUT_UNAVAILABLE",
                    detail="consumer sidecar clocks incomplete: "
                    + "; ".join(sidecar_read.blocked_reasons),
                    checked_at=moment,
                    expected_market_date=market_date,
                    observed_market_date=snapshot.market_date,
                ),
                market_date=market_date,
                missing_members=["consumer_sidecar"],
            )
            receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            finalize()
            return receipt
        else:
            t = stage("sidecar", t, result=sidecar_read.disposition)
    else:
        # No sidecar: the receipt's publish time stays null - P12 records only
        # what it actually read, never a file mtime as a publish time.
        receipt["consumer_receipt"] = None
        receipt["source_published_at"] = None

    # R3 same-day rerun reuse (product ruling 724-REPLAY-RERUN): before
    # re-executing the rule chain, verify the SAME qualified input closure
    # (market date + core manifest sha + account + runner identity + mode)
    # already has a completed, readable published package visible at this
    # use moment.  When it does, this attempt writes its own distinct
    # ALREADY_PUBLISHED receipt binding the ORIGINAL package verbatim -
    # original sha, version, published_at and producing run - and never
    # rewrites the package or recomputes its published_at.  A mismatched
    # input closure keeps the publish-layer PACKAGE_EXISTS_DIFFERS
    # fail-closed; a corrupt or unverifiable package blocks reuse with a
    # named reason rather than reusing unreadable evidence.
    existing_pkg = store.package_for(market_date)
    if existing_pkg is not None:
        reuse_block_reason = None
        pkg_runner = (
            (existing_pkg.runner or {})
            if isinstance(existing_pkg.runner, dict)
            else {}
        )
        # Account/ledger identity carrier (R3 ruling): the decision_set wire
        # shape deliberately carries no mode field (the loader never trusts
        # a wire mode), so the account binding is verified through the
        # PRODUCING run receipt - the synthetic runtime binds account_id to
        # its mode, and a reuse for the same account+mode must find the
        # publication's own producing receipt with the SAME account id.
        # Absent or mismatched provenance refuses reuse fail-closed.
        producing_run = None
        producing_account = None
        producing_package_block = None
        for candidate in reversed(store.runs()):
            if (
                str(candidate.get("market_date")) == market_date.isoformat()
                and str((candidate.get("package") or {}).get("file_sha256") or "")
                == existing_pkg.file_sha256
                and str(candidate.get("status")) == "PUBLISHED"
            ):
                producing_run = candidate.get("run_id")
                producing_account = candidate.get("account_id")
                producing_package_block = candidate.get("package")
                break
        closure_match = (
            str((existing_pkg.input_evidence or {}).get("manifest_sha256") or "")
            == str(snapshot.core_manifest_sha256)
            and str((existing_pkg.input_evidence or {}).get("market_date") or "")
            == market_date.isoformat()
            and pkg_runner.get("ref_id") == runner.runner_ref.ref_id
            and str(pkg_runner.get("version")) == str(runner.runner_ref.version)
            and producing_run is not None
            and str(producing_account or "") == str(account_id)
        )
        visible = (
            existing_pkg.published_at is not None
            and existing_pkg.published_at <= moment
        )
        if existing_pkg.retracted:
            reuse_block_reason = (
                "existing package is retracted; a retracted publication is"
                " not a qualified publication for reuse - the retraction"
                " chain stays traceable and the original bytes are never"
                " overwritten"
            )
        elif producing_run is None:
            reuse_block_reason = (
                "no producing PUBLISHED run receipt binds this package's"
                " digest; provenance is unverifiable and reuse is refused"
                " fail-closed"
            )
        elif closure_match and visible:
            pkg_path = store.package_path(market_date)
            try:
                import hashlib as _hl2
                recomputed = "sha256:" + _hl2.sha256(pkg_path.read_bytes()).hexdigest()
            except OSError:
                recomputed = None
            registry = store.publisher_registry()
            source_id = str((existing_pkg.decision_set or {}).get("source_id") or "")
            registered = registry.get((source_id, market_date.isoformat())) or registry.get((source_id, "*"))
            if (
                recomputed is None
                or recomputed != existing_pkg.file_sha256
                or registered != existing_pkg.file_sha256
            ):
                reuse_block_reason = (
                    "existing package fails integrity/provenance verification "
                    "(recomputed or registry digest mismatch); reuse refused fail-closed"
                )
            else:
                receipt["status"] = STATUS_ALREADY_PUBLISHED
                # Return the publication original verbatim (R3): the
                # package block is inherited whole from the producing run
                # receipt - same id, digest, counts and admission
                # disposition the original publication carried - plus
                # this attempt's reuse annotations.  Nothing about the
                # original package is recomputed or rewritten.
                original_block = (
                    dict(producing_package_block)
                    if isinstance(producing_package_block, dict)
                    else {"package_id": existing_pkg.package_id}
                )
                original_block["file_sha256"] = existing_pkg.file_sha256
                original_block["published_at"] = existing_pkg.published_at.isoformat()
                original_block["producing_run_id"] = producing_run
                original_block["reused_original"] = True
                receipt["package"] = original_block
                receipt["rerun_reuse"] = {
                    "rule": "R3 consume-level reuse",
                    "closure": {
                        "market_date": market_date.isoformat(),
                        "core_manifest_sha256": snapshot.core_manifest_sha256,
                        "account_id": account_id,
                        "producing_account_id": producing_account,
                        "runner_ref": runner.runner_ref.ref_id,
                        "runner_version": str(runner.runner_ref.version),
                        "mode": account_mode,
                        "visible_at_moment": True,
                    },
                    "original_package": {
                        "package_id": existing_pkg.package_id,
                        "file_sha256": existing_pkg.file_sha256,
                        "published_at": existing_pkg.published_at.isoformat(),
                        "producing_run_id": producing_run,
                    },
                    "attempt_clock": moment.isoformat(),
                    "ledger_snapshot_digest": ledger_snapshot_digest,
                }
                receipt["published_at"] = moment.isoformat()
                receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
                finalize()
                return receipt
        elif closure_match and not visible:
            reuse_block_reason = (
                "existing package not yet visible at this use moment "
                "(published_at after the attempt clock); reuse refused fail-closed"
            )
        if reuse_block_reason is not None:
            t = stage("rerun_reuse", t, result="blocked", reason=reuse_block_reason)
            _blocked_receipt(
                receipt,
                InputBlock(
                    reason_code="INPUT_UNAVAILABLE",
                    detail="R3 reuse verification failed: " + reuse_block_reason,
                    checked_at=moment,
                    expected_market_date=market_date,
                    observed_market_date=snapshot.market_date,
                ),
                market_date=market_date,
                missing_members=["published_package"],
            )
            receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            finalize()
            return receipt
        # Closure mismatch: do NOT reuse; the publish layer keeps its named
        # PACKAGE_EXISTS_DIFFERS fail-closed when the decision set differs.

    try:
        output: RunnerOutput = runner.run(
            RunnerRequest(
                snapshot=snapshot,
                next_session=next_session,
                holdings=resolved_holdings,
                pending_securities=pending_securities,
                published_at=moment,
                # The job mints this run's identity; the runner echoes it in
                # its evaluation receipt so the gate binds this exact run.
                run_id=receipt["run_id"],
                decision_cutoff=decision_cutoff,
                # The raw-history envelope is transported verbatim; the
                # runner's per-security gate results come back on
                # source_closure.  P12 never interprets its contents.
                raw_history=raw_history,
            )
        )
    except FactError as exc:
        t = stage("rule", t, result="failed", reason_code=str(exc.reason_code))
        receipt["status"] = STATUS_FAILED
        receipt["error"] = {"reason_code": str(exc.reason_code), "detail": str(exc)}
        if input_evidence is not None:
            receipt["input_evidence"] = input_evidence
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    decisions = output.decision_set
    if decisions is None:
        t = stage(
            "rule",
            t,
            result="blocked",
            reason_code=str(output.disposition or "runner_blocked"),
            diagnostics=output.diagnostics,
        )
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail=(
                    "runner blocked the day inside its seam: "
                    + str(output.disposition or "no decision_set")
                ),
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=["decision_set"],
        )
        if output.disposition is not None:
            receipt["disposition"] = output.disposition
        if output.diagnostics is not None:
            receipt["diagnostics"] = output.diagnostics
        receipt["evaluation_receipt"] = output.evaluation_receipt
        receipt["source_closure"] = output.source_closure
        _bind_day_receipt()
        if output.exclusions:
            receipt["exclusions"] = [
                {
                    "security_code": i.security_code,
                    "reason_code": i.reason_code,
                    "detail": i.detail,
                    "metric": i.metric,
                    "window_start": i.window_start,
                    "window_end": i.window_end,
                    "regime_version": i.regime_version,
                }
                for i in output.exclusions
            ]
        if output.held_signals:
            receipt["held_signals"] = [
                {
                    "security_code": i.security_code,
                    "opportunity_id": i.opportunity_id,
                    "action": i.action,
                    "target_maximum_position": i.target_maximum_position,
                }
                for i in output.held_signals
            ]
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    t = stage(
        "rule",
        t,
        result="ok",
        decisions=len(decisions.decisions),
        exclusions=len(output.exclusions),
    )
    if output.exclusions:
        receipt["exclusions"] = [
            {
                "security_code": item.security_code,
                "reason_code": item.reason_code,
                "detail": item.detail,
                "metric": item.metric,
                "window_start": item.window_start,
                "window_end": item.window_end,
                "regime_version": item.regime_version,
            }
            for item in output.exclusions
        ]
    # Frozen cross-regime dispositions for open positions: HOLD_AND_ALERT only
    # where the holding evaluation depends on the missing volume input; a
    # qualified volume-independent exit still publishes its EXIT_PLAN while
    # the boundary reason is recorded here verbatim.
    if output.holding_directives:
        receipt["holding_directives"] = [
            {
                "security_code": item.security_code,
                "action": item.action,
                "reason_code": item.reason_code,
                "detail": item.detail,
            }
            for item in output.holding_directives
        ]
    # Issue #723 comment-7117663809: the producer's held_signals ride the run
    # receipt verbatim - action and target_maximum_position are the E1
    # adapter's only way to tell a reduce exit_plan from a full exit.
    if output.held_signals:
        receipt["held_signals"] = [
            {
                "security_code": item.security_code,
                "opportunity_id": item.opportunity_id,
                "action": item.action,
                "target_maximum_position": item.target_maximum_position,
            }
            for item in output.held_signals
        ]

    decision_set = decision_set_to_dict(decisions)

    # Run-seam publish gate (issue #719): the runner's own evaluation receipt
    # and source closure must pass coverage/producer/candidate checks before
    # the package publishes; any breach is a whole-day block, receipt only.
    gate_config = publish_gate_config or PUBLISH_GATE_CONFIG
    trusted_ids = _trusted_producer_ids(gate_config, account_mode)
    gate_block = _publish_gate_block(
        output,
        trusted_ids=trusted_ids,
        expected_run_id=receipt["run_id"],
        expected_manifest_sha256=snapshot.core_manifest_sha256,
        market_date=market_date,
    )
    if gate_block is not None:
        reason_code, detail = gate_block
        t = stage("publish_gate", t, result="blocked", reason_code=reason_code)
        _blocked_receipt(
            receipt,
            InputBlock(
                reason_code="INPUT_UNAVAILABLE",
                detail="publish gate refused the run: " + reason_code,
                checked_at=moment,
                expected_market_date=market_date,
                observed_market_date=snapshot.market_date,
            ),
            market_date=market_date,
            missing_members=["evaluation_receipt"],
        )
        receipt["publish_gate"] = {"reason_code": reason_code, **detail}
        # Audit R11: carry the runner's own disposition and diagnostics
        # verbatim onto the P12 run receipt when the gate refuses the run.
        if output.disposition is not None:
            receipt["disposition"] = output.disposition
        if output.diagnostics is not None:
            receipt["diagnostics"] = output.diagnostics
        receipt["evaluation_receipt"] = output.evaluation_receipt
        receipt["source_closure"] = output.source_closure
        _bind_day_receipt()
        # FR-IR-B4: the publish-gate refusal keeps the same-run exclusion
        # evidence on the receipt too - a gate block never hides the
        # per-security exclusions the signed closure already named.
        if output.exclusions:
            receipt["exclusions"] = [
                {
                    "security_code": i.security_code,
                    "reason_code": i.reason_code,
                    "detail": i.detail,
                    "metric": i.metric,
                    "window_start": i.window_start,
                    "window_end": i.window_end,
                    "regime_version": i.regime_version,
                }
                for i in output.exclusions
            ]
        receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
        finalize()
        return receipt
    # The runner's own evaluation receipt and source closure are carried on
    # the P12 run receipt verbatim - P12 transports them, never constructs or
    # rewrites them; the client never rebuilds them either.
    receipt["evaluation_receipt"] = output.evaluation_receipt
    receipt["source_closure"] = output.source_closure
    _bind_day_receipt()

    outcome = store.publish(
        decision_set=decision_set,
        runner={
            "ref_id": runner.runner_ref.ref_id,
            "version": runner.runner_ref.version,
            "digest": runner.runner_ref.digest,
        },
        input_evidence={
            "package_id": snapshot.package_id,
            "market_date": snapshot.market_date.isoformat(),
            "manifest_sha256": snapshot.core_manifest_sha256,
            "content_digest": snapshot.content_digest,
            "row_counts": snapshot.row_counts,
            # The runner-produced source closure rides inside input evidence
            # verbatim; it attests the exact input closure this package came from.
            "source_closure": output.source_closure,
        },
        published_at=moment,
        # Issue #722 r6-1: bind this publication to the run that produced it.
        published_by_run_id=receipt["run_id"],
    )
    t = stage(
        "publish",
        t,
        result=outcome.status,
        package_id=outcome.package.package_id if outcome.package else None,
    )
    receipt["status"] = (
        STATUS_PUBLISHED if outcome.status == "published" else STATUS_ALREADY_PUBLISHED
    )
    entry_plans = sum(1 for item in decisions.decisions if item.entry is not None)
    # Issue #723 count semantics (R10/R11): a package that holds live
    # positions but adds no new buy is publishable and is NOT an empty
    # advice.  ``empty_advice`` is reserved for the package whose only record
    # is the G1 no-qualified-candidate noop (no live decision at all); a
    # holdings-only package reads ``holdings_only`` so the workbench shows
    # "今天无新买入，持仓继续持有" rather than "今天无须下单".
    live = [d for d in decisions.decisions if d.stage is not OpportunityStage.ENDED]
    if entry_plans:
        disposition = "publishable"
    elif live:
        disposition = "holdings_only"
    else:
        disposition = "empty_advice"
    # F10: P11-bound trend observations carried verbatim into the receipt;
    # abstained observations are kept, not dropped.
    if output.trend_observations:
        receipt["trend_observations"] = [
            {
                "opportunity_id": obs.opportunity_id,
                "observation_digest": obs.observation_digest,
                "applicability": obs.applicability,
                "raw_value": obs.raw_value,
            }
            for obs in output.trend_observations
        ]
    receipt["package"] = {
        "package_id": outcome.package.package_id,
        "file_sha256": outcome.package.file_sha256,
        "decision_count": len(decisions.decisions),
        "entry_plan_count": entry_plans,
        "admission_disposition": disposition,
        "decision_set_digest": digest(decision_set),
    }
    # The receipt's own publish time is the run moment P12 committed the
    # package; the P10 supply-side publish time (source_published_at) comes
    # only from a real sidecar clock, else null - never a file mtime.
    receipt["published_at"] = moment.isoformat()
    if receipt.get("source_published_at") is None and sidecar_read is not None:
        receipt["source_published_at"] = (
            sidecar_read.published_at[1] or sidecar_read.published_at[0]
        )
    receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    finalize()
    return receipt


def _load_runner(spec: str | None, candidates_path: Path | None) -> StrategyRuleRunner:
    '''Resolve the bound rule runner; the formal P11 runner plugs in here later.

    Batch A admits only the labelled synthetic runner built from an explicit
    candidates file.  Any other spec is refused rather than silently
    approximated - non-approved versions never run.
    '''

    from quanthus.p12_daily.rule_runner import SyntheticRuleRunner

    if spec and spec != "synthetic-replay":
        raise FactError(
            "RULE_VERSION_REJECTED",
            f"rule runner {spec!r} is not an admitted batch-A version",
        )
    if candidates_path is not None:
        # Issue #722 r9-2: --candidates is a test/debug knob, never part of
        # the systemd -> wrapper -> CLI production path (the wrapper never
        # passes it).  Mark the run's startup so an operator-supplied file
        # is visibly non-production on the receipt/log.
        print(
            "p12-daily-job: --candidates is TEST-ONLY (manual/debug); "
            "it is not part of the production daily run.",
            file=sys.stderr,
        )
    path = candidates_path or Path(__file__).resolve().parents[3] / (
        "config/p12/daily-synthetic-candidates.v1.json"
    )
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("candidates"), list):
        raise FactError("INVALID_FIXTURE", "candidates file must carry a candidates list")
    return SyntheticRuleRunner(candidates=tuple(raw["candidates"]))


def _cli_runner_ref() -> tuple[str, str, str]:
    """Fixed runner identity for CLI input faults.

    Covers a bad ``--market-date`` / ``--next-session`` / ``--decision-cutoff``
    parsed before a strategy runner exists.  The digest is this module file's
    sha256 so the receipt runner is traceable (issue #722 r8-2).
    """
    import hashlib
    file_sha = hashlib.sha256(Path(__file__).resolve().read_bytes()).hexdigest()
    return ("quanthus.p12_daily.daily_job", "cli", "sha256:" + file_sha)


def _json_wire_norm(value):
    """Project one wire payload onto JSON-native values for hashing.

    Mirrors the replay wire boundary: Decimal -> exact source-precision
    text, datetime -> ISO-8601 preserving its own offset, date -> ISO date.
    Any other object raises TypeError - the injection evidence never hashes
    a silent default=str representation."""
    from decimal import Decimal
    if isinstance(value, dict):
        return {k: _json_wire_norm(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_wire_norm(v) for v in value]
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise TypeError(
        "raw-history wire boundary: unmapped object "
        + type(value).__name__ + " cannot be canonicalized"
    )


def _sha256_json(payload) -> str:
    import hashlib as _hl
    canonical = json.dumps(
        _json_wire_norm(payload),
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")
    return "sha256:" + _hl.sha256(canonical).hexdigest()


def build_raw_history_injection(
    *,
    raw_history_root: Path,
    state_dir: Path,
    account_id: str,
    market_date: date,
    decision_cutoff: datetime,
    base_package_root: Path | None = None,
    calendar_members_path: Path | None = None,
    read_history_fn=None,
    source_map_cls=None,
    account_facts_fn=None,
) -> dict:
    """Round h1-sidecar-wiring-dev1-succ6-r1: build the H1 injection once.

    Reads the H1 mapping package root (BASE-MEMBERS.json + DAILY-MEMBERS.json)
    through the frozen SourceMap, calls the accepted 749A read_history reader
    with purpose production_daily at the run point, and returns the injection
    outcome: the verbatim envelope when the read qualifies, plus the coverage
    receipt, the SourceMap binding summary (member roots + map digests) and
    the envelope/coverage digests for the run receipt.  A failed read NEVER
    becomes an envelope: the job then receives no envelope and blocks with
    the original history_inputs_unavailable semantics.

    Callable seams exist so the synthetic fixture tests drive the same code
    path with a controlled reader/map; the production defaults are the real
    read_history / SourceMap / _account_facts."""
    from quanthus.p12_history.clocks import FORMAL_DAILY_UPDATE
    if read_history_fn is None:
        from quanthus.p12_history.reader import read_history as read_history_fn
    if source_map_cls is None:
        from quanthus.p12_history.source_pins import SourceMap as source_map_cls
    if account_facts_fn is None:
        account_facts_fn = _account_facts

    # Round formal-runner-rework-dev1-succ6-r1 (FR-IR-B3 ruling): the intake
    # RECEPTION is its own event, stamped here when the consumer first
    # touches the batch before any member is opened - distinct from the
    # job-start pre-read observation (read_history observed_at) and from
    # the per-member read/verification events.  Versioned additive evidence
    # field; absent on injections built before this contract version.
    from quanthus.p12_history.clocks import utcnow as _utcnow
    batch_intake_at = _utcnow().isoformat()
    root = Path(raw_history_root)
    base_members = root / "BASE-MEMBERS.json"
    daily_members = root / "DAILY-MEMBERS.json"
    binding = {
        "raw_history_root": str(root),
        "base_members_path": str(base_members),
        "daily_members_path": str(daily_members),
        "base_members_sha256": None,
        "daily_members_sha256": None,
        "base_package_root": str(base_package_root) if base_package_root else None,
        "calendar_members_path": str(calendar_members_path) if calendar_members_path else None,
        # The intake reception event: the consumer first contact with this
        # batch, before the mapping files or any member are opened.
        "batch_intake_at": batch_intake_at,
    }
    for key, path in (("base_members_sha256", base_members), ("daily_members_sha256", daily_members)):
        if path.is_file():
            import hashlib as _hl
            binding[key] = "sha256:" + _hl.sha256(path.read_bytes()).hexdigest()
    missing = [
        str(p) for p in (base_members, daily_members) if not p.is_file()
    ]
    if missing:
        return {
            "ok": False,
            "error": "H1 raw-history mapping package incomplete: missing "
            + ", ".join(missing),
            "source_map_binding": binding,
        }
    try:
        kwargs = {}
        if base_package_root is not None:
            kwargs["base_package_root"] = Path(base_package_root)
        if calendar_members_path is not None:
            kwargs["calendar_members_path"] = Path(calendar_members_path)
        source_map = source_map_cls(base_members, daily_members, **kwargs)
    except Exception as exc:  # noqa: BLE001 - input fault, never a bypass
        return {
            "ok": False,
            "error": "H1 SourceMap construction failed: "
            + type(exc).__name__ + ": " + str(exc),
            "source_map_binding": binding,
        }
    try:
        holdings, pending, _state, _digest = account_facts_fn(state_dir, account_id)
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": "account facts for the H1 universe read failed: "
            + type(exc).__name__ + ": " + str(exc),
            "source_map_binding": binding,
        }
    try:
        result = read_history_fn(
            market_date,
            decision_cutoff,
            holdings=holdings,
            pending=pending,
            source_map=source_map,
            purpose=FORMAL_DAILY_UPDATE,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": "H1 read_history raised: "
            + type(exc).__name__ + ": " + str(exc),
            "source_map_binding": binding,
        }
    coverage = dict(result.coverage or {})
    try:
        coverage_digest = _sha256_json(coverage)
    except TypeError as exc:
        return {
            "ok": False,
            "error": "H1 coverage receipt is not wire-canonical: " + str(exc),
            "source_map_binding": binding,
        }
    outcome = {
        "ok": result.status == "READ",
        "reader_status": result.status,
        "read_at": result.read_at,
        "coverage": coverage,
        "coverage_sha256": coverage_digest,
        "source_map_binding": binding,
    }
    if result.status == "READ":
        try:
            outcome["raw_history"] = result.raw_history
            outcome["envelope_sha256"] = _sha256_json(result.raw_history)
        except TypeError as exc:
            outcome["ok"] = False
            outcome["error"] = (
                "H1 envelope is not wire-canonical: " + str(exc)
            )
            outcome.pop("raw_history", None)
    else:
        block = coverage.get("day_block") or {}
        outcome["error"] = (
            "H1 read_history returned INPUT_BLOCKED: "
            + str(block.get("reason_code") or "unnamed day_block")
            + (" - " + str(block.get("detail")) if block.get("detail") else "")
        )
    return outcome


def _injection_input_evidence(injection: dict) -> dict:
    """The run receipt's input evidence for one H1 injection attempt.

    Records the SourceMap binding summary (member roots and the two frozen
    map digests), the envelope/coverage digests and the coverage receipt
    verbatim; a failed injection carries its honest unavailable reason.
    The envelope bytes themselves are transported verbatim to run_daily -
    only their digest is duplicated here."""
    evidence = {
        "kind": "p12.h1-raw-history-injection.v1",
        "reader_status": injection.get("reader_status"),
        "read_at": injection.get("read_at"),
        "source_map_binding": injection.get("source_map_binding"),
        "envelope_sha256": injection.get("envelope_sha256"),
        "coverage_sha256": injection.get("coverage_sha256"),
        "purpose": "production_daily",
    }
    if injection.get("coverage") is not None:
        evidence["coverage"] = injection["coverage"]
    if injection.get("error"):
        evidence["unavailable_reason"] = injection["error"]
    return evidence


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, required=True)
    parser.add_argument(
        "--job-root",
        type=Path,
        default=Path(os.environ.get("QUANTHUS_P12_DAILY_JOB_ROOT", DEFAULT_JOB_ROOT)),
    )
    parser.add_argument("--account", default="SYN-PAPER-A")
    parser.add_argument(
        "--account-mode",
        default="synthetic",
        help="account mode binding the trusted producer list (synthetic|simulation|live)",
    )
    parser.add_argument("--market-date", required=True)
    parser.add_argument(
        "--next-session",
        default=None,
        help="optional; the governed calendar decides next_session (M2 F2)",
    )
    parser.add_argument("--runner", default="synthetic-replay")
    parser.add_argument(
        "--candidates",
        type=Path,
        help="TEST-ONLY: explicit synthetic candidates file for the labelled "
        "synthetic runner; not part of the daily production run (which uses "
        "the bundled config fixture).  For tests and manual debugging only.",
    )
    parser.add_argument(
        "--decision-cutoff",
        default=None,
        help="configured tz-aware decision cutoff, e.g. 2026-11-20T22:30:00+08:00",
    )
    parser.add_argument(
        "--calendar-root",
        type=Path,
        default=None,
        help="P10 forward-calendar product root (pointer + versioned "
        "descriptors); default: the CN02 product path, or a "
        "job_root-local 'calendar/' replica when present",
    )
    parser.add_argument(
        "--sidecar",
        type=Path,
        default=None,
        help="optional P10 daily consumer sidecar record for this run",
    )
    parser.add_argument(
        "--formal-runner-config",
        type=Path,
        default=None,
        help="versioned formal-runner declaration (config/p12/"
        "formal-runner-smoke.v1.json shape); REQUIRED when --runner "
        "p11-formal-history is declared, and the only admission to the "
        "formal P11 chain - an absent or malformed file refuses the run "
        "before it starts (round formal-runner-wiring-dev1-succ6-r1)",
    )
    parser.add_argument(
        "--sidecar-root",
        type=Path,
        default=(
            Path(os.environ["QUANTHUS_P12_SIDECAR_ROOT"])
            if os.environ.get("QUANTHUS_P12_SIDECAR_ROOT")
            else None
        ),
        help="P10 daily consumer sidecar product root; the same-day, "
        "same-purpose record is resolved from it (mutually exclusive "
        "with --sidecar)",
    )
    parser.add_argument(
        "--sidecar-purpose",
        default="production_daily",
        help="sidecar purpose binding for product-root resolution; the "
        "P11/P12 first-release purpose is production_daily",
    )
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=(
            Path(os.environ["QUANTHUS_P12_EVIDENCE_DIR"])
            if os.environ.get("QUANTHUS_P12_EVIDENCE_DIR")
            else None
        ),
        help="directory for the per-run consumer-evidence record output "
        "(task #726); unset writes no evidence record",
    )
    parser.add_argument(
        "--raw-history-root",
        type=Path,
        default=(
            Path(os.environ["QUANTHUS_P12_RAW_HISTORY_ROOT"])
            if os.environ.get("QUANTHUS_P12_RAW_HISTORY_ROOT")
            else None
        ),
        help="H1 raw-history mapping package root (BASE-MEMBERS.json + "
        "DAILY-MEMBERS.json); when set, the job calls the 749A read_history "
        "reader at the run point with purpose production_daily and passes "
        "the p11.raw-history-input.v1 envelope verbatim to run_daily "
        "(round h1-sidecar-wiring-dev1-succ6-r1)",
    )
    parser.add_argument(
        "--raw-history-base-root",
        type=Path,
        default=(
            Path(os.environ["QUANTHUS_P12_RAW_HISTORY_BASE_ROOT"])
            if os.environ.get("QUANTHUS_P12_RAW_HISTORY_BASE_ROOT")
            else None
        ),
        help="override the SourceMap base package root (deployment-local "
        "Base package path); default: the frozen pinned Base root",
    )
    parser.add_argument(
        "--raw-history-calendar-map",
        type=Path,
        default=None,
        help="optional P10 full-history calendar member map overriding the "
        "Base calendar partition registration",
    )
    parser.add_argument(
        "--retract",
        action="store_true",
        help="append a retraction for --market-date instead of running",
    )
    parser.add_argument("--retract-reason", default=None)
    args = parser.parse_args(argv)

    def _input_fault(field, raw, exc):
        write_input_blocked_receipt(
            args.state_dir,
            account_id=args.account,
            market_date=None,
            detail=(
                "daily-job CLI could not parse --" + field + " " + repr(raw)
                + ": " + type(exc).__name__ + ": " + str(exc)
            ),
            runner_ref=_cli_runner_ref(),
            missing_members=("--" + field,),
            evidence_dir=args.evidence_dir,
        )
        return 2

    try:
        market_date = date.fromisoformat(str(args.market_date))
    except (TypeError, ValueError) as exc:
        return _input_fault("market-date", str(args.market_date), exc)
    next_session = None
    if args.next_session is not None:
        try:
            next_session = date.fromisoformat(str(args.next_session))
        except (TypeError, ValueError) as exc:
            return _input_fault("next-session", str(args.next_session), exc)
    decision_cutoff = None
    if args.decision_cutoff is not None:
        try:
            decision_cutoff = datetime.fromisoformat(str(args.decision_cutoff))
        except (TypeError, ValueError) as exc:
            return _input_fault("decision-cutoff", str(args.decision_cutoff), exc)

    store = DailyPackageStore(args.state_dir)
    if args.retract:
        if not args.retract_reason:
            parser.error("--retract requires --retract-reason")
        record = store.retract(
            market_date=market_date,
            reason=args.retract_reason,
            retracted_at=datetime.now(EXCHANGE_TZ),
            actor="operator-cli",
        )
        print(json.dumps(record, ensure_ascii=False, indent=2))
        return 0

    # Round formal-runner-wiring-dev1-succ6-r1: p11-formal-history is admitted
    # ONLY through an explicit versioned --formal-runner-config declaration.
    # Unknown specs keep the original RULE_VERSION_REJECTED refusal verbatim;
    # the formal runner itself assembles AFTER the H1 injection below so its
    # bindings can carry the injection evidence, still before run_daily (and
    # hence before runner.run) consumes any run facts.  When the config is
    # undeclared the spec is not admitted at all - no environment variable or
    # other ambient channel can enable it.
    formal_config = None
    if args.runner == "p11-formal-history":
        from quanthus.p12_daily.p11_formal_runner import (
            load_formal_runner_config,
        )

        if args.formal_runner_config is None:
            raise FactError(
                "RULE_VERSION_REJECTED",
                "rule runner 'p11-formal-history' requires an explicit "
                "--formal-runner-config declaration; the formal P11 chain "
                "is never enabled without its versioned config",
            )
        if args.account_mode != "simulation":
            raise FactError(
                "RULE_VERSION_REJECTED",
                "the formal P11 chain runs under account mode simulation; "
                "--account-mode " + repr(args.account_mode) + " is refused",
            )
        formal_config = load_formal_runner_config(args.formal_runner_config)
        runner = None
    else:
        runner = _load_runner(args.runner, args.candidates)
    # Round h1-sidecar-wiring-dev1-succ6-r1: the H1 injection runs at the
    # run point, before run_daily.  A successful read passes the envelope
    # verbatim; any failure keeps raw_history absent so run_daily blocks
    # with the original history_inputs_unavailable semantics - the honest
    # reason, coverage receipt and SourceMap binding ride the run receipt
    # through input_evidence either way.
    raw_history = None
    input_evidence = None
    if args.raw_history_root is not None:
        if decision_cutoff is None:
            write_input_blocked_receipt(
                args.state_dir,
                account_id=args.account,
                market_date=market_date,
                detail=(
                    "--raw-history-root is configured but --decision-cutoff "
                    "is absent; the H1 read needs the same tz-aware decision "
                    "cutoff the run consumes"
                ),
                runner_ref=_cli_runner_ref(),
                missing_members=("decision_cutoff",),
                evidence_dir=args.evidence_dir,
            )
            return 2
        injection = build_raw_history_injection(
            raw_history_root=args.raw_history_root,
            state_dir=args.state_dir,
            account_id=args.account,
            market_date=market_date,
            decision_cutoff=decision_cutoff,
            base_package_root=args.raw_history_base_root,
            calendar_members_path=args.raw_history_calendar_map,
        )
        input_evidence = _injection_input_evidence(injection)
        if injection.get("ok"):
            raw_history = injection["raw_history"]
        else:
            print(
                "p12-daily-job: H1 raw-history injection unavailable: "
                + str(injection.get("error")),
                file=sys.stderr,
            )
    # Formal runner assembly: after the H1 injection completes, before the
    # run (hence before runner.run).  The injection evidence rides the
    # assembly so the facts view's intake clocks bind the real read; when no
    # injection was attempted (raw_history_root unset) the evidence stays
    # absent and the run blocks at history_inputs_unavailable inside run().
    if formal_config is not None:
        from quanthus.p12_daily.p11_formal_runner import assemble_formal_runner

        runner = assemble_formal_runner(
            formal_config,
            injection_evidence=input_evidence,
            account_id=args.account,
        )
    # Round fullpool-evaluation-dev1-r1 / SMOKE-F11-DECISION (sha256
    # 6e433cfb): the F11 corporate-action input projects per security from
    # the SAME signed coverage resolution the evaluation admission consumes
    # - one source, two shapes.  The resolution runs once here (before
    # run_daily's input gate) and is cached on the runner so runner.run
    # reuses the identical object - never a second parse, never a divergent
    # read.  P10's daily coverage task feeds both consumption points after
    # the 8790 first release (handover semantics frozen in
    # coverage_admission.project_corporate_actions_from_coverage).  Only
    # the formal entry wires this: the synthetic/SyntheticRuleRunner path
    # and every direct run_daily caller keep the manifest-verbatim behavior
    # byte-identical.  The consumer never derives effective adjustment
    # factors; a resolution failure is the typed FactError the admission
    # layer already raises - the run receipt carries it through the same
    # failed path as before.
    corporate_actions_projection = None
    if formal_config is not None and isinstance(raw_history, dict):
        from quanthus.p12_daily.coverage_admission import (
            project_corporate_actions_from_coverage,
        )

        _core_sha = None
        try:
            from quanthus.p12_daily.daily_core_input import qualify_daily_input

            _pointer = (
                args.job_root / 'CURRENT_DAILY_CORE_BASE24.json'
                if args.job_root.is_dir()
                else args.job_root
            )
            _peek = qualify_daily_input(
                _pointer, expected_market_date=market_date,
                checked_at=datetime.now(EXCHANGE_TZ),
            )
            if not isinstance(_peek, InputBlock):
                _core_sha = str(_peek.core_manifest_sha256)
        except FactError:
            _core_sha = None
        if _core_sha is not None:
            resolved_cov = runner.resolve_coverage(
                market_date=market_date,
                decision_cutoff=decision_cutoff,
                core_manifest_sha256=_core_sha,
                raw_history=raw_history,
            )
            runner._coverage_resolution_cache = {
                "key": (market_date.isoformat(), _core_sha),
                "value": resolved_cov,
            }
            corporate_actions_projection = project_corporate_actions_from_coverage(
                resolved_cov["cov_input"]
            )
    receipt = run_daily(
        state_dir=args.state_dir,
        job_root=args.job_root,
        runner=runner,
        market_date=market_date,
        next_session=next_session,
        account_id=args.account,
        account_mode=args.account_mode,
        sidecar_path=args.sidecar,
        sidecar_root=args.sidecar_root,
        sidecar_purpose=args.sidecar_purpose,
        evidence_dir=args.evidence_dir,
        decision_cutoff=decision_cutoff,
        calendar_root=args.calendar_root,
        raw_history=raw_history,
        input_evidence=input_evidence,
        corporate_actions_projection=corporate_actions_projection,
    )
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    # A blocked or precheck run is a successful execution of the fail-closed
    # contract - the timer unit must not record it as a service failure.
    # Only an actual FAILED receipt (a crash or a write that never
    # completed) returns nonzero (audit r2).
    return 0 if receipt["status"] != STATUS_FAILED else 1


if __name__ == "__main__":
    raise SystemExit(main())

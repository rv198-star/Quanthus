"""E1 real-history runner: P11 raw-history-input.v1 -> P12 RunnerOutput.

Issue #718 batch-A step (E1 seam). This adapter owns ONLY the seam translation
between the P11 run_daily_advice_from_history entry point and the P12
StrategyRuleRunner protocol. It never computes listing age, never rebuilds
bars/calendar/facts, and never constructs a P11 object (runner / SeamResources /
card / policy / facts / account / split / source): every one is injected by the
caller, so the adapter stays a thin, source-faithful carrier.

P11 owns the algorithms (event scan, feature panel, listing sessions, expert +
veto). P12 owns the orchestration, the publish gate and the run receipt. The
P11 recommendation modules are merged into this integration tree; the import
still happens inside run so a missing module is a named whole-day block
(history_inputs_unavailable), never a silent fallback to a synthetic decision.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from quanthus.shared.fact_contracts import FactError, digest

from .rule_runner import RunnerOutput, RunnerRequest

RAW_HISTORY_SCHEMA = "p11.raw-history-input.v1"
RAW_HISTORY_SCHEMA_V2 = "p11.raw-history-input.v2"  # ruling 46a504f2 D1-a
HISTORY_INPUTS_UNAVAILABLE = "history_inputs_unavailable"
DECISION_SET_SCHEMA_V2 = "p12.decision-set.v2"


def _closure_exclusions(source_closure: Any) -> tuple:
    """Map the signed closure exclusion originals onto RunnerOutput rows.

    Round formal-runner-rework-dev1-succ6-r1 (FR-IR-B4): the constant
    exclusions=() shape is abolished.  The signed P11 closure carries the
    authoritative per-security exclusion originals (input exclusions merged
    inside the closure before its digest); they are transported verbatim -
    the P12 receipt and the desktop wire must be able to distinguish a
    clean no-candidate evaluation from candidates excluded before the
    expert (e.g. missing price_bound).  Rows inside the nested p11_closure
    wrapper count once (the flat mirror shares the same content).
    """
    from .rule_runner import SecurityExclusion

    if not isinstance(source_closure, dict):
        return ()
    raw_rows = source_closure.get("exclusions")
    if not isinstance(raw_rows, list):
        return ()
    out = []
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        code = row.get("security_code")
        reason = row.get("reason")
        if not code or not reason:
            continue
        member_or_field = str(row.get("member_or_field") or "")
        at = row.get("at")
        scope = row.get("scope")
        detail_parts = []
        if member_or_field:
            detail_parts.append(member_or_field)
        if scope:
            detail_parts.append("scope=" + str(scope))
        if at:
            detail_parts.append("at=" + str(at))
        out.append(
            SecurityExclusion(
                security_code=str(code),
                reason_code=str(reason),
                detail="; ".join(detail_parts) or str(reason),
            )
        )
    return tuple(out)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class P11Bindings:
    """The injected P11 objects run_daily_advice_from_history needs."""

    runner: Any
    resources: Any
    facts: Any
    policy: Any
    account: Any
    card: Any
    split_policy: Any
    source_policy: Any
    snapshot_id: str
    snapshot_manifest_digest: str
    clock: Callable[[], datetime] | None = None
    # Versioned anchor policy forwarded to run_daily_advice_from_history.
    # "equivalent_day" resolves an is_open session whose stored open_at anchor
    # is absent when the local day bound is provably inside the listing; each
    # resolved session is named on the receipt membership_proof.  The P12
    # replay fixes this mode for the October acceptance run.
    anchor_mode: str = "equivalent_day"
    # Optional same-run panel seam (round formal-runner-wiring-dev1-succ6-r1):
    # forwarded verbatim to run_daily_advice_from_history; the factory is
    # invoked inside the P11 job with THIS run's computed features_by_security
    # and its report rebinds resources.panel_report before the receipt is cut.
    # None keeps the historical replay-compatible call shape - the supplied
    # resources.panel_report is then used unchanged.
    panel_report_factory: Callable[[Any], Any] | None = None
    # Round evidence-grade-wiring-dev1-succ6-r1: versioned same-batch grade
    # evidence object forwarded verbatim into the producer write point.
    # None means no formal-grade claim can be verified - the package keeps
    # its original synthetic tier with the honest qualification record.
    grade_evidence: Any = None
    # Round coverage-admission-fix-dev1-succ6-r1 (ruling a4703401 + P11
    # consumption convention v1): the verified signed coverage input's
    # derivation product, forwarded into run_daily_advice_from_raw.  None
    # keeps the legacy passthrough shape for replay/synthetic consumers.
    coverage_admission: Any = None
    # Round smoke-clock-wiring-dev1-succ6-r1 (ruling a18b1269): the minted
    # HistoricalReplayContext token plus the trusted entry's constructed
    # consumption evidence (carrying the p11.historical-replay-package-clock.v1
    # proof).  Both are None outside the declared historical isolated entry -
    # strict/daily callers reproduce the byte-identical legacy call shape.
    replay_context_token: Any = None
    consumption_evidence: Any = None
    # Round fullpool-evaluation-dev1-r1 fix2 (P11 disposition 1beaa95b item 2):
    # the actual-read instant of THIS run, forwarded as the as-observed
    # readability reference for sealed source versions inside the verified
    # historical admission context.  None outside that context.
    as_observed_at: Any = None


@dataclass(frozen=True)
class _RunnerRef:
    ref_id: str
    version: str
    digest: str


class P11HistoryRunner:
    """StrategyRuleRunner backed by P11 run_daily_advice_from_history."""

    def __init__(
        self,
        *,
        runner_ref_id: str,
        runner_version: str,
        bindings: P11Bindings | None,
        runner_digest: str | None = None,
    ) -> None:
        self._ref = _RunnerRef(
            runner_ref_id,
            runner_version,
            runner_digest or digest({"runner": runner_ref_id, "v": runner_version}),
        )
        self._bindings = bindings

    @property
    def runner_ref(self) -> _RunnerRef:
        return self._ref

    def run(self, request: RunnerRequest) -> RunnerOutput:
        raw_history = request.raw_history
        if (
            not isinstance(raw_history, dict)
            or raw_history.get("schema_version") not in (RAW_HISTORY_SCHEMA, RAW_HISTORY_SCHEMA_V2)
        ):
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "raw_history envelope missing or wrong schema_version; "
                "the job blocks the day rather than fabricating history",
            )
        if self._bindings is None:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "P11 runner bindings (runner/resources/card/policy/facts/account) "
                "were not supplied; the fixed P11 modules are required for E1",
            )
        try:
            from quanthus.product_daily.recommendation.history_input import (
                run_daily_advice_from_history,
            )
        except Exception as exc:
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "P11 history_input module unavailable: " + repr(exc),
            ) from exc

        b = self._bindings
        try:
            output = run_daily_advice_from_history(
                raw_history,
                runner=b.runner,
                resources=b.resources,
                facts=b.facts,
                policy=b.policy,
                account=b.account,
                run_id=request.run_id or "",
                snapshot_id=b.snapshot_id,
                snapshot_manifest_digest=b.snapshot_manifest_digest,
                card=b.card,
                split_policy=b.split_policy,
                source_policy=b.source_policy,
                anchor_mode=b.anchor_mode,
                pending_security_codes=[
                    p.security_code for p in (request.pending_securities or ())
                ],
                clock=b.clock or _utc_now,
                panel_report_factory=b.panel_report_factory,
                grade_evidence=b.grade_evidence,
                coverage_admission=b.coverage_admission,
                replay_context_token=b.replay_context_token,
                consumption_evidence=b.consumption_evidence,
                as_observed_at=b.as_observed_at,
            )
        except FactError:
            raise
        except Exception as exc:
            # Consumption convention v1: a zero qualified scope (every supplied
            # market input isolated - e.g. all coverage-unproven) is the original
            # blocked day, NOT a crash.  NoQualifiedRawInputs carries the
            # collected per-security exclusions verbatim; the runner reports the
            # named blocked disposition and P12 lands the INPUT_BLOCKED receipt
            # with them, exactly as the original input gate prescribes.  Any
            # other error keeps the original escalation.
            from quanthus.product_daily.recommendation.contracts import (
                NoQualifiedRawInputs,
            )
            from .rule_runner import SecurityExclusion

            if isinstance(exc, NoQualifiedRawInputs):
                exclusions = tuple(
                    SecurityExclusion(
                        security_code=str(row.get("security_code") or ""),
                        reason_code=str(row.get("reason") or "missing_raw_inputs"),
                        detail=str(row.get("member_or_field") or row.get("reason") or ""),
                    )
                    for row in getattr(exc, "input_exclusions", ()) or ()
                    if isinstance(row, dict)
                )
                return RunnerOutput(
                    decision_set=None,
                    exclusions=exclusions,
                    publishable=False,
                    disposition="missing_raw_inputs",
                    diagnostics={
                        "diagnostics": [
                            "zero qualified evaluation scope: every supplied "
                            "market input isolated - " + str(exc),
                        ],
                        "input_exclusions": [
                            dict(row) for row in getattr(exc, "input_exclusions", ()) or ()
                        ],
                    },
                    evaluation_receipt=None,
                    source_closure=None,
                    held_signals=(),
                )
            raise FactError(
                HISTORY_INPUTS_UNAVAILABLE,
                "P11 history run failed: " + repr(exc),
            ) from exc
        return self._project(output, snapshot=request.snapshot)

    def _project(self, output: Any, *, snapshot: Any = None) -> RunnerOutput:
        from quanthus.p12_daily.decision_loader import (
            load_decision_set,
            load_decision_set_dict,
        )

        result = output.result
        publishable = bool(getattr(result, "publishable", False))
        package = getattr(result, "package", None)
        source_closure = getattr(output, "source_closure", None)
        # Same-run two-identity binding (the e1_replay precedent): P11's
        # source_closure is a producer-SIGNED object whose digest the
        # evaluation receipt binds, so P12 never rewrites it.  This run's
        # daily-core identity rides in a SEPARATE wrapper field p12_core so
        # the publish gate verifies BOTH the untouched P11 closure (digest
        # recompute) AND the P12 core manifest this run actually qualified.
        # A runner invoked without a snapshot (unit/integration seams) keeps
        # the flat producer closure unchanged.
        if isinstance(source_closure, dict) and snapshot is not None:
            p11_closure = dict(source_closure)
            source_closure = dict(p11_closure)
            source_closure["p11_closure"] = p11_closure
            source_closure["p12_core"] = {
                "package_id": getattr(snapshot, "package_id", None),
                "core_manifest_sha256": getattr(snapshot, "core_manifest_sha256", None),
                "index_sha256": getattr(snapshot, "index_sha256", None),
                "base_manifest_sha256": getattr(snapshot, "base_manifest_sha256", None),
                "content_digest": getattr(snapshot, "content_digest", None),
                "row_counts": dict(getattr(snapshot, "row_counts", {}) or {}),
            }
        held_signals = tuple(getattr(output, "held_signals", ()) or ())
        receipt = getattr(output, "receipt", None)
        if package is None or not publishable:
            return RunnerOutput(
                decision_set=None,
                exclusions=_closure_exclusions(source_closure),
                publishable=False,
                disposition=str(getattr(result, "disposition", "blocked")),
                diagnostics={
                    "diagnostics": list(getattr(result, "diagnostics", ()) or ()),
                },
                evaluation_receipt=(
                    receipt.to_dict() if receipt is not None else None
                ),
                source_closure=source_closure,
                held_signals=held_signals,
            )
        wire_sets = [
            item.to_dict() if hasattr(item, "to_dict") else dict(item)
            for item in package.decision_sets
        ]
        if len(wire_sets) != 1:
            raise FactError(
                "INVALID_PACKAGE",
                "expected exactly one decision_set, got " + str(len(wire_sets)),
            )
        wire = wire_sets[0]
        if wire.get("decision_set_schema") == DECISION_SET_SCHEMA_V2:
            decision_set, _ = load_decision_set(
                wire, expected_schema=DECISION_SET_SCHEMA_V2
            )
        else:
            decision_set = load_decision_set_dict(wire, mode="synthetic")
        return RunnerOutput(
            decision_set=decision_set,
            exclusions=_closure_exclusions(source_closure),
            publishable=True,
            disposition=None,
            diagnostics=None,
            evaluation_receipt=(
                receipt.to_dict() if receipt is not None else None
            ),
            source_closure=source_closure,
            held_signals=held_signals,
        )

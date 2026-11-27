"""E5 use-admission gate for the confirm entry (final-acceptance wiring).

Round final-acceptance-dev1-succ6-r1, COORD-E5-WIRING-RULING.json sha256
7f94bb829ccad242b99b95ee08a913d180d7bff28bb1315bd3eca63885523b1e.

The gate binds a validated trusted-registry snapshot, the receipt bytes it
pins, the independently read environment and the confirm-phase cutoff
supplier into one evaluation point.  PaperAccount.submit consults it for
every plan: confirm BEFORE the E7 version-token checks (use-binding before
version tokens).  A missing gate fails closed; a non-admitted outcome
refuses the confirm with the typed E5 reason.  Production enablement
consequence (registered in the acceptance evidence): a service that does
not explicitly wire a gate refuses every confirm - that is the ruling's
intent, not a defect.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from quanthus.product_daily.recommendation.e5_use_receipt import (
    OUTCOME_ADMITTED,
    AdmissionOutcome,
    query_admission,
)


def action_for_plan(side: str, target_qty: int) -> str:
    """Map a confirm-the-plan order to the E5 action vocabulary.

    Implementation adjudication inside the approved frame: a buy-side
    confirm is a new entry; a sell-side confirm whose plan target is zero
    is a full exit, otherwise a reduction.  The mapping is deterministic
    and server-side; a missing registration for the derived action refuses
    fail-closed, never silently widens.
    """
    if side == "buy":
        return "new_entry"
    return "exit" if target_qty == 0 else "reduce"


class UseAdmissionGate:
    """One evaluation point over the trusted registry, environment and cutoff.

    registry_records and receipt_bytes_by_sha are the validated append-only
    registry snapshot and the pinned receipt bytes (this round: config or
    synthetic fixtures; the seam accepts any validated snapshot).
    environment is the independently read truth of the actual run, supplied
    as a mapping or a zero-argument builder evaluated per query so a live
    account view stays current.  cutoff is the confirm-phase clock supplier:
    the replay-declared evaluation clock in replay, the confirm-evaluation
    logical clock in production - never a receipt self-clock and never the
    T decision cutoff, per the ruling.
    """

    def __init__(
        self,
        *,
        registry_records: Any,
        receipt_bytes_by_sha: Mapping[str, bytes],
        environment: Mapping[str, Any] | Callable[[], Mapping[str, Any]],
        cutoff: datetime | Callable[[], datetime],
        purpose_mode: str,
    ) -> None:
        self._records = registry_records
        self._bytes = receipt_bytes_by_sha
        self._environment = environment
        self._cutoff = cutoff
        self._purpose_mode = purpose_mode

    def evaluate(self, *, action: str, account_id: str) -> AdmissionOutcome:
        environment = (
            self._environment() if callable(self._environment) else self._environment
        )
        cutoff = self._cutoff() if callable(self._cutoff) else self._cutoff
        return query_admission(
            registry_records=self._records,
            receipt_bytes_by_sha=self._bytes,
            action=action,
            purpose_mode=self._purpose_mode,
            account_id=account_id,
            cutoff=cutoff,
            environment=environment,
        )

    def admits(self, *, action: str, account_id: str) -> bool:
        return self.evaluate(action=action, account_id=account_id).status == OUTCOME_ADMITTED


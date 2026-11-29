"""November independent replay-use entry (round november-replay-prep-succ6-r1).

Dispatch: receipts/november-replay-prep-succ6/DISPATCH-BRIEF.md sha256
618fb6ab; authorization P12-724-NOVEMBER-REPLAY-CONTINUATION.json sha256
123813a4.  The november historical-replay use needs its own registrable,
real-read activation entry: the october v1 loader hard-validates the
october receipt id and must keep that behavior byte-identical, so this
module is the november-facing entry built on the same strict machinery.

Default-refusing by construction: nothing activates unless the caller
supplies

  * the receipt document itself (P11-issued; this module never fabricates
    one - unsigned, non-adopted, not-yet-effective or unverifiable inputs
    all refuse through the same strict machinery),
  * the caller-declared expected receipt id for the november version, and
  * the complete verified pin sets for all six binding groups plus the
    replay-run identity.

Any missing, partial or mismatched input raises ProductDailyError - the
default state of the november entry is refusal.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from quanthus.product_daily.contracts import ProductDailyError
from quanthus.product_daily.recommendation.paper_replay_use import (
    ReplayUseReceipt,
    activate_use_receipt,
    load_use_receipt,
)


def _fail(code: str, message: str) -> None:
    raise ProductDailyError(code, message)


def load_november_use_receipt(
    raw: Mapping[str, Any],
    *,
    expected_receipt_id: str,
    **expected_pins: Any,
) -> ReplayUseReceipt:
    """Strict-validate a november replay-use receipt.

    expected_receipt_id is REQUIRED and caller-declared: the november
    version's id is fixed by the P11 issuance, not by this entry, so the
    entry never hardcodes or invents it.  An empty declaration refuses -
    the caller cannot 'verify' a version it cannot name.
    """
    if not isinstance(expected_receipt_id, str) or not expected_receipt_id.strip():
        _fail(
            "november_receipt_id_undeclared",
            "the november activation requires the caller-declared expected receipt id",
        )
    return load_use_receipt(raw, receipt_id=expected_receipt_id, **expected_pins)


def activate_november_replay_use(
    raw: Mapping[str, Any],
    *,
    expected_receipt_id: str,
    expected_source: Mapping[str, Any],
    expected_rule: Mapping[str, Any],
    expected_consumer: Mapping[str, Any],
    expected_execution: Mapping[str, Any],
    expected_scope: Mapping[str, Any],
    expected_replay_run: Mapping[str, Any],
) -> ReplayUseReceipt:
    """The november activation entry: default-refusing, strict end to end.

    Every expected_* pin set must be complete and non-empty (the october
    machinery enforces the per-key completeness), the receipt document must
    carry adoption_state=adopted with every scope/grade/clock invariant,
    and the declared november receipt id must match exactly.  Unsigned
    (proposed/null adoption), not-yet-effective or unverifiable inputs all
    refuse with the typed october-contract reasons - this entry adds no
    acceptance path of its own.
    """
    if not isinstance(expected_receipt_id, str) or not expected_receipt_id.strip():
        _fail(
            "november_receipt_id_undeclared",
            "the november activation requires the caller-declared expected receipt id",
        )
    return activate_use_receipt(
        raw,
        expected_source=expected_source,
        expected_rule=expected_rule,
        expected_consumer=expected_consumer,
        expected_execution=expected_execution,
        expected_scope=expected_scope,
        expected_replay_run=expected_replay_run,
        receipt_id=expected_receipt_id,
    )


def load_november_use_receipt_file(path: str | Path, **kwargs: Any) -> ReplayUseReceipt:
    try:
        raw = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        _fail("use_receipt_unreadable", f"{path}: {exc}")
    return load_november_use_receipt(raw, **kwargs)


__all__ = [
    "activate_november_replay_use",
    "load_november_use_receipt",
    "load_november_use_receipt_file",
]

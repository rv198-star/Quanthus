"""Shared compliant E5 use-admission gate fixture for confirm-path tests.

Builds a fully compliant synthetic adopted new_entry receipt, its trusted
register record and a self-consistent environment, then returns a real
UseAdmissionGate - tests exercise the genuine registry machinery end to
end, never a stub that always admits.  Import the receipt/register builders
from test_p12_e5_use_receipt to keep one fixture source of truth.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_p12_e5_use_receipt import (  # noqa: E402
    T_EFFECTIVE,
    _scope,
    make_environment,
    make_register,
    make_receipt_doc,
)

from quanthus.p12_paper.use_admission import UseAdmissionGate  # noqa: E402


def make_compliant_gate(*, cutoff, action="new_entry", purpose="formal_daily",
                        account="SYN-P12-A", env_overrides=None, receipt_mut=None):
    """A real UseAdmissionGate whose evaluation is ADMITTED for the given
    action/purpose/account at the supplied cutoff clock, unless a mutation
    is applied.  cutoff may be a datetime or a zero-arg callable."""
    doc = make_receipt_doc()
    doc["use_action"]["action"] = action
    if action == "no_action":
        doc["use_action"]["order_permission"] = "none"
    elif action == "held":
        doc["use_action"]["order_permission"] = "holdings_only"
    if action != "new_entry":
        doc["issuance"]["receipt_id"] = f"P11-E5-{action.upper()}-20261118-v1"
    if receipt_mut is not None:
        receipt_mut(doc)
    register, raw = make_register(doc, sequence=1, scope=_scope(action=action, purpose=purpose, account=account))
    env = make_environment(action=action, **(env_overrides or {}))
    return UseAdmissionGate(
        registry_records=[register],
        receipt_bytes_by_sha={register["receipt_sha256"]: raw},
        environment=env,
        cutoff=cutoff,
        purpose_mode=purpose,
    ), register, doc


__all__ = ["make_compliant_gate", "T_EFFECTIVE"]


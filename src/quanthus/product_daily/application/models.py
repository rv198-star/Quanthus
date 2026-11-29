"""Transport-free P12 synthetic facts DTOs."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from decimal import Decimal

from quanthus.capabilities.accounting import AccountProjection
from quanthus.capabilities.execution import SyntheticContext
from quanthus.shared.fact_contracts import FactError, digest

POLICY_REFERENCE = "p12-synthetic-facts-0.1"


@dataclass(frozen=True)
class SyntheticRuntimeAuthorization:
    """Trusted composition configuration; never populated from a fact/report request."""

    authority_id: str
    allowed_accounts: frozenset[str]

    def __post_init__(self) -> None:
        if (
            not isinstance(self.authority_id, str)
            or not self.authority_id.strip()
            or not isinstance(self.allowed_accounts, frozenset)
        ):
            raise FactError("UNAUTHORIZED_CONTEXT", "explicit runtime authority required")
        if not self.allowed_accounts or any(
            not isinstance(x, str) or not x.startswith("SYN-") for x in self.allowed_accounts
        ):
            raise FactError("UNAUTHORIZED_CONTEXT", "synthetic allowlist required")

    def require(self, context: SyntheticContext) -> None:
        if context.mode != "synthetic" or context.account_id not in self.allowed_accounts:
            raise FactError("UNAUTHORIZED_CONTEXT", "account not admitted by runtime policy")


class IsolatedReplayRuntimeAuthorization:
    """Versioned isolated-replay simulation runtime authorization.

    Round fullpool-evaluation-dev1-r1 (chief-planner ruling
    REPLAY-WRITE-AUTH-DECISION sha256 a0b07b57, plan a): the isolated
    historical-replay write mode needs a simulation-mode runtime
    authorization the synthetic family structurally cannot supply (its
    require() hard-refuses non-synthetic contexts).  This authority admits
    ONLY contexts that carry BOTH isolation proofs at once:

      1. the account bears the declared isolation marker prefix
         (e.g. SYN-launch-replay-202611 under prefix SYN-launch-replay-)
         and is in the admitted set;
      2. the runtime state root bound at construction is a directory
         outside every production surface (never an absolute /srv/...
         deployment path, never a path naming a production store root),
         and its ledger lineage is either absent (a fresh isolated root)
         or already stamped by this same isolated-replay family - a
         pre-existing foreign ledger is refused rather than adopted.

    The mode must be exactly 'simulation'; synthetic/live contexts are
    refused here just as simulation contexts are refused by the synthetic
    authority - the two families never substitute for one another.

    Hard protection per the ruling: neither the account marker alone nor
    the root alone is sufficient; both are validated together, so a
    replay write can never land in the 8790 personal ledger or any
    production path.  The existing synthetic authority and the formal
    daily authorization behavior stay byte-identical.

    Retirement: when the #724 acceptance closes, this authority is
    deleted if the 8792 historical-replay experience does not adopt it
    (ruling exit condition).
    """

    AUTHORITY_ID = "isolated-replay-simulation:v1"
    LINEAGE_STAMP = "isolated-replay-simulation-root.v1"

    def __init__(
        self,
        allowed_accounts,
        *,
        isolation_prefix: str,
        state_root,
        production_roots=(),
    ) -> None:
        if not isinstance(isolation_prefix, str) or not isolation_prefix.startswith("SYN-"):
            raise FactError(
                "UNAUTHORIZED_CONTEXT",
                "isolated-replay isolation prefix must be a SYN- family marker",
            )
        accounts = frozenset(allowed_accounts)
        if not accounts or any(
            not isinstance(x, str) or not x.startswith(isolation_prefix) for x in accounts
        ):
            raise FactError(
                "UNAUTHORIZED_CONTEXT",
                "isolated-replay accounts must carry the isolation marker prefix",
            )
        root = Path(state_root).resolve()
        parts = set(root.parts)
        if root.is_absolute() and (str(root).startswith("/srv/") or "srv" in parts):
            raise FactError(
                "UNAUTHORIZED_CONTEXT",
                "isolated-replay state root must not resolve inside production /srv deployment paths",
            )
        for prod in production_roots:
            prod_path = Path(prod).resolve()
            if root == prod_path or str(root).startswith(str(prod_path) + "/"):
                raise FactError(
                    "UNAUTHORIZED_CONTEXT",
                    "isolated-replay state root must not resolve inside the production ledger root " + str(prod_path),
                )
        # Ledger lineage: a fresh root (no ledger yet) or a root already
        # stamped by this same isolated family is admissible; a foreign
        # pre-existing ledger is never adopted silently.
        stamp = root / ("." + self.LINEAGE_STAMP)
        ledger = root / "p12-paper-facts.sqlite"
        if ledger.exists() and not stamp.exists():
            raise FactError(
                "UNAUTHORIZED_CONTEXT",
                "the state root already carries a ledger without the isolated-replay lineage stamp; foreign ledgers are never adopted",
            )
        self.authority_id = self.AUTHORITY_ID
        self.allowed_accounts = accounts
        self.isolation_prefix = isolation_prefix
        self.state_root = root
        # Stamp the root when the facts service first opens it: restarts
        # of the same isolated lineage are the two-package-one-account
        # continuation, not foreign adoption.
        root.mkdir(parents=True, exist_ok=True)
        if not stamp.exists():
            stamp.write_text(self.AUTHORITY_ID + chr(10))

    def require(self, context) -> None:
        if (
            getattr(context, "mode", None) != "simulation"
            or getattr(context, "account_id", None) not in self.allowed_accounts
        ):
            raise FactError("UNAUTHORIZED_CONTEXT", "account not admitted by runtime policy")


@dataclass(frozen=True)
class Baseline:
    context: SyntheticContext
    request_id: str
    cash: Decimal
    quantity: int
    security_code: str
    unsettled_quantity: int
    dependent_plan_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if any(
            not isinstance(x, str) or not x.strip() for x in (self.request_id, self.security_code)
        ):
            raise FactError("INVALID_REPORT_SHAPE", "baseline identity is required")
        if not isinstance(self.cash, Decimal) or not self.cash.is_finite() or self.cash < 0:
            raise FactError("INVALID_REPORT_SHAPE", "baseline cash is invalid")
        for name in ("quantity", "unsettled_quantity"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                raise FactError("INVALID_REPORT_SHAPE", f"{name} is invalid")
        if (
            not isinstance(self.dependent_plan_ids, tuple)
            or any(not isinstance(x, str) or not x.strip() for x in self.dependent_plan_ids)
            or len(set(self.dependent_plan_ids)) != len(self.dependent_plan_ids)
        ):
            raise FactError("INVALID_REPORT_SHAPE", "explicit unique dependent plans required")
        exponent = self.cash.as_tuple().exponent
        if not isinstance(exponent, int) or exponent < -2:
            raise FactError("INVALID_REPORT_SHAPE", "baseline cash precision is invalid")
        object.__setattr__(self, "cash", self.cash.quantize(Decimal("0.01")))
        if self.unsettled_quantity:
            raise FactError(
                "UNSUPPORTED_BASELINE_HOLDS",
                "first slice requires explicitly zero unsettled quantity",
            )

    def to_dict(self) -> dict[str, object]:
        c = self.context
        return {
            "request_id": self.request_id,
            "account_id": c.account_id,
            "mode": c.mode,
            "source_id": c.source_id,
            "as_of": c.as_of.isoformat(),
            "coverage_id": c.coverage_id,
            "cash": format(self.cash, "f"),
            "quantity": self.quantity,
            "security_code": self.security_code,
            "unsettled_quantity": self.unsettled_quantity,
            "dependent_plan_ids": self.dependent_plan_ids,
        }

    @property
    def payload_digest(self) -> str:
        return digest(self.to_dict())


@dataclass(frozen=True)
class Receipt:
    receipt_id: str
    status: str
    receipt_digest: str | None = None
    conflicts: tuple[str, ...] = ()


@dataclass(frozen=True)
class SubmissionResult:
    receipt_id: str
    status: str
    projection: AccountProjection
    deviations: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    affected_plans: tuple[str, ...] = ()

    @property
    def current_revision(self) -> int:
        return self.projection.revision

    @property
    def next_action(self) -> str:
        if self.status == "IDEMPOTENCY_CONFLICT":
            return "RESOLVE_CONFLICT"
        if self.status == "NEEDS_RECONCILIATION":
            return "RECONCILE_FACTS"
        return "REASSESS_AFFECTED_PLANS" if self.affected_plans else "NONE"


@dataclass(frozen=True)
class CurrentFactChain:
    fact_id: str
    security_code: str
    fact_revision: int
    quantity: int
    price: Decimal
    confirmed_fee: Decimal
    correction_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": "p12-current-fact-chain-v1",
            "fact_id": self.fact_id,
            "security_code": self.security_code,
            "fact_revision": self.fact_revision,
            "quantity": self.quantity,
            "price": format(self.price, "f"),
            "confirmed_fee": format(self.confirmed_fee, "f"),
            "correction_ids": list(self.correction_ids),
        }


@dataclass(frozen=True)
class CorrectionResult:
    receipt_id: str
    status: str
    projection: AccountProjection
    cash_delta: Decimal
    quantity_delta: int
    conflicts: tuple[str, ...] = ()
    affected_plans: tuple[str, ...] = ()
    current_chain: CurrentFactChain | None = None

    @property
    def current_revision(self) -> int:
        return self.projection.revision

    @property
    def next_action(self) -> str:
        if self.status == "IDEMPOTENCY_CONFLICT":
            return "RESOLVE_CONFLICT"
        if self.status == "NEEDS_RECONCILIATION":
            return "RECONCILE_FACTS"
        return "REASSESS_AFFECTED_PLANS" if self.affected_plans else "NONE"

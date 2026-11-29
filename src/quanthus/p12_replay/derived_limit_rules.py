"""Consumer seam for the P10 derived limit-price artifact (round launch-wiring-dev1-r1).

Contract draft (see the round CANDIDATE-READY contract_notes): the artifact is one
JSON document ``p10.derived-limit-rules.v1`` carrying per-(security, session) limit
rows.  A row whose NATIVE warehouse limit values are present keeps them verbatim
(``source=native``); when the native values are absent the row carries the derived
limit prices computed upstream from the adjacent same-currency previous close, the
dwd_price_limit_regime in force and the ST state - with the derivation evidence and
``source=derived`` labels carried verbatim.  This seam NEVER derives prices itself:
derivation ownership stays with P10; the consumer only binds rows and hands them to
the replay engine.  A security-day without a row resolves None, so the engine
strict path keeps its existing LIMIT_RULE_UNAVAILABLE fail-closed behaviour.

THE ARTIFACT SCHEMA IS A DRAFT: when the actual P10 artifact arrives, any field
mismatch stops the round and is reported before consumption (per the dispatch).
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Mapping

DERIVED_LIMIT_SCHEMA = "p10.derived-limit-rules.v1"


def _day(value) -> str | None:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value.strip()[:10]
    return None


def _money(value) -> Decimal | None:
    if value is None:
        return None
    try:
        out = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    return out if out.is_finite() else None


def load_derived_limit_rules(path) -> dict:
    """Strict-load the derived-limit artifact into a lookup keyed (code, iso-day).

    Returns {"schema_version", "rows": {(code, day): row}, "artifact_sha256"}.
    Malformed rows fail closed at load time (never silently skipped): a consumer
    binding must be complete or absent.
    """
    path = Path(path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("schema_version") != DERIVED_LIMIT_SCHEMA:
        raise ValueError(
            "derived limit artifact schema_version must be " + DERIVED_LIMIT_SCHEMA
        )
    rows: dict[tuple[str, str], dict] = {}
    for index, item in enumerate(raw.get("rows") or ()):
        label = "rows[%d]" % index
        if not isinstance(item, Mapping):
            raise ValueError(label + " must be an object")
        code = str(item.get("security_code") or "")
        day = _day(item.get("session_date"))
        if not code or day is None:
            raise ValueError(label + " needs security_code and session_date")
        upper = _money(item.get("upper_limit_price"))
        lower = _money(item.get("lower_limit_price"))
        reference = _money(item.get("reference_price"))
        ratio = _money(item.get("limit_ratio"))
        if upper is None or lower is None:
            raise ValueError(label + " lacks final limit prices")
        if ratio is None:
            raise ValueError(label + " lacks the effective limit_ratio")
        if reference is None:
            # The reference IS the amplitude contract the matcher consumes;
            # an absent or unparseable one would silently fall back to the
            # bar-derived close - fail closed instead.
            raise ValueError(label + " lacks the reference_price the ratio applied to")
        source = str(item.get("source") or "")
        if source not in ("native", "derived"):
            raise ValueError(label + " source must be native|derived")
        row = {
            "security_code": code,
            "session_date": day,
            "upper_limit_price": upper,
            "lower_limit_price": lower,
            "reference_price": reference,
            "limit_ratio": ratio,
            "source": source,
            "derivation": dict(item.get("derivation") or {}),
            "regime_version": item.get("regime_version"),
            "st_state": item.get("st_state"),
        }
        key = (code, day)
        if key in rows:
            raise ValueError(label + " duplicates " + str(key))
        rows[key] = row
    import hashlib
    return {
        "schema_version": DERIVED_LIMIT_SCHEMA,
        "rows": rows,
        "artifact_sha256": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
    }


def limit_rule_provider_from_artifact(artifact: Mapping[str, Any]):
    """Build the engine-facing limit_rule_provider callable over a loaded artifact.

    The provider returns the engine-consumed shape: limit_ratio / reference_price
    plus the upper/lower prices and the verbatim source labels.  A security-day
    with no row returns None - never a fabricated rule.
    """
    rows = (artifact or {}).get("rows") or {}

    def provide(code: str, fill_day) -> dict | None:
        day = _day(fill_day)
        row = rows.get((str(code), day))
        if row is None:
            return None
        return {
            "limit_ratio": row["limit_ratio"],
            "reference_price": row["reference_price"],
            "upper_limit_price": row["upper_limit_price"],
            "lower_limit_price": row["lower_limit_price"],
            "source": row["source"],
            "derivation": row.get("derivation") or {},
            "regime_version": row.get("regime_version"),
            "st_state": row.get("st_state"),
        }

    return provide


def derive_limit_row_fallback(
    *,
    previous_close,
    regime_ratio,
    st_state: bool | None,
):
    """Reference implementation of the P10 derivation contract (draft mirror).

    upper = prev_close * (1 + ratio), lower = prev_close * (1 - ratio), rounded to
    the 0.01 tick half-up; ST forces ratio 0.05 when the regime admits a wider one.
    This mirrors the documented derivation so fixture rows can be built honestly -
    the artifact consumer NEVER calls it (P10 owns the actual derivation).
    """
    if previous_close is None or regime_ratio is None:
        return None
    close = _money(previous_close)
    ratio = _money(regime_ratio)
    if close is None or ratio is None:
        return None
    if st_state and ratio > Decimal("0.05"):
        ratio = Decimal("0.05")
    tick = Decimal("0.01")
    upper = (close * (1 + ratio)).quantize(tick)
    lower = (close * (1 - ratio)).quantize(tick)
    return {"upper": upper, "lower": lower, "ratio": ratio}

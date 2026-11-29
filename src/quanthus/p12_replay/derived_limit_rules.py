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
from collections.abc import Mapping
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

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
        label = f"rows[{index}]"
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
        out = {
            "limit_ratio": row["limit_ratio"],
            "reference_price": row["reference_price"],
            "upper_limit_price": row["upper_limit_price"],
            "lower_limit_price": row["lower_limit_price"],
            "source": row["source"],
            "derivation": row.get("derivation") or {},
        }
        # absent optional labels stay absent - never the string 'None'
        for opt in ("regime_version", "st_state"):
            if row.get(opt) is not None:
                out[opt] = row.get(opt)
        return out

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


# --- P10 v3 real-ledger binding (round launch-wiring-dev1-r1, supplemental
# input: the accepted v3 parquet artifact limits-ledger-v3.parquet sha256
# c96e0ab9 / key-days 0ebf13e2).  The v3 ledger is the REAL carrier for the
# same rows the JSON draft describes; this loader binds it through the same
# provider interface with named mechanical mappings:
#
#   limit_ratio      <- recovered from (upper - lower) / (2 * reference),
#                       quantized to 0.01 half-up.  The ledger carries rounded
#                       final prices and no explicit ratio; the recovery is
#                       arithmetic re-expression of the artifact's own values,
#                       NEVER a new derivation of prices.  Rows whose inputs
#                       cannot honestly recover (missing prices/reference) are
#                       skipped with the count recorded - never recomputed.
#   source           <- limit_source verbatim (native|derived).
#   reference_price  <- reference_price verbatim; reference_kind/reference_day/
#                       st_status/ipo_window/board/mic/bar_source and the
#                       native flags ride the derivation evidence verbatim.
#   exec_open / open_price_status are PROVENANCE ONLY - the engine consumes
#   the execution open from the same-version warehouse bar rows, never from
#   this ledger.
#
# Keys are (listing_code, execution_date) - the fill session.  Unknown
# (unpriced) rows are absent from the artifact v3 by construction and absent
# rows here resolve None, so the engine strict path refuses fail-closed.

V3_LEDGER_FAMILY = "p10.724.simulated-limits-ledger.v3"


def load_v3_limit_ledger(path) -> dict:
    """Strict-load the P10 v3 parquet limit ledger into the provider interface.

    Returns {"schema_version", "rows": {(code, execution_day): row},
    "artifact_sha256", "stats"}.  Structural defects fail closed at load
    time; rows that cannot honestly compose a numeric rule are skipped and
    counted, never silently reinterpreted.
    """
    import hashlib
    path = Path(path)
    if not path.is_file():
        raise ValueError("v3 limit ledger file does not exist: " + str(path))
    try:
        import pyarrow.parquet as pq
    except ModuleNotFoundError as exc:
        raise ValueError("pyarrow is required to read the v3 parquet ledger") from exc
    table = pq.read_table(str(path))
    required = {
        "signal_date", "execution_date", "listing_code", "board_code", "mic",
        "limit_source", "limit_type", "upper_limit", "lower_limit",
        "reference_price", "reference_kind", "reference_day", "st_status",
        "ipo_window", "suspended", "exec_open", "open_price_status",
        "native_present", "bar_source", "security_id", "listing_id", "venue_id",
    }
    missing_cols = sorted(required - set(table.column_names))
    if missing_cols:
        raise ValueError(
            "v3 limit ledger lacks required columns: " + ",".join(missing_cols)
        )
    columns = {name: table.column(name).to_pylist() for name in table.column_names}
    rows: dict = {}
    stats = {"ledger_rows": table.num_rows, "unpriced_skipped": 0,
             "duplicate_rejected": 0, "priced": 0}
    for i in range(table.num_rows):
        label = f"v3.rows[{i}]"
        rec = {name: columns[name][i] for name in columns}
        code = str(rec.get("listing_code") or "")
        day = _day(rec.get("execution_date"))
        if not code or day is None:
            raise ValueError(label + " lacks listing_code/execution_date")
        upper = _money(rec.get("upper_limit"))
        lower = _money(rec.get("lower_limit"))
        reference = _money(rec.get("reference_price"))
        if upper is None or lower is None or reference is None or reference == 0:
            stats["unpriced_skipped"] += 1
            continue
        ratio = (upper - lower) / (2 * reference)
        ratio = ratio.quantize(Decimal("0.01"))
        source = str(rec.get("limit_source") or "")
        if source not in ("native", "derived"):
            raise ValueError(label + " limit_source " + repr(source) + " is not native|derived")
        key = (code, day)
        if key in rows:
            raise ValueError(label + " duplicates " + str(key))
        derivation = {
            "limit_type": str(rec.get("limit_type") or ""),
            "reference_kind": str(rec.get("reference_kind") or ""),
            "reference_day": str(rec.get("reference_day") or ""),
            "st_status": str(rec.get("st_status") or ""),
            "ipo_window": bool(rec.get("ipo_window")),
            "ex_date": bool(rec.get("ex_date")),
            "suspended": bool(rec.get("suspended")),
            "board_code": str(rec.get("board_code") or ""),
            "mic": str(rec.get("mic") or ""),
            "bar_source": str(rec.get("bar_source") or ""),
            "native_present": bool(rec.get("native_present")),
            "ratio_recovery": "artifact (upper-lower)/(2*reference) quantized 0.01",
            "exec_open": (
                str(rec.get("exec_open")) if rec.get("exec_open") is not None else None
            ),
            "open_price_status": str(rec.get("open_price_status") or ""),
        }
        rows[key] = {
            "security_code": code,
            "security_id": str(rec.get("security_id") or ""),
            "listing_id": str(rec.get("listing_id") or ""),
            "venue_id": str(rec.get("venue_id") or ""),
            "signal_date": _day(rec.get("signal_date")),
            "session_date": day,
            "upper_limit_price": upper,
            "lower_limit_price": lower,
            "reference_price": reference,
            "limit_ratio": ratio,
            "source": source,
            "derivation": derivation,
        }
        stats["priced"] += 1
    return {
        "schema_version": V3_LEDGER_FAMILY,
        "rows": rows,
        "artifact_sha256": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
        "stats": stats,
    }

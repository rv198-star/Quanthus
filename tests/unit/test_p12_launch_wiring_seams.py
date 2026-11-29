"""Launch-wiring seam unit tests: price-bound derivation and the D4 derived-limit
consumer seam (round launch-wiring-dev1-r1).  Fixture-level only - no real
artifacts are read.
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from quanthus.p12_replay.derived_limit_rules import (
    limit_rule_provider_from_artifact,
    load_derived_limit_rules,
)
from quanthus.product_daily.recommendation.feature_adapter import (
    compute_security_feature_facts,
)

from tests.unit.test_p11_feature_adapter import (
    CUTOFF,
    SIGNAL,
    SHANGHAI,
    _bar,
    _days,
    _identity,
    _limit,
)


# ---------------------------------------------------------------------------
# price_bound derivation (P11 launch delivery price-cap section, verbatim)
# ---------------------------------------------------------------------------


def _none_identity():
    """Identity with the production-surface None price_bound."""
    ident = _identity()
    import dataclasses
    return dataclasses.replace(ident, price_bound=None)


def _facts_for_close(close_text, *, n=80):
    days = _days(n)
    closes = [Decimal("95") + Decimal(i) * Decimal("0.42") for i in range(n)]
    closes[-1] = Decimal(close_text)
    bars = [_bar(d, c) for d, c in zip(days, closes, strict=False)]
    limits = [_limit(d, c) for d, c in zip(days, closes, strict=False)]
    return compute_security_feature_facts(
        security_id="sec-1",
        bars=bars,
        actions=(),
        exceptions=(),
        limits=limits,
        trading_dates=days,
        identity=_none_identity(),
        signal_date=SIGNAL,
        signal_close=datetime.combine(SIGNAL, time(15, 0), SHANGHAI),
    )


def test_price_bound_floor_derivation_p11_example():
    """10.237 floors to 10.23 at the 0.01 tick (the P11 verbatim example)."""
    facts = _facts_for_close("10.237")
    assert facts.price_bound == Decimal("10.23")
    basis = facts.price_bound_basis
    assert basis is not None
    assert basis["strategy"] == "p11-launch-t-close-tick-floor-v1"
    assert basis["original_close"] == "10.237"
    assert basis["derived_price_bound"] == "10.23"
    assert basis["tick"] == "0.01"
    assert basis["price_basis"] == "unadjusted_close_same_batch_h1"
    assert basis["session"] == SIGNAL.isoformat()


def test_price_bound_exact_tick_kept_verbatim():
    facts = _facts_for_close("10.30")
    assert facts.price_bound == Decimal("10.30") or facts.price_bound == Decimal("10.3")
    assert str(facts.price_bound) in ("10.30", "10.3")
    assert facts.price_bound_basis["original_close"] == "10.30"


def test_price_bound_sub_tick_close_stays_none():
    """A close that floors below one tick derives nothing - the original
    feature_projection_invalid/price_bound exclusion names it downstream."""
    facts = _facts_for_close("0.009")
    assert facts.price_bound is None
    assert facts.price_bound_basis is None


def test_price_bound_explicit_identity_wins():
    """The identity-supplied explicit bound keeps precedence when present.

    Dead on the production surface (constructors pin None) but the precedence
    rule itself is contract - an evidence-bound override must never be
    overwritten by the derivation.
    """
    facts = compute_security_feature_facts(
        security_id="sec-1",
        bars=[_bar(d, Decimal("95") + Decimal(i)) for i, d in enumerate(_days(80))],
        actions=(),
        exceptions=(),
        limits=[_limit(d, Decimal("95")) for d in _days(80)],
        trading_dates=_days(80),
        identity=_identity(),  # carries price_bound 101.00
        signal_date=SIGNAL,
        signal_close=datetime.combine(SIGNAL, time(15, 0), SHANGHAI),
    )
    assert facts.price_bound == Decimal("101.00")
    assert facts.price_bound_basis is None


# ---------------------------------------------------------------------------
# D4 derived-limit consumer seam
# ---------------------------------------------------------------------------


def _write_artifact(tmp_path: Path, rows) -> Path:
    doc = {
        "schema_version": "p10.derived-limit-rules.v1",
        "batch_id": "syn-limits-1",
        "rows": rows,
    }
    path = tmp_path / "limits.json"
    path.write_text(json.dumps(doc, indent=1) + chr(10))
    return path


def _row(code, day, *, source="derived", upper="11.00", lower="9.00",
         reference="10.00", ratio="0.10", **extra):
    row = {
        "security_code": code,
        "session_date": day,
        "upper_limit_price": upper,
        "lower_limit_price": lower,
        "reference_price": reference,
        "limit_ratio": ratio,
        "source": source,
        "derivation": {"regime": "syn-regime-v1", "st_state": "NORMAL"},
        "regime_version": "syn-regime-v1",
        "st_state": "NORMAL",
    }
    row.update(extra)
    return row


def test_derived_limit_artifact_provider_binds_rows(tmp_path):
    artifact_path = _write_artifact(tmp_path, [
        _row("600000", "2026-11-19", source="derived"),
        _row("600001", "2026-11-19", source="native", derivation=None),
    ])
    artifact = load_derived_limit_rules(artifact_path)
    assert artifact["schema_version"] == "p10.derived-limit-rules.v1"
    assert artifact["artifact_sha256"].startswith("sha256:")
    provider = limit_rule_provider_from_artifact(artifact)
    rule = provider("600000", date(2026, 11, 19))
    assert rule["limit_ratio"] == Decimal("0.10")
    assert rule["reference_price"] == Decimal("10.00")
    assert rule["upper_limit_price"] == Decimal("11.00")
    assert rule["source"] == "derived"
    assert rule["derivation"]["regime"] == "syn-regime-v1"
    native = provider("600001", date(2026, 11, 19))
    assert native["source"] == "native"
    # absent security-day resolves None - the engine strict path owns the refusal
    assert provider("600000", date(2026, 11, 20)) is None
    assert provider("600999", date(2026, 11, 19)) is None


def test_derived_limit_loader_fail_closed_matrix(tmp_path):
    good = _row("600000", "2026-11-19")
    # wrong schema
    bad_schema = tmp_path / "bad1.json"
    bad_schema.write_text(json.dumps({"schema_version": "other", "rows": []}))
    with pytest.raises(ValueError):
        load_derived_limit_rules(bad_schema)
    # missing final limit prices
    with pytest.raises(ValueError, match="final limit"):
        load_derived_limit_rules(_write_artifact(
            tmp_path, [_row("600000", "2026-11-19", upper=None)],
        ))
    # malformed money
    with pytest.raises(ValueError):
        load_derived_limit_rules(_write_artifact(
            tmp_path, [_row("600000", "2026-11-19", reference="not-a-number")],
        ))
    # unknown source literal
    with pytest.raises(ValueError, match="source"):
        load_derived_limit_rules(_write_artifact(
            tmp_path, [_row("600000", "2026-11-19", source="guessed")],
        ))
    # duplicate key
    with pytest.raises(ValueError, match="duplicates"):
        load_derived_limit_rules(_write_artifact(
            tmp_path, [good, dict(good)],
        ))
    # missing keys
    with pytest.raises(ValueError):
        load_derived_limit_rules(_write_artifact(
            tmp_path, [{"security_code": "", "session_date": ""}],
        ))


def test_derived_limit_provider_rule_resolution_in_engine():
    """The engine _limit_rule carries the artifact-derived labels verbatim."""
    from quanthus.p12_replay.engine import ReplayEngine

    artifact = {
        "schema_version": "p10.derived-limit-rules.v1",
        "rows": {
            ("600000", "2026-11-19"): _row("600000", "2026-11-19"),
        },
    }
    engine = ReplayEngine.__new__(ReplayEngine)
    engine.limit_rule_required = True
    engine.limit_rule_provider = limit_rule_provider_from_artifact(artifact)
    # _row values are raw strings - the artifact loader normally decimalizes;
    # the provider path converts through str() either way.
    rule = engine._limit_rule("600000", date(2026, 11, 19))
    assert rule["ratio"] == Decimal("0.10")
    assert rule["reference"] == Decimal("10.00")
    assert rule["reference_overridden"] is True
    assert rule["source"] == "provider-derived"
    assert rule["unavailable"] is False
    assert rule["regime_version"] == "syn-regime-v1"
    # absent security-day stays fail-closed in strict mode
    missing = engine._limit_rule("600999", date(2026, 11, 19))
    assert missing["unavailable"] is True

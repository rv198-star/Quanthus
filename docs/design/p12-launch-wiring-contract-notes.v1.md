# P12 launch-wiring consumption contract notes (draft, round launch-wiring-dev1-r1)

Dispatch: `coordination/receipts/launch-wiring-dev1-r1/DISPATCH-BRIEF.md` sha256
`a52a69efe1f8315028521f6f5f1c0921425c1f1b65053d9a30d19459019301dd`.  Authority: P11
launch-intervention delivery sha256 `b83c1d503379e90f1cc8c06823dbe60306c204ca7a6888c38ca551fe970001f9`
and the product intervention decision sha256
`e844caf235b75e34c3a8b5715b2c7bbfeb961e00f57d3100300d101bdf1d2bb1`.

These notes fix the two consumption-side seam contracts validated this round
against synthetic fixtures.  Real-artifact conformance is a separate gate: any
mismatch between a delivered artifact and the seam below stops consumption and
is reported by name - never silently reinterpreted.

## 1. Derived limit-price artifact seam (D4)

### 1.1 Consumption contract draft `p10.derived-limit-rules.v1`

One JSON document:

```
{
  "schema_version": "p10.derived-limit-rules.v1",
  "batch_id": "...",                    // signing batch identity
  "generated_at": "<iso instant>",      // real derivation clock
  "rows": [
    {
      "security_code": "600000",        // listing code as traded
      "security_id": "...",             // warehouse identity (optional but expected)
      "listing_id": "...",
      "venue_id": "...",
      "signal_date": "2026-11-18",      // T - the decision date the limits serve
      "session_date": "2026-11-19",     // T+1 - the execution session the limits bind
      "upper_limit_price": "3.87",      // final per-share cap; decimal-text
      "lower_limit_price": "3.17",
      "reference_price": "3.52",        // the reference the ratio applied to
      "limit_ratio": "0.10",            // effective ratio actually applied
      "source": "native|derived",       // verbatim native warehouse rows vs upstream derivation
      "derivation": {                   // REQUIRED when source=derived
        "regime": "<dwd_price_limit_regime identity/version>",
        "st_state": "<ST overlay state applied>",
        "previous_close_source": "<bar row identity/version>",
        "rounding": "exchange half-up 0.01"
      },
      "regime_version": "...",
      "st_state": "..."
    }
  ]
}
```

Consumer rules (`src/quanthus/p12_replay/derived_limit_rules.py`):

* rows key on `(security_code, session_date)` - the execution session;
* `source=native` carries the warehouse row verbatim; `source=derived` carries
  the derivation evidence verbatim.  The consumer NEVER derives prices itself -
  derivation ownership stays with P10;
* a security-day WITHOUT a row resolves `None` and the engine strict path keeps
  its `LIMIT_RULE_UNAVAILABLE` fail-closed behaviour; no-limit sessions (IPO
  windows, regime-free boards) are NOT silently priced - they carry no row or a
  named no-limit disposition decided before consumption;
* malformed rows (missing keys, unparseable money, duplicate keys) fail closed
  at load time - never silently skipped.

Engine consumption (round oct09 wiring + this round): `T+1` fills use the
warehouse same-version daily-bar OPEN price; a buy whose session open exceeds
the signed plan cap stays unfilled with `not_marketable/HIGH_OPEN_EXCEEDS_CAP`
carrying `session_open`/`limit` verbatim.  The open price itself comes from the
bar rows, not this artifact - the artifact carries `exec_open` only as provenance.

### 1.2 Actual P10 artifact state at the round date (named differences)

The D4 worker output exists at
`/Users/william/Documents/Codex/2026-11-30/quanthus-p10-724-launch-intervention/d4/worker/output/`
(`limits-ledger-v2.parquet` sha256 `49adc4e4…`, 187,793 rows; key-days subset
`limits-ledger-key-days.parquet` sha256 `3f61d364…`).  It is NOT in the draft
consumption shape - named differences, recorded per the dispatch:

1. **Carrier format**: parquet ledgers, not the draft JSON document.
2. **Key semantics**: rows carry `signal_date` + `execution_date` (the draft
   `session_date` maps to `execution_date`; `signal_date` is additional lineage).
3. **Schema fields**: `limit_source` covers the draft `source`; `upper_limit`/
   `lower_limit` cover the draft prices; `reference_price`/`reference_kind`/
   `reference_day`/`reasons`/`st_status`/`ipo_window`/`ex_date`/`native_*` carry
   the derivation evidence in a different arrangement than the draft `derivation`
   object; `native_present` is false throughout the window (pipeline writes NULL
   constants) so derivation is the only honest path in practice.
4. **No-limit honest buckets**: BSE rows have no warehouse regime baseline and
   are bucketed separately (not silently priced); IPO initial-listing windows
   carry no-limit semantics - neither maps to the draft numeric-limit row.
5. **Unknown rows**: ex-date reference prices honestly unknown for SSE/SZSE
   rows (factor tables end 2026-07/09; only BSE registry terms parsed) - these
   rows must NOT compose into consumable numeric limits.
6. **11-30 execution open honestly absent** until the 11-30 delivery lands.

Disposition per the dispatch: the actual-artifact adaptation is NOT part of
this round's approved scope - consumption of the real ledger waits for the
P10-side binding decision (shape conversion or contract revision) reported
through coordination.  The fixture-validated seam above stays the consumer
contract; the engine behavior (strict refusal + high-open no-fill) is fully
validated this round.

## 2. Coverage v2 consumption seam

### 2.1 Field-by-field comparison: P10 v2 signed artifact vs `p12.formal-coverage-input.v1`

Reference artifact: `D2-SIMULATION-COVERAGE-SIGNED.json` (schema
`quanthus.p10.724.d2-simulation-coverage.signed.v1`), per-day gzip record arrays
`coverage/coverage-<T>.json.gz`.  Verdict: **not byte-consumable** as a v1 input -
consumption composition is required, and per the dispatch it is built on the
P10-outward binding shape while the v1 consumer semantics stay byte-unchanged.

| v1 contract field | v2 source | mapping |
| --- | --- | --- |
| `signed_original.coverage_id` | signed envelope `coverage_id` | verbatim |
| `signed_original.signer` | envelope `signature.signer` | verbatim |
| `signed_original.signed_version` | envelope `signature.signed_version` | verbatim |
| `signed_original.original_sha256` | per-day gzip sha256 (envelope `frozen_p12_roster_projections.<T>.coverage.sha256` / `per_day_coverage_index`) | verbatim per day |
| `signed_original.original_location` | per-day gzip path | verbatim |
| method/version/purpose | envelope `method_and_version`, `purpose[]` | carried as additional `signed_original` keys (consumer ignores unknown keys; the parse layer is non-strict beyond the required four) |
| `batch_binding.batch_id` | envelope `batch_id`/coverage_id + T | composed per day |
| `batch_binding.market_date` | record `T` | verbatim; mixed-day files are corrupt input |
| `batch_binding.decision_cutoff` | purpose cutoff (T 21:30+08 replay; 22:30+08 for 11-27 per D3; daily configured 22:30+08) | run-time fact, not in v2 records - bound by the composing run-sheet |
| `batch_binding.pool_sha256` | envelope `pool.sha256` (roster.json) or the composed pool digest | verbatim when supplied |
| `batch_binding.h1.*` | envelope `accepted_h1_bindings.<T>` | verbatim per day |
| pool row `security_code` | record `code` | key rename |
| pool row `security_id`/`listing_id`/`venue_id` | same-named record keys | verbatim |
| window `scan_two_session` | `scan_state` + `scan_window` [T-1, T] | sessions list expands mechanically (two dates) |
| window `returns_61_session` | `returns_state` + `returns_window_edges` [start, T] | edge-compressed: expanded against the authoritative venue open sessions (P10 signed frozen calendar or the H1 envelope rows), then RE-VERIFIED by the consumer binding against the envelope calendar |
| window `events[]` | `scan_detail.events` / `returns_detail.events` | verbatim passthrough plus two additive aliases: `effective_date` mirrors `ex_date`; `source_publication_date` mirrors a valid ISO `notice_day` (the strictly-before-effective judgment stays in the consumption layer; minute clocks never synthesized) |
| window unknown causes | `scan_detail.problems[]`/`returns_detail.problems[]` typed entries + `reason` summary | verbatim into the v1 window `pending` object (`pending.problems[]` + `pending.missing`); the consumption detail now renders the typed causes verbatim instead of one opaque string |
| window `proven_at` | **ABSENT in v2** | explicit composer input: the composing authority supplies the evidence-derived clock it signs for; the composer never invents one and the derivation layer judges it against the decision cutoff |
| window `register_id` | **ABSENT in v2** | derived composition `<coverage_id>/<T>/<window>` naming the signed batch lineage |
| `in_consumable_roster=false` rows | roster-authority exclusion (warehouse-only rows outside the signed pool) | dropped from the composed pool; counted in `composition_stats` |
| `both_windows_covered`, `venue_mic` | informational | not consumed (the two-window states govern) |

### 2.2 Composition honesty rules

The composer (`coverage_admission.compose_v2_coverage_input`) fails closed on:
mixed-day record files, malformed window edges, returns end-edge not the market
date, missing venue calendar authority, duplicate security codes, non-consumable
state literals, and absent explicit `proven_at`.  It never fabricates clocks,
sessions, causes or terms.

### 2.3 Visibility/as-of discipline

v2 carries no per-day visibility clocks; per the consumption convention the
version selection is the registration layer's sidecar as-of selection over the
coverage-registration carrier (`quanthus.p12.726.coverage-registration.v1`)
anchored three-way by the authoritative publication receipt.  The composed v1
artifact bytes are what gets registered; the historical cutoff is declared per
usage (replay T 21:30 / smoke T 22:30) while the actual signing visibility
clocks ride the registration evidence verbatim - the two are NEVER conflated.

## 3. price_bound construction surfaces (item A disposition)

The T-close derivation lives in the feature projection
(`feature_adapter.compute_security_feature_facts`): `price_bound` derives as
`floor(close/tick)*tick` with `tick=0.01` per the P11 price-bound section;
sub-tick/missing/non-finite closes keep `None` and the plan excludes with the
real `feature_projection_invalid/price_bound` trigger.  The three construction
surfaces that previously hard-wired `price_bound=None`
(`identity.py` / `reader.py` / `history_input.py`) are untouched: they produce
the input rows, not the projection, and the derivation happens exactly once at
the projection seam the P11 text names.  `price_bound_basis` rides the seam
explanation with strategy/session/original/derived values verbatim.

Round: launch-wiring-dev1-r1.  These notes are consumption-contract drafts -
they do not authorize production consumption of real artifacts and do not
change any signed or shared contract.

## 4. Addendum (same round, supplemental input): real v3 artifact binding

Per the coordinator supplemental input (P10 owner return sha256 `ffe50c39`):
the accepted real artifacts are bound directly, no longer fixture-only.

### 4.1 Coverage v3-terms-fixed composition conformance

Real per-day gzip JSON record arrays compose through the production composer
with zero adaptation changes beyond the two named seam facts:

* **gzip carrier**: `load_v2_records` unpacks `.json.gz` transparently; the
  schema of the records is identical to the v2 shape plus the terms-fixed
  additions (`terms` as a b10-verbatim JSON string, `terms_present`,
  `terms_undetermined`).
* **terms unpacking**: the consumption layer reads typed keys at the event
  level, so the composer unpacks the verbatim terms string onto event-level
  keys it does not already carry (`cash_dividend_per_share_gross`,
  `bonus_share_ratio`, `transfer_share_ratio`, currency/unit provenance keys);
  an unparseable terms string on a verified event fails closed.

Conformance evidence (`evidence/real-artifact-binding-probe.json`, 32/32 PASS):

| day | gzip sha256 | pool after roster filter | roster-excluded | both-windows | unknown union | contiguous expansion |
| --- | --- | --- | --- | --- | --- | --- |
| 2026-11-17 | dd7e0c14 | 5,189 | 38 | 4,926 | 263 | yes (61 sessions) |
| 2026-11-18 | ffbfc598 | 5,189 | 38 | 4,926 | 263 | yes |
| 2026-11-27 | 2b089d09 | 5,191 | 36 | 4,906 | 285 | yes |

All three match the signed totals in the owner return verbatim.  One honest
artifact exception: security 300176 carries a `terms_knowable=false` event
whose notice day is not strictly before the ex date - this is the artifact's
own named unknown family (35 such security-days per the owner return), not an
ordering violation; it isolates as unknown coverage by contract.

### 4.2 Limit ledger v3 binding

The v3 parquet ledger (`limits-ledger-v3.parquet` sha256 c96e0ab9, key-days
sha256 0ebf13e2) binds through `load_v3_limit_ledger` with the mechanical
mappings recorded in the module header.  The v3 ledger carries **no explicit
limit_ratio** - it is recovered by arithmetic re-expression of the artifact's
own final prices `(upper-lower)/(2*reference)` quantized to 0.01; rows that
cannot honestly recover are skipped and counted, never recomputed.  BSE rows
are absent from the input per the artifact's own coverage declaration and
resolve None like any absent security-day.  `exec_open`/`open_price_status`
are provenance-only; fills consume the same-version warehouse bar rows.

Engine-level acceptance families on the real provider (probe evidence):

1. derived-limit fill: real row 002671/11-19 fills at the warehouse open 3.53,
   fill receipt carries `limit_rule_source=provider-derived`,
   `limit_rule_upper=3.87` and the verbatim derivation labels;
2. absent security-day (999999): strict refusal `LIMIT_RULE_UNAVAILABLE`,
   never a fallback amplitude;
3. D4 high-open: cap 3.40 vs real open 3.53 stays unfilled with
   `HIGH_OPEN_EXCEEDS_CAP` carrying session_open/limit verbatim.

Fixture-level matrices (synthetic parquet/JSON) pin the loader fail-closed
families: missing columns, duplicate keys, unknown source literals, unpriced
rows skip-counted, malformed money, absent references.

### 4.3 What remains P10-side before live consumption

* the registration carrier (`quanthus.p12.726.coverage-registration.v1`)
  must pin the COMPOSED v1 artifact bytes per day with honest visibility
  evidence - per the run-sheet lineage, visibility and proven clocks ride
  the registration layer while the composer reads the artifact's declared
  cutoff semantics;
* the per-window `proven_at` is an explicit composer input bound to the
  artifact's declared decision cutoff (the P10-signed batch declares its
  content usable-for-decision at the historical cutoff per its cutoff_rule;
  the real signing/visibility clocks ride the registration evidence
  separately - the two are never conflated);
* the actual v3 ledger keys on execution_date (T+1): consumer run-sheets
  bind signal-day candidates to the execution-day rows by the venue calendar.

Round note: none of this authorizes production consumption; it fixes the
consumption seam shape validated by the round fixtures and the read-only
real-artifact probe.

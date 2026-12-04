# astock channel capability registry (template)

| Field | Value |
| --- | --- |
| Design status | template, long-term maintained |
| Scope | All astock-adjacent channels/vendors, current and future |
| Owner | P10 data line, astock subproject ([P10-DATA-SUPPLY-005 / #587](https://github.com/rv198-star/Quanthus/issues/587)) |
| Update cadence | Add-only; updated whenever a work item touches a channel with real evidence for the first time |
| Non-goal | A complete upfront classification of every vendor/channel astock may ever absorb |
| First populated under | P10-DATA-SUPPLY-006 / #789 (astock 0.9.11) |

## Why this exists

astock's vendor/channel set is large and still growing: Cboe, ECB, EIA, Finnhub and Alpha Vantage are the newest additions, on top of the existing `wind` / `tushare` / `choice_mx` / `ifind` / `tdx` / `tickflow` / `huggingface` keyed lanes and the akshare probe set (`lane.china.shibor`, `lane.consumer_confidence`, `lane.gold.*`, `lane.bond_yield_curve`, plus the `quotes:tencent/sina/eastmoney` probes). Nobody currently holds the business knowledge to pre-classify all of it into a complete category schema, and guessing one up front risks the same kind of hidden-identity mistake already seen with `USD/CNY` vs `USD/CNH`, or Cboe's official VIX settlement vs. a real-time quote under the same nickname. This registry records only what has been verified by a real test or confirmed end-to-end against official documentation -- never a forecast of what a vendor probably supports.

## Tiering rule

Exactly three tiers; promotion happens only on real evidence, never by analogy to a sibling vendor:

- **Tier 1 -- Verified.** A real call has succeeded, or a shadow-observation record exists, and the raw response was hashed. Field names, auth requirement, update cadence/lag, and quirks are first-hand observed facts.
- **Tier 2 -- Documented, not verified.** Official documentation has been read and the interface shape (protocol, auth model, parameter pattern) is known, but no end-to-end call has succeeded yet.
- **Tier 3 -- Unregistered.** A key/account exists in `vendor-keys.json`, or the vendor appears in a probe script, but no field-level contract has been recorded. Staying in Tier 3 indefinitely is a correct, honest state, not technical debt, and must not be filled in speculatively.

## Entry schema

| Column | Meaning |
| --- | --- |
| Channel ID | Stable id, e.g. `cboe.vix.daily`, `eia.wti.cushing.spot` |
| Business category | Assigned only when an actual comparison/placeholder need exists (currently: VIX, FX, WTI-spot); otherwise "unclassified" |
| Access method | REST / SDMX / web CSV download / MCP / other |
| Auth | None / API key / MCP token, and where it lives in `vendor-keys.json` |
| Update cadence / lag | e.g. daily official settlement, ~1 day lag, holiday behavior |
| Identity | `official_settlement` / `realtime_quote` / `derived_daily` / `proxy` -- distinguishes channels that look like the same metric but are not interchangeable |
| Known quirks | Rate limits, ToS restrictions, holiday/missing-value handling, documented vs. observed discrepancies |
| Tier | 1 / 2 / 3 |
| Last verified | Date of the most recent real test behind this row |
| Evidence | Raw response hash, probe log path, or doc URL |

## Current snapshot (first population, 0.9.11)

### Tier 1 -- Verified

| Channel ID | Business category | Access method | Auth | Update cadence / lag | Identity | Known quirks | Evidence |
| --- | --- | --- | --- | --- | --- | --- | --- |
| cboe.vix.daily | VIX | Web CSV download, not a parameterized REST API | None | Daily official settlement | official_settlement | Different failure mode than a keyed REST source -- treat as fetch-and-parse | Attach raw CSV hash / probe log path when the 0.9.11 ingest lands |
| eia.wti.cushing.spot | WTI / crude spot | REST, series `RWTC` | API key | Daily | official_settlement | Holiday days are simply absent from the response -- no record, no placeholder | Attach raw response hash / probe log path when the 0.9.11 ingest lands |
| finnhub (quote, placeholder) | VIX (placeholder only) | REST | API key | Real-time quote | realtime_quote | A point-in-time snapshot, not an end-of-day settlement -- must not be read as equivalent to Cboe's official VIX | Attach raw response hash / probe log path when the 0.9.11 ingest lands |
| alphavantage (FX_DAILY, WTI, FX realtime) | FX, WTI (placeholder only) | REST | API key | FX_DAILY ~1 day lag; WTI daily ~1-3 day lag | realtime_quote (FX current rate) / derived_daily (FX_DAILY, WTI) | Holiday/missing days return a literal `.` placeholder value -- different from EIA's "day simply absent" | Attach raw response hash / probe log path when the 0.9.11 ingest lands |

### Tier 2 -- Documented, not verified

| Channel ID | Business category | Access method | Auth | Known so far | Open item |
| --- | --- | --- | --- | --- | --- |
| ecb.reference_fx.daily | FX | SDMX 2.1, confirmed from official docs | TBD | Standard interface shape confirmed | Exact series code / parameter set not yet run end-to-end -- complete before promoting to Tier 1 |

### Tier 3 -- Deliberately blank

These already have an account/key in `vendor-keys.json`, or appear in a CN02 probe script, but have no recorded field-level contract. Leaving them blank is intentional:

- `choice_mx`
- `ifind`
- `wind` (MCP side specifically; its REST/account side is a separate matter)
- `tdx`
- `huggingface`
- `tushare`
- `tickflow` (field-contract level, beyond the existing "ok" probe status)
- akshare probes (`lane.china.shibor`, `lane.consumer_confidence`, `lane.gold.*`, `lane.bond_yield_curve`) -- currently probing `failed`, which is itself recorded, not an unknown

## Maintenance rule

Whichever work item is first to touch a channel with a real test owns updating this document in the same change -- there is no dedicated "registry maintenance" task. A row only moves to a higher tier on the strength of the evidence attached to that change (hash, log path, or a confirmed doc citation), never by inference from a similar vendor already in that tier.

# astock 0.9.11 -- channel capability registry and placeholder-source integration

| Field | Value |
| --- | --- |
| Work item | P10-DATA-SUPPLY-006 / #789 |
| Depends on | [P10-DATA-SUPPLY-005 / #587](https://github.com/rv198-star/Quanthus/issues/587) |
| Parent | [Permanent P10 data line](../design/lld/12-permanent-data-line.md) |
| Registry | [astock channel capability registry](../design/astock-channel-capability-registry.md) |
| Owner direction | 2026-12-04/05: astock may absorb Finnhub/Alpha Vantage as data-gap-filling placeholder channels, reversing the earlier sentiment/finance strict-separation decision; internal interface unification is limited to Option A (explicit/static routing, no runtime automatic cross-vendor failover); the internal (non-network) interface layer is pulled forward into 0.9.11, the network-facing HTTP API/Docker/deployment switch remains a 1.0 GA gate |

## Background

0.9.11 originally scoped three new official channels -- Cboe (VIX), ECB (FX), EIA (WTI) -- plus an optional transport retry layer, with HTTP API/Docker/deployment work explicitly deferred to 1.0 pending the rights/identity/settlement-clock/PIT gates a network-facing service requires. Two decisions were added on top of that original scope and are now part of 0.9.11:

1. Finnhub and Alpha Vantage are absorbed into astock as independent, non-replacing placeholder channels for the same three categories (VIX, FX, WTI), to fill gaps the three official channels cannot cover (USD/CNH vs. ECB's derived USD/CNY; Finnhub's real-time quote vs. the official channels' daily settlement).
2. A business-category unified call interface is introduced for exactly these three categories, under explicit/static routing only (Option A) -- never a runtime-automatic failover (Option B), which was explicitly rejected (see Risks below).

## In scope for 0.9.11

1. **Cboe VIX / ECB FX / EIA WTI** -- the three official channels already planned. ECB is Tier 2 (SDMX 2.1 shape confirmed, series code not yet run end-to-end); Cboe and EIA have a recorded access pattern pending raw-evidence capture.
2. **Finnhub + Alpha Vantage as placeholder channels** -- registered in `vendor-keys.json` under the existing keyed-vendor-lane pattern (same shape as `wind`/`tushare`/`choice_mx`), `criticality: optional`. Each entry's data contract must carry an explicit `source_scope` (`official_settlement` / `realtime_quote` / `derived_daily` / `proxy`) so no downstream consumer can mistake a placeholder quote for the official settlement value it is standing next to.
3. **Business-category unified interface (Option A)** -- scoped to exactly three categories: VIX, FX, WTI-spot. Callers pass an explicit channel identifier or read a static routing config; there is no runtime logic that decides on its own to switch from one vendor to another. This folds into the transport-retry-layer work already planned for 0.9.11 -- it is not a separate work item.
4. **astock channel capability registry** -- first population of the Tier 1/2/3 registry (see linked design doc) covering the five channels above plus the already-running CN02 probe set. Add-only; the full astock vendor universe (wind/tushare/choice_mx/ifind/tdx/tickflow/huggingface, the akshare probe set) stays Tier 3 "deliberately blank" until a future work item touches each with real evidence.
5. **Pre-defined instability threshold** -- the existing 0.9.11 integration-order step ("each source needs at least 3 of 7 shadow-observation days successful") is the sole, pre-committed quantitative basis for ever deciding a channel is "unstable." No channel may be judged unstable by subjective impression.

## Explicitly out of scope

- **Automatic runtime cross-vendor failover (Option B).** Rejected because: (a) same-looking metrics from different vendors are frequently not the same identity (official settlement vs. real-time quote; onshore vs. offshore FX) and an automatic switch silently changes that identity without a record; (b) it masks a genuine source outage instead of surfacing it, contradicting the project's "missing/invalid data blocks and alerts, never silently patched over" invariant; (c) it breaks the audit trail for which vendor actually produced a given day's number; (d) "is this substitute acceptable for this consumer" is a business judgment, not something safe to hand to an unattended runtime rule; (e) it can silently burn a free-tier vendor's rate limit/quota meant for a different purpose. If a channel is later promoted to "default" after failing the shadow-observation threshold, that promotion is a deliberate, human-approved action that must explicitly relabel the data's `source_scope` -- never a silent same-field substitution.
- **HTTP API, Docker service, production deployment switch.** These remain the 1.0 GA gate (new rights, service identity, settlement clock, PIT contract). Only the internal (non-network, no open port) interface-unification layer described above is pulled into 0.9.11.
- **Full classification of the entire astock vendor universe.** Not attempted in this work item. The registry is explicitly add-only and leaves untouched vendors at Tier 3.

## Task breakdown

1. Finish the ECB SDMX series-code/parameter run and attach the raw-response evidence; promote `ecb.reference_fx.daily` from Tier 2 to Tier 1 in the registry.
2. Attach raw-response hash / probe-log evidence for Cboe, EIA, Finnhub, and Alpha Vantage to the registry (currently placeholder "attach when ingest lands" rows).
3. Add Finnhub and Alpha Vantage entries to `vendor-keys.json` following the existing keyed-vendor-lane shape, `criticality: optional`.
4. Define the minimal field set for the VIX / FX / WTI-spot business categories: `source_scope`, `as_of`, `unit`, `raw_sha`, plus the instrument/topic tag. Record it in the registry's entry schema section if it needs to diverge from the generic columns there.
5. Implement the Option A unified call interface for these three categories only -- explicit/static routing, no auto-failover -- folded into the existing transport-retry-layer task.
6. Run the 7-day shadow observation for Cboe/ECB/EIA against the existing >=3/7-day-success threshold before any production admission.
7. If a channel fails that threshold, bring a human decision on promoting Finnhub/Alpha Vantage to "default" for that category, with an explicit `source_scope` relabel -- do not silently substitute the field.
8. Keep the registry doc updated in the same change as any of the above -- do not defer it to a follow-up cleanup task.

## Acceptance criteria

- Registry doc shows all five new channels with a Tier assignment backed by real evidence (not "likely works").
- `vendor-keys.json` carries Finnhub and Alpha Vantage with `criticality: optional`, following the existing schema.
- The business-category interface demonstrably performs explicit/static routing only; no code path auto-switches vendors at runtime.
- Shadow-observation results for Cboe/ECB/EIA are recorded against the pre-defined >=3/7 threshold before any production admission decision.
- Production cron, `CURRENT`, sealed results and outbound mail remain unchanged -- this work item does not touch them.

## References

- [astock channel capability registry](../design/astock-channel-capability-registry.md)
- [Independent astock source subproject](../design/astock-subproject.md)
- [P10 supplementary-source qualification -- 2026-10-29](p10-source-supply-20261029.md)
- [Permanent P10 data line](../design/lld/12-permanent-data-line.md)

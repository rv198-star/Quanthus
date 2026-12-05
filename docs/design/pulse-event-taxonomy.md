# Pulse 事件与行业分类

**Design status:** approved for Pulse shadow review

**Delivery gate:** open for isolated classification, production routing remains a P11 decision

Pulse uses stable sector id `digital_assets`. It is a competing direction in the 5+1 card and only enters when event materiality makes it a leading candidate.

## `digital_assets`

Keywords cover BTC/Bitcoin, ETH/Ethereum, cryptoassets, stablecoins, USDT/USDC, custody, wallets, mining, blockchain and on-chain infrastructure. Exchange risk, quantum cryptography, encryption and AI security become digital-asset tags when an asset anchor is present. A standalone FX exchange-rate or generic encryption article stays in its own broader cluster. The classifier retains source facts and adds tags after acquisition.

Event types include:

- `price_shock`
- `liquidation`
- `regulatory`
- `exchange_risk`
- `custody_infrastructure_incident`
- `stablecoin_risk`
- `quantum_cryptography`
- `ai_security`

Market indicators are `BTCUSD`, `ETHUSD`, `CRYPTO_TOTAL` and `STABLECOIN`. Records expose `sector`, `event_types`, `market_indicators`, `event_link_role` and `event_cluster_keys`.

## Event-cluster roles

The minimum cluster chain is `official_announcement -> industry_reporting -> market_reaction`. `event_link_role` records the observed role for a record, while `event_cluster_keys` preserve shared topics such as `digital_assets`, `quantum_cryptography` and `ai_security`.

The December 4 CNBC Bitcoin article is a `market_reaction` sample. Its page title and description are retained as `source_page_title` and `source_page_description`, with a separate page response SHA. The article keeps the official qualifier that current AI advances do not constitute an immediate and widespread threat while linking the warning to post-quantum migration.

## Acceptance samples and gaps

| Sample | Expected classification | Evidence status |
| --- | --- | --- |
| Bitcoin reaction to post-quantum and AI security warning | `digital_assets`, `price_shock`, `quantum_cryptography`, `ai_security`, `market_reaction` | CNBC page metadata plus Finnhub article response |
| BTC and ETH ordinary price/background item | `digital_assets` with `BTCUSD` or `ETHUSD` | Pulse classifier fixture |
| Stablecoin depeg or reserve incident | `stablecoin_risk`, `STABLECOIN` | Pulse classifier fixture, source availability remains provider-dependent |
| Exchange or custody outage/hack | `exchange_risk` or `custody_infrastructure_incident` | Pulse classifier fixture, source availability remains provider-dependent |
| December 2 NSA/CISA/ONCD announcement and technology-company response | `quantum_cryptography` plus `ai_security`, with `official_announcement` and `industry_reporting` roles | White House official HTML/PDF and Anthropic official response now available. Anthropic page currently names Amazon, Anthropic, Apple, Cloudflare, Google, Meta, Microsoft, OpenAI and Oracle, so the observed set is recorded as nine names rather than forcing an eight-name count |
| MiniMax M4 release | technology/industry event with provider-specific title/body evidence | MiniMax Investor Relations and official blog pages now available in the official-source probe |

Pulse does not add a dedicated digital-asset collector. Finnhub, page metadata enrichment, Alpha Vantage, TickFlow and existing news channels remain the source paths. Missing official or company-first-party evidence stays explicit in the record and does not become a market label.

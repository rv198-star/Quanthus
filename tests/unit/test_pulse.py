import io
import json
import threading
import zipfile
from pathlib import Path
from urllib.request import urlopen

from quanthus.pulse import (
    FetchResult,
    PulseService,
    _PulseHTTPServer,
    assign_event_eligibility,
    classify_record,
    collect_official_sources,
    collect_tickflow,
    deduplicate_finnhub_news,
    filter_finnhub_news_window,
    parse_alpha_currency_exchange,
    parse_alpha_fx_daily,
    parse_alpha_wti,
    parse_finnhub_news,
    parse_finnhub_quote,
    parse_fred,
    parse_gdelt,
    parse_page_metadata,
    parse_page_text,
    parse_rss,
    resolve_job_output,
    run,
)


def test_parsers_keep_source_clocks_and_hashes():
    gdelt_body = json.dumps(
        {
            "articles": [
                {
                    "url": "https://example.test/quantum",
                    "title": "Post-quantum migration",
                    "seendate": "20261204103000",
                    "domain": "example.test",
                    "language": "English",
                    "sourcecountry": "US",
                }
            ]
        }
    ).encode()
    gdelt = parse_gdelt(
        FetchResult("gdelt", 200, gdelt_body),
        received_at="2026-12-04T11:00:00+00:00",
        knowledge_cutoff="20261204110000",
        query="quantum",
    )
    assert gdelt[0]["source_first_seen_at"] == "2026-12-04T10:30:00+00:00"
    assert gdelt[0]["source_published_at"] is None
    assert len(gdelt[0]["raw_response_sha"]) == 64

    fred = parse_fred(
        FetchResult("fred", 200, b"DATE,DGS10,VIXCLS\n2026-12-03,4.2,18.1\n"),
        received_at="2026-12-04T11:00:00+00:00",
        knowledge_cutoff="20261204110000",
    )
    assert {row["series"] for row in fred} == {"DGS10", "VIXCLS"}
    assert all(row["as_of"] == "2026-12-03" for row in fred)

    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.writestr("daily.csv", "DATE,DGS10\n2026-12-03,4.2\n")
    fred_zip = parse_fred(
        FetchResult("fred", 200, zipped.getvalue()),
        received_at="2026-12-04T11:00:00+00:00",
        knowledge_cutoff="20261204110000",
    )
    assert fred_zip[0]["series"] == "DGS10"

    fred_new_header = parse_fred(
        FetchResult("fred", 200, b"observation_date,DGS10\n2026-12-03,4.2\n"),
        received_at="2026-12-04T11:00:00+00:00",
        knowledge_cutoff="20261204110000",
        start_date="2026-12-03",
        end_date="2026-12-03",
    )
    assert fred_new_header[0]["as_of"] == "2026-12-03"
    assert {row["series"] for row in fred_new_header} == {"DGS10"}

    filtered = parse_fred(
        FetchResult(
            "fred",
            200,
            b"DATE,DGS10\n2026-12-02,4.1\n2026-12-03,4.2\n2026-12-04,4.3\n",
        ),
        received_at="2026-12-04T11:00:00+00:00",
        knowledge_cutoff="20261204110000",
        start_date="2026-12-03",
        end_date="2026-12-03",
    )
    assert [row["as_of"] for row in filtered] == ["2026-12-03"]

    rss = parse_rss(
        FetchResult(
            "rss",
            200,
            b"<rss><channel><item><title>AI market</title><description>body</description>"
            b"<link>https://example.test/ai</link>"
            b"<pubDate>Fri, 04 Dec 2026 08:17:00 +0800</pubDate>"
            b"</item></channel></rss>",
        ),
        received_at="2026-12-04T11:00:00+00:00",
        knowledge_cutoff="20261204110000",
        source="marketwatch-rss",
    )
    assert rss[0]["title"] == "AI market"
    assert rss[0]["source_published_at"].endswith("+08:00")

    tickflow, statuses = collect_tickflow(
        ["AAPL.US"],
        endpoint="https://example.test/klines",
        period="1d",
        count=5,
        received_at="2026-12-04T11:00:00+00:00",
        knowledge_cutoff="20261204110000",
        fetcher=lambda url: FetchResult(
            url,
            200,
            b'{"data":{"timestamp":[1795708800000],"open":[1],"high":[2],"low":[0],"close":[1.5],"volume":[3],"amount":[4]}}',
        ),
    )
    assert tickflow[0]["instrument_type"] == "US_equity_proxy"
    assert statuses[0]["records"] == 1


def test_run_isolates_optional_yfinance_and_astock(tmp_path, monkeypatch):
    config = json.loads(Path("config/pipelines/pulse.v1.json").read_text())
    config["official_sources"]["sources"] = [
        {
            "name": "official",
            "url": "https://official.test/joint",
            "source_identity": "official:test",
            "event_link_role": "official_announcement",
        }
    ]
    config.pop("finnhub")
    config.pop("alpha_vantage")
    config["market"]["symbols"] = []
    config["tickflow"]["symbols"] = []
    snapshot = tmp_path / "astock.json"
    snapshot.write_text(json.dumps({"records": [{"symbol": "AAPL", "as_of": "2026-12-03"}]}))
    config["astock_snapshot"] = str(snapshot)

    def fake_fetch(url):
        if "official.test" in url:
            return FetchResult(
                url,
                200,
                b"<html><head><title>Joint cryptographic statement</title></head>"
                b"<body>Post-quantum cryptography</body></html>",
            )
        series = url.split("id=")[1].split("&", 1)[0]
        return FetchResult(url, 200, f"DATE,{series}\n2026-12-04,4.2\n".encode())

    result = run(
        config,
        tmp_path / "out",
        since="20261204000000",
        until="20261204160000",
        fetcher=fake_fetch,
        clock=lambda: "2026-12-04T16:00:00+00:00",
    )
    assert result["status"] == "RUN_COMPLETE"
    assert result["production_mutation"] is False
    rows = (tmp_path / "out" / "RECORDS.jsonl").read_text().splitlines()
    assert len(rows) == 5
    assert {json.loads(row)["source"] for row in rows} == {"astock", "fred", "official_web"}


def test_pulse_provider_parsers_preserve_source_identity_and_nulls():
    received = "2026-12-05T10:00:00+00:00"
    cutoff = "20261205100000"
    news = parse_finnhub_news(
        FetchResult(
            "https://finnhub.io/api/v1/news",
            200,
            json.dumps(
                [{"id": 1, "headline": "AI", "summary": "body", "datetime": 1796463279}]
            ).encode(),
        ),
        received_at=received,
        knowledge_cutoff=cutoff,
        category="general",
    )
    assert news[0]["source_identity"] == "finnhub:news?category=general"
    quote = parse_finnhub_quote(
        FetchResult("https://finnhub.io/api/v1/quote", 200, b'{"c": 1.2, "t": 1796504400}'),
        received_at=received,
        knowledge_cutoff=cutoff,
        symbol="SPY",
    )
    assert quote[0]["instrument_type"] == "equity"
    assert quote[0]["as_of"] == "2026-12-05T21:00:00+00:00"
    assert quote[0]["received_at"] == received
    currency = parse_alpha_currency_exchange(
        FetchResult(
            "https://www.alphavantage.co/query",
            200,
            b'{"Realtime Currency Exchange Rate":{"4. To Currency Name":"United States Dollar"}}',
        ),
        received_at=received,
        knowledge_cutoff=cutoff,
    )
    assert currency[0]["symbol"] == "EURUSD"
    daily = parse_alpha_fx_daily(
        FetchResult(
            "https://www.alphavantage.co/query",
            200,
            b'{"Time Series FX (Daily)":{"2026-12-04":{"4. close":"1.08"}}}',
        ),
        received_at=received,
        knowledge_cutoff=cutoff,
    )
    assert daily[0]["as_of"] == "2026-12-04"
    wti = parse_alpha_wti(
        FetchResult(
            "https://www.alphavantage.co/query",
            200,
            b'{"data":[{"date":"2026-12-04","value":"."}]}',
        ),
        received_at=received,
        knowledge_cutoff=cutoff,
    )
    assert wti[0]["values"]["value"] is None
    assert wti[0]["status"] == "OK_NULL_VALUE"
    page = parse_page_metadata(
        FetchResult(
            "https://example.test/article",
            200,
            b"<html><head><title>fallback</title>"
            b'<meta property="og:title" content="Bitcoin quantum fears">'
            b'<meta property="og:description" '
            b'content="Immediate and widespread threat is not present."></head></html>',
        )
    )
    assert page["source_page_title"] == "Bitcoin quantum fears"
    assert "Immediate" in page["source_page_description"]
    assert "Bitcoin quantum fears" in parse_page_text(
        FetchResult(
            "https://example.test/article",
            200,
            b"<html><script>ignore()</script><article>Bitcoin quantum fears</article>",
        )
    )


def test_finnhub_window_filter_rejects_event_time_and_keeps_missing_clock():
    accepted, rejected = filter_finnhub_news_window(
        [
            {
                "source": "finnhub",
                "source_scope": "global_news",
                "source_published_at": "2026-12-05T00:00:00+00:00",
                "title": "before",
            },
            {
                "source": "finnhub",
                "source_scope": "global_news",
                "source_published_at": "2026-12-05T01:00:00+00:00",
                "title": "inside",
            },
            {
                "source": "finnhub",
                "source_scope": "global_news",
                "source_published_at": "2026-12-05T02:00:01+00:00",
                "title": "after",
            },
            {
                "source": "finnhub",
                "source_scope": "global_news",
                "source_published_at": None,
                "event_time_status": "MISSING",
                "title": "unknown",
            },
        ],
        window_start="20261205000000",
        window_end="20261205020000",
    )
    assert [row["title"] for row in accepted] == ["inside", "unknown"]
    assert {row["rejection_reason"] for row in rejected} == {"BEFORE_WINDOW", "AFTER_WINDOW"}


def test_event_eligibility_separates_current_background_and_market():
    records = assign_event_eligibility(
        [
            {
                "source": "finnhub",
                "source_scope": "global_news",
                "source_published_at": "2026-12-05T19:30:00+00:00",
            },
            {
                "source": "official_web",
                "source_scope": "official_policy",
                "source_published_at": "2026-12-05T18:00:00+00:00",
            },
            {"source": "finnhub", "source_scope": "market_background"},
            {
                "source": "finnhub",
                "source_scope": "global_news",
                "source_published_at": None,
            },
        ],
        window_start="20261205190000",
        window_end="20261205200000",
    )
    assert [row["event_eligibility"] for row in records] == [
        "CURRENT_WINDOW",
        "BACKGROUND",
        "MARKET_BACKGROUND",
        "OUT_OF_WINDOW",
    ]


def test_finnhub_dedup_retains_raw_shas_and_duplicate_sidecar():
    first = {
        "source": "finnhub",
        "source_scope": "global_news",
        "article_id": 7,
        "title": "same",
        "body": "body",
        "url": "https://example.test/same?utm_source=x",
        "raw_response_sha": "a" * 64,
        "source_first_seen_at": "2026-12-05T01:00:00+00:00",
    }
    second = {
        **first,
        "raw_response_sha": "b" * 64,
        "source_first_seen_at": "2026-12-05T01:01:00+00:00",
    }
    unique, duplicates = deduplicate_finnhub_news([first, second])
    assert len(unique) == 1
    assert unique[0]["raw_response_shas"] == ["a" * 64, "b" * 64]
    assert duplicates[0]["duplicate_of"] == unique[0]["dedup_key"]

    url_first = {**first, "article_id": 8, "url": "https://example.test/url?utm_source=a"}
    url_second = {**first, "article_id": 9, "url": "https://example.test/url?utm_medium=b"}
    hash_first = {**first, "article_id": 10, "url": None, "body": "hash"}
    hash_second = {**first, "article_id": 11, "url": None, "body": "hash"}
    unique, duplicates = deduplicate_finnhub_news([url_first, url_second, hash_first, hash_second])
    assert len(unique) == 2
    assert len(duplicates) == 2
    assert all(row["duplicate_of"].startswith("finnhub:") for row in duplicates)


def test_official_sources_preserve_first_party_identity_and_role():
    config = {
        "official_sources": {
            "request_interval_seconds": 0,
            "sources": [
                {
                    "name": "whitehouse_joint",
                    "url": "https://whitehouse.test/joint",
                    "source_identity": "official:ONCD+NSA+CISA",
                    "event_link_role": "official_announcement",
                }
            ],
        }
    }
    records, statuses = collect_official_sources(
        config,
        received_at="2026-12-05T13:00:00+00:00",
        knowledge_cutoff="20261205130000",
        fetcher=lambda url: FetchResult(
            url,
            200,
            b"<html><head><title>Joint cryptographic statement</title>"
            b'<meta property="article:published_time" content="2026-12-02T16:01:42Z">'
            b"</head><body>Recent AI advances do not present an immediate and widespread threat."
            b" Accelerate post-quantum cryptography migration.</body></html>",
        ),
        sleep=lambda _: None,
    )
    record = classify_record(
        records[0],
        {"sectors": {"digital_assets": {"keywords": ["quantum"]}}},
    )
    assert statuses[0]["status_code"] == 200
    assert record["source_identity"] == "official:ONCD+NSA+CISA"
    assert record["source_published_at"] == "2026-12-02T16:01:42Z"
    assert record["event_link_role"] == "official_announcement"
    assert record["event_cluster_keys"] == ["ai_security", "quantum_cryptography"]


def test_digital_asset_taxonomy_preserves_market_reaction_and_cluster():
    taxonomy = {
        "sectors": {
            "digital_assets": {
                "keywords": ["bitcoin", "eth", "stablecoin", "exchange", "quantum"],
            }
        }
    }
    btc = classify_record(
        {
            "title": "Bitcoin drops on quantum fears",
            "body": "The NSA warning does not pose an immediate and widespread threat.",
            "url": "https://example.test/bitcoin-quantum",
        },
        taxonomy,
    )
    assert btc["sector"] == "digital_assets"
    assert btc["event_link_role"] == "market_reaction"
    assert "quantum_cryptography" in btc["event_types"]
    assert btc["event_cluster_keys"] == ["digital_assets", "quantum_cryptography"]
    stablecoin = classify_record(
        {"title": "Stablecoin depeg at exchange custody provider"}, taxonomy
    )
    assert "stablecoin_risk" in stablecoin["event_types"]
    assert "exchange_risk" in stablecoin["event_types"]
    assert "custody_infrastructure_incident" in stablecoin["event_types"]
    eth = classify_record({"title": "ETH network upgrade"}, taxonomy)
    assert eth["market_indicators"] == ["ETHUSD"]


def test_pulse_paths_and_http_readiness(tmp_path):
    config_path = tmp_path / "pulse.json"
    config_path.write_text(json.dumps({"schema": "pulse.v1", "finnhub": {}, "alpha_vantage": {}}))
    secrets_path = tmp_path / "vendor-keys.json"
    secrets_path.write_text(json.dumps({"providers": {"finnhub": {"key": "x"}}}))
    service = PulseService(config_path=config_path, secrets_path=secrets_path, work_root=tmp_path)
    status, payload = service.readiness()
    assert status == 200
    assert payload["providers"] == {"finnhub": True, "alpha_vantage": False}
    assert resolve_job_output("job-1", tmp_path) == tmp_path / "job-1"


def test_run_uses_shared_secrets_for_finnhub_and_alpha(tmp_path):
    config = {
        "schema": "pulse.v1",
        "finnhub": {"endpoint": "https://finnhub.test/api/v1", "request_interval_seconds": 8},
        "alpha_vantage": {
            "endpoint": "https://alpha.test/query",
            "request_interval_seconds": 8,
        },
        "market": {"symbols": []},
        "tickflow": {"symbols": []},
    }
    secrets = tmp_path / "vendor-keys.json"
    secrets.write_text(
        json.dumps({"providers": {"finnhub": {"key": "f-key"}, "alpha_vantage": {"key": "a-key"}}})
    )

    def fake_fetch(url):
        if "finnhub.test" in url and "/news" in url:
            return FetchResult(url, 200, b'[{"headline":"AI","datetime":1796463279}]')
        if "finnhub.test" in url:
            return FetchResult(url, 200, b'{"c": 1.2}')
        if "CURRENCY_EXCHANGE_RATE" in url:
            return FetchResult(
                url,
                200,
                b'{"Realtime Currency Exchange Rate":{"6. Last Refreshed":"2026-12-05 10:00:00"}}',
            )
        if "FX_DAILY" in url:
            return FetchResult(
                url,
                200,
                b'{"Time Series FX (Daily)":{"2026-12-04":{"4. close":"1.08"}}}',
            )
        return FetchResult(url, 200, b'{"data":[{"date":"2026-12-04","value":"."}]}')

    result = run(
        config,
        tmp_path / "pulse-job",
        since="20261205000000",
        until="20261205100000",
        secrets_path=secrets,
        fetcher=fake_fetch,
        sleep=lambda _seconds: None,
    )
    assert result["status"] == "RUN_COMPLETE"
    assert result["record_count"] == 5
    provider_status = [
        status
        for status in result["source_status"]
        if status.get("source") in {"finnhub", "alpha_vantage"}
    ]
    assert all(status["status_code"] == 200 for status in provider_status)
    manifest = (tmp_path / "pulse-job" / "RUN-MANIFEST.json").read_text()
    assert "f-key" not in manifest
    assert "a-key" not in manifest


def test_pulse_http_health_and_ready(tmp_path):
    config_path = tmp_path / "pulse.json"
    config_path.write_text(json.dumps({"schema": "pulse.v1", "finnhub": {}, "alpha_vantage": {}}))
    secrets_path = tmp_path / "vendor-keys.json"
    secrets_path.write_text(json.dumps({"providers": {"finnhub": {"key": "x"}}}))
    service = PulseService(config_path=config_path, secrets_path=secrets_path, work_root=tmp_path)
    server = _PulseHTTPServer(("127.0.0.1", 0), service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}"
        with urlopen(base + "/health") as response:
            assert json.load(response)["status"] == "healthy"
        with urlopen(base + "/ready") as response:
            assert json.load(response)["schema"] == "pulse.v1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

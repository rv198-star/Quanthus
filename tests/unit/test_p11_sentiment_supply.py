import io
import json
import zipfile
from pathlib import Path

from quanthus.p11_sentiment_supply import (
    FetchResult,
    collect_tickflow,
    parse_fred,
    parse_gdelt,
    parse_rss,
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
    config = json.loads(Path("config/pipelines/p11-sentiment-supply.v1.json").read_text())
    config["gdelt"]["queries"] = ["quantum"]
    config["rss"]["feeds"] = []
    config["market"]["symbols"] = []
    config["tickflow"]["symbols"] = []
    snapshot = tmp_path / "astock.json"
    snapshot.write_text(json.dumps({"records": [{"symbol": "AAPL", "as_of": "2026-12-03"}]}))
    config["astock_snapshot"] = str(snapshot)

    def fake_fetch(url):
        if "gdelt" in url:
            return FetchResult(
                url,
                200,
                b'{"articles":[{"url":"https://example.test/a","title":"A","seendate":"20261204090000"}]}',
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
    assert result["status"] == "SHADOW_RUN_COMPLETE"
    assert result["production_mutation"] is False
    rows = (tmp_path / "out" / "RECORDS.jsonl").read_text().splitlines()
    assert len(rows) == 5
    assert {json.loads(row)["source"] for row in rows} == {"astock", "fred", "gdelt-doc"}

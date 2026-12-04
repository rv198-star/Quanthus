"""Independent P11 sentiment supply collector.

The collector owns source acquisition and a small, stable input envelope.  The
P11 expert consumes its output separately from the astock source library.  An
astock snapshot can be supplied as an optional JSON file when a market field is
already produced by P10.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib
import io
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

SCHEMA = "p11-sentiment-supply.v1"
Fetch = Callable[[str], "FetchResult"]


@dataclass(frozen=True)
class FetchResult:
    url: str
    status_code: int
    body: bytes
    content_type: str = ""
    error: str | None = None


def canonical(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def now_utc() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def http_fetch(url: str, timeout: float = 20.0, max_bytes: int = 1_048_576) -> FetchResult:
    request = urllib.request.Request(url, headers={"User-Agent": "Quanthus-P11-Sentiment/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            body = response.read(max_bytes + 1)
            if len(body) > max_bytes:
                return FetchResult(url, int(response.status), b"", error="RESPONSE_TOO_LARGE")
            return FetchResult(
                url,
                int(response.status),
                body,
                response.headers.get_content_type(),
            )
    except urllib.error.HTTPError as exc:
        body = exc.read(max_bytes + 1)
        if len(body) > max_bytes:
            body = b""
        return FetchResult(url, int(exc.code), body, error=f"HTTPError:{exc}")
    except Exception as exc:  # network errors are source-local failures
        return FetchResult(url, 0, b"", error=f"{type(exc).__name__}:{exc}")


def _record(
    *,
    source: str,
    source_scope: str,
    received_at: str,
    knowledge_cutoff: str,
    raw_response_sha: str,
    **fields: Any,
) -> dict[str, Any]:
    return {
        "title": fields.pop("title", None),
        "body": fields.pop("body", None),
        "url": fields.pop("url", None),
        "source": source,
        "source_first_seen_at": fields.pop("source_first_seen_at", received_at),
        "source_published_at": fields.pop("source_published_at", None),
        "received_at": received_at,
        "knowledge_cutoff": knowledge_cutoff,
        "source_scope": source_scope,
        "raw_response_sha": raw_response_sha,
        **fields,
    }


def _gdelt_time(value: Any) -> str | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{14}", value):
        return None
    return (
        f"{value[:4]}-{value[4:6]}-{value[6:8]}T"
        f"{value[8:10]}:{value[10:12]}:{value[12:14]}+00:00"
    )


def parse_gdelt(
    result: FetchResult, *, received_at: str, knowledge_cutoff: str, query: str
) -> list[dict[str, Any]]:
    if result.status_code != 200:
        return []
    try:
        payload = json.loads(result.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    records = []
    for article in payload.get("articles", []):
        if not isinstance(article, dict) or not article.get("url") or not article.get("title"):
            continue
        records.append(
            _record(
                title=str(article["title"]),
                body=None,
                url=str(article["url"]),
                source="gdelt-doc",
                source_scope="global_news",
                source_first_seen_at=_gdelt_time(article.get("seendate")) or received_at,
                received_at=received_at,
                knowledge_cutoff=knowledge_cutoff,
                raw_response_sha=sha256(result.body),
                topic=query,
                domain=article.get("domain"),
                language=article.get("language"),
                source_country=article.get("sourcecountry"),
                clock_precision="second" if _gdelt_time(article.get("seendate")) else "unknown",
            )
        )
    return records


def parse_fred(
    result: FetchResult,
    *,
    received_at: str,
    knowledge_cutoff: str,
    start_date: str | None = None,
    end_date: str | None = None,
) -> list[dict[str, Any]]:
    if result.status_code != 200:
        return []
    try:
        body = result.body
        if body.startswith(b"PK"):
            with zipfile.ZipFile(io.BytesIO(body)) as archive:
                csv_name = next(name for name in archive.namelist() if name.endswith(".csv"))
                body = archive.read(csv_name)
        rows = csv.DictReader(io.StringIO(body.decode("utf-8")))
    except (UnicodeDecodeError, KeyError, StopIteration, zipfile.BadZipFile):
        return []
    records = []
    for row in rows:
        date = row.get("DATE") or row.get("observation_date")
        if not date:
            continue
        if start_date and date < start_date:
            continue
        if end_date and date > end_date:
            continue
        for series, value in row.items():
            if series in {"DATE", "observation_date"} or value in (None, "") or value == ".":
                continue
            records.append(
                _record(
                    title=series,
                    body=None,
                    url=result.url,
                    source="fred",
                    source_scope="macro_background",
                    received_at=received_at,
                    knowledge_cutoff=knowledge_cutoff,
                    raw_response_sha=sha256(result.body),
                    series=series,
                    value=value,
                    as_of=date,
                    clock_precision="day",
                )
            )
    return records


def parse_rss(
    result: FetchResult, *, received_at: str, knowledge_cutoff: str, source: str
) -> list[dict[str, Any]]:
    if result.status_code != 200:
        return []
    try:
        root = ElementTree.fromstring(result.body)
    except ElementTree.ParseError:
        return []
    records = []
    for item in root.iter():
        if item.tag.rsplit("}", 1)[-1] != "item":
            continue
        values = {
            child.tag.rsplit("}", 1)[-1]: (child.text or "").strip()
            for child in item
        }
        title = values.get("title")
        url = values.get("link")
        if not title or not url:
            continue
        published = values.get("pubDate")
        published_at = None
        if published:
            try:
                published_at = parsedate_to_datetime(published).isoformat()
            except (TypeError, ValueError, OverflowError):
                published_at = None
        records.append(
            _record(
                title=title,
                body=values.get("description"),
                url=url,
                source=source,
                source_scope="global_news",
                source_first_seen_at=received_at,
                source_published_at=published_at,
                received_at=received_at,
                knowledge_cutoff=knowledge_cutoff,
                raw_response_sha=sha256(result.body),
                item_id=values.get("guid"),
                clock_precision="second" if published_at else "unknown",
            )
        )
    return records


def _market_kind(symbol: str) -> str:
    if symbol.endswith("=F"):
        return "future"
    if symbol.startswith("^"):
        return "index"
    if symbol.endswith("=X"):
        return "spot"
    return "spot"


def collect_yfinance(
    symbols: Iterable[str], *, received_at: str, knowledge_cutoff: str
) -> tuple[list[dict[str, Any]], str | None]:
    try:
        yfinance = importlib.import_module("yfinance")
    except ImportError:
        return [], "OPTIONAL_DEPENDENCY_UNAVAILABLE:yfinance"
    records: list[dict[str, Any]] = []
    for symbol in symbols:
        try:
            frame = yfinance.Ticker(symbol).history(period="5d", interval="1d", auto_adjust=False)
            for index, row in frame.iterrows():
                values = {str(key): _json_value(value) for key, value in row.items()}
                as_of = index.isoformat() if hasattr(index, "isoformat") else str(index)
                raw = canonical({"symbol": symbol, "as_of": as_of, "values": values})
                records.append(
                    _record(
                        title=symbol,
                        body=None,
                        url="https://finance.yahoo.com/",
                        source="yfinance",
                        source_scope="market_background",
                        received_at=received_at,
                        knowledge_cutoff=knowledge_cutoff,
                        raw_response_sha=sha256(raw),
                        symbol=symbol,
                        instrument_type=_market_kind(symbol),
                        as_of=as_of,
                        values=values,
                        clock_precision="day",
                    )
                )
        except Exception as exc:  # one symbol must not hide other symbols
            records.append(
                _record(
                    title=symbol,
                    body=None,
                    url="https://finance.yahoo.com/",
                    source="yfinance",
                    source_scope="market_background",
                    received_at=received_at,
                    knowledge_cutoff=knowledge_cutoff,
                    raw_response_sha=sha256(symbol.encode()),
                    symbol=symbol,
                    instrument_type=_market_kind(symbol),
                    status="UNAVAILABLE",
                    reason=f"{type(exc).__name__}:{exc}",
                )
            )
    return records, None


def _tickflow_kind(symbol: str) -> str:
    if symbol.endswith(".SH") or symbol.endswith(".SZ"):
        return "A_share_background"
    if symbol.endswith(".US"):
        return "US_equity_proxy"
    return "unsupported_proxy_attempt"


def collect_tickflow(
    symbols: Iterable[str],
    *,
    endpoint: str,
    period: str,
    count: int,
    received_at: str,
    knowledge_cutoff: str,
    fetcher: Fetch,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    statuses: list[dict[str, Any]] = []
    for symbol in symbols:
        query = urllib.parse.urlencode({"symbol": symbol, "period": period, "count": count})
        url = f"{endpoint}?{query}"
        result = fetcher(url)
        raw_sha = sha256(result.body)
        parsed: list[dict[str, Any]] = []
        try:
            payload = json.loads(result.body)
            data = payload.get("data", {})
            timestamps = data.get("timestamp", [])
            fields = {
                key: data.get(key, [])
                for key in ("open", "high", "low", "close", "volume", "amount")
            }
            for index, timestamp in enumerate(timestamps):
                values = {
                    key: values[index]
                    for key, values in fields.items()
                    if index < len(values)
                }
                as_of = datetime.fromtimestamp(
                    int(timestamp) / 1000, tz=timezone.utc
                ).isoformat()
                parsed.append(
                    _record(
                        title=symbol,
                        body=None,
                        url=url,
                        source="tickflow",
                        source_scope="market_background",
                        received_at=received_at,
                        knowledge_cutoff=knowledge_cutoff,
                        raw_response_sha=raw_sha,
                        symbol=symbol,
                        instrument_type=_tickflow_kind(symbol),
                        as_of=as_of,
                        values=values,
                        clock_precision="day",
                    )
                )
        except (TypeError, ValueError, json.JSONDecodeError, OverflowError):
            parsed = []
        if not parsed:
            parsed.append(
                _record(
                    title=symbol,
                    body=None,
                    url=url,
                    source="tickflow",
                    source_scope="market_background",
                    received_at=received_at,
                    knowledge_cutoff=knowledge_cutoff,
                    raw_response_sha=raw_sha,
                    symbol=symbol,
                    instrument_type=_tickflow_kind(symbol),
                    status="UNAVAILABLE",
                    reason=result.error or "EMPTY_RESULT",
                )
            )
        records.extend(parsed)
        statuses.append(
            {
                "source": "tickflow",
                "symbol": symbol,
                "url": url,
                "status_code": result.status_code,
                "records": len(parsed),
                "raw_response_sha": raw_sha,
                "error": result.error,
            }
        )
    return records, statuses


def _json_value(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "item"):
        value = value.item()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value if isinstance(value, (str, int, float, bool)) else str(value)


def load_astock_snapshot(
    path: Path, *, received_at: str, knowledge_cutoff: str
) -> list[dict[str, Any]]:
    payload = json.loads(path.read_bytes())
    rows = payload.get("records", payload) if isinstance(payload, dict) else payload
    if not isinstance(rows, list):
        raise ValueError("ASTOCK_SNAPSHOT_RECORDS_REQUIRED")
    records = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("ASTOCK_SNAPSHOT_ROW_INVALID")
        raw = canonical(row)
        records.append(
            _record(
                title=row.get("title") or row.get("symbol"),
                body=row.get("body"),
                url=row.get("url"),
                source="astock",
                source_scope=row.get("source_scope", "market_background"),
                received_at=received_at,
                knowledge_cutoff=knowledge_cutoff,
                raw_response_sha=row.get("raw_response_sha", sha256(raw)),
                **{
                    key: value
                    for key, value in row.items()
                    if key not in {"source", "raw_response_sha"}
                },
            )
        )
    return records


def build_urls(config: dict[str, Any], *, since: str, until: str) -> list[tuple[str, str]]:
    urls: list[tuple[str, str]] = []
    for query in config["gdelt"]["queries"]:
        params = urllib.parse.urlencode(
            {
                "query": query,
                "mode": "artlist",
                "format": "json",
                "maxrecords": config["gdelt"]["max_records"],
                "sort": "HybridRel",
                "startdatetime": since,
                "enddatetime": until,
            }
        )
        urls.append(("gdelt", f"{config['gdelt']['endpoint']}?{params}"))
    for series in config["fred"]["series"]:
        params = urllib.parse.urlencode(
            {
                "id": series,
                "cosd": f"{since[:4]}-{since[4:6]}-{since[6:8]}",
                "coed": f"{until[:4]}-{until[4:6]}-{until[6:8]}",
            }
        )
        urls.append(("fred", f"{config['fred']['endpoint']}?{params}"))
    for feed in config.get("rss", {}).get("feeds", []):
        urls.append((f"rss:{feed['name']}", feed["url"]))
    return urls


def run(
    config: dict[str, Any],
    output: Path,
    *,
    since: str,
    until: str,
    fetcher: Fetch = http_fetch,
    clock: Callable[[], str] = now_utc,
) -> dict[str, Any]:
    if config.get("schema") != SCHEMA:
        raise ValueError("P11_SENTIMENT_SUPPLY_CONFIG_INVALID")
    received_at = clock()
    records: list[dict[str, Any]] = []
    source_status: list[dict[str, Any]] = []
    raw_dir = output / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    for kind, url in build_urls(config, since=since, until=until):
        fetch_result = fetcher(url)
        raw_sha = sha256(fetch_result.body)
        if fetch_result.body:
            (raw_dir / f"{kind}-{raw_sha}.bin").write_bytes(fetch_result.body)
        if kind == "gdelt":
            parsed = parse_gdelt(
                fetch_result, received_at=received_at, knowledge_cutoff=until, query=url
            )
        elif kind == "fred":
            parsed = parse_fred(
                fetch_result,
                received_at=received_at,
                knowledge_cutoff=until,
                start_date=f"{since[:4]}-{since[4:6]}-{since[6:8]}",
                end_date=f"{until[:4]}-{until[4:6]}-{until[6:8]}",
            )
        else:
            parsed = parse_rss(
                fetch_result,
                received_at=received_at,
                knowledge_cutoff=until,
                source=kind.split(":", 1)[1],
            )
        records.extend(parsed)
        source_status.append(
            {
                "source": kind.split(":", 1)[0],
                "url": url,
                "status_code": fetch_result.status_code,
                "records": len(parsed),
                "raw_response_sha": raw_sha,
                "error": fetch_result.error,
            }
        )
    market_records, market_error = collect_yfinance(
        config["market"]["symbols"], received_at=received_at, knowledge_cutoff=until
    )
    records.extend(market_records)
    source_status.append(
        {"source": "yfinance", "records": len(market_records), "error": market_error}
    )
    tickflow_records, tickflow_status = collect_tickflow(
        config["tickflow"]["symbols"],
        endpoint=config["tickflow"]["endpoint"],
        period=config["tickflow"]["period"],
        count=config["tickflow"]["count"],
        received_at=received_at,
        knowledge_cutoff=until,
        fetcher=fetcher,
    )
    records.extend(tickflow_records)
    source_status.extend(tickflow_status)
    snapshot = config.get("astock_snapshot")
    if snapshot:
        before = len(records)
        records.extend(
            load_astock_snapshot(
                Path(snapshot), received_at=received_at, knowledge_cutoff=until
            )
        )
        source_status.append(
            {"source": "astock", "records": len(records) - before, "mode": "optional_snapshot"}
        )
    records.sort(
        key=lambda row: (
            str(row.get("source")),
            str(row.get("url")),
            str(row.get("as_of", "")),
            str(row.get("title", "")),
        )
    )
    output.mkdir(parents=True, exist_ok=True)
    records_path = output / "RECORDS.jsonl"
    records_path.write_text("".join(canonical(row).decode() for row in records))
    manifest = {
        "schema": SCHEMA,
        "knowledge_cutoff": until,
        "received_at": received_at,
        "record_count": len(records),
        "records_sha256": sha256(records_path.read_bytes()),
        "sources": source_status,
    }
    (output / "RUN-MANIFEST.json").write_bytes(canonical(manifest))
    output_result = {
        "status": "SHADOW_RUN_COMPLETE",
        "schema": SCHEMA,
        "record_count": len(records),
        "records_sha256": manifest["records_sha256"],
        "source_status": source_status,
        "production_mutation": False,
    }
    (output / "RESULT.json").write_bytes(canonical(output_result))
    return output_result


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the independent P11 sentiment supply collector"
    )
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--since", required=True, help="GDELT YYYYMMDDHHMMSS")
    parser.add_argument("--until", required=True, help="GDELT YYYYMMDDHHMMSS")
    args = parser.parse_args()
    print(
        json.dumps(
            run(
                json.loads(args.config.read_bytes()),
                args.output,
                since=args.since,
                until=args.until,
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()

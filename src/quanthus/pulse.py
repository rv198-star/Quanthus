"""Pulse news and market-context collector.

The collector owns source acquisition and a small, stable input envelope.  The
P11 expert consumes its output separately from the astock source library.  An
astock snapshot can be supplied as an optional JSON file when a market field is
already produced by P10.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import html
import http.server
import importlib
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

SCHEMA = "pulse.v1"
DEFAULT_CONFIG_PATH = Path("/srv/quanthus/config/pipelines/pulse.v1.json")
DEFAULT_SECRETS_PATH = Path("/srv/quanthus/config/secrets/vendor-keys.json")
DEFAULT_WORK_ROOT = Path("/srv/quanthus/work")
DEFAULT_RUN_ROOT = Path("/srv/quanthus/run/pulse")
DEFAULT_LOG_ROOT = Path("/srv/quanthus/logs/pulse")
DEFAULT_RECEIPT_ROOT = Path("/srv/quanthus/receipts/pulse")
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
    request = urllib.request.Request(url, headers={"User-Agent": "Quanthus-Pulse/1.0"})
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


def _safe_url(url: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    query = [
        (key, "<redacted>" if key in {"token", "apikey"} else value)
        for key, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    ]
    return urllib.parse.urlunsplit(
        (parsed.scheme, parsed.netloc, parsed.path, urllib.parse.urlencode(query), "")
    )


def _safe_fetch(fetcher: Fetch, url: str) -> FetchResult:
    result = fetcher(url)
    return FetchResult(
        _safe_url(result.url), result.status_code, result.body, result.content_type, result.error
    )


def load_vendor_secrets(path: Path = DEFAULT_SECRETS_PATH) -> dict[str, str]:
    """Read provider keys from the shared P10 registry without copying them to Pulse config."""

    configured = os.environ.get("QUANTHUS_SECRETS_PATH")
    secrets_path = Path(configured) if configured else path
    payload = json.loads(secrets_path.read_bytes())
    providers = payload.get("providers", payload)
    if not isinstance(providers, dict):
        raise ValueError("PULSE_VENDOR_REGISTRY_INVALID")
    return {
        name: value["key"]
        for name, value in providers.items()
        if isinstance(value, dict) and isinstance(value.get("key"), str) and value["key"]
    }


def _provider_key(secrets: dict[str, str], provider: str) -> str | None:
    key = secrets.get(provider)
    return key if key else None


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
        f"{value[:4]}-{value[4:6]}-{value[6:8]}T{value[8:10]}:{value[10:12]}:{value[12:14]}+00:00"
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
                    series_identity=f"fred:{series}",
                    value=value,
                    as_of=date,
                    source_observed_at=date,
                    instrument_type=(
                        "spot"
                        if series == "DCOILWTICO"
                        else "index"
                        if series == "VIXCLS"
                        else "yield"
                    ),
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
        values = {child.tag.rsplit("}", 1)[-1]: (child.text or "").strip() for child in item}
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


def _unix_time(value: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _parse_utc_clock(value: str | None) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        if re.fullmatch(r"\d{14}", value):
            return datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return (
            parsed.replace(tzinfo=timezone.utc)
            if parsed.tzinfo is None
            else parsed.astimezone(timezone.utc)
        )
    except (TypeError, ValueError, OverflowError):
        return None


def parse_finnhub_news(
    result: FetchResult, *, received_at: str, knowledge_cutoff: str, category: str
) -> list[dict[str, Any]]:
    if result.status_code != 200:
        return []
    try:
        payload = json.loads(result.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    if not isinstance(payload, list):
        return []
    raw_sha = sha256(result.body)
    records = []
    for article in payload:
        if not isinstance(article, dict):
            continue
        title = article.get("headline") or article.get("title")
        if not title:
            continue
        published_at = _unix_time(article.get("datetime"))
        records.append(
            _record(
                title=str(title),
                body=article.get("summary"),
                url=article.get("url"),
                source="finnhub",
                source_scope="global_news",
                source_first_seen_at=received_at,
                source_published_at=published_at,
                received_at=received_at,
                knowledge_cutoff=knowledge_cutoff,
                raw_response_sha=raw_sha,
                topic=category,
                article_id=article.get("id"),
                source_identity="finnhub:news?category=" + category,
                publisher=article.get("source"),
                clock_precision="second" if article.get("datetime") else "unknown",
                event_time_status="OBSERVED" if published_at else "MISSING",
            )
        )
    return records


def filter_finnhub_news_window(
    records: Iterable[dict[str, Any]],
    *,
    window_start: str | None,
    window_end: str | None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply the P10 `(start, end]` event-time window locally.

    Finnhub's category endpoint is a rolling snapshot and does not accept the
    P10 window. Records without a provider publication clock remain visible
    with ``event_time_status=MISSING`` so receipt time is never substituted.
    """

    start = _parse_utc_clock(window_start)
    end = _parse_utc_clock(window_end)
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    for record in records:
        published = _parse_utc_clock(record.get("source_published_at"))
        reason = None
        if published is not None and start is not None and published <= start:
            reason = "BEFORE_WINDOW"
        elif published is not None and end is not None and published > end:
            reason = "AFTER_WINDOW"
        if reason is None:
            accepted.append(record)
            continue
        rejected.append(
            {
                **record,
                "rejected_out_of_window": True,
                "rejection_reason": reason,
                "window_start": window_start,
                "window_end": window_end,
                "event_eligibility": "OUT_OF_WINDOW",
            }
        )
    return accepted, rejected


def _canonical_article_url(value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = urllib.parse.urlsplit(value)
    if not parsed.scheme or not parsed.netloc:
        return value
    query = [
        (key, item)
        for key, item in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith("utm_") and key.lower() not in {"gclid", "fbclid"}
    ]
    return urllib.parse.urlunsplit(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path,
            urllib.parse.urlencode(sorted(query)),
            "",
        )
    )


def _finnhub_dedup_keys(record: dict[str, Any]) -> list[str]:
    if record.get("source") != "finnhub" or record.get("source_scope") != "global_news":
        return []
    keys: list[str] = []
    article_id = record.get("article_id")
    if article_id not in (None, ""):
        keys.append(f"finnhub:article:{article_id}")
    url = _canonical_article_url(record.get("url"))
    if url:
        keys.append(f"finnhub:url:{sha256(url.encode())}")
    content = canonical({"title": record.get("title"), "body": record.get("body")})
    keys.append(f"finnhub:content:{sha256(content)}")
    return keys


def deduplicate_finnhub_news(
    records: Iterable[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Collapse rolling snapshots while retaining raw and duplicate evidence."""

    unique: list[dict[str, Any]] = []
    duplicates: list[dict[str, Any]] = []
    index_by_key: dict[str, int] = {}
    for record in records:
        keys = _finnhub_dedup_keys(record)
        if not keys:
            unique.append(record)
            continue
        matched_key = next((key for key in keys if key in index_by_key), None)
        position = index_by_key.get(matched_key) if matched_key else None
        if position is None:
            retained = {
                **record,
                "dedup_key": keys[0],
                "raw_response_shas": [record["raw_response_sha"]],
            }
            unique.append(retained)
            for key in keys:
                index_by_key[key] = len(unique) - 1
            continue
        retained = unique[position]
        raw_shas = set(retained.get("raw_response_shas", []))
        raw_sha = record.get("raw_response_sha")
        if isinstance(raw_sha, str) and raw_sha:
            raw_shas.add(raw_sha)
        retained["raw_response_shas"] = sorted(raw_shas)
        first_seen = [
            value
            for value in (retained.get("source_first_seen_at"), record.get("source_first_seen_at"))
            if isinstance(value, str) and value
        ]
        if first_seen:
            retained["source_first_seen_at"] = min(first_seen)
        duplicates.append(
            {
                **record,
                "duplicate_of": matched_key,
                "dedup_key": matched_key,
            }
        )
    return unique, duplicates


def assign_event_eligibility(
    records: Iterable[dict[str, Any]],
    *,
    window_start: str,
    window_end: str,
) -> list[dict[str, Any]]:
    """Separate current-window news, background pages, and market context."""

    start = _parse_utc_clock(window_start)
    end = _parse_utc_clock(window_end)
    eligible: list[dict[str, Any]] = []
    for record in records:
        scope = str(record.get("source_scope") or "")
        published = _parse_utc_clock(record.get("source_published_at"))
        if scope == "market_background":
            status = "MARKET_BACKGROUND"
        elif record.get("source") == "official_web":
            status = (
                "CURRENT_WINDOW"
                if published is not None
                and start is not None
                and end is not None
                and start < published <= end
                else "BACKGROUND"
            )
        elif scope == "global_news":
            status = (
                "CURRENT_WINDOW"
                if published is not None
                and start is not None
                and end is not None
                and start < published <= end
                else "OUT_OF_WINDOW"
            )
        else:
            status = "BACKGROUND"
        eligible.append({**record, "event_eligibility": status})
    return eligible


def parse_finnhub_quote(
    result: FetchResult, *, received_at: str, knowledge_cutoff: str, symbol: str
) -> list[dict[str, Any]]:
    if result.status_code != 200:
        return []
    try:
        payload = json.loads(result.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    if not isinstance(payload, dict) or not payload:
        return []
    return [
        _record(
            title=symbol,
            body=None,
            url=result.url,
            source="finnhub",
            source_scope="market_background",
            received_at=received_at,
            knowledge_cutoff=knowledge_cutoff,
            raw_response_sha=sha256(result.body),
            symbol=symbol,
            instrument_type="equity",
            as_of=_unix_time(payload.get("t")) or received_at,
            source_observed_at=_unix_time(payload.get("t")),
            values=payload,
            source_identity="finnhub:quote",
            clock_precision="second",
        )
    ]


class _PageMetadataParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.title_parts: list[str] = []
        self.meta: dict[str, str] = {}
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key.lower(): value or "" for key, value in attrs}
        if tag.lower() == "title":
            self._in_title = True
        if tag.lower() == "time" and values.get("datetime"):
            self.meta.setdefault("article:published_time", values["datetime"])
        if tag.lower() != "meta":
            return
        name = values.get("property") or values.get("name")
        content = values.get("content")
        if (
            name
            and content
            and name.lower()
            in {
                "og:title",
                "og:description",
                "description",
                "article:published_time",
                "date",
                "pubdate",
            }
        ):
            self.meta[name.lower()] = content.strip()

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._in_title and data.strip():
            self.title_parts.append(data.strip())


def parse_page_metadata(result: FetchResult) -> dict[str, str]:
    if result.status_code != 200 or not result.body:
        return {}
    parser = _PageMetadataParser()
    try:
        parser.feed(result.body.decode("utf-8", "replace"))
    except (ValueError, IndexError):
        return {}
    title = parser.meta.get("og:title") or " ".join(parser.title_parts).strip()
    description = parser.meta.get("og:description") or parser.meta.get("description")
    return {
        key: value
        for key, value in {
            "source_page_title": title,
            "source_page_description": description or "",
            "source_page_published_at": parser.meta.get("article:published_time")
            or parser.meta.get("date")
            or parser.meta.get("pubdate")
            or "",
        }.items()
        if value
    }


def parse_page_text(result: FetchResult, *, max_chars: int = 12_000) -> str:
    """Extract a bounded visible-text excerpt for official web pages."""

    if result.status_code != 200 or not result.body:
        return ""
    text = result.body.decode("utf-8", "replace")
    text = re.sub(r"(?is)<(script|style|noscript).*?>.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()[:max_chars]


def _needs_page_metadata(record: dict[str, Any]) -> bool:
    text = " ".join(str(record.get(key) or "") for key in ("title", "body", "url")).lower()
    return any(
        token in text
        for token in (
            "quantum",
            "post-quantum",
            "cryptograph",
            "encryption",
            "nsa",
            "cisa",
            "oncd",
            "minimax",
            "m4",
        )
    )


def classify_record(record: dict[str, Any], taxonomy: dict[str, Any]) -> dict[str, Any]:
    """Attach stable sector/event tags without changing source facts or prices."""

    text = " ".join(
        str(record.get(key) or "")
        for key in (
            "title",
            "body",
            "source_page_title",
            "source_page_description",
            "url",
        )
    ).lower()
    sectors = taxonomy.get("sectors", {}) if isinstance(taxonomy, dict) else {}
    if not isinstance(sectors, dict) or "digital_assets" not in sectors:
        return record
    has_asset_anchor = bool(
        re.search(
            r"\b(bitcoin|btc|ethereum|eth|crypto|cryptocurrency|cryptoassets|stablecoin|usdt|usdc|custody|wallet|blockchain|on-chain|mining)\b",
            text,
        )
    )
    has_quantum_context = any(
        token in text for token in ("quantum", "post-quantum", "cryptograph", "encryption")
    )
    has_ai_context = any(
        token in text for token in ("artificial intelligence", "ai ", "ai-", "super intelligence")
    )
    existing_role = record.get("event_link_role")
    if not has_asset_anchor:
        if has_quantum_context:
            cluster_keys = ["quantum_cryptography"]
            if has_ai_context:
                cluster_keys.append("ai_security")
            return {
                **record,
                "event_types": ["quantum_cryptography"],
                "event_link_role": existing_role or "industry_reporting",
                "event_cluster_keys": sorted(set(cluster_keys)),
            }
        return record
    event_types: list[str] = []
    if any(token in text for token in ("drop", "fall", "rout", "price", "capitulation", "surge")):
        event_types.append("price_shock")
    if any(token in text for token in ("liquidat", "leverage", "long position", "short position")):
        event_types.append("liquidation")
    if any(
        token in text for token in ("regulator", "sec ", "cftc", "legislation", "ban", "sanction")
    ):
        event_types.append("regulatory")
    if any(token in text for token in ("exchange", "hack", "bankrupt", "outage")):
        event_types.append("exchange_risk")
    if any(
        token in text for token in ("custody", "wallet", "bridge", "oracle", "validator", "mining")
    ):
        event_types.append("custody_infrastructure_incident")
    if any(token in text for token in ("stablecoin", "usdt", "usdc", "depeg")):
        event_types.append("stablecoin_risk")
    if any(token in text for token in ("quantum", "post-quantum", "cryptograph", "encryption")):
        event_types.append("quantum_cryptography")
    if any(
        token in text for token in ("artificial intelligence", "ai ", "ai-", "digital security")
    ):
        event_types.append("ai_security")
    if not event_types:
        event_types.append("digital_asset_context")
    indicators: list[str] = []
    if "bitcoin" in text or "btc" in text:
        indicators.append("BTCUSD")
    if "ethereum" in text or " eth " in f" {text} ":
        indicators.append("ETHUSD")
    if any(token in text for token in ("stablecoin", "usdt", "usdc")):
        indicators.append("STABLECOIN")
    if not indicators:
        indicators.append("CRYPTO_TOTAL")
    role = existing_role or (
        "market_reaction"
        if "price_shock" in event_types or "liquidation" in event_types
        else "industry_reporting"
    )
    cluster_keys = ["digital_assets"]
    if "quantum_cryptography" in event_types:
        cluster_keys.append("quantum_cryptography")
    if "ai_security" in event_types:
        cluster_keys.append("ai_security")
    return {
        **record,
        "sector": "digital_assets",
        "event_types": sorted(set(event_types)),
        "market_indicators": sorted(set(indicators)),
        "event_link_role": role,
        "event_cluster_keys": sorted(set(cluster_keys)),
    }


def parse_alpha_currency_exchange(
    result: FetchResult, *, received_at: str, knowledge_cutoff: str
) -> list[dict[str, Any]]:
    if result.status_code != 200:
        return []
    try:
        payload = json.loads(result.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    values = payload.get("Realtime Currency Exchange Rate") if isinstance(payload, dict) else None
    if not isinstance(values, dict):
        return []
    return [
        _record(
            title="EUR/USD",
            body=None,
            url=result.url,
            source="alpha_vantage",
            source_scope="market_background",
            received_at=received_at,
            knowledge_cutoff=knowledge_cutoff,
            raw_response_sha=sha256(result.body),
            symbol="EURUSD",
            instrument_type="spot",
            as_of=values.get("6. Last Refreshed") or received_at,
            values=values,
            source_identity="alpha_vantage:CURRENCY_EXCHANGE_RATE",
            clock_precision="second",
        )
    ]


def parse_alpha_fx_daily(
    result: FetchResult, *, received_at: str, knowledge_cutoff: str
) -> list[dict[str, Any]]:
    if result.status_code != 200:
        return []
    try:
        payload = json.loads(result.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    series = payload.get("Time Series FX (Daily)") if isinstance(payload, dict) else None
    if not isinstance(series, dict) or not series:
        return []
    as_of = sorted(series)[-1]
    return [
        _record(
            title="EUR/USD",
            body=None,
            url=result.url,
            source="alpha_vantage",
            source_scope="market_background",
            received_at=received_at,
            knowledge_cutoff=knowledge_cutoff,
            raw_response_sha=sha256(result.body),
            symbol="EURUSD",
            instrument_type="spot",
            as_of=as_of,
            values=series[as_of],
            source_identity="alpha_vantage:FX_DAILY",
            clock_precision="day",
        )
    ]


def parse_alpha_wti(
    result: FetchResult, *, received_at: str, knowledge_cutoff: str
) -> list[dict[str, Any]]:
    if result.status_code != 200:
        return []
    try:
        payload = json.loads(result.body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        return []
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return []
    values = dict(rows[0])
    if values.get("value") == ".":
        values["value"] = None
    return [
        _record(
            title="WTI",
            body=None,
            url=result.url,
            source="alpha_vantage",
            source_scope="market_background",
            received_at=received_at,
            knowledge_cutoff=knowledge_cutoff,
            raw_response_sha=sha256(result.body),
            symbol="WTI",
            instrument_type="spot",
            as_of=values.get("date"),
            source_observed_at=values.get("date"),
            values=values,
            series_identity="alpha_vantage:WTI:spot_reference",
            source_identity="alpha_vantage:WTI",
            clock_precision="day",
            status="OK_NULL_VALUE" if values.get("value") is None else "OK",
        )
    ]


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
    if symbol.endswith(".FUT"):
        return "future_proxy"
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
                    key: values[index] for key, values in fields.items() if index < len(values)
                }
                as_of = datetime.fromtimestamp(int(timestamp) / 1000, tz=timezone.utc).isoformat()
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
                        contract_identity=(
                            "tickflow:undisclosed" if symbol.endswith(".FUT") else None
                        ),
                        values=values,
                        status="PROXY_ONLY" if symbol.endswith(".FUT") else "OK",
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
                    contract_identity=("tickflow:undisclosed" if symbol.endswith(".FUT") else None),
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


def _unavailable_record(
    *,
    source: str,
    source_scope: str,
    identity: str,
    title: str,
    received_at: str,
    knowledge_cutoff: str,
    reason: str,
) -> dict[str, Any]:
    return _record(
        title=title,
        body=None,
        url=None,
        source=source,
        source_scope=source_scope,
        received_at=received_at,
        knowledge_cutoff=knowledge_cutoff,
        raw_response_sha=sha256(reason.encode()),
        source_identity=identity,
        status="UNAVAILABLE",
        reason=reason,
        clock_precision="unknown",
    )


def _paced_fetch(
    fetcher: Fetch,
    url: str,
    *,
    last_request: list[float | None],
    interval_seconds: float,
    sleep: Callable[[float], None],
) -> FetchResult:
    if last_request[0] is not None:
        delay = interval_seconds - (time.monotonic() - last_request[0])
        if delay > 0:
            sleep(delay)
    result = _safe_fetch(fetcher, url)
    last_request[0] = time.monotonic()
    return result


def collect_finnhub(
    config: dict[str, Any],
    *,
    token: str | None,
    received_at: str,
    knowledge_cutoff: str,
    fetcher: Fetch,
    sleep: Callable[[float], None] = time.sleep,
    window_start: str | None = None,
    window_end: str | None = None,
    rejected_records: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    provider = config.get("finnhub", {})
    endpoint = str(provider.get("endpoint", "https://finnhub.io/api/v1")).rstrip("/")
    categories = [
        str(value)
        for value in provider.get("news_categories", [provider.get("news_category", "general")])
    ]
    symbols = [str(symbol) for symbol in provider.get("quote_symbols", ["SPY"])]
    interval_seconds = float(provider.get("request_interval_seconds", 8))
    jobs = [("news_" + category, {"category": category}) for category in categories]
    jobs.extend(("quote_" + symbol, {"symbol": symbol}) for symbol in symbols)
    if not token:
        reason = "SECRET_NOT_REGISTERED:finnhub"
        return [
            _unavailable_record(
                source="finnhub",
                source_scope="global_news" if name.startswith("news_") else "market_background",
                identity="finnhub:" + name,
                title=name,
                received_at=received_at,
                knowledge_cutoff=knowledge_cutoff,
                reason=reason,
            )
            for name, _ in jobs
        ], [
            {"source": "finnhub", "request": name, "status": "UNAVAILABLE", "error": reason}
            for name, _ in jobs
        ]
    records: list[dict[str, Any]] = []
    statuses: list[dict[str, Any]] = []
    last_request: list[float | None] = [None]
    for name, params in jobs:
        params = dict(params)
        params["token"] = token
        path = "/news" if name.startswith("news_") else "/quote"
        url = endpoint + path + "?" + urllib.parse.urlencode(params)
        result = _paced_fetch(
            fetcher, url, last_request=last_request, interval_seconds=interval_seconds, sleep=sleep
        )
        if name.startswith("news_"):
            parsed = parse_finnhub_news(
                result,
                received_at=received_at,
                knowledge_cutoff=knowledge_cutoff,
                category=params["category"],
            )
            parsed, rejected = filter_finnhub_news_window(
                parsed,
                window_start=window_start,
                window_end=window_end,
            )
            if rejected_records is not None:
                rejected_records.extend(rejected)
            rejected_reasons: dict[str, int] = {}
            for rejected_record in rejected:
                reason = str(rejected_record.get("rejection_reason", "UNKNOWN"))
                rejected_reasons[reason] = rejected_reasons.get(reason, 0) + 1
        else:
            rejected_reasons = {}
            parsed = parse_finnhub_quote(
                result,
                received_at=received_at,
                knowledge_cutoff=knowledge_cutoff,
                symbol=params["symbol"],
            )
        if name.startswith("news_") and parsed and provider.get("page_metadata", False):
            max_pages = int(provider.get("page_metadata_max_articles", 12))
            page_interval = float(provider.get("page_metadata_interval_seconds", interval_seconds))
            candidates = [record for record in parsed if _needs_page_metadata(record)]
            for record in candidates[:max_pages]:
                page_url = record.get("url")
                if not isinstance(page_url, str) or not page_url:
                    continue
                page_result = _paced_fetch(
                    fetcher,
                    page_url,
                    last_request=last_request,
                    interval_seconds=page_interval,
                    sleep=sleep,
                )
                metadata = parse_page_metadata(page_result)
                page_text = parse_page_text(page_result)
                record.update(metadata)
                record["source_page_status_code"] = page_result.status_code
                record["source_page_raw_response_sha"] = sha256(page_result.body)
                record["source_page_content_sha256"] = sha256(page_result.body)
                record["source_page_text_chars"] = len(page_text)
                record["source_page_content_completeness"] = (
                    "bounded_excerpt" if page_text else "metadata_only"
                )
                record["page_status"] = (
                    "OK_TEXT"
                    if page_result.status_code == 200 and page_text
                    else "OK_METADATA_ONLY"
                    if page_result.status_code == 200 and metadata
                    else f"HTTP_{page_result.status_code}"
                    if page_result.status_code
                    else "NO_RESPONSE"
                )
                record["source_page_error"] = page_result.error
                record["source_page_received_at"] = now_utc()
                statuses.append(
                    {
                        "source": "finnhub_page",
                        "request": "article_page",
                        "url": page_result.url,
                        "status_code": page_result.status_code,
                        "records": 0 if not metadata else 1,
                        "raw_response_sha": sha256(page_result.body),
                        "page_status": record["page_status"],
                        "content_completeness": record["source_page_content_completeness"],
                        "article_id": record.get("article_id"),
                        "error": page_result.error,
                    }
                )
        fallback = []
        if not parsed and not (name.startswith("news_") and rejected_reasons):
            fallback = [
                _unavailable_record(
                    source="finnhub",
                    source_scope="global_news" if name.startswith("news_") else "market_background",
                    identity="finnhub:" + name,
                    title=name,
                    received_at=received_at,
                    knowledge_cutoff=knowledge_cutoff,
                    reason=(
                        result.error or f"HTTP_{result.status_code}"
                        if result.status_code
                        else "NO_RESPONSE"
                    ),
                )
            ]
        records.extend(parsed or fallback)
        statuses.append(
            {
                "source": "finnhub",
                "request": name,
                "url": result.url,
                "status_code": result.status_code,
                "records": len(parsed),
                "rejected_out_of_window": sum(rejected_reasons.values()),
                "rejected_reasons": rejected_reasons,
                "raw_response_sha": sha256(result.body),
                "error": result.error,
            }
        )
    return records, statuses


def collect_official_sources(
    config: dict[str, Any],
    *,
    received_at: str,
    knowledge_cutoff: str,
    fetcher: Fetch,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Read a bounded list of public first-party pages without credentials."""

    provider = config.get("official_sources", {})
    sources = provider.get("sources", []) if isinstance(provider, dict) else []
    interval_seconds = float(provider.get("request_interval_seconds", 2))
    if not isinstance(sources, list):
        raise ValueError("PULSE_OFFICIAL_SOURCES_INVALID")
    records: list[dict[str, Any]] = []
    statuses: list[dict[str, Any]] = []
    last_request: list[float | None] = [None]
    for source in sources:
        if not isinstance(source, dict) or not source.get("name") or not source.get("url"):
            raise ValueError("PULSE_OFFICIAL_SOURCE_INVALID")
        name = str(source["name"])
        url = str(source["url"])
        result = _paced_fetch(
            fetcher,
            url,
            last_request=last_request,
            interval_seconds=interval_seconds,
            sleep=sleep,
        )
        raw_sha = sha256(result.body)
        metadata = parse_page_metadata(result)
        excerpt = parse_page_text(result)
        published_at = metadata.pop("source_page_published_at", None)
        parsed = []
        if result.status_code == 200 and result.body:
            parsed.append(
                _record(
                    title=metadata.get("source_page_title") or name,
                    body=excerpt or metadata.get("source_page_description"),
                    url=url,
                    source="official_web",
                    source_scope=str(source.get("source_scope", "official_policy")),
                    source_first_seen_at=received_at,
                    source_published_at=published_at,
                    received_at=received_at,
                    knowledge_cutoff=knowledge_cutoff,
                    raw_response_sha=raw_sha,
                    source_identity=str(source.get("source_identity", "official:" + name)),
                    source_page_title=metadata.get("source_page_title"),
                    source_page_description=metadata.get("source_page_description"),
                    source_page_status_code=result.status_code,
                    source_page_raw_response_sha=raw_sha,
                    document_url=source.get("document_url"),
                    event_link_role=str(source.get("event_link_role", "official_announcement")),
                    provider_record_id=name,
                    clock_precision="second" if published_at else "unknown",
                )
            )
        records.extend(
            parsed
            or [
                _unavailable_record(
                    source="official_web",
                    source_scope=str(source.get("source_scope", "official_policy")),
                    identity=str(source.get("source_identity", "official:" + name)),
                    title=name,
                    received_at=received_at,
                    knowledge_cutoff=knowledge_cutoff,
                    reason=result.error or f"HTTP_{result.status_code}"
                    if result.status_code
                    else "NO_RESPONSE",
                )
            ]
        )
        statuses.append(
            {
                "source": "official_web",
                "request": name,
                "url": url,
                "status_code": result.status_code,
                "records": len(parsed),
                "raw_response_sha": raw_sha,
                "error": result.error,
            }
        )
    return records, statuses


def collect_alpha_vantage(
    config: dict[str, Any],
    *,
    token: str | None,
    received_at: str,
    knowledge_cutoff: str,
    fetcher: Fetch,
    sleep: Callable[[float], None] = time.sleep,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    provider = config.get("alpha_vantage", {})
    endpoint = str(provider.get("endpoint", "https://www.alphavantage.co/query"))
    interval_seconds = float(provider.get("request_interval_seconds", 8))
    jobs = [
        (
            "currency_exchange_rate_eurusd",
            {"function": "CURRENCY_EXCHANGE_RATE", "from_currency": "EUR", "to_currency": "USD"},
        ),
        (
            "fx_daily_eurusd",
            {
                "function": "FX_DAILY",
                "from_symbol": "EUR",
                "to_symbol": "USD",
                "outputsize": "compact",
            },
        ),
        ("wti_daily", {"function": "WTI", "interval": "daily"}),
    ]
    if not token:
        reason = "SECRET_NOT_REGISTERED:alpha_vantage"
        return [
            _unavailable_record(
                source="alpha_vantage",
                source_scope="market_background",
                identity="alpha_vantage:" + name,
                title=name,
                received_at=received_at,
                knowledge_cutoff=knowledge_cutoff,
                reason=reason,
            )
            for name, _ in jobs
        ], [
            {"source": "alpha_vantage", "request": name, "status": "UNAVAILABLE", "error": reason}
            for name, _ in jobs
        ]
    records: list[dict[str, Any]] = []
    statuses: list[dict[str, Any]] = []
    last_request: list[float | None] = [None]
    for name, params in jobs:
        params = {**params, "apikey": token}
        url = endpoint + "?" + urllib.parse.urlencode(params)
        result = _paced_fetch(
            fetcher, url, last_request=last_request, interval_seconds=interval_seconds, sleep=sleep
        )
        if name == "currency_exchange_rate_eurusd":
            parsed = parse_alpha_currency_exchange(
                result, received_at=received_at, knowledge_cutoff=knowledge_cutoff
            )
        elif name == "fx_daily_eurusd":
            parsed = parse_alpha_fx_daily(
                result, received_at=received_at, knowledge_cutoff=knowledge_cutoff
            )
        else:
            parsed = parse_alpha_wti(
                result, received_at=received_at, knowledge_cutoff=knowledge_cutoff
            )
        records.extend(
            parsed
            or [
                _unavailable_record(
                    source="alpha_vantage",
                    source_scope="market_background",
                    identity="alpha_vantage:" + name,
                    title=name,
                    received_at=received_at,
                    knowledge_cutoff=knowledge_cutoff,
                    reason=(
                        result.error or f"HTTP_{result.status_code}"
                        if result.status_code
                        else "NO_RESPONSE"
                    ),
                )
            ]
        )
        statuses.append(
            {
                "source": "alpha_vantage",
                "request": name,
                "url": result.url,
                "status_code": result.status_code,
                "records": len(parsed),
                "raw_response_sha": sha256(result.body),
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
    for query in config.get("gdelt", {}).get("queries", []):
        params = urllib.parse.urlencode(
            {
                "query": query,
                "mode": "artlist",
                "format": "json",
                "maxrecords": config.get("gdelt", {}).get("max_records", 50),
                "sort": "HybridRel",
                "startdatetime": since,
                "enddatetime": until,
            }
        )
        urls.append(("gdelt", f"{config['gdelt']['endpoint']}?{params}"))
    for series in config.get("fred", {}).get("series", []):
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
    secrets_path: Path = DEFAULT_SECRETS_PATH,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    if config.get("schema") != SCHEMA:
        raise ValueError("PULSE_CONFIG_INVALID")
    received_at = clock()
    records: list[dict[str, Any]] = []
    source_status: list[dict[str, Any]] = []
    try:
        secrets = load_vendor_secrets(secrets_path)
    except FileNotFoundError:
        secrets = {}
    raw_dir = output / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)

    provider_request_number = [0]

    def capture_provider_fetch(url: str) -> FetchResult:
        provider_request_number[0] += 1
        result = _safe_fetch(fetcher, url)
        if result.body:
            raw_sha = sha256(result.body)
            (raw_dir / f"provider-{provider_request_number[0]:02d}-{raw_sha}.bin").write_bytes(
                result.body
            )
        return result

    for kind, url in build_urls(config, since=since, until=until):
        fetch_result = _safe_fetch(fetcher, url)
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
    finnhub_records: list[dict[str, Any]] = []
    finnhub_status: list[dict[str, Any]] = []
    rejected_records: list[dict[str, Any]] = []
    if "finnhub" in config:
        finnhub_records, finnhub_status = collect_finnhub(
            config,
            token=_provider_key(secrets, "finnhub"),
            received_at=received_at,
            knowledge_cutoff=until,
            fetcher=capture_provider_fetch,
            sleep=sleep,
            window_start=since,
            window_end=until,
            rejected_records=rejected_records,
        )
    records.extend(finnhub_records)
    source_status.extend(finnhub_status)
    alpha_records: list[dict[str, Any]] = []
    alpha_status: list[dict[str, Any]] = []
    if "alpha_vantage" in config:
        alpha_records, alpha_status = collect_alpha_vantage(
            config,
            token=_provider_key(secrets, "alpha_vantage"),
            received_at=received_at,
            knowledge_cutoff=until,
            fetcher=capture_provider_fetch,
            sleep=sleep,
        )
    records.extend(alpha_records)
    source_status.extend(alpha_status)
    official_records: list[dict[str, Any]] = []
    official_status: list[dict[str, Any]] = []
    if "official_sources" in config:
        official_records, official_status = collect_official_sources(
            config,
            received_at=received_at,
            knowledge_cutoff=until,
            fetcher=capture_provider_fetch,
            sleep=sleep,
        )
    records.extend(official_records)
    source_status.extend(official_status)
    market_records, market_error = collect_yfinance(
        config.get("market", {}).get("symbols", []), received_at=received_at, knowledge_cutoff=until
    )
    records.extend(market_records)
    source_status.append(
        {"source": "yfinance", "records": len(market_records), "error": market_error}
    )
    tickflow_records, tickflow_status = collect_tickflow(
        config.get("tickflow", {}).get("symbols", []),
        endpoint=config.get("tickflow", {}).get("endpoint", ""),
        period=config.get("tickflow", {}).get("period", "1d"),
        count=config.get("tickflow", {}).get("count", 5),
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
            load_astock_snapshot(Path(snapshot), received_at=received_at, knowledge_cutoff=until)
        )
        source_status.append(
            {"source": "astock", "records": len(records) - before, "mode": "optional_snapshot"}
        )
    records, duplicate_records = deduplicate_finnhub_news(records)
    records.sort(
        key=lambda row: (
            str(row.get("source")),
            str(row.get("url")),
            str(row.get("as_of", "")),
            str(row.get("title", "")),
        )
    )
    taxonomy = config.get("taxonomy", {})
    records = [classify_record(record, taxonomy) for record in records]
    records = assign_event_eligibility(records, window_start=since, window_end=until)
    output.mkdir(parents=True, exist_ok=True)
    records_path = output / "RECORDS.jsonl"
    records_path.write_text("".join(canonical(row).decode() for row in records))
    rejected_path = output / "REJECTED-OUT-OF-WINDOW.jsonl"
    rejected_path.write_text("".join(canonical(row).decode() for row in rejected_records))
    duplicate_path = output / "DUPLICATES.jsonl"
    duplicate_path.write_text("".join(canonical(row).decode() for row in duplicate_records))
    manifest = {
        "schema": SCHEMA,
        "execution": {"production_mutation": False, "module": "Pulse"},
        "knowledge_cutoff": until,
        "received_at": received_at,
        "record_count": len(records),
        "records_sha256": sha256(records_path.read_bytes()),
        "rejected_out_of_window": {
            "count": len(rejected_records),
            "sha256": sha256(rejected_path.read_bytes()),
        },
        "duplicates": {
            "count": len(duplicate_records),
            "sha256": sha256(duplicate_path.read_bytes()),
        },
        "sources": source_status,
    }
    (output / "RUN-MANIFEST.json").write_bytes(canonical(manifest))
    output_result = {
        "status": "RUN_COMPLETE",
        "schema": SCHEMA,
        "record_count": len(records),
        "records_sha256": manifest["records_sha256"],
        "source_status": source_status,
        "production_mutation": False,
    }
    (output / "RESULT.json").write_bytes(canonical(output_result))
    checksum_lines = []
    for path in sorted(
        path for path in output.rglob("*") if path.is_file() and path.name != "SHA256SUMS"
    ):
        checksum_lines.append(f"{sha256(path.read_bytes())}  {path.relative_to(output)}")
    (output / "SHA256SUMS").write_text("\n".join(checksum_lines) + "\n")
    return output_result


def resolve_job_output(job_id: str, work_root: Path = DEFAULT_WORK_ROOT) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", job_id):
        raise ValueError("PULSE_JOB_ID_INVALID")
    return work_root / job_id


def write_receipt(
    *,
    result: dict[str, Any],
    job_id: str,
    output: Path,
    receipt_root: Path = DEFAULT_RECEIPT_ROOT,
) -> Path:
    receipt_root.mkdir(parents=True, exist_ok=True)
    receipt = receipt_root / f"{job_id}.json"
    payload = {
        "schema": "pulse.receipt.v1",
        "job_id": job_id,
        "output": str(output),
        "status": result.get("status"),
        "schema_version": result.get("schema"),
        "record_count": result.get("record_count"),
        "records_sha256": result.get("records_sha256"),
        "production_mutation": False,
    }
    receipt.write_bytes(canonical(payload))
    return receipt


class PulseService:
    def __init__(
        self,
        *,
        config_path: Path,
        secrets_path: Path = DEFAULT_SECRETS_PATH,
        work_root: Path = DEFAULT_WORK_ROOT,
        run_root: Path = DEFAULT_RUN_ROOT,
        log_root: Path = DEFAULT_LOG_ROOT,
        receipt_root: Path = DEFAULT_RECEIPT_ROOT,
    ) -> None:
        self.config_path = config_path
        self.secrets_path = secrets_path
        self.work_root = work_root
        self.run_root = run_root
        self.log_root = log_root
        self.receipt_root = receipt_root
        self._run_lock = threading.Lock()

    def _log(self, payload: dict[str, Any]) -> None:
        self.log_root.mkdir(parents=True, exist_ok=True)
        with (self.log_root / "pulse.jsonl").open("ab") as stream:
            stream.write(canonical(payload))

    def _config(self) -> dict[str, Any]:
        config = json.loads(self.config_path.read_bytes())
        if not isinstance(config, dict):
            raise ValueError("PULSE_CONFIG_INVALID")
        if config.get("schema") != SCHEMA:
            raise ValueError("PULSE_CONFIG_INVALID")
        return config

    def readiness(self) -> tuple[int, dict[str, Any]]:
        try:
            config = self._config()
            secrets = load_vendor_secrets(self.secrets_path)
        except FileNotFoundError as exc:
            return 503, {"status": "not_ready", "reason": f"MISSING:{exc.filename}"}
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            return 503, {"status": "not_ready", "reason": f"INVALID:{type(exc).__name__}"}
        required = [name for name in ("finnhub", "alpha_vantage") if name in config]
        providers = {name: name in secrets for name in required}
        return 200, {"status": "ready", "schema": SCHEMA, "providers": providers}

    def execute(self, request: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        if not self._run_lock.acquire(blocking=False):
            return 409, {"status": "busy", "reason": "PULSE_RUN_ALREADY_ACTIVE"}
        try:
            job_id = request.get("job_id")
            since = request.get("since")
            until = request.get("until")
            if (
                not isinstance(job_id, str)
                or not isinstance(since, str)
                or not isinstance(until, str)
            ):
                return 400, {"status": "invalid_request", "reason": "JOB_WINDOW_REQUIRED"}
            if not re.fullmatch(r"\d{14}", since) or not re.fullmatch(r"\d{14}", until):
                return 400, {"status": "invalid_request", "reason": "WINDOW_FORMAT_INVALID"}
            output = resolve_job_output(job_id, self.work_root)
            if output.exists():
                return 409, {
                    "status": "conflict",
                    "reason": "PULSE_JOB_EXISTS",
                    "output": str(output),
                }
            self.run_root.mkdir(parents=True, exist_ok=True)
            self._log({"event": "run_started", "job_id": job_id, "output": str(output)})
            result = run(
                self._config(),
                output,
                since=since,
                until=until,
                secrets_path=self.secrets_path,
            )
            receipt = write_receipt(
                result=result, job_id=job_id, output=output, receipt_root=self.receipt_root
            )
            self._log(
                {
                    "event": "run_completed",
                    "job_id": job_id,
                    "output": str(output),
                    "receipt": str(receipt),
                    "records_sha256": result.get("records_sha256"),
                }
            )
            return 200, {**result, "job_id": job_id, "output": str(output), "receipt": str(receipt)}
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return 400, {"status": "invalid_request", "reason": f"{type(exc).__name__}:{exc}"}
        finally:
            self._run_lock.release()


class _PulseHTTPServer(http.server.ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], service: PulseService) -> None:
        super().__init__(address, _PulseRequestHandler)
        self.service = service


class _PulseRequestHandler(http.server.BaseHTTPRequestHandler):
    server: _PulseHTTPServer

    def _write_json(self, status: int, payload: dict[str, Any]) -> None:
        body = canonical(payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            self._write_json(200, {"status": "healthy", "service": "pulse", "schema": SCHEMA})
            return
        if self.path == "/ready":
            status, payload = self.server.service.readiness()
            self._write_json(status, payload)
            return
        self._write_json(404, {"status": "not_found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/v1/runs":
            self._write_json(404, {"status": "not_found"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            request = json.loads(self.rfile.read(length))
        except (ValueError, json.JSONDecodeError):
            self._write_json(400, {"status": "invalid_request", "reason": "JSON_REQUIRED"})
            return
        if not isinstance(request, dict):
            self._write_json(400, {"status": "invalid_request", "reason": "OBJECT_REQUIRED"})
            return
        status, payload = self.server.service.execute(request)
        self._write_json(status, payload)

    def log_message(self, _format: str, *_args: Any) -> None:
        return


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pulse-cli", description="Run the Pulse supply module")
    subparsers = parser.add_subparsers(dest="command", required=True)
    run_parser = subparsers.add_parser("run", help="run one Pulse collection job")
    run_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    run_parser.add_argument("--secrets", type=Path, default=DEFAULT_SECRETS_PATH)
    run_parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    run_parser.add_argument("--receipt-root", type=Path, default=DEFAULT_RECEIPT_ROOT)
    run_parser.add_argument("--job-id", required=True)
    run_parser.add_argument("--since", required=True, help="UTC YYYYMMDDHHMMSS")
    run_parser.add_argument("--until", required=True, help="UTC YYYYMMDDHHMMSS")
    serve_parser = subparsers.add_parser("serve", help="serve the Pulse HTTP API")
    serve_parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    serve_parser.add_argument("--secrets", type=Path, default=DEFAULT_SECRETS_PATH)
    serve_parser.add_argument("--work-root", type=Path, default=DEFAULT_WORK_ROOT)
    serve_parser.add_argument("--run-root", type=Path, default=DEFAULT_RUN_ROOT)
    serve_parser.add_argument("--log-root", type=Path, default=DEFAULT_LOG_ROOT)
    serve_parser.add_argument("--receipt-root", type=Path, default=DEFAULT_RECEIPT_ROOT)
    serve_parser.add_argument("--host", default="127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8091)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "run":
        output = resolve_job_output(args.job_id, args.work_root)
        if output.exists():
            raise SystemExit("PULSE_JOB_EXISTS:" + str(output))
        result = run(
            json.loads(args.config.read_bytes()),
            output,
            since=args.since,
            until=args.until,
            secrets_path=args.secrets,
        )
        receipt = write_receipt(
            result=result,
            job_id=args.job_id,
            output=output,
            receipt_root=args.receipt_root,
        )
        print(
            json.dumps(
                {**result, "job_id": args.job_id, "output": str(output), "receipt": str(receipt)},
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return 0
    service = PulseService(
        config_path=args.config,
        secrets_path=args.secrets,
        work_root=args.work_root,
        run_root=args.run_root,
        log_root=args.log_root,
        receipt_root=args.receipt_root,
    )
    with _PulseHTTPServer((args.host, args.port), service) as server:
        server.serve_forever()
    return 0


if __name__ == "__main__":
    main()

"""Model-generated explanation layer for the P11 operator projection.

The projection remains deterministic. This module is the only integration point
that may call the already registered decision/chat provider: it batches the
small set of displayed facts into one strict-JSON chat request, validates every
sentence against the sealed fact fields, caches successes by canonical content
key, and renders the exact Chinese placeholder “暂缺” when no validated model
output exists. It never falls back to a unified template sentence.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

SCHEMA = "quanthus.sentiment.explanation-cache.v1"
POLICY_VERSION = "p11-explanation-detach.v1"
PLACEHOLDER = "暂缺"
DEFAULT_BASE_URL = "https://gw.72live.com"
DEFAULT_MODEL = "deepseek-v4.1-flash"
DEFAULT_PATH = "/v1/chat/completions"

EXPLANATION_FIELDS = ("explanation_sentence", "why_matters", "watch")


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def fact_key(row: dict[str, Any]) -> str:
    """Return the content identity for one displayed fact/explanation row."""
    payload = {
        "schema": SCHEMA,
        "kind": row.get("kind"),
        "perspective": row.get("perspective"),
        "title": row.get("title"),
        "direction_label": row.get("direction_label"),
        "impact": row.get("impact"),
        "reliability": row.get("reliability"),
        "evidence_time": row.get("evidence_time"),
    }
    return "sha256:" + hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def default_cache_path(output: Path, result_date: str) -> Path:
    """Return the conventional per-day explanation artifact beside one output package."""
    return Path(output).parent / "explanation-cache" / f"{result_date}.json"


def load_cache(path: Path | None) -> tuple[dict[str, dict[str, str]], str | None]:
    """Read a cache artifact, treating corruption as a bounded cache miss.

    A damaged artifact must not prevent the factual daily report. The caller gets
    an explicit error string for the audit metadata and continues with an empty
    cache; valid rows are still reused.
    """
    if path is None or not Path(path).is_file():
        return {}, None
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return {}, f"EXPLANATION_CACHE_CORRUPT:{type(error).__name__}"
    if not isinstance(payload, dict) or payload.get("schema") != SCHEMA:
        return {}, "EXPLANATION_CACHE_SCHEMA_MISMATCH"
    if payload.get("policy_version") != POLICY_VERSION:
        return {}, "EXPLANATION_CACHE_POLICY_MISMATCH"
    rows = payload.get("items", {}) if isinstance(payload, dict) else {}
    if not isinstance(rows, dict):
        return {}, "EXPLANATION_CACHE_ITEMS_INVALID"
    result: dict[str, dict[str, str]] = {}
    for key, row in rows.items():
        if not isinstance(row, dict):
            continue
        values = {field: str(row.get(field) or "") for field in EXPLANATION_FIELDS}
        if all(values.values()):
            result[str(key)] = values
    return result, None


def write_cache(path: Path, rows: dict[str, dict[str, str]], *, model: str, generated_at: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema": SCHEMA,
        "policy_version": POLICY_VERSION,
        "model": model,
        "generated_at": generated_at,
        "items": dict(sorted(rows.items())),
    }
    data = (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    with tempfile.NamedTemporaryFile(prefix=".explanations.", dir=path.parent, delete=False) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        temporary = Path(stream.name)
    os.replace(temporary, path)


def collect_rows(projection: dict[str, Any]) -> list[dict[str, Any]]:
    """Collect displayed events in stable output order."""
    rows: list[dict[str, Any]] = []
    for card in projection.get("fixed_global_cards", []):
        for event in card.get("events", []):
            rows.append(
                {
                    "kind": "fixed",
                    "perspective": card.get("title"),
                    "event_id": event.get("event_id"),
                    "title": event.get("title"),
                    "direction_label": event.get("direction_label"),
                    "impact": event.get("impact"),
                    "reliability": event.get("reliability"),
                    "evidence_time": event.get("evidence_time"),
                    "target": event,
                }
            )
    dynamic = projection.get("dynamic_lead_card")
    if dynamic:
        rows.append(
            {
                "kind": "dynamic",
                "perspective": "动态主导事件",
                "event_id": dynamic.get("event_id", "dynamic"),
                "title": dynamic.get("title"),
                "direction_label": dynamic.get("direction_label"),
                "impact": dynamic.get("impact"),
                "reliability": dynamic.get("reliability"),
                "evidence_time": dynamic.get("evidence_time"),
                "target": dynamic,
            }
        )
    for alert in projection.get("hard_risk_alerts", []):
        rows.append(
            {
                "kind": "hard_risk",
                "perspective": "系统性硬风险",
                "event_id": alert.get("event_id", alert.get("title")),
                "title": alert.get("title"),
                "direction_label": alert.get("direction_label"),
                "impact": alert.get("impact"),
                "reliability": alert.get("reliability"),
                "evidence_time": alert.get("evidence_time"),
                "target": alert,
            }
        )
    return rows


def _ascii_tokens(text: str) -> set[str]:
    return set(re.findall(r"[A-Za-z0-9]+", text))


def _cjk_chars(text: str) -> set[str]:
    return {char for char in text if "\u4e00" <= char <= "\u9fff"}


def _normal_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def validate_explanation(row: dict[str, Any], values: dict[str, str]) -> list[str]:
    """Return validation errors; an empty list means the text may be displayed."""
    errors: list[str] = []
    source_text = "\n".join(
        str(row.get(key) or "")
        for key in ("title", "direction_label", "impact", "reliability", "perspective", "evidence_time")
    )
    allowed_ascii = _ascii_tokens(source_text)
    title_chars = _cjk_chars(_normal_text(str(row.get("title") or "")))
    fact_chars = title_chars | _cjk_chars(
        _normal_text(str(row.get("impact") or "") + str(row.get("direction_label") or ""))
    )
    forbidden = ("暂缺", "买入", "卖出", "加仓", "TAILWIND", "HEADWIND", "CONFLICT", "READY", "UNAVAILABLE")
    for field in EXPLANATION_FIELDS:
        text = values.get(field, "")
        if not text:
            errors.append(field + ":EMPTY")
            continue
        if len(text) < 8 or len(text) > 120:
            errors.append(field + ":LENGTH")
        if any(term in text for term in forbidden):
            errors.append(field + ":FORBIDDEN")
        if re.search(r"[0-9a-f]{16,}", text):
            errors.append(field + ":HASH")
        raw_unsupported = _ascii_tokens(text) - allowed_ascii
        unsupported = {
            token
            for token in raw_unsupported
            if not (
                any(not token.isdigit() and (token in allowed or allowed in token) for allowed in allowed_ascii)
            )
        }
        if unsupported:
            errors.append(field + ":UNSUPPORTED_ASCII")
        overlap = _cjk_chars(_normal_text(text)) & title_chars
        if title_chars and len(overlap) < min(4, len(title_chars)):
            fact_overlap = _cjk_chars(_normal_text(text)) & fact_chars
            if len(fact_overlap) < min(3, len(fact_chars)):
                errors.append(field + ":LOW_FACT_OVERLAP")
    return errors


def build_prompt(rows: list[dict[str, Any]]) -> list[dict[str, str]]:
    payload_rows = []
    for index, row in enumerate(rows):
        payload_rows.append(
            {
                "id": str(index),
                "板块": row.get("perspective"),
                "事实标题": row.get("title"),
                "方向判断": row.get("direction_label"),
                "影响对象": row.get("impact"),
                "证据可靠性": row.get("reliability"),
                "证据时点": row.get("evidence_time"),
            }
        )
    instructions = (
        "你是财经日报解释层。只根据每条给定事实写中文读者可读文本，不使用外部知识，不补充新事实、"
        "新数字、代码、哈希或交易建议。对每一项返回恰好三个字段："
        "explanation_sentence 是围绕本条事实的一句解释，20-70字；"
        "why_matters 说明该事实为什么影响其影响对象，20-80字；"
        "watch 写下一步最应核实的具体事实或数据，20-80字。"
        "三个字段都必须点名或明确指代本条事实，不使用“因此”“所以”这类解释连接词，"
        "不得使用可以套用到其他事件的泛化模板句。"
        "只输出严格 JSON，格式为 {\"items\":[{\"id\":\"0\",\"explanation_sentence\":\"...\",\"why_matters\":\"...\",\"watch\":\"...\"}]}。"
    )
    return [
        {"role": "system", "content": instructions},
        {"role": "user", "content": json.dumps({"items": payload_rows}, ensure_ascii=False)},
    ]


def parse_generated_json(content: str) -> dict[str, dict[str, str]]:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        start = content.find("{")
        end = content.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("MODEL_OUTPUT_NOT_JSON")
        payload = json.loads(content[start : end + 1])
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError("MODEL_OUTPUT_ITEMS_MISSING")
    result: dict[str, dict[str, str]] = {}
    for item in items:
        if not isinstance(item, dict) or "id" not in item:
            continue
        result[str(item["id"])] = {field: str(item.get(field) or "").strip() for field in EXPLANATION_FIELDS}
    return result


def chat_json_completion(
    messages: list[dict[str, str]],
    *,
    api_key: str,
    base_url: str = DEFAULT_BASE_URL,
    model: str = DEFAULT_MODEL,
    timeout_seconds: float = 60.0,
) -> str:
    url = base_url.rstrip("/") + DEFAULT_PATH
    payload = {
        "model": model,
        "messages": messages,
        "temperature": 0,
        "max_tokens": 6000,
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            body = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:240]
        raise RuntimeError(f"EXPLANATION_HTTP_{error.status}: {detail}") from error
    except (OSError, TimeoutError, json.JSONDecodeError) as error:
        raise RuntimeError(f"EXPLANATION_TRANSPORT: {type(error).__name__}") from error
    try:
        return str(body["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError) as error:
        raise RuntimeError("EXPLANATION_RESPONSE_SHAPE") from error


def apply_explanations(
    projection: dict[str, Any],
    *,
    cache: dict[str, dict[str, str]] | None = None,
    generator: Callable[[list[dict[str, str]]], str] | None = None,
    update_cache: dict[str, dict[str, str]] | None = None,
    batch_size: int = 8,
    deadline_monotonic: float | None = None,
) -> dict[str, Any]:
    """Overlay validated model explanations onto display fields.

    Rows absent from cache/generator output, failing validation, or incomplete are
    explicitly left as 暂缺. No deterministic template is used as a substitute.
    """
    import copy

    result = copy.deepcopy(projection)
    rows = collect_rows(result)
    cache_used = cache is not None
    cache = cache or {}
    missing: list[tuple[int, dict[str, Any]]] = []
    assigned: dict[int, dict[str, str]] = {}
    cache_hits = 0
    for index, row in enumerate(rows):
        key = fact_key(row)
        row["fact_key"] = key
        cached = cache.get(key)
        if cached and not validate_explanation(row, cached):
            assigned[index] = cached
            cache_hits += 1
        else:
            missing.append((index, row))
    generated_count = 0
    failed_count = 0
    deadline_hit = False
    if generator and missing:
        batch_size = max(1, int(batch_size))
        for start in range(0, len(missing), batch_size):
            if deadline_monotonic is not None and time.monotonic() >= deadline_monotonic:
                failed_count += len(missing) - start
                deadline_hit = True
                break
            batch = missing[start : start + batch_size]
            prompt_rows = [row for _index, row in batch]
            try:
                content = generator(build_prompt(prompt_rows))
                parsed = parse_generated_json(content)
            except Exception:
                parsed = {}
            for local_index, (row_index, row) in enumerate(batch):
                values = parsed.get(str(local_index)) or {}
                errors = validate_explanation(row, values)
                if errors:
                    failed_count += 1
                    continue
                assigned[row_index] = values
                if update_cache is not None:
                    update_cache[row["fact_key"]] = values
                generated_count += 1
    for index, row in enumerate(rows):
        values = assigned.get(index)
        target = row["target"]
        if values:
            for field in EXPLANATION_FIELDS:
                target[field] = values[field]
            target["explanation_status"] = "MODEL_GENERATED"
        else:
            for field in EXPLANATION_FIELDS:
                target[field] = PLACEHOLDER
            target["explanation_status"] = "MISSING"
    statuses = [row["target"].get("explanation_status") for row in rows]
    result["explanation_layer"] = {
        "schema": "quanthus.sentiment.explanation-layer.v1",
        "mode": "model_generated",
        "placeholder": PLACEHOLDER,
        "row_count": len(rows),
        "missing_count": statuses.count("MISSING"),
        "cache_used": cache_used,
        "deadline_exceeded": deadline_hit if generator is not None else False,
    }
    return result


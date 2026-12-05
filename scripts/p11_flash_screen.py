"""Shadow-only DeepSeek Flash screening over a frozen fact package."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

SCHEMA = "p11.flash-screen.v1"
DEFAULT_ENDPOINT = "https://gw.72live.com/v1/chat/completions"
DEFAULT_MODEL = "deepseek-v4.1-flash"
DEFAULT_KEY_ENV = "QUANTHUS_DECISION_KEY_MAGPIE"
SYSTEM_INSTRUCTION = (
    "Select events with substantive market, macro or industry impact. "
    "Ignore ordinary price moves and reposts, and do not pad the result. "
    "If no event is important, return an empty clusters array. "
    "Return only a JSON object with a clusters array. "
    "Each cluster must contain flash_cluster_id, member_event_ids, headline, "
    "impacted_scope, materiality and reason. Use only supplied event IDs. "
    "Do not use external search or tools."
)


def canonical(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    ).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("FLASH_INPUT_OBJECT_REQUIRED")
            rows.append(row)
    return rows


def response_clusters(
    payload: dict[str, Any], allowed_ids: set[str]
) -> tuple[list[dict[str, Any]], list[str]]:
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ValueError("FLASH_RESPONSE_CHOICES_MISSING")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise ValueError("FLASH_RESPONSE_CONTENT_MISSING")
    decoded = json.loads(content)
    clusters = decoded.get("clusters") if isinstance(decoded, dict) else None
    if not isinstance(clusters, list):
        raise ValueError("FLASH_RESPONSE_CLUSTERS_REQUIRED")
    invalid_ids: list[str] = []
    valid: list[dict[str, Any]] = []
    for cluster in clusters:
        if not isinstance(cluster, dict):
            raise ValueError("FLASH_RESPONSE_CLUSTER_OBJECT_REQUIRED")
        members = cluster.get("member_event_ids", [])
        if not isinstance(members, list):
            raise ValueError("FLASH_RESPONSE_MEMBER_IDS_REQUIRED")
        invalid_ids.extend(str(value) for value in members if str(value) not in allowed_ids)
        valid.append(cluster)
    return valid, sorted(set(invalid_ids))


def _request(
    endpoint: str,
    key: str,
    model: str,
    records: list[dict[str, Any]],
    *,
    timeout: float,
    fetcher: Callable[[urllib.request.Request, float], tuple[int, dict[str, str], bytes]]
    | None = None,
) -> tuple[int, dict[str, str], bytes, str]:
    allowed_ids = [str(row.get("event_id")) for row in records]
    body = {
        "model": model,
        "messages": [
            {
                "role": "system",
                "content": SYSTEM_INSTRUCTION,
            },
            {
                "role": "user",
                "content": json.dumps(
                    {"records": records, "allowed_event_ids": allowed_ids}, ensure_ascii=False
                ),
            },
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }
    raw_request = canonical(body)
    request = urllib.request.Request(
        endpoint,
        data=raw_request,
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    if fetcher is None:

        def fetcher(
            request: urllib.request.Request, timeout: float
        ) -> tuple[int, dict[str, str], bytes]:
            try:
                with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
                    return (
                        int(response.status),
                        dict(response.headers.items()),
                        response.read(8_000_000),
                    )
            except urllib.error.HTTPError as error:
                return error.code, dict(error.headers.items()), error.read(8_000_000)

    status, headers, response = fetcher(request, timeout)
    return status, headers, response, sha256(raw_request)


def run(
    freeze_dir: Path,
    output: Path,
    *,
    endpoint: str = DEFAULT_ENDPOINT,
    model: str = DEFAULT_MODEL,
    key_env: str = DEFAULT_KEY_ENV,
    batch_size: int = 20,
    interval_seconds: float = 0.0,
    timeout: float = 60.0,
    sleep: Callable[[float], None] = time.sleep,
    fetcher: Callable[[urllib.request.Request, float], tuple[int, dict[str, str], bytes]]
    | None = None,
) -> dict[str, Any]:
    manifest_path = freeze_dir / "RUN-MANIFEST.json"
    input_path = freeze_dir / "FLASH-INPUT.jsonl"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("mode") != "freeze" or not manifest.get("cutoff_binding_sha256"):
        raise ValueError("FLASH_FREEZE_BINDING_REQUIRED")
    rows = load_jsonl(input_path)
    key = os.environ.get(key_env)
    if not key:
        raise ValueError("FLASH_KEY_UNAVAILABLE:" + key_env)
    if batch_size < 1:
        raise ValueError("FLASH_BATCH_SIZE_INVALID")
    output.mkdir(parents=True, exist_ok=True)
    raw_dir = output / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    result_rows: list[dict[str, Any]] = []
    batches = [rows[index : index + batch_size] for index in range(0, len(rows), batch_size)]
    for index, batch in enumerate(batches, 1):
        if index > 1 and interval_seconds > 0:
            sleep(interval_seconds)
        started = time.monotonic()
        request_status = "ANSWERED"
        error = None
        status_code = 0
        headers: dict[str, str] = {}
        response = b""
        request_sha = None
        clusters: list[dict[str, Any]] = []
        invalid_ids: list[str] = []
        try:
            status_code, headers, response, request_sha = _request(
                endpoint, key, model, batch, timeout=timeout, fetcher=fetcher
            )
            if status_code != 200:
                request_status = "HTTP_ERROR"
                error = "HTTP_" + str(status_code)
            else:
                decoded = json.loads(response)
                clusters, invalid_ids = response_clusters(
                    decoded, {str(row.get("event_id")) for row in batch}
                )
                if invalid_ids:
                    request_status = "INVALID_EVENT_IDS"
                    error = "FLASH_RESPONSE_INVALID_EVENT_IDS"
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            request_status = "SCHEMA_OR_TRANSPORT_ERROR"
            error = type(exc).__name__ + ":" + str(exc)
        response_sha = sha256(response)
        raw_path = raw_dir / f"response-{index:04d}-{response_sha}.json"
        raw_path.write_bytes(response)
        usage = {}
        if response:
            try:
                usage = json.loads(response).get("usage", {})
            except json.JSONDecodeError:
                usage = {}
        result_rows.append(
            {
                "schema": SCHEMA,
                "batch_id": f"batch-{index:04d}",
                "record_ids": [str(row.get("event_id")) for row in batch],
                "model": model,
                "provider": "magpie",
                "endpoint": endpoint,
                "request_sha256": request_sha,
                "response_sha256": response_sha,
                "raw_response_path": str(raw_path),
                "status_code": status_code,
                "status": request_status,
                "elapsed_seconds": round(time.monotonic() - started, 3),
                "usage": usage,
                "clusters": clusters,
                "invalid_event_ids": invalid_ids,
                "error": error,
            }
        )
    response_path = output / "FLASH-RESPONSE.jsonl"
    response_path.write_bytes(b"".join(canonical(row) for row in result_rows))
    result = {
        "schema": SCHEMA,
        "production_mutation": False,
        "freeze_manifest_sha256": sha256(manifest_path.read_bytes()),
        "flash_input_sha256": sha256(input_path.read_bytes()),
        "model": model,
        "endpoint": endpoint,
        "batch_count": len(result_rows),
        "answered_batches": sum(row["status"] == "ANSWERED" for row in result_rows),
        "failed_batches": sum(row["status"] != "ANSWERED" for row in result_rows),
        "response_sha256": sha256(response_path.read_bytes()),
    }
    (output / "RESULT.json").write_bytes(canonical(result))
    checksums = []
    for path in sorted(
        path for path in output.rglob("*") if path.is_file() and path.name != "SHA256SUMS"
    ):
        checksums.append(f"{sha256(path.read_bytes())}  {path.relative_to(output)}")
    (output / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="utf-8")
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--endpoint", default=DEFAULT_ENDPOINT)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--key-env", default=DEFAULT_KEY_ENV)
    parser.add_argument("--batch-size", type=int, default=20)
    parser.add_argument("--interval-seconds", type=float, default=0.0)
    parser.add_argument("--timeout", type=float, default=60.0)
    args = parser.parse_args()
    print(json.dumps(run(**vars(args)), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

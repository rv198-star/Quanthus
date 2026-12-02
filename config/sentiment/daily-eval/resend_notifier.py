"""Send one sealed #759 package through the existing Resend configuration."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from urllib import error as urllib_error
from urllib import request

from operator_mail import build

RECIPIENT = "61718@qq.com"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _settings() -> tuple[str, str, str, str]:
    api_key = os.environ.get("QUANTHUS_RESEND_API_KEY", "").strip()
    sender = os.environ.get("QUANTHUS_RESEND_FROM", "").strip()
    secret_path = os.environ.get("MAIL", "").strip()
    if not api_key and secret_path:
        secret = json.loads(Path(secret_path).read_bytes())
        api_key = str(secret["api_key"]).strip()
        sender = sender or str(secret["sender"]).strip()
    if not api_key or not sender:
        raise RuntimeError("RESEND_CONFIGURATION_MISSING")
    return (
        api_key,
        sender,
        os.environ.get("QUANTHUS_RESEND_API_URL", "https://api.resend.com/emails"),
        RECIPIENT,
    )


def _atomic(path: Path, value: dict[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
    with tempfile.NamedTemporaryFile(
        prefix=f".{path.name}.", dir=path.parent, delete=False
    ) as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        temporary = Path(stream.name)
    os.replace(temporary, path)


def _bounded_error(exc: BaseException) -> str:
    return " ".join(str(exc).split())[:300] or type(exc).__name__


def _retryable_http(code: int) -> bool:
    return code == 429 or 500 <= code <= 599


def _flatten_strings(value: object) -> list[str]:
    if isinstance(value, dict):
        result = []
        for item in value.values():
            result.extend(_flatten_strings(item))
        return result
    if isinstance(value, (list, tuple, set)):
        result = []
        for item in value:
            result.extend(_flatten_strings(item))
        return result
    if value in (None, "", "UNAVAILABLE"):
        return []
    return [str(value)]


def _skip_receipt(
    output: Path, result_date: str, package_sha: str, sealed_at: str | None, reason: str
) -> dict[str, object]:
    package_dir = output / result_date
    transport = package_dir / "TRANSPORT-RECEIPT.json"
    idempotency_key = f"p11-759-sealed:{result_date}:{package_sha}"
    record = {
        "schema": "quanthus.sentiment.resend-transport-receipt.v1",
        "provider": "resend",
        "message_id": None,
        "http_status": None,
        "submitted_at": None,
        "attempts": 0,
        "last_error": reason,
        "delivery_status": "not_sent_input_incomplete",
        "delivery_at": None,
        "idempotency_key": idempotency_key,
        "sealed_package_sha256": package_sha,
        "sealed_at": sealed_at,
        "result_date": result_date,
        "receipt_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    _atomic(transport, record)
    return {"status": "not_ready", "reason": reason, "receipt": str(transport)}


def send(
    sealed: Path,
    output: Path,
    expected_result_date: str | None = None,
    *,
    allow_late_recovery: bool = False,
    recovery_completion: Path | None = None,
) -> dict[str, object]:
    receipt_path = sealed / "SEALED.json"
    publication_path = sealed / "PUBLICATION.json"
    if not receipt_path.is_file() or not publication_path.is_file():
        return {"status": "not_ready", "reason": "SEALED_OR_PUBLICATION_MISSING"}
    receipt = json.loads(receipt_path.read_bytes())
    publication = json.loads(publication_path.read_bytes())
    package_sha = digest(receipt_path)
    if publication.get("receipt_sha256") != package_sha:
        raise RuntimeError("PUBLICATION_RECEIPT_DIGEST_MISMATCH")
    result_date = str(receipt["result_date"])
    if expected_result_date is not None and result_date != expected_result_date:
        return {"status": "not_ready", "reason": "SEALED_RESULT_DATE_MISMATCH"}
    publication_status = publication.get("status")
    late_recovery = publication_status == "LATE" and allow_late_recovery
    if publication_status != "ON_TIME" and not late_recovery:
        return {"status": "not_ready", "reason": "PUBLICATION_NOT_ON_TIME"}
    recovery_sha = None
    if late_recovery:
        if recovery_completion is None or not recovery_completion.is_file():
            return {"status": "not_ready", "reason": "RECOVERY_COMPLETION_MISSING"}
        recovery = json.loads(recovery_completion.read_bytes())
        recovery_sha = digest(recovery_completion)
        if (
            recovery.get("completion_outcome") != "COMPLETE_LATE"
            or recovery.get("status") != "COMPLETE"
            or recovery.get("counts", {}).get("pending") != 0
        ):
            return {"status": "not_ready", "reason": "RECOVERY_COMPLETION_INCOMPLETE"}
    if not receipt.get("sealed_at"):
        return {"status": "not_ready", "reason": "SEALED_AT_MISSING"}
    if receipt.get("missing_windows") or receipt.get("missing_slots"):
        return _skip_receipt(
            output,
            result_date,
            package_sha,
            receipt.get("sealed_at"),
            "INPUT_WINDOW_INCOMPLETE",
        )
    package_dir = output / result_date
    transport = package_dir / "TRANSPORT-RECEIPT.json"
    if transport.is_file():
        prior = json.loads(transport.read_bytes())
        if prior.get("delivery_status") in {"submitted_unverified", "delivered"}:
            return {
                "status": "skipped",
                "receipt": str(transport),
                "idempotency_key": prior["idempotency_key"],
            }
    build(sealed, package_dir)
    draft = json.loads((package_dir / "EMAIL-PACKAGE.json").read_bytes())
    api_key, sender, api_url, recipient = _settings()
    idempotency_key = f"p11-759-sealed:{result_date}:{package_sha}"
    body = (package_dir / "EMAIL-DRAFT.md").read_text()
    if late_recovery:
        body = (
            "运行标签：COMPLETE_LATE / RECOVERY\n"
            "本邮件对应迟到封存结果，恢复回件已完成，未按时封存。\n"
            f"恢复完成件 SHA256：{recovery_sha}\n\n" + body
        )
    payload = {
        "from": sender,
        "to": [recipient],
        "subject": (
            f"Quanthus 舆情评测日报 {result_date} COMPLETE_LATE RECOVERY"
            if late_recovery
            else f"Quanthus 舆情评测日报 {result_date} {publication_status}"
        ),
        "text": body,
    }
    try:
        configured_retries = int(os.environ.get("QUANTHUS_RESEND_RETRIES", "2"))
    except ValueError as exc:
        raise RuntimeError("RESEND_RETRIES_INVALID") from exc
    max_attempts = min(max(configured_retries + 1, 1), 3)
    try:
        timeout = min(max(float(os.environ.get("QUANTHUS_RESEND_TIMEOUT_SECONDS", "15")), 1), 30)
    except ValueError as exc:
        raise RuntimeError("RESEND_TIMEOUT_INVALID") from exc
    last_error = None
    submitted_at = None
    http_status = None
    provider_id = None
    for attempt in range(1, max_attempts + 1):
        try:
            req = request.Request(
                api_url,
                data=json.dumps(payload, ensure_ascii=False).encode(),
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "Idempotency-Key": idempotency_key,
                    "User-Agent": "Quanthus-Sentiment-Notifier/1.0",
                },
                method="POST",
            )
            with request.urlopen(req, timeout=timeout) as response:
                http_status = response.getcode()
                body = json.loads(response.read(8192) or b"{}")
            if not isinstance(body, dict) or not isinstance(body.get("id"), str) or not body["id"]:
                raise RuntimeError("RESEND_PROVIDER_RESPONSE_ID_MISSING")
            provider_id = body["id"]
            submitted_at = datetime.now().astimezone().isoformat(timespec="seconds")
            break
        except urllib_error.HTTPError as exc:
            http_status = exc.code
            try:
                detail = exc.read(1024).decode("utf-8", errors="replace")
            except OSError:
                detail = ""
            last_error = f"HTTP_{exc.code}" + (f": {_bounded_error(detail)}" if detail else "")
            if not _retryable_http(exc.code):
                break
        except (OSError, ValueError, RuntimeError) as exc:
            last_error = _bounded_error(exc)
        if attempt < max_attempts:
            time.sleep((30, 120)[attempt - 1])
    if provider_id is None:
        record = {
            "schema": "quanthus.sentiment.resend-transport-receipt.v1",
            "provider": "resend",
            "message_id": None,
            "http_status": http_status,
            "submitted_at": submitted_at,
            "attempts": attempt,
            "last_error": last_error,
            "delivery_status": "failed",
            "delivery_at": None,
            "idempotency_key": idempotency_key,
            "sealed_package_sha256": package_sha,
            "sealed_at": receipt.get("sealed_at"),
            "result_date": result_date,
            "publication_status": publication_status,
            "late_recovery": late_recovery,
            "recovery_completion_sha256": recovery_sha,
            "versions": receipt.get("versions"),
            "recipient": recipient,
            "receipt_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        _atomic(transport, record)
        return record
    record = {
        "schema": "quanthus.sentiment.resend-transport-receipt.v1",
        "provider": "resend",
        "message_id": provider_id,
        "http_status": http_status,
        "submitted_at": submitted_at,
        "attempts": attempt,
        "last_error": last_error,
        "delivery_status": "submitted_unverified",
        "delivery_at": None,
        "idempotency_key": idempotency_key,
        "sealed_package_sha256": package_sha,
        "sealed_at": receipt.get("sealed_at"),
        "result_date": result_date,
        "publication_status": publication_status,
        "late_recovery": late_recovery,
        "recovery_completion_sha256": recovery_sha,
        "versions": receipt.get("versions"),
        "recipient": recipient,
        "receipt_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "data_confidence": sorted(
            {
                value
                for card in draft.get("cards", [])
                for value in _flatten_strings(card.get("data_confidence"))
            }
        ),
        "source_arrival_at": sorted(
            {
                value
                for card in draft.get("cards", [])
                for value in _flatten_strings(card.get("source_arrival_at"))
            }
        ),
        "missing_items": sorted(
            {
                value
                for card in draft.get("cards", [])
                for value in _flatten_strings(card.get("missing_items"))
            }
        ),
    }
    _atomic(transport, record)
    return record


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sealed", type=Path, required=True)
    parser.add_argument("--result-date", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--allow-late-recovery", action="store_true")
    parser.add_argument("--recovery-completion", type=Path)
    args = parser.parse_args()
    sealed = args.sealed
    if not (sealed / "SEALED.json").is_file():
        sealed = sealed / args.result_date
    print(
        json.dumps(
            send(
                sealed,
                args.out,
                expected_result_date=args.result_date,
                allow_late_recovery=args.allow_late_recovery,
                recovery_completion=args.recovery_completion,
            ),
            ensure_ascii=False,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()

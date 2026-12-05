#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path
from urllib.request import HTTPRedirectHandler, Request, build_opener

SEND_URL = "https://api.resend.com/emails"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def env(path: Path) -> dict[str, str]:
    values = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".mail-", dir=path.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(name, path)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--event", required=True, type=Path)
    parser.add_argument("--env", required=True, type=Path)
    parser.add_argument("--state", required=True, type=Path)
    args = parser.parse_args()
    event = json.loads(args.event.read_text(encoding="utf-8"))
    settings = env(args.env)
    token = os.environ.get("QUANTHUS_RESEND_API_KEY", "")
    sender = settings.get("QUANTHUS_RESEND_FROM", "")
    recipients = [x.strip() for x in settings.get("QUANTHUS_RESEND_TO", "").split(",") if x.strip()]
    if not token or "@" not in sender or not recipients:
        print("MAIL_CONFIG_INVALID")
        return 2
    status = event.get("status")
    status_text = "成功" if status == "SUCCESS" else "失败"
    subject = f"[OCI-US Daily同步{status_text}] Quanthus {event['market_date']}"
    lines = [
        f"数据日期：{event['market_date']}",
        "同步来源：CN01",
        f"同步状态：{status_text}",
        f"封包 SHA-256：{event.get('manifest_sha256', '未提供')}",
        f"成员数：{event.get('member_count', 0)}",
        f"字节数：{event.get('bytes', 0)}",
    ]
    if event.get("target"):
        lines.insert(2, f"目标目录：{event['target']}/")
    if status != "SUCCESS":
        lines.append(f"失败原因：{event.get('reason', '未提供')}")
    lines.extend([f"完成时间：{time.strftime('%Y-%m-%dT%H:%M:%S%z')}", f"结果：{event.get('outcome', '')}"])
    payload = json.dumps({"from": sender, "to": recipients, "subject": subject, "text": "\n".join(lines)}).encode()
    event_id = f"oci-us-daily-sync-{event['market_date']}-{event['release_id']}-{status}-{event.get('reason', '')}"
    key = hashlib.sha256(event_id.encode()).hexdigest()
    receipt = args.state / (key + ".json")
    if receipt.exists() and json.loads(receipt.read_bytes()).get("status") == "sent":
        return 0
    attempts = max(1, min(3, int(settings.get("QUANTHUS_RESEND_RETRIES", "1")) + 1))
    timeout = int(settings.get("QUANTHUS_RESEND_TIMEOUT_SECONDS", "15"))
    for attempt in range(1, attempts + 1):
        atomic(receipt, {"status": "submitting", "attempts": attempt, "event_id": event_id})
        try:
            req = Request(SEND_URL, data=payload, headers={"Authorization": "Bearer " + token,
                "Idempotency-Key": key, "Content-Type": "application/json", "Accept": "application/json",
                "User-Agent": "Quanthus-OCI-US-Daily-Sync/1.0"}, method="POST")
            with build_opener(NoRedirect).open(req, timeout=timeout) as response:
                reply = json.loads(response.read(8192))
            if not isinstance(reply.get("id"), str) or not reply["id"]:
                raise RuntimeError("MAIL_PROVIDER_RECEIPT_MISSING")
            atomic(receipt, {"status": "sent", "attempts": attempt, "event_id": event_id})
            print("mail=sent")
            return 0
        except Exception:
            atomic(receipt, {"status": "failed", "attempts": attempt, "event_id": event_id})
            if attempt < attempts:
                time.sleep(1)
    print("mail=failed")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

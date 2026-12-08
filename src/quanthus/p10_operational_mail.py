"""Task-local operational API mail; no data imports or notification service."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Any
from urllib import request
from zoneinfo import ZoneInfo

EVENT_KEYS = {
    "kind",
    "run_id",
    "role",
    "market_date",
    "status",
    "reason",
    "observed_at",
    "pipeline_revision",
    "manifests",
    "execution_authorized",
}
STATUSES = {"complete", "partial", "closed", "busy", "failed"}
_NODE = os.environ.get("QUANTHUS_NODE", "cn01")
if not re.fullmatch(r"[a-z0-9-]{1,32}", _NODE):
    raise ValueError("QUANTHUS_NODE_INVALID")
CN01_DAILY_RECEIPTS = Path("/srv/quanthus/receipts") / f"{_NODE}-daily-collection"


def atomic(path: Path, value: dict[str, Any]) -> None:
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex)
    with temporary.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def validate(value: dict[str, Any]) -> None:
    if (
        set(value) != EVENT_KEYS
        or value["kind"] != "p10-container-job-event-v1"
        or value["role"] not in {"daily", "recovery", "weekly"}
        or value["status"] not in STATUSES
        or value["execution_authorized"] is not False
        or not re.fullmatch(r"[a-z0-9-]{1,100}", str(value["run_id"]))
        or not re.fullmatch(r"[A-Z0-9_]{1,100}", str(value["reason"]))
        or not re.fullmatch(r"[0-9a-f]{40}", str(value["pipeline_revision"]))
        or not isinstance(value["manifests"], list)
        or any(not re.fullmatch(r"sha256:[0-9a-f]{64}", str(h)) for h in value["manifests"])
    ):
        raise ValueError("P10_OPERATIONAL_EVENT_INVALID")
    date.fromisoformat(value["market_date"])
    if datetime.fromisoformat(value["observed_at"]).tzinfo is None:
        raise ValueError("P10_EVENT_CLOCK_REQUIRES_ZONE")
    if value["status"] == "complete" and not value["manifests"]:
        raise ValueError("P10_COMPLETE_EVENT_REQUIRES_VERIFIED_MANIFEST")


def render_event(value: dict[str, Any]) -> tuple[str, str]:
    """Present only the validated terminal event; never infer data or backup gates."""
    validate(value)
    role = {"daily": "每日数据", "recovery": "数据补建", "weekly": "每周数据"}[value["role"]]
    status = {
        "complete": "完成",
        "partial": "部分完成",
        "closed": "休市处理完成",
        "busy": "已有任务运行",
        "failed": "失败",
    }[value["status"]]
    late = value["reason"].startswith("LATE_RECOVERY_")
    reason = value["reason"].removeprefix("LATE_RECOVERY_")
    descriptions = {
        ("complete", "QUALIFIED_1D_NATIVE5M"): "日频和 5 分钟 ODS/DWD 已构建完成，并通过验证。",
        ("partial", "CORE_READY_5M_HELD_SOURCE_QUALITY"): (
            "日频核心数据已就绪；5 分钟来源未通过质量检查，完整 Daily 尚未完成。"
        ),
        ("partial", "CORE_READY_5M_PENDING"): (
            "日频核心数据已就绪；5 分钟数据仍待完成，完整 Daily 尚未完成。"
        ),
        ("partial", "WEEKLY_FINANCIAL_VERIFIED_OTHER_DOMAINS_HELD"): (
            "每周财务数据已通过验证；其他领域仍暂缓，完整 Weekly 尚未完成。"
        ),
        ("closed", "AUTHORITATIVE_CLOSED_EVENT_SOURCE_READY"): (
            "交易日历确认当日休市，事件来源已就绪；此结果不代表交易日行情构建成功。"
        ),
        ("busy", "DATE_WRITER_ALREADY_ACTIVE"): (
            "同一日期已有构建任务运行，本次未重复启动。请等待在途任务的最终结果。"
        ),
        ("failed", "CONTAINER_RUN_FAILED"): (
            "采集或构建任务未完成。本通知没有具体故障详情，需要查看对应运行日志。"
        ),
        ("failed", "ASTOCK_DAILY_CUTOFF"): (
            "Astock Daily 到北京时间 21:00 仍未采集完成，已停止当日自动采集。"
        ),
    }
    fallback = {
        "complete": "任务已完成，并取得验收清单；具体通过范围以对应运行记录为准。",
        "partial": "任务仅部分完成，尚不能视为完整交付；具体范围请查看运行记录。",
        "closed": "任务报告休市处理完成；具体处理范围请查看运行记录。",
        "busy": "已有任务占用运行资源；最终结果请查看运行记录。",
        "failed": "任务失败，尚未确认完整交付；具体原因请查看运行日志。",
    }
    test = value["reason"].startswith("ACCEPTANCE_")
    label = status + ("·延迟" if late else "") + ("·测试" if test else "")
    subject = f"【{label}】Quanthus {value['market_date']} {role}"
    if test:
        subject += "（通道验收测试）"
    observed = datetime.fromisoformat(value["observed_at"]).astimezone(ZoneInfo("Asia/Shanghai"))
    lines = [
        f"数据日期：{value['market_date']}",
        f"处理结果：{role}{status}",
        descriptions.get((value["status"], reason), fallback[value["status"]]),
        f"记录时间：{observed:%Y-%m-%d %H:%M:%S}（北京时间）",
    ]
    if test:
        lines.insert(0, "这是邮件通道验收测试，不代表真实数据任务结果。")
    if late:
        lines.append("时效说明：本次属于延迟补建，未达到原定按时交付目标。")
    if reason != "ASTOCK_DAILY_CUTOFF":
        lines.extend(["", "GDrive 备份由独立同步任务确认，本通知仅说明数据任务结果。"])
    lines.extend(
        [
            "",
            "排查信息（需要时使用）：",
            f"任务编号：{value['run_id']}",
            f"代码版本：{value['pipeline_revision'][:12]}",
            f"状态代码：{value['reason']}",
        ]
    )
    return subject, "\n".join(lines)


def _event_key(value: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _previous_notification(
    event: Path, state: Path, value: dict[str, Any]
) -> tuple[dict[str, Any], str] | None:
    """Use only same-day durable job events and their existing successful mail receipts."""
    sent = []
    for role in ("daily", "recovery"):
        for peer in event.parent.glob(f"{role}-{value['market_date']}-*.json"):
            if peer == event:
                continue
            if peer.is_symlink() or peer.stat().st_size > 8192:
                raise ValueError("P10_MAIL_SMALL_PHYSICAL_EVENT_REQUIRED")
            prior = json.loads(peer.read_bytes())
            validate(prior)
            if (
                prior["market_date"] != value["market_date"]
                or prior["role"] != role
                or peer.name != prior["run_id"] + ".json"
            ):
                raise ValueError("P10_MAIL_PEER_IDENTITY_DIFFERS")
            key = _event_key(prior)
            receipt = state / (key + ".json")
            if receipt.is_symlink():
                raise ValueError("P10_MAIL_PHYSICAL_RECEIPT_REQUIRED")
            if receipt.exists():
                record = json.loads(receipt.read_bytes())
                if record.get("event_sha256") != key:
                    raise ValueError("P10_MAIL_RECEIPT_IDENTITY_DIFFERS")
                if record.get("status") == "sent" and not prior["reason"].startswith("ACCEPTANCE_"):
                    sent.append((prior, key))
    return max(
        sent,
        key=lambda pair: (datetime.fromisoformat(pair[0]["observed_at"]), pair[1]),
        default=None,
    )


def deliver(event: Path, state: Path, secret: Path, *, attempts: int = 2) -> str:
    """API idempotency plus a durable local receipt, independent of Docker."""
    if event.is_symlink() or event.stat().st_size > 8192:
        raise ValueError("P10_MAIL_SMALL_PHYSICAL_EVENT_REQUIRED")
    value = json.loads(event.read_bytes())
    validate(value)
    if attempts not in {1, 2}:
        raise ValueError("P10_MAIL_BOUNDED_ATTEMPTS_REQUIRED")
    key = _event_key(value)
    if state.resolve() != state.absolute():
        raise ValueError("P10_MAIL_PHYSICAL_STATE_REQUIRED")
    state.mkdir(parents=True, exist_ok=True)
    # Daily and its recovery check share one lock, including failed/partial events.
    # The original per-event API key and successful receipts remain immutable.
    scope = "daily-" + value["market_date"] if value["role"] in {"daily", "recovery"} else key
    with (state / (scope + ".lock")).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        receipt = state / (key + ".json")
        if receipt.exists():
            status = json.loads(receipt.read_bytes()).get("status")
            if status == "sent":
                return "already_sent"
            if status == "suppressed_unchanged":
                return "unchanged_result_already_sent"
        if (
            value["role"] in {"daily", "recovery"}
            and value["status"] in {"complete", "closed"}
            and value["manifests"]
            and not value["reason"].startswith("ACCEPTANCE_")
        ):
            previous = _previous_notification(event, state, value)
            if previous is not None:
                prior, previous_key = previous
                if (
                    prior["status"] == value["status"]
                    and sorted(prior["manifests"]) == sorted(value["manifests"])
                    and prior["reason"].removeprefix("LATE_RECOVERY_")
                    == value["reason"].removeprefix("LATE_RECOVERY_")
                ):
                    atomic(
                        receipt,
                        {
                            "status": "suppressed_unchanged",
                            "event_sha256": key,
                            "duplicate_of_event_sha256": previous_key,
                        },
                    )
                    return "unchanged_result_already_sent"
        # Runtime injection only: never bake a key into image ENV/ARG/layers.
        # Legacy file input remains readable for earlier independent send receipts.
        if "QUANTHUS_RESEND_API_KEY" in os.environ:
            settings = {
                "api_key": os.environ["QUANTHUS_RESEND_API_KEY"],
                "sender": os.environ.get("QUANTHUS_RESEND_FROM", "report@mindthus.com"),
                "recipients": [
                    v.strip()
                    for v in os.environ.get("QUANTHUS_RESEND_TO", "61718@qq.com").split(",")
                ],
            }
        else:
            settings = json.loads(secret.read_bytes())
        timeout = int(os.environ.get("QUANTHUS_RESEND_TIMEOUT_SECONDS", "15"))
        attempts = int(os.environ.get("QUANTHUS_RESEND_RETRIES", str(attempts - 1))) + 1
        if not 1 <= timeout <= 30 or attempts not in {1, 2}:
            raise ValueError("P10_MAIL_NOTIFICATION_BUDGET_INVALID")
        if (
            set(settings) != {"api_key", "sender", "recipients"}
            or not isinstance(settings["api_key"], str)
            or not settings["api_key"]
            or not isinstance(settings["sender"], str)
            or not settings["sender"]
            or not isinstance(settings["recipients"], list)
            or not 1 <= len(settings["recipients"]) <= 10
            or any(not isinstance(x, str) or "@" not in x for x in settings["recipients"])
        ):
            raise ValueError("P10_MAIL_PRIVATE_SETTINGS_INVALID")
        subject, body = render_event(value)
        payload = {
            "from": settings["sender"],
            "to": settings["recipients"],
            "subject": subject,
            "text": body,
        }
        for attempt in range(attempts):
            try:
                req = request.Request(
                    "https://api.resend.com/emails",
                    data=json.dumps(payload).encode(),
                    headers={
                        "Authorization": "Bearer " + settings["api_key"],
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                        "User-Agent": "Quanthus-Warehouse-Notifier/1.0",
                        "Idempotency-Key": key,
                    },
                    method="POST",
                )
                with request.urlopen(req, timeout=timeout) as response:
                    reply = json.loads(response.read(8192))
                if not isinstance(reply.get("id"), str) or not reply["id"]:
                    raise ValueError("P10_MAIL_PROVIDER_RECEIPT_MISSING")
                atomic(receipt, {"status": "sent", "event_sha256": key, "attempts": attempt + 1})
                return "sent"
            except Exception:
                # Never retain API responses, exception strings or credential contents.
                atomic(receipt, {"status": "failed", "event_sha256": key, "attempts": attempt + 1})
                if attempt + 1 < attempts:
                    time.sleep(1)
        raise RuntimeError("P10_OPERATIONAL_MAIL_FAILED_EVENT_RETAINED")


def notify(event: Path, state: Path, secret: Path) -> str:
    """Notification failure never changes the sealed data job's disposition."""
    try:
        return deliver(event, state, secret)
    except Exception:
        return "failed_event_retained"


def notify_cn01_daily_failure(event: Path) -> str:
    if (
        event.parent.resolve() != CN01_DAILY_RECEIPTS / "events"
        or event.is_symlink() or event.stat().st_size > 8192
    ):
        raise ValueError("CN01_DAILY_MAIL_EVENT_DESTINATION_INVALID")
    value = json.loads(event.read_bytes())
    validate(value)
    node = os.environ.get("QUANTHUS_NODE", "cn01")
    run_id = f"daily-{value['market_date']}-{node}-astock"
    if (
        value["role"] != "daily" or value["status"] != "failed"
        or value["reason"] != "ASTOCK_DAILY_CUTOFF"
        or value["run_id"] != run_id or event.name != run_id + ".json"
    ):
        raise ValueError("CN01_DAILY_MAIL_EVENT_INVALID")
    if any(not os.environ.get("QUANTHUS_RESEND_" + key) for key in ("API_KEY", "FROM", "TO")):
        return "failed_event_retained"
    return notify(event, CN01_DAILY_RECEIPTS / "mail", Path("/run/secrets/mail.json"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--event", type=Path, required=True)
    parser.add_argument("--cn01-daily-failure", action="store_true")
    args = parser.parse_args()
    if args.cn01_daily_failure:
        result = notify_cn01_daily_failure(args.event)
    else:
        if args.event.parent.resolve() != Path("/run/events"):
            raise ValueError("P10_MAIL_EVENT_DESTINATION_INVALID")
        result = notify(args.event, Path("/run/mail"), Path("/run/secrets/mail.json"))
    print(json.dumps({"mail": result}))
    if result == "failed_event_retained":
        raise SystemExit(2)


if __name__ == "__main__":
    main()

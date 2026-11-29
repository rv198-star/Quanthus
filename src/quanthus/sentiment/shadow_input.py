"""Read the locally approved P10 #735 shadow slice and bind each text to its receipt."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path

from .runtime import BJT, SCHEMA, JsonRow, _clock

OWNER_SCHEMA = "quanthus.p10.735.shadow-input.owner-return.v1"
MANIFEST_SCHEMA = "quanthus.p10.735.shadow-slice-manifest.v1"


def _bound(path: Path, expected: str, reason: str) -> bytes:
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(reason)
    return raw


def _require(passed: bool, reason: str) -> None:
    if not passed:
        raise ValueError(reason)


def _admit(root: Path, path: Path, sums: dict[str, str], expected: str) -> tuple[bytes, JsonRow]:
    _require(path.resolve().is_relative_to(root), "MEMBER_PATH_OUTSIDE_BUNDLE")
    _require(sums.get(path.relative_to(root).as_posix()) == expected, "MEMBER_DIGEST_UNBOUND")
    raw = _bound(path, expected, "MEMBER_SHA256_MISMATCH")
    return raw, {"ref": str(path), "sha256": expected}


def _title(text: str, item_id: str) -> str:
    return next(
        (
            line
            for line in map(str.strip, text.splitlines()[:24])
            if len(line) < 120
            and line.endswith(("公告", "决议", "报告", "意见", "函"))
            and not line.startswith("#")
        ),
        f"巨潮公告 {item_id}",
    )


def _convert(
    root: Path, member: JsonRow, owner: JsonRow, sums: dict[str, str], pins: list[JsonRow]
) -> JsonRow:
    path = root / member["consumer_path"]
    kind = member["kind"]
    news = kind == "flash-news-fulltext"
    _require(news or kind == "announcement-extracted-markdown", "UNSUPPORTED_SHADOW_MEMBER")
    expected = member["member_sha256"] if news else member["markdown_sha256"]
    version = member["member_sha256"] if news else member["pdf_sha256"]
    item_id = member["source_document_id"]
    _require(
        (owner["kind"], owner["source"], owner["source_document_id"])
        == (kind, member["source"], item_id)
        and Path(owner["path"]) == path
        and owner["content_sha256"] == expected
        and owner["source_version_sha256"] == version
        and all(
            owner[k] == member[k]
            for k in (
                "published_at",
                "published_precision",
                "version_first_seen_at",
                "receipt_response_completed_at",
            )
        )
        and member["qualification"] == "RAW_CAPTURE_ONLY",
        "OWNER_MEMBER_VERSION_MISMATCH",
    )
    raw, ref = _admit(root, path, sums, expected)
    evidence = [ref, *pins]
    received = [
        _clock(member[k]) for k in ("version_first_seen_at", "receipt_response_completed_at")
    ]
    if news:
        item = json.loads(raw)
        payload = item["payload"]
        source_receipt = item["raw_source_receipt"]
        _require(
            item["schema"] == "quanthus.p10.forward-text-record.v1"
            and item["qualification"] == "RAW_CAPTURE_ONLY"
            and item["semantic_sha256"] == member["semantic_sha256"]
            and item["version_first_seen_at"] == member["version_first_seen_at"]
            and item["source_artifact_known_at"] == member["source_artifact_known_at"]
            and source_receipt["response_completed_at"] == member["receipt_response_completed_at"]
            and (payload["source_document_id"], payload["source"]) == (item_id, member["source"])
            and payload["source_publication"]["published_at"] == member["published_at"]
            and payload["source_publication"]["precision"] == member["published_precision"],
            "FLASH_SOURCE_VERSION_MISMATCH",
        )
        _require(
            source_receipt["http_status"] == 200 and source_receipt["truncated"] is False,
            "FLASH_SOURCE_INCOMPLETE",
        )
        received.append(_clock(item["source_artifact_known_at"]))
        title, content, url, grade = (
            payload["title"],
            payload["body"],
            payload["source_url"],
            "attributed",
        )
        _require(isinstance(content, str), "FLASH_BODY_TYPE_INVALID")
        _require(bool(content.strip()), "FLASH_BODY_EMPTY")
    else:
        source, extraction, archive = (
            _read_provenance(root, path, member, sums, filename, evidence)
            for filename in ("SOURCE.json", "EXTRACTION.json", "ARCHIVED.json")
        )
        pdf = source["source_receipt"]
        _require(
            source["sha256"]
            == extraction["pdf_sha256"]
            == archive["sha256"]
            == pdf["raw"]["sha256"]
            == version
            and source["metadata_member_sha256"] == member["member_sha256"]
            and source["bytes"]
            == archive["bytes"]
            == pdf["raw"]["size_bytes"]
            == member["pdf_bytes"]
            and extraction["markdown"]["sha256"] == expected
            and extraction["markdown"]["size_bytes"] == member["markdown_bytes"] == len(raw)
            and extraction["markdown"]["commit_interval"]["end"] == member["markdown_commit_end"]
            and extraction["state"] == member["extraction_state"],
            "ANNOUNCEMENT_SOURCE_VERSION_MISMATCH",
        )
        _require(
            extraction["state"] == "EXTRACTED"
            and extraction["truncated"] is False
            and extraction["failed_pages"] == []
            and pdf["http_status"] == 200
            and pdf["truncated"] is False,
            "ANNOUNCEMENT_BODY_INCOMPLETE",
        )
        received.extend(
            _clock(t)
            for t in (
                pdf["response_completed_at"],
                extraction["extracted_at"],
                extraction["markdown"]["commit_interval"]["end"],
            )
        )
        content = raw.decode("utf-8")
        title, url, grade = _title(content, item_id), source["source_url"], "official"
    return {
        "id": item_id,
        "source_id": member["source"],
        "kind": "news" if news else "disclosure",
        "revision": version,
        "published_at": member["published_at"],
        "precision": "EXACT",
        "received_at": max(received).astimezone(BJT).isoformat(),
        "title": title,
        "content": content,
        "url": url,
        "grade": grade,
        "content_sha256": sha256(content.encode()).hexdigest(),
        "uses": ["stage1_actual_shadow"],
        "evidence": evidence,
        "basis": "P10 #735 RAW_TRIAL_ONLY 同版收件及正文就绪钟。",
    }


def _read_provenance(
    root: Path,
    path: Path,
    member: JsonRow,
    sums: dict[str, str],
    filename: str,
    evidence: list[JsonRow],
) -> JsonRow:
    raw, ref = _admit(
        root, path.parent / filename, sums, member["provenance_files"][filename]["sha256"]
    )
    evidence.append(ref)
    result: JsonRow = json.loads(raw)
    return result


def load_shadow(owner_path: Path, owner_sha: str, target_date: str) -> JsonRow:
    owner_path = owner_path.resolve()
    owner = json.loads(_bound(owner_path, owner_sha, "OWNER_RETURN_SHA256_MISMATCH"))
    _require(
        owner["schema"] == OWNER_SCHEMA
        and owner["decision"] == "READABLE_RAW_TRIAL_ONLY_SHADOW_INPUT"
        and owner["owner_review"]["require_item_bound"] is True,
        "SHADOW_USE_NOT_ADMITTED",
    )
    root = Path(owner["worker"]["root"]).resolve()
    manifest_path = Path(owner["manifest"]["path"])
    _require(manifest_path == root / "MANIFEST.json", "SHADOW_MANIFEST_PATH_MISMATCH")
    manifest_sha = owner["manifest"]["sha256"]
    manifest = json.loads(_bound(manifest_path, manifest_sha, "SHADOW_MANIFEST_SHA256_MISMATCH"))
    _require(
        manifest["schema"] == MANIFEST_SCHEMA
        and manifest["license_use"].startswith("RAW_TRIAL_ONLY "),
        "SHADOW_MANIFEST_USE_MISMATCH",
    )
    checks = _bound(
        root / "SHA256SUMS",
        owner["owner_review"]["checksum_manifest_sha256"],
        "CHECKSUM_MANIFEST_MISMATCH",
    )
    sums = {
        name: value
        for value, name in (row.split(maxsplit=1) for row in checks.decode().splitlines())
    }
    _require(
        len(sums) == owner["owner_review"]["checksum_count"]
        and sums["MANIFEST.json"] == manifest_sha,
        "CHECKSUM_MANIFEST_UNBOUND",
    )
    owner_rows = {row["slice_id"]: row for row in owner["window"]["rows"]}
    _require(
        len(owner_rows) == len(owner["window"]["rows"])
        and sorted(owner_rows) == sorted(row["slice_id"] for row in manifest["entries"]),
        "SHADOW_MEMBERSHIP_MISMATCH",
    )
    pins: list[JsonRow] = [
        {"ref": str(owner_path), "sha256": owner_sha},
        {"ref": str(manifest_path), "sha256": manifest_sha},
    ]
    records, rejected = [], []
    for member in manifest["entries"]:
        try:
            records.append(_convert(root, member, owner_rows[member["slice_id"]], sums, pins))
        except (OSError, KeyError, ValueError, TypeError) as error:
            reason = str(error) if type(error) is ValueError else "SHADOW_MEMBER_UNREADABLE"
            rejected.append({"id": member["source_document_id"], "reason": reason})
    signal = owner["window"]["signal_date"]
    return {
        "schema": SCHEMA,
        "input_version": "p10-735-" + manifest_sha[:12],
        "case": "P10-735-" + signal,
        "signal_date": signal,
        "target_date": target_date,
        "use": "RAW_TRIAL_ONLY",
        "input_rejections": rejected,
        "records": records,
        "input_gaps": [
            *owner["gaps"],
            {"kind": "MARKET_SNAPSHOT_NOT_IN_SHADOW_SLICE", "source": pins[0]},
            {"kind": "ACCOUNT_SNAPSHOT_NOT_IN_SHADOW_SLICE", "source": pins[0]},
        ],
    }

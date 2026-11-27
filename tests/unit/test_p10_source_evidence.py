from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quanthus.p10_daily_sidecar_publisher import HARD_MEMBERS
from quanthus.p10_source_evidence import (
    SourceEvidenceError,
    prepare_consumer_channel_visible,
    prepare_publication_commit,
    prepare_upstream_chain_attestation,
    prepare_validation_complete,
    validate_core_context,
    verify_source_chain,
    write_attestation,
)
from quanthus.pipelines.securities_warehouse import daily_base24_cycle as cycle
from quanthus.pipelines.securities_warehouse.base22 import file_sha
from quanthus.pipelines.securities_warehouse.daily_core_domain import (
    _TABLE_KEYS,
    verify_daily_domain_increment,
)
from quanthus.pipelines.securities_warehouse.daily_core_ods_catalog import (
    DAILY_CORE_PRODUCT_SCOPE,
    _daily_core_quality_sha256,
)

MEMBERS = ("dwd_security_bar", "dwd_trading_calendar")
DAY = "2026-11-24"
PURPOSE = "production_daily"
CONSUMER = "p12-749a-test-consumer"
M0 = "sha256:" + hashlib.sha256(b"m0-fixture").hexdigest()
CHANNEL = "DATES/CURRENT_DAILY_CORE_BASE24"


def sha_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def canonical_file(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")


def write_core_package(root: Path, day=DAY) -> tuple[Path, dict]:
    core = root / "run" / "core"
    counts = {}
    for table in _TABLE_KEYS:
        if table in HARD_MEMBERS:
            relative = HARD_MEMBERS[table].format(day=day)
        else:
            relative = f"payload/fixture/{table}/market_date={day}/part-00000.parquet"
        path = core / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        rows = (
            [{"interval_size": "1d", "price_basis": "none"}]
            if table == "dwd_security_bar"
            else [{"fixture_id": table}]
        )
        pq.write_table(pa.Table.from_pylist(rows), path)
        counts[table] = 1
    canonical_file(
        core / "audit.json", {"result": "accepted", "market_date": day, "variant": "evidence"}
    )
    files = [
        {
            "path": path.relative_to(core).as_posix(),
            "sha256": file_sha(path),
            "size_bytes": path.stat().st_size,
        }
        for path in sorted(core.rglob("*"))
        if path.is_file()
    ]
    canonical_bytes = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    manifest = {
        "schema_version": 2,
        "kind": "cn01_daily_core_dwd_increment",
        "package_id": "daily-core-20261124-evidence-test",
        "market_date": day,
        "product_scope": DAILY_CORE_PRODUCT_SCOPE,
        "quality_policy": "p10-business-value-warehouse-quality.v1",
        "quality_policy_sha256": _daily_core_quality_sha256(),
        "consumable_intervals": ["1d"],
        "selected_releases": {
            "market_daily_core": {
                "release_id": "market-release-test",
                "manifest_sha256": sha_text("market-release"),
            },
            "calendar_daily_events": {
                "release_id": "events-release-test",
                "manifest_sha256": sha_text("events-release"),
            },
        },
        "unavailable_products": {
            "intraday_1m": "not_part_of_daily_core_not_qualified_as_daily",
            "intraday_5m": "not_part_of_daily_core_see_separate_product_status",
        },
        "files": files,
        "row_counts": counts,
        "content_digest": "sha256:" + hashlib.sha256(canonical_bytes).hexdigest(),
    }
    canonical_file(core / "manifest.json", manifest)
    entry = {
        "kind": cycle.KIND,
        "market_date": day,
        "status": "CORE_READY_5M_PENDING",
        "core": str(core),
        "core_manifest_sha256": file_sha(core / "manifest.json"),
        "core_row_counts": counts,
        "pipeline_revision": "a" * 40,
        "collector_revision": "b" * 40,
        "base_manifest_sha256": sha_text("base"),
        "source_manifest_sha256": {
            "market_daily_core": sha_text("market-release"),
            "calendar_daily_events": sha_text("events-release"),
        },
        "config_sha256": sha_text("config"),
        "consumer_admission": "NOT_GRANTED",
        "execution_authorized": False,
    }
    canonical_file(core.parent / "core-receipt.json", entry)
    return core, entry


def write_ods_release(
    ods_root: Path,
    *,
    release_path: str,
    release_id: str,
    artifacts: list[dict],
    day=DAY,
) -> Path:
    release_dir = ods_root / release_path
    release_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for artifact in artifacts:
        artifact = dict(artifact)
        target = release_dir / artifact["relative_path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(artifact.pop("payload"))
        rows.append(
            {
                "name": artifact["name"],
                "relative_path": artifact["relative_path"],
                "sha256": file_sha(target),
                "size_bytes": target.stat().st_size,
                "source_revision": artifact["source_revision"],
                "knowledge_cutoff": artifact["knowledge_cutoff"],
            }
        )
    release_doc = {
        "schema_version": 1,
        "release_id": release_id,
        "schedule": "daily",
        "market_date": day,
        "created_at": day + "T17:30:00+08:00",
        "producer": "cn02-p10-container@daily.service",
        "status": "ready",
        "artifacts": rows,
    }
    canonical_file(release_dir / "release.json", release_doc)
    (release_dir / "READY").write_text(file_sha(release_dir / "release.json") + "\n")
    return release_dir


def artifact_bytes(name: str) -> bytes:
    table = pa.Table.from_pylist([{"fixture": name}])
    import io

    sink = io.BytesIO()
    pq.write_table(table, sink)
    return sink.getvalue()


def write_market_release(ods_root: Path, *, release_id: str, release_path: str, day=DAY) -> Path:
    return write_ods_release(
        ods_root,
        release_path=release_path,
        release_id=release_id,
        day=day,
        artifacts=[
            {
                "name": "daily_ohlcv_none_delta",
                "relative_path": "daily_ohlcv_none_delta.parquet",
                "source_revision": "source-revision",
                "knowledge_cutoff": day + "T16:30:00+08:00",
                "payload": artifact_bytes("price-" + release_id),
            },
            {
                "name": "trading_calendar",
                "relative_path": "trading_calendar.parquet",
                "source_revision": "source-revision",
                "knowledge_cutoff": day + "T16:31:00+08:00",
                "payload": artifact_bytes("calendar-" + release_id),
            },
        ],
    )


def write_catalog(
    root: Path,
    core: Path,
    ods_root: Path,
    day=DAY,
    *,
    tamper: str | None = None,
) -> Path:
    catalog_root = root / "run" / "catalog"
    market_dir = write_market_release(
        ods_root,
        release_id="market-release-test",
        release_path="daily/2026-11-24/market-release-test",
    )
    events_dir = write_ods_release(
        ods_root,
        release_path="daily/2026-11-24/events-release-test",
        release_id="events-release-test",
        artifacts=[
            {
                "name": "announcements_delta",
                "relative_path": "announcements_delta.parquet",
                "source_revision": "source-revision",
                "knowledge_cutoff": "2026-11-24T16:32:00+08:00",
                "payload": artifact_bytes("events"),
            },
        ],
    )
    market_release = json.loads((market_dir / "release.json").read_text())
    events_release = json.loads((events_dir / "release.json").read_text())

    def artifact_row(release_doc, name):
        row = next(item for item in release_doc["artifacts"] if item["name"] == name)
        result = dict(row)
        if tamper == "price_sha" and name == "daily_ohlcv_none_delta":
            result["sha256"] = sha_text("tampered")
        if tamper == "price_revision" and name == "daily_ohlcv_none_delta":
            result["source_revision"] = "other-revision"
        if tamper == "price_cutoff" and name == "daily_ohlcv_none_delta":
            result["knowledge_cutoff"] = "2026-11-24T16:33:00+08:00"
        return result

    semantic = {
        "schema_version": 2,
        "kind": "daily_ods_product_catalog",
        "market_date": day,
        "product_scope": DAILY_CORE_PRODUCT_SCOPE,
        "required_lanes": ["market_daily_core", "calendar_daily_events"],
        "excluded_optional_lanes": [
            {"lane": "intraday_1m", "status": "not_in_product", "formal_ready": False},
            {"lane": "intraday_5m", "status": "not_in_product", "formal_ready": False},
        ],
        "consumer_scope": "daily-only-no-minute-input",
        "source_provenance_required": True,
        "quality_policy_id": "p10-business-value-warehouse-quality.v1",
        "quality_policy_sha256": _daily_core_quality_sha256(),
        "schedule_contract": {
            "id": "fixture-schedule",
            "revision": "fixture-revision",
            "config_sha256": sha_text("schedule-config"),
        },
        "lanes": [
            {
                "lane": "market_daily_core",
                "release_id": "market-release-test",
                "release_path": "daily/2026-11-24/market-release-test",
                "release_manifest_sha256": file_sha(market_dir / "release.json"),
                "created_at": "2026-11-24T17:30:00+08:00",
                "artifacts": [
                    artifact_row(market_release, "daily_ohlcv_none_delta"),
                    artifact_row(market_release, "trading_calendar"),
                ],
            },
            {
                "lane": "calendar_daily_events",
                "release_id": "events-release-test",
                "release_path": "daily/2026-11-24/events-release-test",
                "release_manifest_sha256": file_sha(events_dir / "release.json"),
                "created_at": "2026-11-24T17:31:00+08:00",
                "artifacts": [artifact_row(events_release, "announcements_delta")],
            },
        ],
    }
    semantic["catalog_digest"] = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(semantic, ensure_ascii=True, separators=(",", ":"), sort_keys=True).encode(
                "ascii"
            )
        ).hexdigest()
    )
    canonical_file(catalog_root / "catalog.json", semantic)
    (catalog_root / "READY").write_text(file_sha(catalog_root / "catalog.json") + "\n")
    manifest_path = core / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    manifest["catalog_sha256"] = file_sha(catalog_root / "catalog.json")
    manifest["catalog_digest"] = semantic["catalog_digest"]
    manifest["selected_releases"]["market_daily_core"]["manifest_sha256"] = file_sha(
        market_dir / "release.json"
    )
    manifest["selected_releases"]["calendar_daily_events"]["manifest_sha256"] = file_sha(
        events_dir / "release.json"
    )
    canonical_file(manifest_path, manifest)
    files = manifest["files"]
    for row in files:
        if row["path"] == "manifest.json":
            row["sha256"] = file_sha(manifest_path)
            row["size_bytes"] = manifest_path.stat().st_size
    canonical_bytes = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    manifest["content_digest"] = "sha256:" + hashlib.sha256(canonical_bytes).hexdigest()
    canonical_file(manifest_path, manifest)
    (core / "READY").write_text(file_sha(manifest_path) + "\n")
    receipt_path = core.parent / "core-receipt.json"
    receipt = json.loads(receipt_path.read_text())
    receipt["core_manifest_sha256"] = file_sha(manifest_path)
    canonical_file(receipt_path, receipt)
    verify_daily_domain_increment(core)
    return catalog_root


def write_job_root(job_root: Path, entry: dict) -> Path:
    job_root.mkdir(parents=True, exist_ok=True)
    day = entry["market_date"]
    index = {
        "kind": cycle.KIND,
        "dates": {day: entry},
        "execution_authorized": False,
        "consumer_admission": "NOT_GRANTED",
    }
    canonical_file(job_root / "DATES.json", index)
    canonical_file(
        job_root / "CURRENT_DAILY_CORE_BASE24.json",
        {
            "kind": cycle.KIND,
            "selected_scope": "core",
            "market_date": day,
            "entry": entry,
            "execution_authorized": False,
            "consumer_admission": "NOT_GRANTED",
            "index_sha256": file_sha(job_root / "DATES.json"),
            "date_coverage": {day: entry["status"]},
        },
    )
    return job_root


def committed_entry(core: Path) -> dict:
    """The finalized committed entry is the immutable core-receipt content itself."""
    return json.loads((core.parent / "core-receipt.json").read_text())


def write_commit_credential(
    path: Path,
    job_root: Path,
    *,
    day=DAY,
    event="PUBLISH",
    publisher="daily_base24_cycle.publish",
    channel=CHANNEL,
    clock_start="2026-11-24T19:00:00+08:00",
    clock_end="2026-11-24T19:00:02+08:00",
) -> Path:
    canonical_file(
        path,
        {
            "schema": "quanthus.p10.726.core-commit-credential.v1",
            "event": event,
            "publisher": publisher,
            "channel": channel,
            "job_root": str(job_root),
            "market_date": day,
            "clock": {"start": clock_start, "end": clock_end},
        },
    )
    return path


def observed_state(job_root: Path, core: Path) -> dict:
    context = validate_core_context(core_root=core, day=DAY)
    return {
        "dates_sha256": file_sha(job_root / "DATES.json"),
        "current_pointer_sha256": file_sha(job_root / "CURRENT_DAILY_CORE_BASE24.json"),
        "core_receipt_sha256": context.receipt_sha256,
        "manifest_sha256": context.manifest_sha256,
        "members": [
            {
                "member_id": row["member_id"],
                "sha256": row["sha256"],
                "size_bytes": row["size_bytes"],
            }
            for row in context.members
        ],
    }


def write_read_credential(
    path: Path,
    job_root: Path,
    core: Path,
    *,
    day=DAY,
    reader="quanthus-p12-daily.service",
    channel=CHANNEL,
    clock_start="2026-11-24T19:01:00+08:00",
    clock_end="2026-11-24T19:01:03+08:00",
) -> Path:
    canonical_file(
        path,
        {
            "schema": "quanthus.p10.726.channel-read-credential.v1",
            "reader": reader,
            "channel": channel,
            "job_root": str(job_root),
            "market_date": day,
            "observed": observed_state(job_root, core),
            "clock": {"start": clock_start, "end": clock_end},
        },
    )
    return path


def write_lineage(
    path: Path,
    *,
    release_id="market-release-test",
    lane="market_daily_core",
    predecessors: list[dict] | None = None,
    declaration: dict | None = None,
) -> Path:
    value = {
        "schema": "quanthus.p10.726.upstream-lineage.v1",
        "lane": lane,
        "release_id": release_id,
        "predecessors": list(predecessors or []),
    }
    if declaration is not None:
        value["no_predecessor_declaration"] = declaration
    canonical_file(path, value)
    return path


def first_version_declaration() -> dict:
    return {
        "authority": "p10-source-governance-fixture-role",
        "reason": "first governed production_daily upstream release for market_daily_core",
        "declared_at": "2026-11-24T16:31:05+08:00",
    }


def build_fixture(
    tmp_path: Path, *, tamper: str | None = None
) -> tuple[Path, Path, Path, Path, dict]:
    core, entry = write_core_package(tmp_path)
    ods_root = tmp_path / "ods"
    catalog_root = write_catalog(tmp_path, core, ods_root, tamper=tamper)
    final_entry = committed_entry(core)
    job_root = write_job_root(tmp_path / "job", final_entry)
    return core, catalog_root, ods_root, job_root, final_entry


def lineage_args(tmp_path: Path) -> dict[str, Path]:
    lineage = tmp_path / "lineage-market.json"
    if not lineage.exists():
        write_lineage(lineage, declaration=first_version_declaration())
    return {"market_daily_core": lineage}


def verify(core, catalog_root, ods_root, tmp_path, *, lineage=True):
    return verify_source_chain(
        core_root=core,
        catalog_root=catalog_root,
        ods_root=ods_root,
        day=DAY,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
        lineage_paths=lineage_args(tmp_path) if lineage else None,
    )


def when(text: str) -> datetime:
    return datetime.fromisoformat(text)


# --- 合法路径 ----------------------------------------------------------------


def test_two_hard_member_chain_verifies_with_declared_first_version(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    report = verify(core, catalog_root, ods_root, tmp_path)
    assert report["status"] == "VERIFIED"
    assert report["artifact_failures"] == []
    assert sorted(item["member_id"] for item in report["members"]) == sorted(MEMBERS)
    assert all(item["state"] == "VERIFIED" for item in report["members"])
    lineage = report["lineage"]
    assert len(lineage) == 1 and lineage[0]["status"] == "VERIFIED"
    assert lineage[0]["first_version_declaration"]["authority"]
    assert lineage[0]["predecessors"] == []


def test_missing_lineage_input_keeps_chain_unknown(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    report = verify(core, catalog_root, ods_root, tmp_path, lineage=False)
    assert report["status"] == "CHAIN_INCOMPLETE"
    assert report["lineage"][0]["status"] == "UNKNOWN"
    with pytest.raises(SourceEvidenceError, match="UPSTREAM_CHAIN_NOT_BYTE_VERIFIED"):
        prepare_upstream_chain_attestation(
            evidence_id="upstream-chain",
            verification=report,
            clock_start=when("2026-11-24T16:31:00+08:00"),
            clock_end=when("2026-11-24T16:31:00+08:00"),
        )


def test_first_version_requires_authoritative_declaration(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    write_lineage(tmp_path / "lineage-market.json")
    report = verify(core, catalog_root, ods_root, tmp_path)
    assert report["lineage"][0]["status"] == "FAILED"
    assert report["lineage"][0]["reason"] == "LINEAGE_NO_PREDECESSOR_UNDECLARED"
    assert report["status"] == "CHAIN_INCOMPLETE"


def test_byte_verified_predecessor_completes_chain(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    pred_dir = write_market_release(
        ods_root,
        release_id="market-release-prior",
        release_path="daily/2026-11-23/market-release-prior",
        day="2026-11-23",
    )
    write_lineage(
        tmp_path / "lineage-market.json",
        predecessors=[{"release_id": "market-release-prior", "release_dir": str(pred_dir)}],
    )
    report = verify(core, catalog_root, ods_root, tmp_path)
    assert report["status"] == "VERIFIED"
    lineage = report["lineage"][0]
    assert lineage["predecessors"][0]["release_id"] == "market-release-prior"
    assert lineage["predecessors"][0]["market_date"] == "2026-11-23"
    price = next(a for a in report["artifacts"] if a["name"] == "daily_ohlcv_none_delta")
    assert price["predecessor_revisions"] == ["market-release-prior"]


def test_predecessor_not_earlier_is_rejected(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    pred_dir = write_market_release(
        ods_root,
        release_id="market-release-prior",
        release_path="daily/2026-11-24/market-release-prior",
        day="2026-11-24",
    )
    write_lineage(
        tmp_path / "lineage-market.json",
        predecessors=[{"release_id": "market-release-prior", "release_dir": str(pred_dir)}],
    )
    report = verify(core, catalog_root, ods_root, tmp_path)
    assert report["lineage"][0]["status"] == "FAILED"
    assert report["lineage"][0]["reason"] == "LINEAGE_PREDECESSOR_NOT_EARLIER"


def test_predecessor_byte_failure_is_rejected(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    pred_dir = write_market_release(
        ods_root,
        release_id="market-release-prior",
        release_path="daily/2026-11-23/market-release-prior",
        day="2026-11-23",
    )
    target = pred_dir / "daily_ohlcv_none_delta.parquet"
    target.write_bytes(target.read_bytes() + b"tamper")
    write_lineage(
        tmp_path / "lineage-market.json",
        predecessors=[{"release_id": "market-release-prior", "release_dir": str(pred_dir)}],
    )
    report = verify(core, catalog_root, ods_root, tmp_path)
    assert report["lineage"][0]["status"] == "FAILED"
    assert report["lineage"][0]["reason"] == "LINEAGE_PREDECESSOR_BYTE_FAILURE"


def test_mixed_predecessor_and_declaration_is_rejected(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    pred_dir = write_market_release(
        ods_root,
        release_id="market-release-prior",
        release_path="daily/2026-11-23/market-release-prior",
        day="2026-11-23",
    )
    write_lineage(
        tmp_path / "lineage-market.json",
        predecessors=[{"release_id": "market-release-prior", "release_dir": str(pred_dir)}],
        declaration=first_version_declaration(),
    )
    report = verify(core, catalog_root, ods_root, tmp_path)
    assert report["lineage"][0]["status"] == "FAILED"
    assert report["lineage"][0]["reason"] == "LINEAGE_MIXED_PREDECESSOR_STATE"


def test_predecessor_root_absent_is_rejected(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    write_lineage(
        tmp_path / "lineage-market.json",
        predecessors=[{"release_id": "market-release-prior", "release_dir": "daily/absent"}],
    )
    report = verify(core, catalog_root, ods_root, tmp_path)
    assert report["lineage"][0]["status"] == "FAILED"
    assert report["lineage"][0]["reason"] == "LINEAGE_PREDECESSOR_ROOT_ABSENT"


def test_upstream_attestation_mints_only_from_verified_chain(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    report = verify(core, catalog_root, ods_root, tmp_path)
    payload = prepare_upstream_chain_attestation(
        evidence_id="upstream-chain",
        verification=report,
        clock_start=when("2026-11-24T16:31:00+08:00"),
        clock_end=when("2026-11-24T16:31:00+08:00"),
    )
    assert payload["action"]["chain_state"] == "COMPLETE"
    assert len(payload["action"]["artifacts"]) == 2
    target = tmp_path / "evidence" / "upstream-chain.json"
    identity = write_attestation(target, payload)
    assert identity["action"] == "WRITE_NEW"
    assert identity["sha256"] == file_sha(target)


def test_tampered_artifact_sha_fails_closed(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path, tamper="price_sha")
    report = verify(core, catalog_root, ods_root, tmp_path)
    assert report["status"] == "CHAIN_INCOMPLETE"
    failure = next(
        item for item in report["artifact_failures"] if item["artifact"] == "daily_ohlcv_none_delta"
    )
    assert failure["reason"] == "ARTIFACT_CATALOG_SHA_MISMATCH"


def test_member_bytes_mismatch_blocks_chain(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    member = core / HARD_MEMBERS["dwd_security_bar"].format(day=DAY)
    member.write_bytes(member.read_bytes() + b"x")
    with pytest.raises(SourceEvidenceError, match="CORE_MEMBER_SHA_MISMATCH"):
        validate_core_context(core_root=core, day=DAY)


# --- Core 回执契约核验 --------------------------------------------------------


def test_receipt_date_mismatch_rejected(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    receipt_path = core.parent / "core-receipt.json"
    receipt = json.loads(receipt_path.read_text())
    receipt["market_date"] = "2026-11-25"
    canonical_file(receipt_path, receipt)
    with pytest.raises(SourceEvidenceError, match="CORE_RECEIPT_DATE_MISMATCH"):
        validate_core_context(core_root=core, day=DAY)


def test_receipt_manifest_mismatch_rejected(tmp_path):
    core, catalog_root, ods_root, _job, _entry = build_fixture(tmp_path)
    receipt_path = core.parent / "core-receipt.json"
    receipt = json.loads(receipt_path.read_text())
    receipt["core_manifest_sha256"] = sha_text("wrong")
    canonical_file(receipt_path, receipt)
    with pytest.raises(SourceEvidenceError, match="CORE_RECEIPT_MANIFEST_MISMATCH"):
        validate_core_context(core_root=core, day=DAY)


# --- 发布与可见写证准备 --------------------------------------------------------


def _full_setup(tmp_path):
    core, catalog_root, ods_root, job_root, entry = build_fixture(tmp_path)
    evidence_dir = tmp_path / "evidence"
    commit_path = write_commit_credential(evidence_dir / "commit-credential.json", job_root)
    read_path = write_read_credential(evidence_dir / "read-credential.json", job_root, core)
    return core, job_root, commit_path, read_path, evidence_dir


def test_publication_derives_event_and_clock_from_commit_credential(tmp_path):
    core, job_root, commit_path, _read, _ev = _full_setup(tmp_path)
    payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    assert payload["action"]["event"] == "PUBLISH"
    assert payload["action"]["publisher"] == "daily_base24_cycle.publish"
    assert payload["clock"]["start"] == "2026-11-24T19:00:00+08:00"
    assert payload["clock"]["end"] == "2026-11-24T19:00:02+08:00"
    assert payload["binding"]["descriptor_sha256"] == file_sha(core.parent / "core-receipt.json")


def test_publication_revise_event_comes_from_credential_not_caller(tmp_path):
    core, job_root, commit_path, _read, evidence_dir = _full_setup(tmp_path)
    write_commit_credential(commit_path, job_root, event="REVISE")
    payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    assert payload["action"]["event"] == "REVISE"


def test_publication_requires_occurred_commit_credential(tmp_path):
    core, job_root, commit_path, _read, evidence_dir = _full_setup(tmp_path)
    missing = evidence_dir / "absent-credential.json"
    with pytest.raises(SourceEvidenceError, match="COMMIT_CREDENTIAL_ABSENT"):
        prepare_publication_commit(
            evidence_id="core-commit",
            commit_credential_path=missing,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


def test_publication_fails_closed_when_committed_state_changes(tmp_path):
    core, job_root, commit_path, _read, _ev = _full_setup(tmp_path)
    receipt_path = core.parent / "core-receipt.json"
    receipt_path.write_bytes(receipt_path.read_bytes() + b"tamper")
    with pytest.raises(SourceEvidenceError):
        prepare_publication_commit(
            evidence_id="core-commit",
            commit_credential_path=commit_path,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


def test_visibility_binds_commit_and_read_with_causality(tmp_path):
    core, job_root, commit_path, read_path, evidence_dir = _full_setup(tmp_path)
    commit_payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    pub_path = evidence_dir / "core-commit.json"
    write_attestation(pub_path, commit_payload)
    visible = prepare_consumer_channel_visible(
        evidence_id="core-visible",
        commit_credential_path=commit_path,
        read_credential_path=read_path,
        publication_attestation_path=pub_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    assert visible["action"]["publication_evidence_id"] == "core-commit"
    assert visible["clock"]["start"] == "2026-11-24T19:01:00+08:00"
    assert visible["binding"] == commit_payload["binding"]


def test_visibility_requires_read_credential(tmp_path):
    core, job_root, commit_path, read_path, evidence_dir = _full_setup(tmp_path)
    commit_payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    pub_path = evidence_dir / "core-commit.json"
    write_attestation(pub_path, commit_payload)
    with pytest.raises(SourceEvidenceError, match="READ_CREDENTIAL_ABSENT"):
        prepare_consumer_channel_visible(
            evidence_id="core-visible",
            commit_credential_path=commit_path,
            read_credential_path=evidence_dir / "absent-read.json",
            publication_attestation_path=pub_path,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


def test_visibility_before_publication_end_rejected(tmp_path):
    core, job_root, commit_path, read_path, evidence_dir = _full_setup(tmp_path)
    write_read_credential(
        read_path,
        job_root,
        core,
        clock_start="2026-11-24T18:59:59+08:00",
        clock_end="2026-11-24T19:00:01+08:00",
    )
    commit_payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    pub_path = evidence_dir / "core-commit.json"
    write_attestation(pub_path, commit_payload)
    with pytest.raises(SourceEvidenceError, match="VISIBILITY_BEFORE_PUBLICATION"):
        prepare_consumer_channel_visible(
            evidence_id="core-visible",
            commit_credential_path=commit_path,
            read_credential_path=read_path,
            publication_attestation_path=pub_path,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


def test_visibility_channel_mismatch_rejected(tmp_path):
    core, job_root, commit_path, read_path, evidence_dir = _full_setup(tmp_path)
    write_read_credential(read_path, job_root, core, channel="OTHER-CHANNEL")
    commit_payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    pub_path = evidence_dir / "core-commit.json"
    write_attestation(pub_path, commit_payload)
    with pytest.raises(SourceEvidenceError, match="VISIBILITY_CHANNEL_MISMATCH"):
        prepare_consumer_channel_visible(
            evidence_id="core-visible",
            commit_credential_path=commit_path,
            read_credential_path=read_path,
            publication_attestation_path=pub_path,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


def test_visibility_stale_read_bytes_rejected(tmp_path):
    core, job_root, commit_path, read_path, evidence_dir = _full_setup(tmp_path)
    commit_payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    pub_path = evidence_dir / "core-commit.json"
    write_attestation(pub_path, commit_payload)
    pointer = job_root / "CURRENT_DAILY_CORE_BASE24.json"
    # byte-level staleness: rewrite identical semantics with different bytes
    pointer.write_text(json.dumps(json.loads(pointer.read_text()), indent=2) + "\n")
    with pytest.raises(SourceEvidenceError, match="READ_POINTER_BYTES_CHANGED"):
        prepare_consumer_channel_visible(
            evidence_id="core-visible",
            commit_credential_path=commit_path,
            read_credential_path=read_path,
            publication_attestation_path=pub_path,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


def test_visibility_incomplete_member_closure_rejected(tmp_path):
    core, job_root, commit_path, read_path, evidence_dir = _full_setup(tmp_path)
    read_payload = json.loads(read_path.read_text())
    read_payload["observed"]["members"] = read_payload["observed"]["members"][:1]
    canonical_file(read_path, read_payload)
    commit_payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    pub_path = evidence_dir / "core-commit.json"
    write_attestation(pub_path, commit_payload)
    with pytest.raises(SourceEvidenceError, match="READ_MEMBER_CLOSURE_INCOMPLETE"):
        prepare_consumer_channel_visible(
            evidence_id="core-visible",
            commit_credential_path=commit_path,
            read_credential_path=read_path,
            publication_attestation_path=pub_path,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


def test_visibility_publication_binding_mismatch_rejected(tmp_path):
    core, job_root, commit_path, read_path, evidence_dir = _full_setup(tmp_path)
    commit_payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    mutated = dict(commit_payload)
    mutated["binding"] = dict(commit_payload["binding"])
    mutated["binding"]["m0_ref"] = sha_text("other-m0")
    pub_path = evidence_dir / "core-commit.json"
    write_attestation(pub_path, mutated)
    with pytest.raises(SourceEvidenceError, match="PUBLICATION_BINDING_MISMATCH"):
        prepare_consumer_channel_visible(
            evidence_id="core-visible",
            commit_credential_path=commit_path,
            read_credential_path=read_path,
            publication_attestation_path=pub_path,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


# --- validation 与写证幂等 ----------------------------------------------------


def test_prepare_validation_binds_actual_core_receipt_bytes(tmp_path):
    core, _cat, _ods, _job, _entry = build_fixture(tmp_path)
    payload = prepare_validation_complete(
        evidence_id="core-validation",
        core_root=core,
        day=DAY,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
        member_ids=list(MEMBERS),
        subject="daily_base24_cycle.assemble",
        validation_result="PASS",
        clock_start=when("2026-11-24T18:30:00+08:00"),
        clock_end=when("2026-11-24T18:30:05+08:00"),
    )
    assert payload["binding"]["descriptor_sha256"] == file_sha(core.parent / "core-receipt.json")
    assert payload["core_receipt_sha256"] == file_sha(core.parent / "core-receipt.json")


def test_prepare_validation_rejects_non_pass_result(tmp_path):
    core, _cat, _ods, _job, _entry = build_fixture(tmp_path)
    with pytest.raises(SourceEvidenceError, match="VALIDATION_RESULT_NOT_PASS"):
        prepare_validation_complete(
            evidence_id="core-validation",
            core_root=core,
            day=DAY,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
            member_ids=list(MEMBERS),
            subject="daily_base24_cycle.assemble",
            validation_result="FAIL",
            clock_start=when("2026-11-24T18:30:00+08:00"),
            clock_end=when("2026-11-24T18:30:05+08:00"),
        )


def test_write_attestation_idempotent_same_bytes(tmp_path):
    core, job_root, commit_path, _read, evidence_dir = _full_setup(tmp_path)
    payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    target = evidence_dir / "commit.json"
    first = write_attestation(target, payload)
    mtime_before = target.stat().st_mtime_ns
    second = write_attestation(target, payload)
    assert first["action"] == "WRITE_NEW"
    assert second["action"] == "RETAINED_EXISTING_IDENTICAL"
    assert second["sha256"] == first["sha256"]
    assert target.stat().st_mtime_ns == mtime_before


def test_write_attestation_conflict_preserves_original(tmp_path):
    core, job_root, commit_path, _read, evidence_dir = _full_setup(tmp_path)
    payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    target = evidence_dir / "commit.json"
    write_attestation(target, payload)
    original = target.read_bytes()
    conflicting = dict(payload)
    conflicting["clock"] = dict(payload["clock"])
    conflicting["clock"]["end"] = "2026-11-24T19:00:03+08:00"
    with pytest.raises(SourceEvidenceError, match="ATTESTATION_PATH_CONTENT_CONFLICT"):
        write_attestation(target, conflicting)
    assert target.read_bytes() == original


def test_write_attestation_clock_identity_mismatch_rejected(tmp_path):
    core, job_root, commit_path, _read, evidence_dir = _full_setup(tmp_path)
    payload = prepare_publication_commit(
        evidence_id="core-commit",
        commit_credential_path=commit_path,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )
    payload["clock"]["evidence_ref"] = "wrong-id"
    with pytest.raises(SourceEvidenceError, match="ATTESTATION_CLOCK_IDENTITY_MISMATCH"):
        write_attestation(evidence_dir / "bad.json", payload)


def test_reversed_clock_rejected_for_validation(tmp_path):
    core, _cat, _ods, _job, _entry = build_fixture(tmp_path)
    with pytest.raises(SourceEvidenceError, match="CLOCK_INTERVAL_REVERSED"):
        prepare_validation_complete(
            evidence_id="v",
            core_root=core,
            day=DAY,
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
            member_ids=list(MEMBERS),
            subject="daily_base24_cycle.assemble",
            validation_result="PASS",
            clock_start=when("2026-11-24T18:30:05+08:00"),
            clock_end=when("2026-11-24T18:30:00+08:00"),
        )

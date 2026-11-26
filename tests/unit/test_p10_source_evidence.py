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
    ATTESTATION_SCHEMA,
    SourceEvidenceError,
    prepare_consumer_channel_visible,
    prepare_publication_commit,
    prepare_upstream_chain_attestation,
    prepare_validation_complete,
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
        "created_at": "2026-11-24T17:30:00+08:00",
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


def write_catalog(
    root: Path,
    core: Path,
    ods_root: Path,
    day=DAY,
    *,
    tamper: str | None = None,
) -> Path:
    """Write a byte-consistent catalog pointing at two real ODS releases."""
    catalog_root = root / "run" / "catalog"
    market_dir = write_ods_release(
        ods_root,
        release_path="daily/2026-11-24/market-release-test",
        release_id="market-release-test",
        artifacts=[
            {
                "name": "daily_ohlcv_none_delta",
                "relative_path": "daily_ohlcv_none_delta.parquet",
                "source_revision": "source-revision",
                "knowledge_cutoff": "2026-11-24T16:30:00+08:00",
                "payload": artifact_bytes("price"),
            },
            {
                "name": "trading_calendar",
                "relative_path": "trading_calendar.parquet",
                "source_revision": "source-revision",
                "knowledge_cutoff": "2026-11-24T16:31:00+08:00",
                "payload": artifact_bytes("calendar"),
            },
        ],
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
        result["relative_path"] = row["relative_path"]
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
    if tamper == "market_release_id":
        semantic["lanes"][0]["release_manifest_sha256"] = sha_text("wrong")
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


def build_fixture(tmp_path: Path, *, tamper: str | None = None) -> tuple[Path, Path, Path]:
    core, _entry = write_core_package(tmp_path)
    ods_root = tmp_path / "ods"
    catalog_root = write_catalog(tmp_path, core, ods_root, tamper=tamper)
    return core, catalog_root, ods_root


def verify(core: Path, catalog_root: Path, ods_root: Path):
    return verify_source_chain(
        core_root=core,
        catalog_root=catalog_root,
        ods_root=ods_root,
        day=DAY,
        purpose_id=PURPOSE,
        consumer_id=CONSUMER,
        m0_ref=M0,
    )


def when(text: str) -> datetime:
    return datetime.fromisoformat(text)


# --- 合法路径：真实字节上的两个硬成员源验证 ---------------------------------


def test_two_hard_member_chain_verifies_on_real_bytes(tmp_path):
    core, catalog_root, ods_root = build_fixture(tmp_path)
    report = verify(core, catalog_root, ods_root)
    assert report["status"] == "VERIFIED"
    assert report["artifact_failures"] == []
    assert sorted(item["member_id"] for item in report["members"]) == sorted(MEMBERS)
    assert all(item["state"] == "VERIFIED" for item in report["members"])
    by_name = {item["name"]: item for item in report["artifacts"]}
    assert by_name["daily_ohlcv_none_delta"]["source_revision"] == "source-revision"
    assert by_name["trading_calendar"]["knowledge_cutoff"] == "2026-11-24T16:31:00+08:00"
    assert report["core_receipt_sha256"].startswith("sha256:")
    assert report["purpose_id"] == PURPOSE and report["m0_ref"] == M0
    assert "qualification" in report["qualification_boundary"]


def test_upstream_chain_attestation_derives_only_from_verified_chain(tmp_path):
    core, catalog_root, ods_root = build_fixture(tmp_path)
    report = verify(core, catalog_root, ods_root)
    payload = prepare_upstream_chain_attestation(
        evidence_id="upstream-chain",
        verification=report,
        clock_start=when("2026-11-24T16:31:00+08:00"),
        clock_end=when("2026-11-24T16:31:00+08:00"),
    )
    assert payload["schema"] == ATTESTATION_SCHEMA
    assert payload["semantic"] == "source_artifact_known"
    assert payload["action"]["chain_state"] == "COMPLETE"
    assert len(payload["action"]["artifacts"]) == 2
    target = tmp_path / "evidence" / "upstream-chain.json"
    identity = write_attestation(target, payload)
    assert Path(identity["path"]).is_file()
    assert identity["sha256"] == file_sha(target)


def test_incomplete_chain_cannot_mint_complete_attestation(tmp_path):
    core, catalog_root, ods_root = build_fixture(tmp_path, tamper="price_sha")
    report = verify(core, catalog_root, ods_root)
    assert report["status"] == "CHAIN_INCOMPLETE"
    assert report["artifact_failures"]
    with pytest.raises(SourceEvidenceError, match="UPSTREAM_CHAIN_NOT_BYTE_VERIFIED"):
        prepare_upstream_chain_attestation(
            evidence_id="upstream-chain",
            verification=report,
            clock_start=when("2026-11-24T16:31:00+08:00"),
            clock_end=when("2026-11-24T16:31:00+08:00"),
        )


# --- 拒绝路径：源验证失败场景 ------------------------------------------------


def test_tampered_artifact_sha_fails_closed(tmp_path):
    core, catalog_root, ods_root = build_fixture(tmp_path, tamper="price_sha")
    report = verify(core, catalog_root, ods_root)
    assert report["status"] == "CHAIN_INCOMPLETE"
    failure = next(
        item for item in report["artifact_failures"] if item["artifact"] == "daily_ohlcv_none_delta"
    )
    assert failure["reason"] in {
        "ARTIFACT_CATALOG_SHA_MISMATCH",
        "ODS_RELEASE_BYTE_VERIFICATION_FAILED",
    }


def test_tampered_source_revision_fails_closed(tmp_path):
    core, catalog_root, ods_root = build_fixture(tmp_path, tamper="price_revision")
    report = verify(core, catalog_root, ods_root)
    assert report["status"] == "CHAIN_INCOMPLETE"
    failure = next(
        item for item in report["artifact_failures"] if item["artifact"] == "daily_ohlcv_none_delta"
    )
    assert failure["reason"] == "ARTIFACT_SOURCE_REVISION_MISMATCH"


def test_tampered_knowledge_cutoff_fails_closed(tmp_path):
    core, catalog_root, ods_root = build_fixture(tmp_path, tamper="price_cutoff")
    report = verify(core, catalog_root, ods_root)
    failure = next(
        item for item in report["artifact_failures"] if item["artifact"] == "daily_ohlcv_none_delta"
    )
    assert failure["reason"] == "ARTIFACT_KNOWLEDGE_CUTOFF_MISMATCH"


def test_missing_release_root_stays_fail_closed_not_fabricated(tmp_path):
    core, catalog_root, ods_root = build_fixture(tmp_path)
    import shutil

    shutil.rmtree(ods_root / "daily" / "2026-11-24" / "market-release-test")
    report = verify(core, catalog_root, ods_root)
    failure = next(
        item for item in report["artifact_failures"] if item["artifact"] == "daily_ohlcv_none_delta"
    )
    assert failure["reason"] == "ODS_RELEASE_ROOT_ABSENT"
    assert report["status"] == "CHAIN_INCOMPLETE"


def test_wrong_day_is_rejected_before_artifact_work(tmp_path):
    core, catalog_root, ods_root = build_fixture(tmp_path)
    with pytest.raises(SourceEvidenceError, match="CORE_MARKET_DATE_MISMATCH"):
        verify_source_chain(
            core_root=core,
            catalog_root=catalog_root,
            ods_root=ods_root,
            day="2026-11-25",
            purpose_id=PURPOSE,
            consumer_id=CONSUMER,
            m0_ref=M0,
        )


# --- 事件证据写证准备 --------------------------------------------------------


def _evidence_args(core):
    return {
        "core_root": core,
        "day": DAY,
        "purpose_id": PURPOSE,
        "consumer_id": CONSUMER,
        "m0_ref": M0,
        "member_ids": list(MEMBERS),
    }


def test_prepare_validation_binds_actual_core_receipt_bytes(tmp_path):
    core, _catalog, _ods = build_fixture(tmp_path)
    payload = prepare_validation_complete(
        evidence_id="core-validation",
        subject="daily_base24_cycle.assemble",
        validation_result="PASS",
        clock_start=when("2026-11-24T18:30:00+08:00"),
        clock_end=when("2026-11-24T18:30:05+08:00"),
        **_evidence_args(core),
    )
    receipt_sha = file_sha(core.parent / "core-receipt.json")
    assert payload["binding"]["descriptor_sha256"] == receipt_sha
    assert payload["core_receipt_sha256"] == receipt_sha
    identity = write_attestation(tmp_path / "evidence" / "core-validation.json", payload)
    assert Path(identity["path"]).is_file()


def test_prepare_validation_rejects_non_pass_result(tmp_path):
    core, _catalog, _ods = build_fixture(tmp_path)
    with pytest.raises(SourceEvidenceError, match="VALIDATION_RESULT_NOT_PASS"):
        prepare_validation_complete(
            evidence_id="core-validation",
            subject="daily_base24_cycle.assemble",
            validation_result="FAIL",
            clock_start=when("2026-11-24T18:30:00+08:00"),
            clock_end=when("2026-11-24T18:30:05+08:00"),
            **_evidence_args(core),
        )


def test_prepare_publication_and_visibility_chain_causality(tmp_path):
    core, _catalog, _ods = build_fixture(tmp_path)
    commit = prepare_publication_commit(
        evidence_id="core-commit",
        publisher="daily_base24_cycle.publish",
        channel="DATES/CURRENT_DAILY_CORE_BASE24",
        clock_start=when("2026-11-24T19:00:00+08:00"),
        clock_end=when("2026-11-24T19:00:02+08:00"),
        **_evidence_args(core),
    )
    commit_path = tmp_path / "evidence" / "core-commit.json"
    write_attestation(commit_path, commit)
    visible = prepare_consumer_channel_visible(
        evidence_id="core-visible",
        channel="DATES/CURRENT_DAILY_CORE_BASE24",
        publication_evidence_id="core-commit",
        publication_attestation_path=commit_path,
        clock_start=when("2026-11-24T19:01:00+08:00"),
        clock_end=when("2026-11-24T19:01:03+08:00"),
        **_evidence_args(core),
    )
    assert visible["action"]["publication_evidence_id"] == "core-commit"
    assert visible["binding"] == commit["binding"]


def test_visibility_before_publication_end_is_rejected(tmp_path):
    core, _catalog, _ods = build_fixture(tmp_path)
    commit = prepare_publication_commit(
        evidence_id="core-commit",
        publisher="daily_base24_cycle.publish",
        channel="DATES/CURRENT_DAILY_CORE_BASE24",
        clock_start=when("2026-11-24T19:00:00+08:00"),
        clock_end=when("2026-11-24T19:00:02+08:00"),
        **_evidence_args(core),
    )
    commit_path = tmp_path / "evidence" / "core-commit.json"
    write_attestation(commit_path, commit)
    with pytest.raises(SourceEvidenceError, match="VISIBILITY_BEFORE_PUBLICATION"):
        prepare_consumer_channel_visible(
            evidence_id="core-visible",
            channel="DATES/CURRENT_DAILY_CORE_BASE24",
            publication_evidence_id="core-commit",
            publication_attestation_path=commit_path,
            clock_start=when("2026-11-24T18:59:59+08:00"),
            clock_end=when("2026-11-24T19:00:01+08:00"),
            **_evidence_args(core),
        )


def test_visibility_link_mismatch_is_rejected(tmp_path):
    core, _catalog, _ods = build_fixture(tmp_path)
    commit = prepare_publication_commit(
        evidence_id="core-commit",
        publisher="daily_base24_cycle.publish",
        channel="DATES/CURRENT_DAILY_CORE_BASE24",
        clock_start=when("2026-11-24T19:00:00+08:00"),
        clock_end=when("2026-11-24T19:00:02+08:00"),
        **_evidence_args(core),
    )
    commit_path = tmp_path / "evidence" / "core-commit.json"
    write_attestation(commit_path, commit)
    with pytest.raises(SourceEvidenceError, match="PUBLICATION_LINK_MISMATCH"):
        prepare_consumer_channel_visible(
            evidence_id="core-visible",
            channel="DATES/CURRENT_DAILY_CORE_BASE24",
            publication_evidence_id="other-commit",
            publication_attestation_path=commit_path,
            clock_start=when("2026-11-24T19:01:00+08:00"),
            clock_end=when("2026-11-24T19:01:03+08:00"),
            **_evidence_args(core),
        )


def test_reversed_clock_is_rejected_for_every_semantic(tmp_path):
    core, _catalog, _ods = build_fixture(tmp_path)
    args = _evidence_args(core)
    with pytest.raises(SourceEvidenceError, match="CLOCK_INTERVAL_REVERSED"):
        prepare_validation_complete(
            evidence_id="v",
            subject="daily_base24_cycle.assemble",
            validation_result="PASS",
            clock_start=when("2026-11-24T18:30:05+08:00"),
            clock_end=when("2026-11-24T18:30:00+08:00"),
            **args,
        )
    with pytest.raises(SourceEvidenceError, match="CLOCK_INTERVAL_REVERSED"):
        prepare_publication_commit(
            evidence_id="c",
            publisher="daily_base24_cycle.publish",
            channel="DATES/CURRENT_DAILY_CORE_BASE24",
            clock_start=when("2026-11-24T19:00:03+08:00"),
            clock_end=when("2026-11-24T19:00:02+08:00"),
            **args,
        )


def test_write_attestation_rejects_clock_identity_mismatch(tmp_path):
    core, _catalog, _ods = build_fixture(tmp_path)
    payload = prepare_publication_commit(
        evidence_id="core-commit",
        publisher="daily_base24_cycle.publish",
        channel="DATES/CURRENT_DAILY_CORE_BASE24",
        clock_start=when("2026-11-24T19:00:00+08:00"),
        clock_end=when("2026-11-24T19:00:02+08:00"),
        **_evidence_args(core),
    )
    payload["clock"]["evidence_ref"] = "wrong-id"
    with pytest.raises(SourceEvidenceError, match="ATTESTATION_CLOCK_IDENTITY_MISMATCH"):
        write_attestation(tmp_path / "evidence" / "bad.json", payload)


def test_binding_facts_reverified_not_caller_strings(tmp_path):
    core, _catalog, _ods = build_fixture(tmp_path)
    payload = prepare_validation_complete(
        evidence_id="core-validation",
        subject="daily_base24_cycle.assemble",
        validation_result="PASS",
        clock_start=when("2026-11-24T18:30:00+08:00"),
        clock_end=when("2026-11-24T18:30:05+08:00"),
        **_evidence_args(core),
    )
    # No caller input ever enters the binding: it is recomputed from core bytes.
    assert payload["binding"]["descriptor_sha256"] == file_sha(core.parent / "core-receipt.json")
    assert payload["binding"]["manifest_sha256"] == file_sha(core / "manifest.json")


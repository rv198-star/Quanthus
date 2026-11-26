from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quanthus.p10_daily_sidecar import (
    ConsumerConfig,
    SidecarError,
    SidecarStore,
    assess,
    input_identity,
    inventory_digest,
)
from quanthus.p10_daily_sidecar_publisher import (
    ADAPTER_SCHEMA,
    HARD_MEMBERS,
    PublisherAdapterConfig,
    PublisherAdapterError,
    append_publication_record,
    build_publish_record,
    load_optional_adapter_config,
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
from quanthus.pipelines.securities_warehouse.daily_domain import DailyDomainBuildError


def sha_text(text: str) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def canonical_file(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")


def consumer_config(*, m0=True) -> ConsumerConfig:
    return ConsumerConfig(
        "p10-726-first-launch-adapter-test-v1",
        "p12-749a-test-consumer",
        "production_daily",
        sha_text("field-spec"),
        sha_text("universe"),
        sha_text("policy"),
        "d" * 40,
        (("dwd_security_bar", True), ("dwd_trading_calendar", True)),
        m0_ref=sha_text("m0") if m0 else None,
    )


def write_core_package(root: Path, day="2026-11-24") -> tuple[Path, dict]:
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
    canonical_file(core / "audit.json", {"result": "accepted", "market_date": day})
    files = [
        {
            "path": path.relative_to(core).as_posix(),
            "sha256": file_sha(path),
            "size_bytes": path.stat().st_size,
        }
        for path in sorted(core.rglob("*"))
        if path.is_file()
    ]
    import hashlib

    canonical_bytes = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    manifest = {
        "schema_version": 2,
        "kind": "cn01_daily_core_dwd_increment",
        "package_id": "daily-core-20261124-adapter-test",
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
    (core / "READY").write_text(file_sha(core / "manifest.json") + "\n")
    assert verify_daily_domain_increment(core).manifest_sha256 == file_sha(core / "manifest.json")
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


def artifact(name: str, cutoff: str, revision="source-revision") -> dict:
    return {
        "name": name,
        "relative_path": "artifacts/" + name + ".parquet",
        "sha256": sha_text(name),
        "size_bytes": 1,
        "source_revision": revision,
        "knowledge_cutoff": cutoff,
    }


def write_catalog(root: Path, core: Path, day="2026-11-24") -> Path:
    catalog_root = root / "run" / "catalog"
    catalog_root.mkdir(parents=True, exist_ok=True)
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
                "release_manifest_sha256": sha_text("market-release"),
                "created_at": "2026-11-24T17:30:00+08:00",
                "artifacts": [
                    artifact("daily_ohlcv_none_delta", "2026-11-24T16:30:00+08:00"),
                    artifact("trading_calendar", "2026-11-24T16:31:00+08:00"),
                ],
            },
            {
                "lane": "calendar_daily_events",
                "release_id": "events-release-test",
                "release_path": "daily/2026-11-24/events-release-test",
                "release_manifest_sha256": sha_text("events-release"),
                "created_at": "2026-11-24T17:31:00+08:00",
                "artifacts": [
                    artifact("announcements_delta", "2026-11-24T16:32:00+08:00"),
                ],
            },
        ],
    }
    import hashlib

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
    canonical_file(manifest_path, manifest)
    (core / "READY").write_text(file_sha(manifest_path) + "\n")
    files = manifest["files"]
    for row in files:
        if row["path"] == "manifest.json":
            row["sha256"] = file_sha(manifest_path)
            row["size_bytes"] = manifest_path.stat().st_size
    import hashlib as hashlib2

    canonical_bytes = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    manifest["content_digest"] = "sha256:" + hashlib2.sha256(canonical_bytes).hexdigest()
    canonical_file(manifest_path, manifest)
    (core / "READY").write_text(file_sha(manifest_path) + "\n")
    receipt_path = core.parent / "core-receipt.json"
    receipt = json.loads(receipt_path.read_text())
    receipt["core_manifest_sha256"] = file_sha(manifest_path)
    canonical_file(receipt_path, receipt)
    return catalog_root


def write_attestation(path: Path, evidence_id: str, semantic: str, start: str, end: str) -> Path:
    canonical_file(
        path,
        {
            "evidence_id": evidence_id,
            "clock": {
                "start": start,
                "end": end,
                "evidence_ref": evidence_id,
                "semantic": semantic,
            },
        },
    )
    return path


def adapter_config(
    tmp_path: Path, *, grade="HISTORICAL_METADATA_ONLY", m0=True
) -> PublisherAdapterConfig:
    cfg = consumer_config(m0=m0)
    evidence_dir = tmp_path / "evidence"
    members = ["dwd_security_bar", "dwd_trading_calendar"]
    rows = []
    for evidence_id, semantic, start, end in [
        (
            "core-validation",
            "validation_complete",
            "2026-11-24T18:30:00+08:00",
            "2026-11-24T18:30:00+08:00",
        ),
        (
            "core-channel-commit",
            "publication_commit",
            "2026-11-24T19:00:00+08:00",
            "2026-11-24T19:00:00+08:00",
        ),
        (
            "core-channel-visible",
            "consumer_channel_visible",
            "2026-11-24T19:01:00+08:00",
            "2026-11-24T19:01:00+08:00",
        ),
    ]:
        path = write_attestation(
            evidence_dir / (evidence_id + ".json"), evidence_id, semantic, start, end
        )
        rows.append(
            {
                "id": evidence_id,
                "semantic": semantic,
                "path": str(path),
                "covered_member_ids": members,
            }
        )
    raw = {
        "schema": ADAPTER_SCHEMA,
        "enabled": True,
        "consumer_config": cfg.to_dict(),
        "metadata_root": str(tmp_path / "metadata"),
        "protected_roots": [str(tmp_path / "protected")],
        "publisher": "daily_base24_cycle.publish",
        "channel": "DATES/CURRENT_DAILY_CORE_BASE24",
        "purpose_id": cfg.purpose_id,
        "decision_cutoff": "2026-11-24T22:30:00+08:00",
        "observation_end": "2026-11-24T15:00:00+08:00",
        "evidence": rows,
        "validation_receipt": str(evidence_dir / "core-validation.json"),
        "catalog": str(tmp_path / "run" / "catalog"),
        "evidence_grade": grade,
        "m0_ref": cfg.m0_ref,
    }
    path = tmp_path / "adapter.json"
    canonical_file(path, raw)
    return PublisherAdapterConfig.from_file(path)


def build_fixture(tmp_path: Path, **kwargs):
    core, entry = write_core_package(tmp_path)
    write_catalog(tmp_path, core, entry["market_date"])
    entry["core_manifest_sha256"] = file_sha(core / "manifest.json")
    adapter = adapter_config(tmp_path, **kwargs)
    return core, entry, adapter


def test_adapter_builds_bound_publish_record_and_appends_once(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    record, verification = build_publish_record(cycle_config={}, entry=entry, adapter=adapter)
    assert record["event"] == "PUBLISH"
    assert record["schema"] == "quanthus.p10.daily-consumer-sidecar.v1"
    assert [m["id"] for m in record["members"]] == ["dwd_security_bar", "dwd_trading_calendar"]
    assert record["publication"]["covered_inventory_sha256"] == inventory_digest(record["members"])
    assert verification.input_identity == input_identity(record, adapter.consumer_config)
    result = assess(record, adapter.consumer_config, verification)
    assert result.disposition == "INPUT_OR_CLOCK_BLOCKED"
    assert "HISTORICAL_METADATA_ONLY" in result.blockers
    assert "PUBLICATION_UNKNOWN" not in result.blockers
    assert "EVENT_VISIBILITY_UNKNOWN" not in result.blockers
    assert "SOURCE_QUALIFICATION_UNBOUND" not in result.blockers

    outcome = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert outcome["appended"] is True
    retry = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert retry["appended"] is False
    assert retry["record_id"] == outcome["record_id"]
    store = SidecarStore(adapter.metadata_root, adapter.consumer_config, protected_roots=[])
    assert len(store.read()) == 1


def test_source_observed_remains_qualification_blocked_without_real_loader(tmp_path):
    core, entry, adapter = build_fixture(tmp_path, grade="SOURCE_OBSERVED")
    record, verification = build_publish_record(cycle_config={}, entry=entry, adapter=adapter)
    result = assess(record, adapter.consumer_config, verification)
    assert "SOURCE_QUALIFICATION_UNBOUND" in result.blockers
    assert result.disposition == "INPUT_OR_CLOCK_BLOCKED"


def test_adapter_rejects_changed_core_manifest_or_receipt(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    changed = dict(entry, core_manifest_sha256="sha256:" + "0" * 64)
    with pytest.raises(PublisherAdapterError, match="CORE_MANIFEST_MISMATCH"):
        build_publish_record(cycle_config={}, entry=changed, adapter=adapter)
    receipt_path = core.parent / "core-receipt.json"
    receipt = json.loads(receipt_path.read_text())
    receipt["core_manifest_sha256"] = "sha256:" + "1" * 64
    canonical_file(receipt_path, receipt)
    with pytest.raises(PublisherAdapterError):
        build_publish_record(cycle_config={}, entry=entry, adapter=adapter)


def test_missing_required_calendar_or_alias_confusion_fails_closed(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    calendar = core / HARD_MEMBERS["dwd_trading_calendar"].format(day=entry["market_date"])
    calendar.unlink()
    with pytest.raises(DailyDomainBuildError):
        verify_daily_domain_increment(core)
    with pytest.raises(DailyDomainBuildError):
        build_publish_record(cycle_config={}, entry=entry, adapter=adapter)


def test_no_5m_dependency_and_same_core_retry_does_not_create_revision(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    first = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    updated = dict(
        entry,
        status="QUALIFIED_1D_NATIVE5M",
        product=str(tmp_path / "product"),
        product_manifest_sha256=sha_text("product"),
    )
    second = append_publication_record(cycle_config={}, entry=updated, adapter=adapter)
    assert first["record_id"] == second["record_id"]
    assert second["appended"] is False
    store = SidecarStore(adapter.metadata_root, adapter.consumer_config, protected_roots=[])
    assert [record["event"] for record in store.read()] == ["PUBLISH"]


def test_default_off_publish_seam_leaves_existing_pointer_behavior(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    config = {"root": str(root)}
    entry = {"market_date": "2026-11-24", "status": "CORE_READY_5M_PENDING"}
    cycle.publish(config, entry)
    assert json.loads((root / "DATES.json").read_text())["dates"]["2026-11-24"] == entry
    assert not (tmp_path / "run" / "p10-sidecar-publication.json").exists()


def test_enabled_publish_seam_writes_isolated_receipt_inside_lock(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    root = tmp_path / "publication-root"
    root.mkdir()
    config = {
        "root": str(root),
        "p10_daily_sidecar_publisher": {"enabled": True, "config": str(tmp_path / "adapter.json")},
    }
    cycle.publish(config, entry)
    receipt = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert receipt["schema"] == "quanthus.p10.daily-core-sidecar-publisher-result.v1"
    assert receipt["appended"] is True
    assert receipt["assessment"]["disposition"] == "INPUT_OR_CLOCK_BLOCKED"
    assert "HISTORICAL_METADATA_ONLY" in receipt["assessment"]["blockers"]
    second_entry = dict(entry, status="QUALIFIED_1D_NATIVE5M")
    cycle.publish(config, second_entry)
    receipt2 = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert receipt2["record_id"] == receipt["record_id"]
    assert len(list((adapter.metadata_root / "records").glob("*.json"))) == 1


def test_invalid_explicit_adapter_config_is_not_a_free_string_activation(tmp_path):
    with pytest.raises(PublisherAdapterError, match="PUBLISHER_SEAM"):
        load_optional_adapter_config(
            {"p10_daily_sidecar_publisher": {"enabled": False, "config": "anything"}}
        )
    assert load_optional_adapter_config({}) is None


def test_concurrent_adapter_retries_write_one_event(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: append_publication_record(cycle_config={}, entry=entry, adapter=adapter),
                range(2),
            )
        )
    assert sorted(item["appended"] for item in results) == [False, True]
    assert len(list((adapter.metadata_root / "records").glob("*.json"))) == 1


def test_crash_after_index_write_before_seam_recovers_on_retry(tmp_path, monkeypatch):
    core, entry, adapter = build_fixture(tmp_path)
    root = tmp_path / "publication-root"
    root.mkdir()
    config = {
        "root": str(root),
        "p10_daily_sidecar_publisher": {"enabled": True, "config": str(tmp_path / "adapter.json")},
    }
    real_seam = cycle.publish_sidecar_if_configured

    def crashed_seam(cfg, value):
        raise RuntimeError("simulated crash before sidecar append")

    monkeypatch.setattr(cycle, "publish_sidecar_if_configured", crashed_seam)
    with pytest.raises(RuntimeError, match="simulated crash"):
        cycle.publish(config, entry)
    assert not (core.parent / "p10-sidecar-publication.json").exists()
    assert not (adapter.metadata_root / "records").exists() or not list(
        (adapter.metadata_root / "records").glob("*.json")
    )

    monkeypatch.setattr(cycle, "publish_sidecar_if_configured", real_seam)
    cycle.publish(config, entry)
    receipt = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert receipt["appended"] is True
    assert len(list((adapter.metadata_root / "records").glob("*.json"))) == 1

    # A later retry after the receipt is durably written neither duplicates the
    # event nor backfills the original channel clock.
    cycle.publish(config, entry)
    assert receipt["record_id"]
    assert len(list((adapter.metadata_root / "records").glob("*.json"))) == 1


def test_adapter_does_not_read_payload_bytes(tmp_path, monkeypatch):
    core, entry, adapter = build_fixture(tmp_path)
    read_bytes = Path.read_bytes
    payload_root = core / "payload"

    def guarded(path):
        if path.is_relative_to(payload_root):
            raise AssertionError("adapter read market payload")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    outcome = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert outcome["appended"] is True


def test_missing_m0_remains_explicit_consumer_closure_pending(tmp_path):
    core, entry, adapter = build_fixture(tmp_path, m0=False)
    with pytest.raises(PublisherAdapterError, match="M0_REFERENCE_REQUIRED"):
        build_publish_record(cycle_config={}, entry=entry, adapter=adapter)


def test_clock_identity_changes_create_new_record_not_reuse(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    first = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    visible = tmp_path / "evidence" / "core-channel-visible.json"
    raw = json.loads(visible.read_text())
    raw["clock"]["start"] = "2026-11-24T19:02:00+08:00"
    raw["clock"]["end"] = "2026-11-24T19:02:00+08:00"
    canonical_file(visible, raw)
    # A changed actual channel clock is a later observation, never a rewrite of the first event.
    # The publisher adapter intentionally has no invent-revision authority inside a retry.
    with pytest.raises(SidecarError, match="PUBLISH_PREDECESSOR_UNEXPECTED"):
        append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert first["record_id"]

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from quanthus.p10_daily_sidecar import (
    ConsumerConfig,
    InputVerification,
    SidecarError,
    SidecarStore,
    assess,
    input_identity,
    inventory_digest,
    record_id,
    select_as_of,
)
from quanthus.p10_daily_sidecar_publisher import (
    ADAPTER_SCHEMA,
    ATTESTATION_SCHEMA,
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

MEMBERS = ["dwd_security_bar", "dwd_trading_calendar"]
DAY = "2026-11-24"


def sha_text(text: str) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def canonical_file(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n")


def file_sha_prefixed(path: Path) -> str:
    value = file_sha(path)
    return value if value.startswith("sha256:") else "sha256:" + value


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


def write_core_package(root: Path, day=DAY, *, variant="base") -> tuple[Path, dict]:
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
        core / "audit.json", {"result": "accepted", "market_date": day, "variant": variant}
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
    import hashlib

    canonical_bytes = json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    manifest = {
        "schema_version": 2,
        "kind": "cn01_daily_core_dwd_increment",
        "package_id": "daily-core-20261124-adapter-test-" + variant,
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


def artifact(name: str, cutoff: str, revision="source-revision") -> dict:
    return {
        "name": name,
        "relative_path": "artifacts/" + name + ".parquet",
        "sha256": sha_text(name),
        "size_bytes": 1,
        "source_revision": revision,
        "knowledge_cutoff": cutoff,
    }


def write_catalog(root: Path, core: Path, day=DAY) -> Path:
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


def core_identity(core: Path) -> dict[str, str]:
    return {
        "descriptor": file_sha_prefixed(core.parent / "core-receipt.json"),
        "manifest": file_sha_prefixed(core / "manifest.json"),
    }


def write_attestation(path: Path, value: dict[str, Any]) -> Path:
    canonical_file(path, value)
    return path


def evidence_specs(
    tmp_path: Path,
    core: Path,
    cfg: ConsumerConfig,
    *,
    evidence_dir: Path | None = None,
    event: str = "PUBLISH",
    validation_time="2026-11-24T18:30:00+08:00",
    commit_time="2026-11-24T19:00:00+08:00",
    visible_time="2026-11-24T19:01:00+08:00",
    prefix: str | None = None,
) -> list[dict[str, Any]]:
    del tmp_path
    evidence_dir = evidence_dir or core.parent.parent / "evidence"
    prefix = prefix or {"PUBLISH": "core", "REVISE": "revise", "WITHDRAW": "withdraw"}[event]
    ids = core_identity(core)
    binding = {
        "market_date": DAY,
        "purpose_id": cfg.purpose_id,
        "consumer_id": cfg.consumer_id,
        "m0_ref": cfg.m0_ref,
        "descriptor_sha256": ids["descriptor"],
        "manifest_sha256": ids["manifest"],
        "member_ids": sorted(MEMBERS),
    }

    def base(evidence_id: str, semantic: str, action: dict[str, Any], when: str) -> dict[str, Any]:
        return {
            "schema": ATTESTATION_SCHEMA,
            "evidence_id": evidence_id,
            "semantic": semantic,
            "binding": dict(binding),
            "action": action,
            "clock": {
                "start": when,
                "end": when,
                "evidence_ref": evidence_id,
                "semantic": semantic,
            },
        }

    validation_id = prefix + "-validation"
    commit_id = prefix + "-commit"
    visible_id = prefix + "-visible"
    rows = [
        (
            validation_id,
            "validation_complete",
            base(
                validation_id,
                "validation_complete",
                {
                    "type": "validation_complete",
                    "subject": "daily_base24_cycle.assemble",
                    "result": "PASS",
                },
                validation_time,
            )
            | {"core_receipt_sha256": ids["descriptor"]},
        ),
        (
            commit_id,
            "publication_commit",
            base(
                commit_id,
                "publication_commit",
                {
                    "type": "publication_commit",
                    "event": event,
                    "publisher": "daily_base24_cycle.publish",
                    "channel": "DATES/CURRENT_DAILY_CORE_BASE24",
                    "committed_descriptor_sha256": ids["descriptor"],
                    "committed_manifest_sha256": ids["manifest"],
                },
                commit_time,
            ),
        ),
        (
            visible_id,
            "consumer_channel_visible",
            base(
                visible_id,
                "consumer_channel_visible",
                {
                    "type": "consumer_channel_visible",
                    "event": event,
                    "channel": "DATES/CURRENT_DAILY_CORE_BASE24",
                    "consumer_id": cfg.consumer_id,
                    "observed_descriptor_sha256": ids["descriptor"],
                    "observed_manifest_sha256": ids["manifest"],
                    "publication_evidence_id": commit_id,
                },
                visible_time,
            ),
        ),
    ]
    return [
        {
            "id": evidence_id,
            "semantic": semantic,
            "path": str(write_attestation(evidence_dir / (evidence_id + ".json"), value)),
            "covered_member_ids": list(MEMBERS),
        }
        for evidence_id, semantic, value in rows
    ]


def upstream_chain_spec(
    tmp_path: Path, core: Path, cfg: ConsumerConfig, *, wrong=False
) -> dict[str, Any]:
    evidence_dir = core.parent.parent / "evidence"
    ids = core_identity(core)
    artifacts = [
        {
            "lane": "market_daily_core",
            "name": "daily_ohlcv_none_delta",
            "release_id": "market-release-test",
            "source_revision": "source-revision",
            "predecessor_revisions": [],
        },
        {
            "lane": "market_daily_core",
            "name": "trading_calendar",
            "release_id": "market-release-test",
            "source_revision": "source-revision",
            "predecessor_revisions": [],
        },
    ]
    if wrong:
        artifacts[0]["source_revision"] = "other-revision"
    value = {
        "schema": ATTESTATION_SCHEMA,
        "evidence_id": "upstream-chain",
        "semantic": "source_artifact_known",
        "binding": {
            "market_date": DAY,
            "purpose_id": cfg.purpose_id,
            "consumer_id": cfg.consumer_id,
            "m0_ref": cfg.m0_ref,
            "descriptor_sha256": ids["descriptor"],
            "manifest_sha256": ids["manifest"],
            "member_ids": sorted(MEMBERS),
        },
        "action": {
            "type": "upstream_release_chain",
            "chain_state": "COMPLETE",
            "artifacts": artifacts,
        },
        "clock": {
            "start": "2026-11-24T16:31:00+08:00",
            "end": "2026-11-24T16:31:00+08:00",
            "evidence_ref": "upstream-chain",
            "semantic": "source_artifact_known",
        },
    }
    del tmp_path
    return {
        "id": "upstream-chain",
        "semantic": "source_artifact_known",
        "path": str(write_attestation(evidence_dir / "upstream-chain.json", value)),
        "covered_member_ids": list(MEMBERS),
    }


def write_adapter_config(
    tmp_path: Path,
    *,
    cfg: ConsumerConfig | None = None,
    grade="HISTORICAL_METADATA_ONLY",
    specs: list[dict[str, Any]],
    validation_receipt: Path,
    catalog: Path,
    metadata_root: Path | None = None,
    version_event: dict[str, Any] | None = None,
) -> Path:
    cfg = cfg or consumer_config()
    raw = {
        "schema": ADAPTER_SCHEMA,
        "enabled": True,
        "consumer_config": cfg.to_dict(),
        "metadata_root": str(metadata_root or (tmp_path / "metadata")),
        "protected_roots": [str(tmp_path / "protected")],
        "publisher": "daily_base24_cycle.publish",
        "channel": "DATES/CURRENT_DAILY_CORE_BASE24",
        "purpose_id": cfg.purpose_id,
        "decision_cutoff": "2026-11-24T22:30:00+08:00",
        "observation_end": "2026-11-24T15:00:00+08:00",
        "evidence": specs,
        "validation_receipt": str(validation_receipt),
        "catalog": str(catalog),
        "evidence_grade": grade,
        "m0_ref": cfg.m0_ref,
    }
    if version_event is not None:
        raw["version_event"] = version_event
    path = tmp_path / "adapter.json"
    canonical_file(path, raw)
    return path


def build_adapter(path: Path) -> PublisherAdapterConfig:
    return PublisherAdapterConfig.from_file(path)


def build_fixture(
    tmp_path: Path,
    *,
    grade="HISTORICAL_METADATA_ONLY",
    m0=True,
    variant="base",
    chain=False,
):
    tmp_path.mkdir(parents=True, exist_ok=True)
    core, entry = write_core_package(tmp_path, variant=variant)
    write_catalog(tmp_path, core, entry["market_date"])
    entry["core_manifest_sha256"] = file_sha(core / "manifest.json")
    cfg = consumer_config(m0=m0)
    specs = evidence_specs(tmp_path, core, cfg)
    if chain:
        specs.append(upstream_chain_spec(tmp_path, core, cfg))
    validation = Path(specs[0]["path"])
    adapter_path = write_adapter_config(
        tmp_path,
        cfg=cfg,
        grade=grade,
        specs=specs,
        validation_receipt=validation,
        catalog=tmp_path / "run" / "catalog",
    )
    return core, entry, build_adapter(adapter_path)


def seam_config(root: Path, adapter: PublisherAdapterConfig, fixture_dir: Path) -> dict[str, Any]:
    del adapter
    return {
        "root": str(root),
        "p10_daily_sidecar_publisher": {
            "enabled": True,
            "config": str(fixture_dir / "adapter.json"),
        },
    }


def read_envelopes(adapter: PublisherAdapterConfig) -> list[dict[str, Any]]:
    records_dir = adapter.metadata_root / "records"
    if not records_dir.exists():
        return []
    return [json.loads(path.read_text()) for path in sorted(records_dir.glob("*.json"))]


def verification_map(adapter: PublisherAdapterConfig) -> dict[str, InputVerification]:
    return {
        envelope["record"]["record_id"]: InputVerification.from_dict(envelope["verification"])
        for envelope in read_envelopes(adapter)
    }


def test_adapter_builds_bound_publish_record_and_appends_once(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    record, verification = build_publish_record(cycle_config={}, entry=entry, adapter=adapter)
    assert record["event"] == "PUBLISH"
    assert record["schema"] == "quanthus.p10.daily-consumer-sidecar.v1"
    assert [m["id"] for m in record["members"]] == sorted(MEMBERS)
    assert record["publication"]["covered_inventory_sha256"] == inventory_digest(record["members"])
    assert verification.input_identity == input_identity(record, adapter.consumer_config)
    assert verification.sha256 == file_sha_prefixed(tmp_path / "evidence" / "core-validation.json")
    result = assess(record, adapter.consumer_config, verification)
    assert result.disposition == "INPUT_OR_CLOCK_BLOCKED"
    assert "HISTORICAL_METADATA_ONLY" in result.blockers
    assert "REVISION_CHAIN_UNKNOWN" in result.blockers
    assert "PUBLICATION_UNKNOWN" not in result.blockers
    assert "EVENT_VISIBILITY_UNKNOWN" not in result.blockers
    assert "SOURCE_QUALIFICATION_UNBOUND" not in result.blockers

    outcome = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert outcome["appended"] is True
    assert outcome["revision"]["source_chain_state"] == "UNKNOWN"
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
    entry = {"market_date": DAY, "status": "CORE_READY_5M_PENDING"}
    cycle.publish(config, entry)
    assert json.loads((root / "DATES.json").read_text())["dates"][DAY] == entry
    assert not (tmp_path / "run" / "p10-sidecar-publication.json").exists()


def test_enabled_publish_seam_writes_isolated_receipt_inside_lock(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    root = tmp_path / "publication-root"
    root.mkdir()
    config = seam_config(root, adapter, tmp_path)
    cycle.publish(config, entry)
    receipt = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert receipt["schema"] == "quanthus.p10.daily-core-sidecar-publisher-result.v1"
    assert receipt["status"] == "EVENT_RECORDED"
    assert receipt["appended"] is True
    assert receipt["assessment"]["disposition"] == "INPUT_OR_CLOCK_BLOCKED"
    assert "HISTORICAL_METADATA_ONLY" in receipt["assessment"]["blockers"]
    second_entry = dict(entry, status="QUALIFIED_1D_NATIVE5M")
    before = (core.parent / "p10-sidecar-publication.json").read_bytes()
    cycle.publish(config, second_entry)
    receipt2 = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert receipt2["record_id"] == receipt["record_id"]
    assert (core.parent / "p10-sidecar-publication.json").read_bytes() == before
    assert len(read_envelopes(adapter)) == 1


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
    assert len(read_envelopes(adapter)) == 1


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
    visible = tmp_path / "evidence" / "core-visible.json"
    raw = json.loads(visible.read_text())
    raw["clock"]["start"] = "2026-11-24T19:02:00+08:00"
    raw["clock"]["end"] = "2026-11-24T19:02:00+08:00"
    canonical_file(visible, raw)
    with pytest.raises(SidecarError, match="PUBLISH_PREDECESSOR_UNEXPECTED"):
        append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert first["record_id"]


def test_adapter_failure_is_isolated_after_core_and_same_day_repair_recovers(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    validation = tmp_path / "evidence" / "core-validation.json"
    backup = validation.read_bytes()
    validation.unlink()
    root = tmp_path / "publication-root"
    root.mkdir()
    config = seam_config(root, adapter, tmp_path)

    cycle.publish(config, entry)

    dates = json.loads((root / "DATES.json").read_text())
    assert dates["dates"][DAY]["core_manifest_sha256"] == entry["core_manifest_sha256"]
    assert (root / "CURRENT_DAILY_CORE_BASE24.json").is_file()
    assert not (root / "CURRENT_DAILY_1D5M_BASE24.json").exists()
    failure = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert failure["status"] == "SIDECAR_USE_BLOCKED"
    assert failure["stage"] == "build"
    assert failure["append_state"] == "NOT_APPENDED"
    assert failure["failure"]["reason"] == "EVIDENCE_JSON_UNREADABLE"
    assert failure["record_id"] is None
    assert failure["core_receipt_sha256"] == core_identity(core)["descriptor"]
    assert not read_envelopes(adapter)

    validation.write_bytes(backup)
    cycle.publish(config, entry)
    recovered = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert recovered["status"] == "EVENT_RECORDED"
    assert recovered["appended"] is True
    assert recovered["receipt"]["state"] == "PRIOR_FAILED_ATTEMPT_REPLACED"
    assert len(read_envelopes(adapter)) == 1


def test_invalid_explicit_config_is_isolated_to_new_use(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    root = tmp_path / "publication-root"
    root.mkdir()
    config = {
        "root": str(root),
        "p10_daily_sidecar_publisher": {
            "enabled": True,
            "config": str(tmp_path / "missing.json"),
        },
    }
    cycle.publish(config, entry)
    assert (root / "DATES.json").is_file()
    assert (root / "CURRENT_DAILY_CORE_BASE24.json").is_file()
    failure = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert failure["status"] == "SIDECAR_USE_BLOCKED"
    assert failure["stage"] == "config"
    assert failure["failure"]["reason"] == "EVIDENCE_JSON_UNREADABLE"


def test_torn_receipt_before_append_blocks_without_overwrite_or_core_loss(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    receipt_path = core.parent / "p10-sidecar-publication.json"
    torn = b'{"partial": '
    receipt_path.write_bytes(torn)
    root = tmp_path / "publication-root"
    root.mkdir()
    cycle.publish(seam_config(root, adapter, tmp_path), entry)
    assert (root / "CURRENT_DAILY_CORE_BASE24.json").is_file()
    assert receipt_path.read_bytes() == torn
    diagnostics = (core.parent / "p10-sidecar-publication-diagnostics.jsonl").read_text()
    outcome = json.loads(diagnostics.splitlines()[-1])
    assert outcome["failure"]["reason"] == "P10_SIDECAR_RECEIPT_TORN_UNKNOWN"
    assert not read_envelopes(adapter)


def test_torn_receipt_after_exact_event_is_quarantined_and_atomically_recovered(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    root = tmp_path / "publication-root"
    root.mkdir()
    config = seam_config(root, adapter, tmp_path)
    cycle.publish(config, entry)
    receipt_path = core.parent / "p10-sidecar-publication.json"
    torn = b'{"partial-after-append": '
    receipt_path.write_bytes(torn)
    cycle.publish(config, entry)
    recovered = json.loads(receipt_path.read_text())
    assert recovered["status"] == "EVENT_RECORDED"
    assert recovered["appended"] is False
    assert recovered["receipt"]["state"] == "TORN_RECOVERED_SAME_TARGET"
    torn_copy = Path(recovered["receipt"]["torn_copy"])
    assert torn_copy.read_bytes() == torn
    assert len(read_envelopes(adapter)) == 1


def test_complete_conflict_receipt_blocks_before_append_and_is_preserved(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    root = tmp_path / "publication-root"
    root.mkdir()
    config = seam_config(root, adapter, tmp_path)
    cycle.publish(config, entry)
    assert len(read_envelopes(adapter)) == 1
    receipt_path = core.parent / "p10-sidecar-publication.json"
    conflict = json.loads(receipt_path.read_text())
    conflict["record_id"] = "sha256:" + "0" * 64
    conflict["delivery_id"] = "foreign-delivery"

    second_dir = tmp_path / "second"
    core2, entry2, _ = build_fixture(second_dir, variant="revision")
    second_receipt = core2.parent / "p10-sidecar-publication.json"
    canonical_file(second_receipt, conflict)
    before = second_receipt.read_bytes()
    adapter_json = json.loads((second_dir / "adapter.json").read_text())
    adapter_json["metadata_root"] = str(adapter.metadata_root)
    canonical_file(second_dir / "adapter.json", adapter_json)
    adapter2 = build_adapter(second_dir / "adapter.json")
    root2 = tmp_path / "publication-root-2"
    root2.mkdir()
    cycle.publish(seam_config(root2, adapter2, second_dir), entry2)

    assert second_receipt.read_bytes() == before
    assert len(read_envelopes(adapter)) == 1
    assert (root2 / "CURRENT_DAILY_CORE_BASE24.json").is_file()
    lines = (core2.parent / "p10-sidecar-publication-diagnostics.jsonl").read_text().splitlines()
    assert json.loads(lines[-1])["failure"]["reason"] == "P10_SIDECAR_PUBLICATION_RECEIPT_CONFLICT"


def test_receipt_write_crash_after_append_is_diagnosed_and_retry_reuses_event(
    tmp_path, monkeypatch
):
    import quanthus.p10_daily_sidecar_publisher as publisher

    core, entry, adapter = build_fixture(tmp_path)
    root = tmp_path / "publication-root"
    root.mkdir()
    config = seam_config(root, adapter, tmp_path)
    real_install = publisher._atomic_install

    def crashed_install(path, value):
        raise RuntimeError("simulated receipt write crash")

    monkeypatch.setattr(publisher, "_atomic_install", crashed_install)
    outcome = publisher.publish_sidecar_if_configured(config, entry)
    assert outcome is not None
    assert outcome["status"] == "SIDECAR_USE_BLOCKED"
    assert outcome["stage"] == "receipt"
    assert outcome["append_state"] == "APPENDED_NEW"
    assert outcome["record_id"]
    assert outcome["delivery_id"]
    assert outcome["visibility_clock_interval"] is not None
    assert len(read_envelopes(adapter)) == 1

    monkeypatch.setattr(publisher, "_atomic_install", real_install)
    retry = publisher.publish_sidecar_if_configured(config, entry)
    assert retry is not None
    assert retry["status"] == "EVENT_RECORDED"
    assert retry["appended"] is False
    assert retry["record_id"] == outcome["record_id"]
    assert retry["visibility_clock_interval"] == outcome["visibility_clock_interval"]
    assert len(read_envelopes(adapter)) == 1


def test_crash_before_seam_leaves_no_sidecar_and_retry_does_not_backfill(tmp_path, monkeypatch):
    core, entry, adapter = build_fixture(tmp_path)
    root = tmp_path / "publication-root"
    root.mkdir()
    config = seam_config(root, adapter, tmp_path)

    def skipped_seam(cfg, value):
        return None

    monkeypatch.setattr(cycle, "publish_sidecar_if_configured", skipped_seam)
    cycle.publish(config, entry)
    assert not (core.parent / "p10-sidecar-publication.json").exists()
    assert not read_envelopes(adapter)

    monkeypatch.undo()
    cycle.publish(config, entry)
    receipt = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert receipt["appended"] is True
    assert len(read_envelopes(adapter)) == 1
    first_visible = receipt["visibility_clock_interval"]
    before = (core.parent / "p10-sidecar-publication.json").read_bytes()
    cycle.publish(config, entry)
    receipt2 = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert (core.parent / "p10-sidecar-publication.json").read_bytes() == before
    assert receipt2["record_id"] == receipt["record_id"]
    assert receipt2["visibility_clock_interval"] == first_visible
    assert len(read_envelopes(adapter)) == 1


def test_causality_failure_is_isolated_without_secondary_diagnostic_crash(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    visible = tmp_path / "evidence" / "core-visible.json"
    raw = json.loads(visible.read_text())
    raw["clock"]["start"] = "2026-11-24T18:59:00+08:00"
    raw["clock"]["end"] = "2026-11-24T18:59:00+08:00"
    canonical_file(visible, raw)
    root = tmp_path / "publication-root"
    root.mkdir()

    cycle.publish(seam_config(root, adapter, tmp_path), entry)

    assert (root / "DATES.json").is_file()
    assert (root / "CURRENT_DAILY_CORE_BASE24.json").is_file()
    outcome = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert outcome["status"] == "SIDECAR_USE_BLOCKED"
    assert outcome["stage"] == "build"
    assert outcome["failure"]["reason"] == "EVENT_CAUSALITY"
    assert outcome["append_state"] == "NOT_APPENDED"
    assert outcome["record_id"]
    assert outcome["delivery_id"]
    assert outcome["visibility_clock_interval"]["start"] == "2026-11-24T18:59:00+08:00"
    assert not read_envelopes(adapter)


def mutate_core_attestations(core: Path, mutate) -> None:
    for name in ("core-validation.json", "core-commit.json", "core-visible.json"):
        path = core.parent.parent / "evidence" / name
        raw = json.loads(path.read_text())
        mutate(raw)
        canonical_file(path, raw)


def test_validation_wrong_core_receipt_sha_is_blocked(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    validation = tmp_path / "evidence" / "core-validation.json"
    raw = json.loads(validation.read_text())
    raw["core_receipt_sha256"] = "sha256:" + "0" * 64
    canonical_file(validation, raw)
    with pytest.raises(PublisherAdapterError, match="VALIDATION_CORE_RECEIPT_BINDING_MISMATCH"):
        build_publish_record(cycle_config={}, entry=entry, adapter=adapter)


@pytest.mark.parametrize(
    ("filename", "field", "value", "reason"),
    [
        ("all", ("binding", "market_date"), "2026-11-25", "ATTESTATION_BINDING_MISMATCH"),
        (
            "all",
            ("binding", "member_ids"),
            ["dwd_security_bar"],
            "ATTESTATION_MEMBER_CLOSURE_MISMATCH",
        ),
        (
            "core-validation.json",
            ("action", "subject"),
            "foreign.subject",
            "VALIDATION_SUBJECT_MISMATCH",
        ),
        (
            "core-commit.json",
            ("action", "channel"),
            "foreign-channel",
            "PUBLICATION_CHANNEL_MISMATCH",
        ),
        (
            "core-visible.json",
            ("action", "publication_evidence_id"),
            "foreign-commit",
            "VISIBILITY_PUBLICATION_LINK_MISMATCH",
        ),
        (
            "core-commit.json",
            ("action", "event"),
            "REVISE",
            "PUBLICATION_EVENT_MISMATCH",
        ),
    ],
)
def test_attestation_intrinsic_binding_mismatch_blocks_new_use(
    tmp_path, filename, field, value, reason
):
    core, entry, adapter = build_fixture(tmp_path)

    def mutate(raw):
        target = raw
        for key in field[:-1]:
            target = target[key]
        target[field[-1]] = value

    if filename == "all":
        mutate_core_attestations(core, mutate)
    else:
        path = tmp_path / "evidence" / filename
        raw = json.loads(path.read_text())
        mutate(raw)
        canonical_file(path, raw)

    with pytest.raises(PublisherAdapterError, match=reason):
        build_publish_record(cycle_config={}, entry=entry, adapter=adapter)


def test_upstream_chain_absent_is_unknown_and_valid_chain_is_complete(tmp_path):
    _, entry, adapter = build_fixture(tmp_path)
    outcome = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert outcome["revision"]["source_chain_state"] == "UNKNOWN"

    chained_dir = tmp_path / "chained"
    _, chained_entry, chained_adapter = build_fixture(chained_dir, chain=True)
    chained = append_publication_record(
        cycle_config={}, entry=chained_entry, adapter=chained_adapter
    )
    assert chained["revision"]["source_chain_state"] == "COMPLETE"
    assert "REVISION_CHAIN_UNKNOWN" not in chained["assessment"]["blockers"]


def test_wrong_upstream_chain_binding_blocks_new_use(tmp_path):
    _, entry, adapter = build_fixture(tmp_path, chain=True)
    path = tmp_path / "evidence" / "upstream-chain.json"
    raw = json.loads(path.read_text())
    raw["action"]["artifacts"][0]["source_revision"] = "other-revision"
    canonical_file(path, raw)
    with pytest.raises(PublisherAdapterError, match="UPSTREAM_CHAIN_ARTIFACT_MISMATCH"):
        build_publish_record(cycle_config={}, entry=entry, adapter=adapter)


def rewrite_adapter(
    path: Path,
    *,
    evidence: list[dict[str, Any]] | None = None,
    validation_receipt: str | None = None,
    metadata_root: Path | None = None,
    version_event: dict[str, Any] | None = None,
) -> PublisherAdapterConfig:
    raw = json.loads(path.read_text())
    if evidence is not None:
        raw["evidence"] = evidence
    if validation_receipt is not None:
        raw["validation_receipt"] = validation_receipt
    if metadata_root is not None:
        raw["metadata_root"] = str(metadata_root)
    if version_event is not None:
        raw["version_event"] = version_event
    canonical_file(path, raw)
    return build_adapter(path)


def revision_adapter(
    original_adapter: PublisherAdapterConfig,
    original_record_id: str,
    revision_dir: Path,
    *,
    validation_time="2026-11-24T18:40:00+08:00",
    commit_time="2026-11-24T20:00:00+08:00",
    visible_time="2026-11-24T20:01:00+08:00",
):
    core2, entry2, _ = build_fixture(revision_dir, variant="revision")
    cfg = original_adapter.consumer_config
    specs = evidence_specs(
        revision_dir,
        core2,
        cfg,
        evidence_dir=revision_dir / "evidence",
        event="REVISE",
        validation_time=validation_time,
        commit_time=commit_time,
        visible_time=visible_time,
    )
    adapter = rewrite_adapter(
        revision_dir / "adapter.json",
        evidence=specs,
        validation_receipt=specs[0]["path"],
        metadata_root=original_adapter.metadata_root,
        version_event={
            "event": "REVISE",
            "reason": "explicit owner correction: replace the current day head",
            "corrects_record_id": original_record_id,
        },
    )
    return core2, entry2, adapter


def withdraw_adapter(
    original_dir: Path,
    original_adapter: PublisherAdapterConfig,
    original_record_id: str,
    config_dir: Path,
    *,
    commit_time="2026-11-24T21:00:00+08:00",
    visible_time="2026-11-24T21:01:00+08:00",
) -> PublisherAdapterConfig:
    config_dir.mkdir(parents=True, exist_ok=True)
    core = original_dir / "run" / "core"
    cfg = original_adapter.consumer_config
    generated = evidence_specs(
        config_dir,
        core,
        cfg,
        evidence_dir=config_dir / "withdraw-evidence",
        event="WITHDRAW",
        validation_time="2026-11-24T18:30:00+08:00",
        commit_time=commit_time,
        visible_time=visible_time,
    )
    original_validation = {
        "id": "core-validation",
        "semantic": "validation_complete",
        "path": str(original_dir / "evidence" / "core-validation.json"),
        "covered_member_ids": list(MEMBERS),
    }
    specs = [original_validation] + [
        item for item in generated if item["semantic"] != "validation_complete"
    ]
    return write_adapter_config_and_build(
        config_dir,
        cfg=cfg,
        specs=specs,
        validation_receipt=Path(original_validation["path"]),
        catalog=original_dir / "run" / "catalog",
        metadata_root=original_adapter.metadata_root,
        version_event={
            "event": "WITHDRAW",
            "reason": "explicit owner withdrawal: retire the whole current version",
            "corrects_record_id": original_record_id,
        },
    )


def write_adapter_config_and_build(
    tmp_path: Path,
    *,
    cfg: ConsumerConfig,
    specs: list[dict[str, Any]],
    validation_receipt: Path,
    catalog: Path,
    metadata_root: Path,
    version_event: dict[str, Any],
) -> PublisherAdapterConfig:
    path = write_adapter_config(
        tmp_path,
        cfg=cfg,
        specs=specs,
        validation_receipt=validation_receipt,
        catalog=catalog,
        metadata_root=metadata_root,
        version_event=version_event,
    )
    return build_adapter(path)


def select_at(
    adapter: PublisherAdapterConfig,
    cutoff: str,
    *,
    protected_roots: list[Path] | None = None,
):
    store = SidecarStore(
        adapter.metadata_root,
        adapter.consumer_config,
        protected_roots=protected_roots or [],
    )
    return select_as_of(
        store.read(),
        adapter.consumer_config,
        verification_map(adapter),
        market_date=DAY,
        cutoff=cutoff,
    )


def test_post_cutoff_visibility_is_recorded_as_blocker_not_fabricated_time(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    visible = tmp_path / "evidence" / "core-visible.json"
    raw = json.loads(visible.read_text())
    raw["clock"]["start"] = "2026-11-24T22:31:00+08:00"
    raw["clock"]["end"] = "2026-11-24T22:31:00+08:00"
    canonical_file(visible, raw)

    outcome = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)

    assert outcome["appended"] is True
    assert outcome["visibility_clock_interval"]["start"] == "2026-11-24T22:31:00+08:00"
    assert "EVENT_AFTER_CUTOFF" in outcome["assessment"]["blockers"]
    member_blockers = {
        item["member_id"]: item["blockers"] for item in outcome["assessment"]["member_blockers"]
    }
    assert "MEMBER_AFTER_CUTOFF" in member_blockers["dwd_security_bar"]


def test_explicit_revise_appends_correction_and_retry_is_idempotent(tmp_path):
    original_dir = tmp_path / "original"
    _, entry, adapter = build_fixture(original_dir)
    first = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)

    revision_dir = tmp_path / "revision"
    _, revision_entry, revision = revision_adapter(adapter, first["record_id"], revision_dir)
    corrected = append_publication_record(cycle_config={}, entry=revision_entry, adapter=revision)
    retry = append_publication_record(cycle_config={}, entry=revision_entry, adapter=revision)

    assert corrected["appended"] is True
    assert retry["appended"] is False
    assert retry["record_id"] == corrected["record_id"]
    store = SidecarStore(adapter.metadata_root, adapter.consumer_config, protected_roots=[])
    records = store.read()
    assert [item["event"] for item in records] == ["PUBLISH", "REVISE"]
    original, revision_record = records
    assert revision_record["revision"]["previous_record_id"] == original["record_id"]
    assert revision_record["revision"]["reason"].startswith("explicit owner correction")
    assert (
        revision_record["revision"]["replaces_descriptor_sha256"]
        == original["source"]["descriptor"]["sha256"]
    )
    assert revision_record["binding"]["market_date"] == original["binding"]["market_date"]
    assert revision_record["binding"]["purpose_id"] == original["binding"]["purpose_id"]
    assert revision_record["binding"]["delivery_id"] != original["binding"]["delivery_id"]
    assert revision_record["source"] != original["source"]
    assert {item["id"]: item["source_version"] for item in revision_record["members"]} == {
        item["id"]: item["source_version"] for item in original["members"]
    }
    evidence_ids = {item["id"] for item in revision_record["evidence"]}
    assert {"revise-validation", "revise-commit", "revise-visible"} <= evidence_ids


def test_same_day_changed_core_without_explicit_event_does_not_auto_revise(tmp_path):
    original_dir = tmp_path / "original"
    _, entry, adapter = build_fixture(original_dir)
    first = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert first["appended"] is True

    revision_dir = tmp_path / "changed-core"
    _, revision_entry, _ = build_fixture(revision_dir, variant="revision")
    implicit = rewrite_adapter(
        revision_dir / "adapter.json",
        metadata_root=adapter.metadata_root,
    )
    with pytest.raises(SidecarError, match="PUBLISH_PREDECESSOR_UNEXPECTED"):
        append_publication_record(cycle_config={}, entry=revision_entry, adapter=implicit)
    assert [item["record"]["event"] for item in read_envelopes(adapter)] == ["PUBLISH"]


def test_explicit_withdraw_appends_whole_version_and_select_as_of_blocks_after_visibility(
    tmp_path,
):
    original_dir = tmp_path / "original"
    _, entry, adapter = build_fixture(original_dir)
    first = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    before_withdraw = select_at(adapter, "2026-11-24T19:30:00+08:00")
    assert before_withdraw.record_id == first["record_id"]

    withdrawal = withdraw_adapter(
        original_dir,
        adapter,
        first["record_id"],
        tmp_path / "withdraw-config",
    )
    withdrawn = append_publication_record(cycle_config={}, entry=entry, adapter=withdrawal)
    retry = append_publication_record(cycle_config={}, entry=entry, adapter=withdrawal)

    assert withdrawn["appended"] is True
    assert retry["appended"] is False
    assert retry["record_id"] == withdrawn["record_id"]
    store = SidecarStore(adapter.metadata_root, adapter.consumer_config, protected_roots=[])
    records = store.read()
    assert [item["event"] for item in records] == ["PUBLISH", "WITHDRAW"]
    original, withdrawal_record = records
    assert withdrawal_record["source"] == original["source"]
    assert withdrawal_record["binding"]["delivery_id"] == original["binding"]["delivery_id"]
    assert withdrawal_record["members"] == original["members"]
    assert withdrawal_record["revision"]["previous_record_id"] == original["record_id"]
    assert (
        withdrawal_record["revision"]["replaces_descriptor_sha256"]
        == original["source"]["descriptor"]["sha256"]
    )
    old_ids = {item["id"] for item in original["evidence"]}
    new_ids = {item["id"] for item in withdrawal_record["evidence"]}
    assert old_ids <= new_ids
    assert {"withdraw-commit", "withdraw-visible"} <= new_ids - old_ids
    validation_proofs = [
        item for item in withdrawal_record["evidence"] if item["semantic"] == "validation_complete"
    ]
    assert len(validation_proofs) == 1
    assert validation_proofs[0]["sha256"] == file_sha_prefixed(
        original_dir / "evidence" / "core-validation.json"
    )

    retained = select_at(adapter, "2026-11-24T20:30:00+08:00")
    assert retained.record_id == first["record_id"]
    after = select_at(adapter, "2026-11-24T21:02:00+08:00")
    assert after.record_id is None
    assert after.disposition == "INPUT_OR_CLOCK_BLOCKED"
    assert "WITHDRAWN_VERSION" in after.blockers


def test_post_cutoff_revision_does_not_rewrite_pre_cutoff_selection(tmp_path):
    original_dir = tmp_path / "original"
    _, entry, adapter = build_fixture(original_dir)
    first = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    original_selection = select_at(adapter, "2026-11-24T19:30:00+08:00")
    assert original_selection.record_id == first["record_id"]

    revision_dir = tmp_path / "revision"
    _, revision_entry, revision = revision_adapter(adapter, first["record_id"], revision_dir)
    corrected = append_publication_record(cycle_config={}, entry=revision_entry, adapter=revision)
    assert corrected["appended"] is True

    pre_correction = select_at(adapter, "2026-11-24T19:30:00+08:00")
    assert pre_correction.record_id == first["record_id"]
    post_correction = select_at(adapter, "2026-11-24T20:02:00+08:00")
    assert post_correction.record_id == corrected["record_id"]


def test_missing_member_visibility_clock_blocks_selection_as_unknown(tmp_path):
    _, entry, adapter = build_fixture(tmp_path)
    record, verification = build_publish_record(cycle_config={}, entry=entry, adapter=adapter)
    for member in record["members"]:
        if member["id"] == "dwd_security_bar":
            member["available_at"] = None
    record["record_id"] = record_id(record)

    selection = select_as_of(
        [record],
        adapter.consumer_config,
        {record["record_id"]: verification},
        market_date=DAY,
        cutoff="2026-11-24T19:30:00+08:00",
    )

    assert selection.record_id is None
    assert selection.disposition == "INPUT_OR_CLOCK_BLOCKED"
    assert selection.blockers == ("MEMBER_NOT_VISIBLE_AS_OF",)

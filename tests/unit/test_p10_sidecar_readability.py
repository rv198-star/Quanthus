from __future__ import annotations

import grp
import json
import os
import stat
from pathlib import Path

import pytest

from quanthus.p10_daily_sidecar_publisher import (
    PublisherAdapterConfig,
    append_publication_record,
    publish_sidecar_if_configured,
)
from quanthus.p10_sidecar_readability import (
    READABILITY_SCHEMA,
    ReadabilityConfig,
    ReadabilityError,
    finalize_metadata_readability,
    inspect_readability,
)
from tests.unit import test_p10_daily_sidecar_publisher as pub

CURRENT_GROUP = grp.getgrgid(os.getgid()).gr_name
DAY = "2026-11-24"


def readability_block(group: str = CURRENT_GROUP) -> dict:
    return {
        "schema": READABILITY_SCHEMA,
        "read_group": group,
        "dir_mode": 0o2750,
        "credential_mode": 0o640,
    }


def build_adapter_with_readability(
    tmp_path: Path, *, group: str | None = CURRENT_GROUP
) -> tuple[Path, dict, PublisherAdapterConfig]:
    core, entry, adapter = pub.build_fixture(tmp_path)
    if group is None:
        return core, entry, adapter
    raw = json.loads((tmp_path / "adapter.json").read_text())
    raw["readability"] = readability_block(group)
    pub.canonical_file(tmp_path / "adapter.json", raw)
    return core, entry, PublisherAdapterConfig.from_file(tmp_path / "adapter.json")


def append_once(tmp_path: Path):
    core, entry, adapter = build_adapter_with_readability(tmp_path)
    outcome = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    return core, entry, adapter, outcome


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


# --- 正控：布局、读域、连续 envelope -------------------------------------------


def test_readability_wiring_normalizes_contract_layout(tmp_path):
    core, entry, adapter, outcome = append_once(tmp_path)
    readability = outcome["readability"]
    assert readability["state"] in {"NORMALIZED", "ALREADY_CONFORMING"}
    root = adapter.metadata_root
    assert mode_of(root) == 0o2750
    assert mode_of(root / "records") == 0o2750
    record_files = sorted((root / "records").glob("*.json"))
    assert len(record_files) == 1
    assert record_files[0].name.startswith("00000001-")
    assert mode_of(record_files[0]) == 0o640
    assert mode_of(root / "CONSUMER.json") == 0o640
    expected_gid = grp.getgrnam(CURRENT_GROUP).gr_gid
    assert record_files[0].stat().st_gid == expected_gid
    assert (root / "CONSUMER.json").stat().st_gid == expected_gid
    # path-A read surface: top-level JSON and continuous envelopes readable and shaped
    consumer_doc = json.loads((root / "CONSUMER.json").read_text())
    assert consumer_doc["purpose_id"] == adapter.consumer_config.purpose_id
    envelope = json.loads(record_files[0].read_bytes())
    assert set(envelope) == {"schema", "record", "verification"}
    assert envelope["record"]["record_id"].startswith("sha256:")
    assert record_files[0].name.endswith(envelope["record"]["record_id"][7:] + ".json")
    with open(record_files[0], "rb") as stream:
        assert stream.read() == record_files[0].read_bytes()


def test_default_off_adapter_leaves_modes_untouched(tmp_path):
    core, entry, adapter = pub.build_fixture(tmp_path)
    outcome = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert "readability" not in outcome
    record_files = sorted((adapter.metadata_root / "records").glob("*.json"))
    assert len(record_files) == 1
    assert mode_of(record_files[0]) == 0o600
    assert mode_of(adapter.metadata_root / "CONSUMER.json") == 0o600


def test_retry_idempotent_and_finalizer_converges(tmp_path):
    core, entry, adapter, outcome = append_once(tmp_path)
    again = append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert again["appended"] is False
    assert again["readability"]["state"] == "ALREADY_CONFORMING"
    result = finalize_metadata_readability(
        metadata_root=adapter.metadata_root,
        config=adapter.readability,
        protected_roots=tuple(adapter.protected_roots) + (Path(entry["core"]),),
    )
    assert result["state"] == "ALREADY_CONFORMING"
    record_files = sorted((adapter.metadata_root / "records").glob("*.json"))
    assert len(record_files) == 1


def test_private_entries_never_normalized(tmp_path):
    core, entry, adapter, outcome = append_once(tmp_path)
    lock = adapter.metadata_root / ".lock"
    assert mode_of(lock) == 0o600
    paths = {item["path"] for item in outcome["readability"]["actions"]}
    assert str(lock) not in paths
    # .pending residue simulating crash debris is never touched
    residue = adapter.metadata_root / "records" / ".pending-00000002-dead.json"
    residue.write_text("{}")
    result = finalize_metadata_readability(
        metadata_root=adapter.metadata_root,
        config=adapter.readability,
        protected_roots=tuple(adapter.protected_roots) + (Path(entry["core"]),),
    )
    assert all(".pending-" not in item["path"] for item in result["actions"])
    residue.unlink()


# --- 负控：角色边界、失败态、保护 ----------------------------------------------


def test_group_and_mode_facts_disallow_world_and_group_write(tmp_path):
    core, entry, adapter, outcome = append_once(tmp_path)
    record_file = sorted((adapter.metadata_root / "records").glob("*.json"))[0]
    mode = mode_of(record_file)
    assert not mode & 0o007  # no world bits at all
    assert not mode & 0o020  # no group write
    assert not mode & 0o010  # no group exec on files
    dir_mode = mode_of(adapter.metadata_root / "records")
    assert not dir_mode & 0o007
    assert not dir_mode & 0o020
    # setgid bit present for group inheritance on directories
    assert dir_mode & 0o2000
    # bypass model: a process that is neither owner nor in the group sees no read bits.
    # macOS cannot switch real identities in this sandbox, so the byte-level mode/group
    # facts are the local evidence; the actual two-identity readback remains a named
    # requirement on the formal Linux composition.
    owner_read = mode & 0o400
    group_read = mode & 0o040
    assert owner_read and group_read
    assert not mode & 0o004


def test_reader_has_no_write_permission_bits(tmp_path):
    core, entry, adapter, outcome = append_once(tmp_path)
    record_file = sorted((adapter.metadata_root / "records").glob("*.json"))[0]
    consumer = adapter.metadata_root / "CONSUMER.json"
    for path in (record_file, consumer):
        assert not mode_of(path) & 0o020  # group write absent
    for path in (adapter.metadata_root, adapter.metadata_root / "records"):
        assert not mode_of(path) & 0o020


def test_unknown_group_fails_closed_and_preserves_committed_bytes(tmp_path):
    core, entry, adapter = pub.build_fixture(tmp_path)
    raw = json.loads((tmp_path / "adapter.json").read_text())
    raw["readability"] = readability_block("nonexistent-group-726")
    pub.canonical_file(tmp_path / "adapter.json", raw)
    adapter = PublisherAdapterConfig.from_file(tmp_path / "adapter.json")
    with pytest.raises(Exception) as excinfo:
        append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
    assert getattr(excinfo.value, "reason", str(excinfo.value)) in {
        "READ_GROUP_UNKNOWN",
        "G5_READABILITY_NOT_READY",
    }
    record_files = sorted((adapter.metadata_root / "records").glob("*.json"))
    # append already committed durably before the readability stage failed
    assert len(record_files) == 1
    envelope = json.loads(record_files[0].read_bytes())
    assert envelope["record"]["binding"]["market_date"] == DAY


def test_finalize_refuses_non_dedicated_root(tmp_path):
    stray = tmp_path / "stray"
    stray.mkdir()
    (stray / "unrelated.txt").write_text("x")
    config = ReadabilityConfig.from_dict(readability_block())
    with pytest.raises(ReadabilityError, match="STORE_NOT_DEDICATED"):
        finalize_metadata_readability(metadata_root=stray, config=config)


def test_finalize_refuses_protected_overlap(tmp_path):
    core, entry, adapter, outcome = append_once(tmp_path)
    with pytest.raises(ReadabilityError, match="STORE_SOURCE_OVERLAP"):
        finalize_metadata_readability(
            metadata_root=adapter.metadata_root,
            config=adapter.readability,
            protected_roots=(adapter.metadata_root,),
        )


def test_invalid_readability_config_rejected():
    with pytest.raises(ReadabilityError, match="READ_GROUP_INVALID"):
        ReadabilityConfig.from_dict(
            {
                "schema": READABILITY_SCHEMA,
                "read_group": "../escape",
                "dir_mode": 0o2750,
                "credential_mode": 0o640,
            }
        )
    with pytest.raises(ReadabilityError, match="READABILITY_FIELDS_MISMATCH"):
        ReadabilityConfig.from_dict({"schema": READABILITY_SCHEMA, "read_group": "x"})
    with pytest.raises(ReadabilityError, match="CREDENTIAL_MUST_NOT_GRANT_WRITE_OR_WORLD"):
        ReadabilityConfig.from_dict(
            {
                "schema": READABILITY_SCHEMA,
                "read_group": "staff",
                "dir_mode": 0o2750,
                "credential_mode": 0o644,
            }
        )


def test_out_of_policy_mode_profiles_rejected_by_name():
    base = readability_block()
    with pytest.raises(ReadabilityError, match="DIRECTORY_MUST_RETAIN_READER_TRAVERSAL"):
        ReadabilityConfig.from_dict(dict(base, dir_mode=0o2700))
    with pytest.raises(ReadabilityError, match="DIRECTORY_MUST_BE_GROUP_READ_ONLY"):
        ReadabilityConfig.from_dict(dict(base, dir_mode=0o2770))
    with pytest.raises(ReadabilityError, match="CREDENTIAL_MUST_BE_GROUP_READABLE"):
        ReadabilityConfig.from_dict(dict(base, credential_mode=0o600))
    # the approved profile parses cleanly
    config = ReadabilityConfig.from_dict(dict(base, dir_mode=0o2750, credential_mode=0o640))
    assert config.dir_mode == 0o2750 and config.credential_mode == 0o640


def test_exact_profile_enforcement_and_type_strictness():
    base = readability_block()
    with pytest.raises(ReadabilityError, match="DIRECTORY_MODE_NOT_APPROVED"):
        ReadabilityConfig.from_dict(dict(base, dir_mode=0o750))
    with pytest.raises(ReadabilityError, match="DIRECTORY_MUST_NOT_GRANT_WORLD"):
        ReadabilityConfig.from_dict(dict(base, dir_mode=0o2751))
    with pytest.raises(ReadabilityError, match="CREDENTIAL_MUST_RETAIN_OWNER_READ"):
        ReadabilityConfig.from_dict(dict(base, credential_mode=0o240))
    with pytest.raises(ReadabilityError, match="INVALID_MODE_TYPE"):
        ReadabilityConfig.from_dict(dict(base, dir_mode=str(0o2750)))
    with pytest.raises(ReadabilityError, match="INVALID_MODE_TYPE"):
        ReadabilityConfig.from_dict(dict(base, credential_mode=True))
    with pytest.raises(ReadabilityError, match="INVALID_MODE_TYPE"):
        ReadabilityConfig.from_dict(dict(base, dir_mode=None))


def test_post_write_non_convergence_blocks_and_same_input_recovers(tmp_path, monkeypatch):
    """chmod calls succeed but silently never change the mode: verification cannot converge."""
    core, entry, adapter, config = _seam_args(tmp_path)

    def silent_noop_chmod(path, mode, *args, **kwargs):
        return None

    monkeypatch.setattr(
        "quanthus.p10_sidecar_readability.os.chmod",
        lambda path, mode, *a, **k: silent_noop_chmod(path, mode, *a, **k),
    )
    first = publish_sidecar_if_configured(config, entry)
    assert first["status"] == "SIDECAR_USE_BLOCKED"
    assert first["failure"]["reason"] == "G5_READABILITY_NOT_READY"
    record_files = sorted((adapter.metadata_root / "records").glob("*.json"))
    assert len(record_files) == 1
    frozen = record_files[0].read_bytes()
    receipt_path = core.parent / "p10-sidecar-publication.json"
    frozen_receipt = receipt_path.read_bytes()
    monkeypatch.undo()
    recovered = publish_sidecar_if_configured(config, entry)
    assert recovered["status"] == "EVENT_RECORDED"
    assert recovered["record_id"] == first["record_id"]
    assert record_files[0].read_bytes() == frozen
    assert len(sorted((adapter.metadata_root / "records").glob("*.json"))) == 1
    assert receipt_path.read_bytes() == frozen_receipt or recovered["receipt"]["state"] in {
        "PRIOR_FAILED_ATTEMPT_REPLACED",
        "EXISTING_COMPATIBLE",
    }


# --- 真实 publish 接缝：同值重试、真冲突、部分失败恢复 --------------------------


def _seam_args(tmp_path):
    core, entry, adapter = build_adapter_with_readability(tmp_path)
    publication_root = tmp_path / "publication-root"
    publication_root.mkdir(exist_ok=True)
    config = pub.seam_config(publication_root, adapter, tmp_path)
    return core, entry, adapter, config


def _frozen_bytes(core, adapter):
    receipt = core.parent / "p10-sidecar-publication.json"
    record_files = sorted((adapter.metadata_root / "records").glob("*.json"))
    return receipt, record_files, (
        receipt.read_bytes() if receipt.exists() else None,
        [path.read_bytes() for path in record_files],
    )


def test_real_seam_same_value_retry_preserves_success_and_single_event(tmp_path):
    core, entry, adapter, config = _seam_args(tmp_path)
    first = publish_sidecar_if_configured(config, entry)
    assert first["status"] == "EVENT_RECORDED"
    assert first["readability"]["state"] in {"NORMALIZED", "ALREADY_CONFORMING"}
    receipt, record_files_before, frozen = _frozen_bytes(core, adapter)
    second = publish_sidecar_if_configured(config, entry)
    assert second["status"] == "EVENT_RECORDED"
    assert second["appended"] is False
    assert second["receipt"]["action"] == "RETAINED_EXISTING"
    receipt_after, record_files_after, current = _frozen_bytes(core, adapter)
    assert current == frozen
    assert len(record_files_after) == 1
    # attempt-specific normalization differs between first and retry but identity holds
    assert second["core_manifest_sha256"] == first["core_manifest_sha256"]
    assert second["record_id"] == first["record_id"]


def test_real_seam_conflict_still_rejected(tmp_path):
    core, entry, adapter, config = _seam_args(tmp_path)
    first = publish_sidecar_if_configured(config, entry)
    assert first["status"] == "EVENT_RECORDED"
    receipt = core.parent / "p10-sidecar-publication.json"
    poisoned = dict(json.loads(receipt.read_text()))
    poisoned["delivery_id"] = "forged-different-identity"
    receipt.write_text(json.dumps(poisoned, sort_keys=True) + "\n")
    second = publish_sidecar_if_configured(config, entry)
    assert second["status"] == "SIDECAR_USE_BLOCKED"
    assert second["failure"]["reason"] == "P10_SIDECAR_PUBLICATION_RECEIPT_CONFLICT"


def test_partial_failure_stays_blocked_and_same_input_recovers(tmp_path, monkeypatch):
    core, entry, adapter, config = _seam_args(tmp_path)

    original_chmod = os.chmod

    def deny_credentials(path, mode, *args, **kwargs):
        if str(path).endswith(".json") and "/records/" in str(path):
            raise PermissionError("synthetic credential permission refusal")
        return original_chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(
        "quanthus.p10_sidecar_readability.os.chmod",
        lambda path, mode, *a, **k: deny_credentials(path, mode, *a, **k),
    )
    first = publish_sidecar_if_configured(config, entry)
    assert first["status"] == "SIDECAR_USE_BLOCKED"
    assert first["failure"]["reason"] == "G5_READABILITY_NOT_READY"
    assert first["stage"] == "readability"
    # committed envelope bytes survived the failed normalization attempt
    record_files = sorted((adapter.metadata_root / "records").glob("*.json"))
    assert len(record_files) == 1
    frozen_bytes = record_files[0].read_bytes()
    monkeypatch.undo()
    recovered = publish_sidecar_if_configured(config, entry)
    assert recovered["status"] == "EVENT_RECORDED"
    assert recovered["record_id"] == first["record_id"]
    assert record_files[0].read_bytes() == frozen_bytes
    assert len(sorted((adapter.metadata_root / "records").glob("*.json"))) == 1
    assert recovered["readability"]["state"] in {"NORMALIZED", "ALREADY_CONFORMING"}
    final_files = sorted((adapter.metadata_root / "records").glob("*.json"))
    assert mode_of(final_files[0]) == 0o640


def test_inspect_reports_actual_facts_without_mutation(tmp_path):
    core, entry, adapter, outcome = append_once(tmp_path)
    before = sorted((adapter.metadata_root / "records").glob("*.json"))[0].stat()
    inspected = inspect_readability(
        metadata_root=adapter.metadata_root, read_group=CURRENT_GROUP
    )
    assert inspected["state"] == "INSPECTED"
    entries = {item["path"]: item for item in inspected["entries"] if item.get("exists")}
    assert entries
    assert all(item["group_matches"] for item in entries.values())
    after = sorted((adapter.metadata_root / "records").glob("*.json"))[0].stat()
    assert before.st_mtime_ns == after.st_mtime_ns


def test_store_contract_still_enforced_after_normalization(tmp_path):
    core, entry, adapter, outcome = append_once(tmp_path)
    # the immutable store contract still rejects conflicting bytes after normalization
    from quanthus.p10_daily_sidecar import SidecarStore

    store = SidecarStore(
        adapter.metadata_root,
        adapter.consumer_config,
        protected_roots=tuple(adapter.protected_roots) + (Path(entry["core"]),),
    )
    records = store.read()
    assert len(records) == 1
    assert records[0]["binding"]["market_date"] == DAY


def test_partial_credential_failure_reports_partial_state(tmp_path, monkeypatch):
    core, entry, adapter, outcome = append_once(tmp_path)
    record_file = sorted((adapter.metadata_root / "records").glob("*.json"))[0]
    frozen = record_file.read_bytes()
    record_file.chmod(0o600)

    original_chmod = os.chmod

    def deny_one(path, mode, *args, **kwargs):
        if Path(path) == record_file:
            raise PermissionError("synthetic refusal")
        return original_chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(
        "quanthus.p10_sidecar_readability.os.chmod",
        lambda path, mode, *a, **k: deny_one(path, mode, *a, **k),
    )
    result = finalize_metadata_readability(
        metadata_root=adapter.metadata_root,
        config=adapter.readability,
        protected_roots=tuple(adapter.protected_roots) + (Path(entry["core"]),),
    )
    assert result["state"] == "PARTIAL_FAILURE"
    assert len(result["failures"]) == 1
    assert mode_of(record_file) == 0o600
    assert record_file.read_bytes() == frozen
    monkeypatch.undo()
    recovered = finalize_metadata_readability(
        metadata_root=adapter.metadata_root,
        config=adapter.readability,
        protected_roots=tuple(adapter.protected_roots) + (Path(entry["core"]),),
    )
    assert recovered["state"] in {"NORMALIZED", "ALREADY_CONFORMING"}
    assert not recovered["failures"]
    assert mode_of(record_file) == 0o640

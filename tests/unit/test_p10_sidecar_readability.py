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
    with pytest.raises(ReadabilityError, match="READ_GROUP_UNKNOWN"):
        append_publication_record(cycle_config={}, entry=entry, adapter=adapter)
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
    with pytest.raises(ReadabilityError, match="CREDENTIAL_MODE_MUST_NOT_GRANT_WRITE_OR_WORLD"):
        ReadabilityConfig.from_dict(
            {
                "schema": READABILITY_SCHEMA,
                "read_group": "staff",
                "dir_mode": 0o2750,
                "credential_mode": 0o644,
            }
        )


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

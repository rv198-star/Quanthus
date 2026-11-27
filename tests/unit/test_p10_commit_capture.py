"""G4 commit-credential capture: real publish-seam positive and scoped negative proof."""

from __future__ import annotations

import json
import stat
from pathlib import Path

from quanthus.p10_commit_capture import (
    CAPTURE_CONFIG_SCHEMA,
    COMMIT_CREDENTIAL_SCHEMA,
    capture_commit_credential_if_configured,
    load_capture_config,
)
from quanthus.p10_source_evidence import prepare_publication_commit, verify_commit_credential
from quanthus.pipelines.securities_warehouse import daily_base24_cycle as cycle
from quanthus.pipelines.securities_warehouse.base22 import file_sha
from tests.unit.test_p10_daily_sidecar_publisher import build_fixture, write_core_package

DAY = "2026-11-24"
PUBLISHER = "daily_base24_cycle.publish"
CHANNEL = "cn01-production-daily-core"


def credential_config(
    tmp_path: Path,
    *,
    root: Path | None = None,
    event: str = "PUBLISH",
    version_event=None,
    publisher: str = PUBLISHER,
    channel: str = CHANNEL,
) -> dict:
    return {
        "schema": CAPTURE_CONFIG_SCHEMA,
        "credential_root": str(root or (tmp_path / "credential-root")),
        "publisher": publisher,
        "channel": channel,
        "event": event,
        "version_event": version_event,
    }


def seam_config(root: Path, config: dict, *, enabled: bool = True) -> dict:
    return {
        "root": str(root),
        "p10_g4_commit_capture": {"enabled": enabled, "config": config},
    }


def publish_with_capture(tmp_path: Path, config: dict, entry: dict, *, root: Path | None = None):
    job_root = root or (tmp_path / "job")
    job_root.mkdir(parents=True, exist_ok=True)
    cycle_config = seam_config(job_root, config)
    cycle.publish(cycle_config, entry)
    return job_root, cycle_config


def credentials_in(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(root.glob("core-commit-credential-*.json"))


def diagnostics_lines(core: Path) -> list[dict]:
    path = core.parent / "p10-g4-commit-capture-diagnostics.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_default_off_publish_has_zero_capture_io(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    job_root = tmp_path / "job"
    job_root.mkdir()
    cycle.publish({"root": str(job_root)}, entry)
    assert json.loads((job_root / "DATES.json").read_text())["dates"][DAY]["core"] == entry["core"]
    assert not (tmp_path / "credential-root").exists()
    assert diagnostics_lines(core) == []
    disabled = seam_config(job_root, credential_config(tmp_path), enabled=False)
    cycle.publish(disabled, dict(entry, status="QUALIFIED_1D_NATIVE5M"))
    assert not (tmp_path / "credential-root").exists()
    assert load_capture_config({"root": str(job_root)}) is None
    assert load_capture_config(disabled) is None


def test_real_same_version_commit_seals_byte_bound_credential(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    config = credential_config(tmp_path)
    job_root, _cycle_config = publish_with_capture(tmp_path, config, entry)
    files = credentials_in(Path(config["credential_root"]))
    assert len(files) == 1
    raw = json.loads(files[0].read_text())
    assert set(raw) == {
        "schema",
        "event",
        "publisher",
        "channel",
        "job_root",
        "market_date",
        "clock",
    }
    assert raw["schema"] == COMMIT_CREDENTIAL_SCHEMA
    assert raw["event"] == "PUBLISH"
    assert raw["publisher"] == PUBLISHER
    assert raw["channel"] == CHANNEL
    assert raw["job_root"] == str(job_root.resolve())
    assert raw["market_date"] == DAY
    assert raw["clock"]["start"] <= raw["clock"]["end"]
    assert raw["clock"]["start"].endswith("+08:00")
    lines = diagnostics_lines(core)
    assert len(lines) == 1
    assert lines[0]["state"] == "CREDENTIAL_SEALED"
    assert lines[0]["facts"]["pointer_selected_same_version"] is True
    receipt_sha = file_sha(core.parent / "core-receipt.json")
    assert lines[0]["facts"]["descriptor_sha256"] == receipt_sha
    expected_name = (
        "core-commit-credential-" + DAY + "-" + receipt_sha.removeprefix("sha256:")[:16] + ".json"
    )
    assert files[0].name == expected_name


def test_same_core_republish_reuses_original_bytes_and_clock(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    config = credential_config(tmp_path)
    publish_with_capture(tmp_path, config, entry)
    root = Path(config["credential_root"])
    first = credentials_in(root)[0].read_bytes()
    # A 5m-qualified / status-only republish of the identical committed core.
    updated = dict(
        entry,
        status="QUALIFIED_1D_NATIVE5M",
        product=str(tmp_path / "run" / "product"),
        product_manifest_sha256=file_sha(core / "manifest.json"),
    )
    publish_with_capture(tmp_path, config, updated)
    files = credentials_in(root)
    assert len(files) == 1
    assert files[0].read_bytes() == first
    lines = diagnostics_lines(core)
    assert len(lines) == 2
    assert lines[0]["state"] == "CREDENTIAL_SEALED"
    assert lines[1]["state"] == "REUSED_EXISTING_CREDENTIAL"
    assert lines[1]["minted"] is False
    assert lines[1]["clock"] == lines[0]["clock"]


def test_later_day_then_backfill_does_not_mint_credential(tmp_path):
    from tests.unit.test_p10_daily_sidecar_publisher import write_catalog

    # The newer day commits first: separate run root with its own receipt.
    second_root = tmp_path / "second"
    second_root.mkdir()
    core2, entry2 = write_core_package(second_root, day="2026-11-25", variant="newer")
    write_catalog(second_root, core2, "2026-11-25")
    entry2["core_manifest_sha256"] = file_sha(core2 / "manifest.json")
    config = credential_config(tmp_path)
    job_root = tmp_path / "job"
    job_root.mkdir()
    cycle_config = seam_config(job_root, config)
    cycle.publish(cycle_config, entry2)
    assert len(credentials_in(Path(config["credential_root"]))) == 1
    # Backfilled older date enters the index but the CURRENT pointer still selects
    # the newer day; no same-version commit credential may be minted for it.
    core, entry, _adapter = build_fixture(tmp_path / "backfill")
    cycle.publish(cycle_config, entry)
    files = credentials_in(Path(config["credential_root"]))
    assert len(files) == 1
    lines = diagnostics_lines(core)
    assert lines[-1]["state"] == "COMMIT_POINTER_NOT_SAME_VERSION"
    assert lines[-1]["minted"] is False
    index = json.loads((job_root / "DATES.json").read_text())
    assert set(index["dates"]) == {DAY, "2026-11-25"}


def test_receipt_date_mismatch_is_scoped_and_core_publish_unaffected(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    from tests.unit.test_p10_daily_sidecar_publisher import canonical_file

    receipt_path = core.parent / "core-receipt.json"
    receipt = json.loads(receipt_path.read_text())
    receipt["market_date"] = "2026-11-23"
    canonical_file(receipt_path, receipt)
    config = credential_config(tmp_path)
    job_root, _cfg = publish_with_capture(tmp_path, config, entry)
    assert credentials_in(Path(config["credential_root"])) == []
    lines = diagnostics_lines(core)
    assert len(lines) == 1
    assert lines[0]["state"] == "CAPTURE_SCOPED_FAILURE"
    assert lines[0]["reason"] == "COMMIT_RECEIPT_DATE_MISMATCH"
    assert json.loads((job_root / "DATES.json").read_text())["dates"][DAY]["core"] == entry["core"]


def test_entry_manifest_mismatch_is_scoped_failure(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    from tests.unit.test_p10_daily_sidecar_publisher import canonical_file

    receipt_path = core.parent / "core-receipt.json"
    receipt = json.loads(receipt_path.read_text())
    receipt["core_manifest_sha256"] = "sha256:" + "0" * 64
    canonical_file(receipt_path, receipt)
    # Entry carries the true manifest digest, so receipt/entry identity diverges.
    config = credential_config(tmp_path)
    publish_with_capture(tmp_path, config, entry)
    lines = diagnostics_lines(core)
    assert lines[-1]["state"] == "CAPTURE_SCOPED_FAILURE"
    assert lines[-1]["reason"] in {
        "COMMIT_RECEIPT_MANIFEST_MISMATCH",
        "COMMIT_ENTRY_MANIFEST_MISMATCH",
    }
    assert credentials_in(Path(config["credential_root"])) == []


def test_unnamed_publisher_or_invalid_event_is_scoped_never_publication_breaking(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    unnamed = credential_config(tmp_path, publisher="")
    job_root = tmp_path / "job"
    job_root.mkdir()
    cycle.publish(seam_config(job_root, unnamed), entry)
    assert json.loads((job_root / "DATES.json").read_text())["dates"][DAY]
    assert credentials_in(Path(unnamed["credential_root"])) == []
    lines = diagnostics_lines(core)
    assert lines[-1]["state"] == "CAPTURE_SCOPED_FAILURE"
    assert lines[-1]["reason"] == "CAPTURE_IDENTITY_REQUIRED"
    invalid_event = credential_config(tmp_path, event="OBSERVED")
    job2 = tmp_path / "job2"
    job2.mkdir()
    cycle.publish(seam_config(job2, invalid_event), entry)
    lines = diagnostics_lines(core)
    assert lines[-1]["reason"] == "CAPTURE_EVENT_INVALID"
    explicit_target_on_publish = credential_config(
        tmp_path, version_event={"reason": "x", "corrects_record_id": "sha256:" + "1" * 64}
    )
    job3 = tmp_path / "job3"
    job3.mkdir()
    cycle.publish(seam_config(job3, explicit_target_on_publish), entry)
    assert diagnostics_lines(core)[-1]["reason"] == "PUBLISH_EXPLICIT_TARGET_UNEXPECTED"


def test_missing_or_malformed_capture_config_is_scoped(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    job_root = tmp_path / "job"
    job_root.mkdir()
    embedded = seam_config(job_root, {"schema": CAPTURE_CONFIG_SCHEMA})
    cycle.publish(embedded, entry)
    lines = diagnostics_lines(core)
    assert lines[-1]["state"] == "CAPTURE_SCOPED_FAILURE"
    assert lines[-1]["reason"] == "CAPTURE_CONFIG_FIELDS_MISMATCH"
    file_config = tmp_path / "capture.json"
    file_config.write_text(json.dumps(credential_config(tmp_path)))
    keyed = {
        "root": str(job_root),
        "p10_g4_commit_capture": {"enabled": True, "config": str(file_config)},
    }
    core2, entry2 = write_core_package(tmp_path / "second", day=DAY, variant="keyed")
    from tests.unit.test_p10_daily_sidecar_publisher import write_catalog

    write_catalog(tmp_path / "second", core2, DAY)
    entry2["core_manifest_sha256"] = file_sha(core2 / "manifest.json")
    cycle.publish(keyed, entry2)
    assert len(credentials_in(Path(tmp_path / "credential-root"))) == 1
    missing = {
        "root": str(tmp_path / "jobx"),
        "p10_g4_commit_capture": {"enabled": True, "config": str(tmp_path / "absent.json")},
    }
    (tmp_path / "jobx").mkdir()
    core3, entry3 = write_core_package(tmp_path / "third", day=DAY, variant="missing")
    write_catalog(tmp_path / "third", core3, DAY)
    entry3["core_manifest_sha256"] = file_sha(core3 / "manifest.json")
    cycle.publish(missing, entry3)
    lines3 = diagnostics_lines(core3)
    assert lines3[-1]["state"] == "CAPTURE_SCOPED_FAILURE"
    assert lines3[-1]["reason"] == "CAPTURE_CONFIG_UNREADABLE"


def test_output_write_failure_is_scoped_and_retry_mints(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    cred_root = tmp_path / "credential-root"
    cred_root.mkdir()
    cred_root.chmod(stat.S_IRUSR | stat.S_IXUSR)
    config = credential_config(tmp_path, root=cred_root)
    job_root = tmp_path / "job"
    job_root.mkdir()
    try:
        cycle.publish(seam_config(job_root, config), entry)
    finally:
        cred_root.chmod(stat.S_IRWXU)
    lines = diagnostics_lines(core)
    assert lines[-1]["state"] == "CAPTURE_SCOPED_FAILURE"
    assert lines[-1]["reason"] == "CAPTURE_IO_FAILURE"
    assert credentials_in(cred_root) == []
    assert json.loads((job_root / "DATES.json").read_text())["dates"][DAY]
    # Same committed input retried after the output failure: the credential now mints.
    cycle.publish(seam_config(job_root, config), entry)
    files = credentials_in(cred_root)
    assert len(files) == 1
    assert diagnostics_lines(core)[-1]["state"] == "CREDENTIAL_SEALED"


def test_pending_crash_tempfile_does_not_block_retry_and_torn_target_is_preserved(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    config = credential_config(tmp_path)
    cred_root = Path(config["credential_root"])
    cred_root.mkdir()
    receipt_sha = file_sha(core.parent / "core-receipt.json").removeprefix("sha256:")
    # Power-loss shape: only the staging tempfile survived, no target file.
    pending_name = ".pending-core-commit-credential-" + DAY + "-" + receipt_sha[:16] + ".json-x"
    (cred_root / pending_name).write_bytes(b"partial")
    publish_with_capture(tmp_path, config, entry)
    files = credentials_in(cred_root)
    assert len(files) == 1
    assert diagnostics_lines(core)[-1]["state"] == "CREDENTIAL_SEALED"
    # Torn target bytes are never overwritten; the gap is scoped and preserved.
    target = files[0]
    target.write_bytes(b'{"schema":"quanthus.p10.726.core-commit-cr')
    job2 = tmp_path / "job2"
    job2.mkdir()
    cycle.publish(seam_config(job2, config), entry)
    lines = diagnostics_lines(core)
    assert lines[-1]["state"] == "CAPTURE_SCOPED_FAILURE"
    assert lines[-1]["reason"] == "COMMITTED_STATE_UNREADABLE"
    assert target.read_bytes() == b'{"schema":"quanthus.p10.726.core-commit-cr'


def test_identity_conflict_preserves_original_bytes(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    config = credential_config(tmp_path)
    cred_root = Path(config["credential_root"])
    cred_root.mkdir()
    receipt_sha = file_sha(core.parent / "core-receipt.json").removeprefix("sha256:")
    target = cred_root / ("core-commit-credential-" + DAY + "-" + receipt_sha[:16] + ".json")
    foreign = {
        "schema": COMMIT_CREDENTIAL_SCHEMA,
        "event": "PUBLISH",
        "publisher": "someone-else",
        "channel": CHANNEL,
        "job_root": str((tmp_path / "job").resolve()),
        "market_date": DAY,
        "clock": {"start": "2026-11-24T19:00:00+08:00", "end": "2026-11-24T19:00:01+08:00"},
    }
    target.write_text(json.dumps(foreign, sort_keys=True) + "\n")
    original_bytes = target.read_bytes()
    publish_with_capture(tmp_path, config, entry)
    assert target.read_bytes() == original_bytes
    lines = diagnostics_lines(core)
    assert lines[-1]["state"] == "IDENTITY_CONFLICT_PRESERVED"
    assert lines[-1]["reason"] == "G4_CREDENTIAL_IDENTITY_CONFLICT"
    assert lines[-1]["minted"] is False


def test_same_day_real_change_requires_explicit_version_event(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    config = credential_config(tmp_path)
    job_root, cycle_config = publish_with_capture(tmp_path, config, entry)
    original = credentials_in(Path(config["credential_root"]))
    assert len(original) == 1
    original_sha = file_sha(original[0])
    # Same day, genuinely different committed core (different bytes, different receipt).
    revised_root = tmp_path / "revised"
    revised_root.mkdir()
    core2, entry2 = write_core_package(revised_root, day=DAY, variant="revised")
    from tests.unit.test_p10_daily_sidecar_publisher import write_catalog

    write_catalog(revised_root, core2, DAY)
    entry2["core_manifest_sha256"] = file_sha(core2 / "manifest.json")
    # Without authority: the gap is named and no second credential minted.
    cycle.publish(cycle_config, entry2)
    lines = diagnostics_lines(core2)
    assert lines[-1]["state"] == "VERSION_EVENT_AUTHORITY_REQUIRED"
    sealed = credentials_in(Path(config["credential_root"]))
    assert len(sealed) == 1
    assert sealed[0].read_bytes() == original[0].read_bytes()
    # With an explicit REVISE version_event authority the new version is sealed
    # alongside the preserved original.
    revise = credential_config(
        tmp_path,
        event="REVISE",
        version_event={
            "reason": "corrected committed core for same day",
            "corrects_record_id": original_sha,
        },
    )
    revise_config = seam_config(job_root, revise)
    cycle.publish(revise_config, entry2)
    files = credentials_in(Path(config["credential_root"]))
    assert len(files) == 2
    assert original[0].read_bytes() in {path.read_bytes() for path in files}
    new_file = [path for path in files if path != original[0]][0]
    new_raw = json.loads(new_file.read_text())
    assert new_raw["event"] == "REVISE"
    lines = diagnostics_lines(core2)
    assert lines[-1]["state"] == "CREDENTIAL_SEALED"
    # Repeating the same revision reuses the new credential; no third event.
    cycle.publish(revise_config, entry2)
    assert len(credentials_in(Path(config["credential_root"]))) == 2
    assert diagnostics_lines(core2)[-1]["state"] == "REUSED_EXISTING_CREDENTIAL"


def test_credential_root_overlapping_publication_is_refused(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    job_root = tmp_path / "job"
    job_root.mkdir()
    overlapping = credential_config(tmp_path, root=job_root / "inside")
    cycle.publish(seam_config(job_root, overlapping), entry)
    lines = diagnostics_lines(core)
    assert lines[-1]["state"] == "CAPTURE_SCOPED_FAILURE"
    assert lines[-1]["reason"] == "CREDENTIAL_ROOT_OVERLAPS_PUBLICATION"
    assert json.loads((job_root / "DATES.json").read_text())["dates"][DAY]


def test_capture_failure_never_blocks_sidecar_or_pointer_completion(tmp_path):
    core, entry, adapter = build_fixture(tmp_path)
    config = credential_config(tmp_path, publisher="")
    job_root = tmp_path / "job"
    job_root.mkdir()
    cycle_config = seam_config(job_root, config)
    cycle_config["p10_daily_sidecar_publisher"] = {
        "enabled": True,
        "config": str(tmp_path / "adapter.json"),
    }
    cycle.publish(cycle_config, entry)
    assert (job_root / "CURRENT_DAILY_CORE_BASE24.json").is_file()
    receipt = json.loads((core.parent / "p10-sidecar-publication.json").read_text())
    assert receipt["status"] == "EVENT_RECORDED"
    capture_lines = diagnostics_lines(core)
    assert len(capture_lines) == 1
    assert capture_lines[-1]["state"] == "CAPTURE_SCOPED_FAILURE"
    del adapter


def test_sealed_credential_verifies_through_existing_p12_handoff_chain(tmp_path):
    from datetime import datetime as dt
    from datetime import timedelta

    from quanthus.p10_source_evidence import (
        prepare_consumer_channel_visible,
        write_attestation,
    )
    from tests.unit.test_p10_source_evidence import write_read_credential

    real_channel = "DATES/CURRENT_DAILY_CORE_BASE24"
    core, entry, _adapter = build_fixture(tmp_path)
    config = credential_config(tmp_path, channel=real_channel)
    job_root, _cfg = publish_with_capture(tmp_path, config, entry)
    credential = credentials_in(Path(config["credential_root"]))[0]
    verified = verify_commit_credential(credential_path=credential)
    assert verified["event"] == "PUBLISH"
    assert verified["publisher"] == PUBLISHER
    assert verified["channel"] == real_channel
    assert verified["market_date"] == DAY
    assert verified["context"].receipt_sha256 == file_sha(core.parent / "core-receipt.json")
    assert verified["context"].manifest_sha256 == file_sha(core / "manifest.json")
    assert verified["dates_sha256"] == file_sha((tmp_path / "job") / "DATES.json")
    raw = json.loads(credential.read_text())
    assert verified["clock"]["start"] == raw["clock"]["start"]
    assert verified["clock"]["end"] == raw["clock"]["end"]
    payload = prepare_publication_commit(
        evidence_id="g4-fixture-handoff",
        commit_credential_path=credential,
        purpose_id="p10-726-first-launch-adapter-test-v1",
        consumer_id="p12-749a-test-consumer",
        m0_ref=None,
    )
    assert payload["schema"] == "quanthus.p10.daily-core-sidecar-attestation.v1"
    assert payload["action"]["event"] == "PUBLISH"
    assert payload["action"]["publisher"] == PUBLISHER
    assert payload["action"]["committed_descriptor_sha256"] == verified["context"].receipt_sha256
    assert payload["action"]["committed_manifest_sha256"] == verified["context"].manifest_sha256
    assert payload["clock"]["start"] == raw["clock"]["start"]
    assert payload["clock"]["end"] == raw["clock"]["end"]
    assert payload["clock"]["semantic"] == "publication_commit"
    # The minimal P12 handoff shape completed end-to-end on the real local fixture:
    # sealed credential -> verified commit -> publication attestation -> visibility
    # with a same-channel read causally after the measured commit clock end.
    publication_path = Path(
        write_attestation(tmp_path / "publication-attestation.json", payload)["path"]
    )
    commit_end = dt.fromisoformat(raw["clock"]["end"])
    read_start = commit_end + timedelta(seconds=1)
    read_end = read_start + timedelta(seconds=2)
    read_credential = write_read_credential(
        tmp_path / "read-credential.json",
        job_root,
        core,
        channel=real_channel,
        clock_start=read_start.isoformat(),
        clock_end=read_end.isoformat(),
    )
    visible = prepare_consumer_channel_visible(
        evidence_id="g4-fixture-visibility",
        commit_credential_path=credential,
        read_credential_path=read_credential,
        publication_attestation_path=publication_path,
        purpose_id="p10-726-first-launch-adapter-test-v1",
        consumer_id="p12-749a-test-consumer",
        m0_ref=None,
    )
    assert visible["semantic"] == "consumer_channel_visible"
    assert visible["binding"]["descriptor_sha256"] == verified["context"].receipt_sha256
    assert visible["action"]["channel"] == real_channel
    assert visible["action"]["publication_evidence_id"] == "g4-fixture-handoff"
    assert visible["clock"]["start"] == read_start.isoformat()


def test_seam_direct_call_without_measured_clock_is_scoped_failure(tmp_path):
    core, entry, _adapter = build_fixture(tmp_path)
    config = credential_config(tmp_path)
    job_root, cycle_config = publish_with_capture(tmp_path, config, entry)
    # Direct adapter misuse without the measured commit start never mints a clock.
    for path in credentials_in(Path(config["credential_root"])):
        path.unlink()
    (core.parent / "p10-g4-commit-capture-diagnostics.jsonl").unlink()
    outcome = capture_commit_credential_if_configured(cycle_config, entry)
    assert outcome is not None
    assert outcome["state"] == "CAPTURE_SCOPED_FAILURE"
    assert outcome["reason"] == "COMMIT_CLOCK_UNMEASURED"
    assert credentials_in(Path(config["credential_root"])) == []
    del core, job_root


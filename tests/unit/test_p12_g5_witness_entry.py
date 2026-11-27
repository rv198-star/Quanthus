"""Synthetic verification for the G5 raw witness read entry.

Round g5-witness-entry-dev1-succ6-r1.  Everything is synthetic: fixture
core packages and job channels built with the p10 fixture builders, no
real issuance/channel/custody anywhere.

Coverage:
  end-to-end        commit -> witness read -> verify_read_credential passes
  default-off       undeclared config wires nothing, zero behavior
  commit anchor     missing market-date entry fails closed before byte reads
  drift             mid-read index/pointer drift fails closed, failure artifact preserved
  lateness          existing first-use sidecar probe refuses WITNESS_AFTER_SIDECAR
  custody           custody under a declared P10-writable ancestor refused
  tampering         member/manifest byte drift named by the contract machinery
  idempotency       byte-identical re-seal is a no-op; repeat reads never mutate the channel
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from quanthus.p10_source_evidence import SourceEvidenceError, verify_read_credential
from quanthus.p12_daily.g5_witness_entry import (
    CONFIG_ENV,
    WitnessError,
    perform_witness_read,
    read_witness_config,
    validate_custody_root,
    witness_read_if_declared,
)

from tests.unit.test_p10_source_evidence import (
    committed_entry,
    write_core_package,
    write_job_root,
)

TZ = timezone(timedelta(hours=8))
DAY = "2026-11-24"
CHANNEL = "DATES/CURRENT_DAILY_CORE_BASE24"


def _fixture(tmp_path: Path):
    core, entry = write_core_package(tmp_path)
    final_entry = committed_entry(core)
    job_root = write_job_root(tmp_path / "job", final_entry)
    custody = tmp_path / "p12-custody"
    return core, job_root, custody


def _config(job_root: Path, custody: Path, *, probe=None, extra=None) -> dict:
    cfg = {
        "schema_version": "quanthus.p12.726.g5-witness-config.v1",
        "job_root": str(job_root),
        "market_date": DAY,
        "reader": "quanthus-p12-daily.service",
        "channel": CHANNEL,
        "custody_root": str(custody),
        "p10_writable_ancestors": [str(job_root), str(job_root / "run")],
    }
    if probe is not None:
        cfg["sidecar_probe_path"] = str(probe)
    if extra:
        cfg.update(extra)
    return cfg


def _clock_factory(start="2026-11-24T19:01:00+08:00", step_ms=500):
    box = [datetime.fromisoformat(start)]

    def clock():
        value = box[0]
        box[0] = box[0] + timedelta(milliseconds=step_ms)
        return value

    return clock


# ---------------------------------------------------------------------------
# end-to-end happy path
# ---------------------------------------------------------------------------


def test_commit_to_witness_read_to_verify_end_to_end(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    result = perform_witness_read(_config(job_root, custody), now=_clock_factory())
    cred_path = Path(result["credential_path"])
    assert cred_path.is_file()
    # the sealed credential verifies against the live channel bytes through
    # the unmodified upstream contract verifier
    verified = verify_read_credential(credential_path=cred_path)
    assert verified["reader"] == "quanthus-p12-daily.service"
    assert verified["channel"] == CHANNEL
    assert verified["market_date"] == DAY
    observed = verified["observed"]
    assert observed["dates_sha256"].startswith("sha256:")
    assert len(observed["members"]) == 2
    for row in observed["members"]:
        assert row["sha256"].startswith("sha256:")
    # the independent envelope pins run identity and the credential sha
    envelope = json.loads(Path(result["envelope_path"]).read_text())
    assert envelope["schema"] == "quanthus.p12.726.g5-witness-envelope.v1"
    assert envelope["credential_sha256"] == result["credential_sha256"]
    assert envelope["run"]["uid"] is not None
    # exact seven contract fields on the credential
    raw = json.loads(cred_path.read_text())
    assert set(raw) == {"schema", "reader", "channel", "job_root", "market_date", "observed", "clock"}
    assert set(raw["observed"]) == {
        "dates_sha256", "current_pointer_sha256", "core_receipt_sha256", "manifest_sha256", "members",
    }


def test_real_clock_interval_recorded(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    result = perform_witness_read(_config(job_root, custody), now=_clock_factory())
    clock = result["credential"]["clock"]
    assert clock["start"] < clock["end"]


# ---------------------------------------------------------------------------
# default-off
# ---------------------------------------------------------------------------


def test_undeclared_config_zero_behavior(tmp_path, monkeypatch):
    monkeypatch.delenv(CONFIG_ENV, raising=False)
    assert read_witness_config() is None
    assert witness_read_if_declared() is None
    # zero artifacts anywhere
    assert list(tmp_path.rglob("channel-read-credential.json")) == []


def test_declared_malformed_config_fails_closed(tmp_path, monkeypatch):
    bad = tmp_path / "bad.json"
    bad.write_text("{ nope")
    monkeypatch.setenv(CONFIG_ENV, str(bad))
    with pytest.raises(WitnessError, match="WITNESS_CONFIG_UNREADABLE"):
        read_witness_config()


# ---------------------------------------------------------------------------
# boundary refusals
# ---------------------------------------------------------------------------


def test_missing_commit_entry_fails_before_byte_reads(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    cfg["market_date"] = "2026-11-25"  # not committed
    with pytest.raises(WitnessError, match="WITNESS_COMMIT_ENTRY_MISSING"):
        perform_witness_read(cfg, now=_clock_factory())
    # failure artifact preserved inside custody
    failures = list(custody.rglob("witness-failure.json"))
    assert len(failures) == 1
    payload = json.loads(failures[0].read_text())
    assert "WITNESS_COMMIT_ENTRY_MISSING" in payload["failure_reason"]
    assert payload["market_date"] == "2026-11-25"


def test_custody_under_p10_writable_ancestor_refused(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    evil = job_root / "nested-custody"
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_UNDER_P10_WRITABLE"):
        validate_custody_root(evil, [str(job_root)])
    cfg = _config(job_root, evil)
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_UNDER_P10_WRITABLE"):
        perform_witness_read(cfg, now=_clock_factory())


def test_custody_inside_core_run_root_refused(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    # the run root holds the Core payloads - P10 writable; custody beneath it
    # must be refused even though the job root itself is not the parent
    evil = job_root / "run" / "witness-custody"
    cfg = _config(job_root, evil)
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_UNDER_P10_WRITABLE"):
        perform_witness_read(cfg, now=_clock_factory())


def test_sidecar_lateness_probe_refuses(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    probe = tmp_path / "first-use-sidecar-exists.marker"
    probe.write_text("published")
    with pytest.raises(WitnessError, match="WITNESS_AFTER_SIDECAR"):
        perform_witness_read(_config(job_root, custody, probe=probe), now=_clock_factory())


def test_mid_read_dates_drift_fails_closed_with_preserved_failure(tmp_path, monkeypatch):
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    index_path = job_root / "DATES.json"
    original_bytes = index_path.read_bytes()
    # simulate the publisher's 5m index rewrite landing mid-read at the sha
    # layer: the first boundary read hashes the original bytes, the boundary
    # re-read hashes rewritten content
    import quanthus.p12_daily.g5_witness_entry as witness_mod

    real_file_sha = witness_mod.file_sha
    hashes = {"count": 0}

    def drifting_sha(path):
        value = real_file_sha(path)
        if Path(path) == index_path:
            hashes["count"] += 1
            if hashes["count"] >= 2:
                return "sha256:" + "0" * 64
        return value

    monkeypatch.setattr(witness_mod, "file_sha", drifting_sha)
    try:
        with pytest.raises(WitnessError, match="WITNESS_SNAPSHOT_DRIFT"):
            perform_witness_read(cfg, now=_clock_factory())
    finally:
        monkeypatch.undo()
    assert index_path.read_bytes() == original_bytes  # channel never mutated by the witness
    failures = list(custody.rglob("witness-failure.json"))
    assert len(failures) == 1
    payload = json.loads(failures[0].read_text())
    assert "WITNESS_SNAPSHOT_DRIFT" in payload["failure_reason"]
    # the original failure is preserved: a later re-read on the consistent
    # snapshot succeeds with its own new clock - never an overwrite
    result = perform_witness_read(cfg, now=_clock_factory("2026-11-24T19:05:00+08:00"))
    assert Path(result["credential_path"]).is_file()
    assert len(list(custody.rglob("witness-failure.json"))) == 1


def test_member_bytes_tamper_named_by_contract(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    member_file = core / f"payload/security_market_observation/dwd_security_bar/market_date={DAY}/part-00000.parquet"
    member_file.write_bytes(b"tampered")
    with pytest.raises(SourceEvidenceError):
        perform_witness_read(_config(job_root, custody), now=_clock_factory())


def test_manifest_tamper_named_by_contract(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    manifest = core / "manifest.json"
    doc = json.loads(manifest.read_text())
    doc["files"][0]["size_bytes"] += 1
    manifest.write_text(json.dumps(doc, sort_keys=True) + chr(10))
    with pytest.raises(SourceEvidenceError):
        perform_witness_read(_config(job_root, custody), now=_clock_factory())


# ---------------------------------------------------------------------------
# idempotency and non-mutation
# ---------------------------------------------------------------------------


def test_witness_never_mutates_channel(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    before = {p: p.read_bytes() for p in sorted(job_root.rglob("*")) if p.is_file()}
    before |= {p: p.read_bytes() for p in sorted(core.parent.rglob("*")) if p.is_file()}
    perform_witness_read(_config(job_root, custody), now=_clock_factory())
    after = {p: p.read_bytes() for p in sorted(job_root.rglob("*")) if p.is_file()}
    after |= {p: p.read_bytes() for p in sorted(core.parent.rglob("*")) if p.is_file()}
    assert before == after


def test_repeat_read_idempotent_semantics(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    clock1 = _clock_factory("2026-11-24T19:01:00+08:00", step_ms=0)
    first = perform_witness_read(cfg, now=clock1)
    cred_bytes_1 = Path(first["credential_path"]).read_bytes()
    # identical clock inputs -> identical bytes -> no-op re-seal (no rewrite)
    clock2 = _clock_factory("2026-11-24T19:01:00+08:00", step_ms=0)
    second = perform_witness_read(cfg, now=clock2)
    assert second["credential_path"] == first["credential_path"]
    assert Path(second["credential_path"]).read_bytes() == cred_bytes_1
    # a distinct real clock necessarily yields a distinct artifact set -
    # repeat reads are additive observations, never destructive
    clock3 = _clock_factory("2026-11-24T19:02:00+08:00", step_ms=0)
    third = perform_witness_read(cfg, now=clock3)
    assert third["credential_path"] != first["credential_path"]
    assert Path(third["credential_path"]).is_file()
    # the first credential still verifies byte-exactly against the channel
    verify_read_credential(credential_path=Path(first["credential_path"]))


def test_five_minute_index_rewrite_produces_no_use_events(tmp_path):
    # the witness writes exclusively inside its custody root: even if the
    # publisher's 5m index rewrite lands between reads, the channel gains no
    # witness-originated content of any kind
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    perform_witness_read(cfg, now=_clock_factory())
    index = json.loads((job_root / "DATES.json").read_text())
    index["execution_authorized"] = False  # simulate the periodic rewrite content flip
    index["rewrite_note"] = "5m-refresh"
    (job_root / "DATES.json").write_text(json.dumps(index, sort_keys=True) + chr(10))
    channel_files = sorted(p.name for p in job_root.iterdir())
    assert channel_files == ["CURRENT_DAILY_CORE_BASE24.json", "DATES.json"]


# ---------------------------------------------------------------------------
# rework round g5-witness-rework-dev1-succ6-r1: the three blocking findings
# ---------------------------------------------------------------------------


def test_omitted_ancestors_declaration_refused_fail_closed(tmp_path):
    # G5W-F1 audit probe reproduction: omitting p10_writable_ancestors must
    # NOT silently drop isolation - the read refuses before any byte read.
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    del cfg["p10_writable_ancestors"]
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_DECLARATION_REQUIRED"):
        perform_witness_read(cfg, now=_clock_factory())
    assert not custody.exists() or list(custody.rglob("channel-read-credential.json")) == []


def test_empty_ancestors_list_refused_fail_closed(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    cfg["p10_writable_ancestors"] = []
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_DECLARATION_REQUIRED"):
        perform_witness_read(cfg, now=_clock_factory())


def test_malformed_ancestors_entries_refused(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    cfg["p10_writable_ancestors"] = [str(job_root), ""]
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_DECLARATION_REQUIRED"):
        perform_witness_read(cfg, now=_clock_factory())


def test_nested_custody_under_job_root_refused_even_with_empty_declaration(tmp_path):
    # the audit's exact probe: nested custody inside job_root must never
    # succeed regardless of declaration gaps - here with a valid non-empty
    # declaration that does NOT mention job_root, the intrinsic refusal holds
    core, job_root, custody = _fixture(tmp_path)
    evil = job_root / "nested-custody"
    cfg = _config(job_root, evil)
    cfg["p10_writable_ancestors"] = ["/some/unrelated/ods-root"]
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_UNDER_P10_WRITABLE"):
        perform_witness_read(cfg, now=_clock_factory())


def test_malformed_dates_json_typed_failure_with_preserved_artifact(tmp_path):
    # G5W-F2 audit probe reproduction: malformed DATES.json must surface as a
    # typed witness failure (never raw JSONDecodeError) and preserve the
    # failure artifact inside custody.
    core, job_root, custody = _fixture(tmp_path)
    (job_root / "DATES.json").write_bytes(b"{ not json at all")
    try:
        perform_witness_read(_config(job_root, custody), now=_clock_factory())
        raised = None
    except WitnessError as exc:
        raised = exc
    except Exception as exc:  # noqa: BLE001 - a raw exception here is the audit's exact defect
        pytest.fail(f"raw exception leaked: {type(exc).__name__}: {exc}")
    assert raised is not None
    assert "WITNESS_DATES_INDEX_MALFORMED" in str(raised)
    failures = list(custody.rglob("witness-failure.json*"))
    assert len(failures) == 1
    payload = json.loads(failures[0].read_text())
    assert "WITNESS_DATES_INDEX_MALFORMED" in payload["failure_reason"]


def test_non_object_dates_index_typed_failure(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    (job_root / "DATES.json").write_text("[1,2,3]")
    with pytest.raises(WitnessError, match="WITNESS_DATES_INDEX_MALFORMED"):
        perform_witness_read(_config(job_root, custody), now=_clock_factory())


def test_same_start_double_failure_both_preserved(tmp_path):
    # G5W-F3 audit probe reproduction: two failed attempts sharing the same
    # start timestamp must BOTH be preserved - the second never replaces the
    # first.
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    cfg["market_date"] = "2026-11-25"  # uncommitted: deterministic failure

    def frozen_clock():
        return datetime(2026, 11, 24, 19, 1, 0, tzinfo=TZ)

    for _ in range(2):
        with pytest.raises(WitnessError, match="WITNESS_COMMIT_ENTRY_MISSING"):
            perform_witness_read(cfg, now=frozen_clock)
    failures = sorted(custody.rglob("witness-failure*.json"))
    assert len(failures) == 2, [str(f) for f in failures]
    names = sorted(f.name for f in failures)
    assert names == ["witness-failure-2.json", "witness-failure.json"]
    for f in failures:
        payload = json.loads(f.read_text())
        assert "WITNESS_COMMIT_ENTRY_MISSING" in payload["failure_reason"]


def test_same_start_triple_failure_all_preserved(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    cfg["market_date"] = "2026-11-25"

    def frozen_clock():
        return datetime(2026, 11, 24, 19, 1, 0, tzinfo=TZ)

    for _ in range(3):
        with pytest.raises(WitnessError):
            perform_witness_read(cfg, now=frozen_clock)
    failures = sorted(custody.rglob("witness-failure*.json"))
    assert len(failures) == 3


def test_identical_repeated_failures_also_all_preserved(tmp_path):
    # evidence-first semantics per the rework contract: even byte-identical
    # repeated failures are distinct evidence events and every one of them
    # is preserved additively - failure artifacts never dedupe
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    cfg["market_date"] = "2026-11-25"

    def frozen_clock():
        return datetime(2026, 11, 24, 19, 1, 0, tzinfo=TZ)

    for _ in range(2):
        with pytest.raises(WitnessError):
            perform_witness_read(cfg, now=frozen_clock)
    failures = sorted(custody.rglob("witness-failure*.json"))
    assert len(failures) == 2


# ---------------------------------------------------------------------------
# rework round 2 g5-witness-rework2-dev1-succ6-r1: G5W-R1 write boundary
# ---------------------------------------------------------------------------


def test_core_chain_custody_refusal_writes_zero_files(tmp_path):
    # G5W-R1 audit probe reproduction: custody nested inside the resolved
    # core chain is refused in phase two - and the refusal must write ZERO
    # files under the just-refused root (writing the failure artifact there
    # would violate the very isolation the refusal protects).
    core, job_root, custody = _fixture(tmp_path)
    evil = core / "nested-custody"
    cfg = _config(job_root, evil)
    cfg["p10_writable_ancestors"] = ["/some/unrelated/ods-root"]
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_UNDER_P10_WRITABLE"):
        perform_witness_read(cfg, now=_clock_factory())
    assert not evil.exists(), list(evil.rglob("*")) if evil.exists() else ""


def test_core_run_parent_custody_refusal_writes_zero_files(tmp_path):
    core, job_root, custody = _fixture(tmp_path)
    evil = core.parent / "witness-custody"
    cfg = _config(job_root, evil)
    cfg["p10_writable_ancestors"] = ["/some/unrelated/ods-root"]
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_UNDER_P10_WRITABLE"):
        perform_witness_read(cfg, now=_clock_factory())
    assert not evil.exists()


def test_job_nested_refusal_zero_writes_phase_parity(tmp_path):
    # phase one behaves the same: the audit's control case stays zero-write
    core, job_root, custody = _fixture(tmp_path)
    evil = job_root / "nested-custody"
    cfg = _config(job_root, evil)
    with pytest.raises(WitnessError, match="WITNESS_CUSTODY_UNDER_P10_WRITABLE"):
        perform_witness_read(cfg, now=_clock_factory())
    assert not evil.exists()


def test_valid_custody_ordinary_failure_still_preserved(tmp_path):
    # no overcorrection: an ordinary read failure inside VALID custody keeps
    # the full preserved-artifact channel
    core, job_root, custody = _fixture(tmp_path)
    cfg = _config(job_root, custody)
    cfg["market_date"] = "2026-11-25"
    with pytest.raises(WitnessError, match="WITNESS_COMMIT_ENTRY_MISSING"):
        perform_witness_read(cfg, now=_clock_factory())
    failures = list(custody.rglob("witness-failure*.json"))
    assert len(failures) == 1

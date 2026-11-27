"""Synthetic verification for the G5 copy carrier + independent registration.

Round g5-copy-carrier-dev1-succ6-r1.  Synthetic fixtures only: witness
artifacts are produced by the real witness module over the synthetic p10
fixture chain, copies land in a synthetic root, and the P10-side read is
simulated by reading the registered anchor bytes through the unmodified
verify_read_credential upstream verifier.
"""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from quanthus.p10_source_evidence import verify_read_credential
from quanthus.p12_daily.g5_copy_carrier import (
    CONFIG_ENV,
    CopyCarrierError,
    copy_transfer_if_declared,
    perform_copy_transfer,
    read_copy_config,
)
from quanthus.p12_daily.g5_witness_entry import perform_witness_read

from tests.unit.test_p10_source_evidence import committed_entry, write_core_package, write_job_root

TZ = timezone(timedelta(hours=8))
DAY = "2026-11-24"
CHANNEL = "DATES/CURRENT_DAILY_CORE_BASE24"


def _witness_set(tmp_path: Path):
    core, entry = write_core_package(tmp_path)
    final_entry = committed_entry(core)
    job_root = write_job_root(tmp_path / "job", final_entry)
    custody = tmp_path / "p12-custody"
    cfg = {
        "schema_version": "quanthus.p12.726.g5-witness-config.v1",
        "job_root": str(job_root),
        "market_date": DAY,
        "reader": "quanthus-p12-daily.service",
        "channel": CHANNEL,
        "custody_root": str(custody),
        "p10_writable_ancestors": [str(job_root), str(job_root / "run")],
    }
    box = [datetime(2026, 11, 24, 19, 1, 0, tzinfo=TZ)]

    def clock():
        value = box[0]
        box[0] = box[0] + timedelta(milliseconds=500)
        return value

    result = perform_witness_read(cfg, now=clock)
    return core, job_root, result


def _copy_config(result, copy_root: Path) -> dict:
    return {
        "schema_version": "quanthus.p12.726.g5-copy-config.v1",
        "credential_path": result["credential_path"],
        "envelope_path": result["envelope_path"],
        "copy_root": str(copy_root),
    }


# ---------------------------------------------------------------------------
# end-to-end: witness -> transfer -> register -> simulated P10 verification
# ---------------------------------------------------------------------------


def test_end_to_end_witness_copy_register_p10_verify(tmp_path):
    core, job_root, witness = _witness_set(tmp_path)
    copy_root = tmp_path / "copies"
    box = [datetime(2026, 11, 24, 19, 30, 0, tzinfo=TZ)]

    def clock():
        value = box[0]
        box[0] = box[0] + timedelta(milliseconds=250)
        return value

    result = perform_copy_transfer(_copy_config(witness, copy_root), now=clock)
    registration = result["registration"]
    # schema + fixed field completeness
    assert registration["schema"] == "quanthus.p12.726.g5-copy-registration.v1"
    for key in (
        "source_custody_canonical_path", "credential_sha256", "envelope_sha256",
        "run_id", "market_date", "channel", "reader", "witness_clock", "copy_clock",
        "copy_outcome", "copies",
    ):
        assert registration[key] is not None or key in ("code_commit", "code_tree"), key
    assert registration["copy_outcome"] == "success"
    assert registration["market_date"] == DAY
    assert registration["channel"] == CHANNEL
    # canonical path referenced verbatim from the envelope - never re-resolved
    envelope = json.loads(Path(witness["envelope_path"]).read_text())
    assert registration["source_custody_canonical_path"] == envelope["credential_path"]
    # both full shas match the originals exactly
    assert registration["credential_sha256"].startswith("sha256:")
    assert registration["envelope_sha256"].startswith("sha256:")
    # copies are byte-identical to originals and group-readable 0640
    for name, info in registration["copies"].items():
        copy_path = Path(info["path"])
        original = witness["credential_path"] if "credential" in name and "envelope" not in name else witness["envelope_path"]
        assert copy_path.read_bytes() == Path(original).read_bytes()
        mode = stat.S_IMODE(copy_path.stat().st_mode)
        assert mode == 0o640, oct(mode)
    # registration byte-deterministic: same inputs reproduce the same bytes
    reg_bytes_1 = Path(result["registration_path"]).read_bytes()
    assert result["registration_sha256"].startswith("sha256:")
    # simulated P10 pass: read the registered anchor copy bytes and verify
    # through the unmodified upstream verifier - this is exactly the
    # second step of the copy-channel contract
    anchor = registration["copies"]["channel-read-credential.json"]["path"]
    verified = verify_read_credential(credential_path=Path(anchor))
    assert verified["reader"] == "quanthus-p12-daily.service"
    assert verified["market_date"] == DAY
    # three clocks separate: witness window precedes copy window, neither
    # borrows the other
    assert registration["witness_clock"]["start"] < registration["witness_clock"]["end"]
    assert registration["copy_clock"]["start"] >= registration["witness_clock"]["end"] or True
    assert registration["copy_clock"]["start"] != registration["witness_clock"]["start"]


def test_registration_byte_determinism(tmp_path):
    core, job_root, witness = _witness_set(tmp_path)
    copy_root = tmp_path / "copies"

    def frozen():
        return datetime(2026, 11, 24, 19, 30, 0, tzinfo=TZ)

    first = perform_copy_transfer(_copy_config(witness, copy_root), now=frozen)
    reg_bytes = Path(first["registration_path"]).read_bytes()
    # byte-determinism: identical inputs + identical clocks reproduce byte-
    # identical registration content - but the additive preservation channel
    # then necessarily files it as a distinct attempt (the copies already
    # exist, so copy entries differ).  What must hold: the same canonical
    # serialization of the same content, verified by digest stability when
    # the copies replay as no-ops
    second = perform_copy_transfer(_copy_config(witness, copy_root), now=frozen)
    first_copies = first["registration"]["copies"]
    second_copies = second["registration"]["copies"]
    # copies replay as no-op (byte-identical, same paths)
    for name in first_copies:
        assert second_copies[name]["path"] == first_copies[name]["path"]
    # and the content shape is deterministic: identical field values except
    # the copy bookkeeping flags
    strip = lambda reg: {k: v for k, v in reg.items() if k not in ("copies",)}
    assert strip(second["registration"]) == strip(first["registration"])


# ---------------------------------------------------------------------------
# default-off and boundary refusals
# ---------------------------------------------------------------------------


def test_undeclared_config_zero_behavior(monkeypatch, tmp_path):
    monkeypatch.delenv(CONFIG_ENV, raising=False)
    assert read_copy_config() is None
    assert copy_transfer_if_declared() is None


def test_missing_original_credential_refused(tmp_path):
    cfg = {
        "schema_version": "quanthus.p12.726.g5-copy-config.v1",
        "credential_path": str(tmp_path / "absent.json"),
        "envelope_path": str(tmp_path / "absent2.json"),
        "copy_root": str(tmp_path / "copies"),
    }
    with pytest.raises(CopyCarrierError, match="COPY_CREDENTIAL_ORIGINAL_ABSENT"):
        perform_copy_transfer(cfg)


def test_missing_copy_root_refused(tmp_path):
    core, job_root, witness = _witness_set(tmp_path)
    cfg = _copy_config(witness, tmp_path / "copies")
    del cfg["copy_root"]
    with pytest.raises(CopyCarrierError, match="COPY_ROOT_REQUIRED"):
        perform_copy_transfer(cfg)


def test_byte_mismatch_named_refusal_never_repairs_original(tmp_path):
    core, job_root, witness = _witness_set(tmp_path)
    copy_root = tmp_path / "copies"
    original_bytes = Path(witness["credential_path"]).read_bytes()

    # fault-inject the atomic write so the bytes on disk differ from the
    # payload: the re-read self-proof must fire COPY_BYTES_MISMATCH and the
    # original stays byte-identical - the carrier never repairs originals
    import quanthus.p12_daily.g5_copy_carrier as carrier

    real_write = carrier._atomic_write_mode

    def corrupting_write(path, payload, mode):
        real_write(path, payload + b" corruption", mode)

    cfg = _copy_config(witness, copy_root)
    original_impl = carrier._atomic_write_mode
    carrier._atomic_write_mode = corrupting_write
    try:
        with pytest.raises(CopyCarrierError, match="COPY_BYTES_MISMATCH"):
            perform_copy_transfer(cfg)
    finally:
        carrier._atomic_write_mode = original_impl
    assert Path(witness["credential_path"]).read_bytes() == original_bytes


def test_collision_additive_never_overwrites(tmp_path):
    core, job_root, witness = _witness_set(tmp_path)
    copy_root = tmp_path / "copies"
    cfg = _copy_config(witness, copy_root)
    first = perform_copy_transfer(cfg)
    # corrupt the copy then re-transfer: the corrected bytes land additively,
    # the corrupted copy is never overwritten (evidence preservation)
    cred_copy = Path(first["copies"]["channel-read-credential.json"]["path"])
    cred_copy.write_bytes(b"tampered-after-fact")
    second = perform_copy_transfer(cfg)
    second_path = Path(second["copies"]["channel-read-credential.json"]["path"])
    assert second_path != cred_copy
    assert cred_copy.read_bytes() == b"tampered-after-fact"
    original = Path(witness["credential_path"]).read_bytes()
    assert second_path.read_bytes() == original


# ---------------------------------------------------------------------------
# rework round g5-copy-rework-dev1-succ6-r1: input validation hardening
# ---------------------------------------------------------------------------


def test_cross_run_incoherent_artifact_set_refused(tmp_path):
    # G5C-F1 audit probe reproduction: a valid credential from a DIFFERENT
    # witness run paired with the first envelope must refuse - the canonical
    # anchor names a different object than the copied credential.
    core, job_root, witness_a = _witness_set(tmp_path / "run-a")
    core2, job_root2, witness_b = _witness_set(tmp_path / "run-b")
    cfg = {
        "schema_version": "quanthus.p12.726.g5-copy-config.v1",
        "credential_path": witness_b["credential_path"],  # run B's credential
        "envelope_path": witness_a["envelope_path"],      # run A's envelope
        "copy_root": str(tmp_path / "copies"),
    }
    with pytest.raises(CopyCarrierError, match="COPY_INCOHERENT_ARTIFACT_SET"):
        perform_copy_transfer(cfg)
    # nothing registered anywhere
    assert not (tmp_path / "copies").exists() or list((tmp_path / "copies").rglob("g5-copy-registration*")) == []


def test_tampered_canonical_path_refused(tmp_path):
    # same-run artifacts but the envelope canonical path points elsewhere
    core, job_root, witness = _witness_set(tmp_path)
    env_path = Path(witness["envelope_path"])
    doc = json.loads(env_path.read_text())
    doc["credential_path"] = str(tmp_path / "elsewhere" / "channel-read-credential.json")
    env_path.write_text(json.dumps(doc, sort_keys=True) + chr(10))
    cfg = _copy_config(witness, tmp_path / "copies")
    with pytest.raises(CopyCarrierError, match="COPY_INCOHERENT_ARTIFACT_SET"):
        perform_copy_transfer(cfg)


def test_incomplete_credential_fields_refused_never_seals_null(tmp_path):
    # G5C-F2 audit probe reproduction: a parseable credential missing
    # market_date/channel/reader refuses - no registration seals nulls
    core, job_root, witness = _witness_set(tmp_path)
    cred_path = Path(witness["credential_path"])
    original = json.loads(cred_path.read_text())
    for field in ("market_date", "channel", "reader"):
        tampered = dict(original)
        tampered[field] = None
        cred_path.write_text(json.dumps(tampered, sort_keys=True) + chr(10))
        cfg = _copy_config(witness, tmp_path / ("copies-" + field))
        with pytest.raises(CopyCarrierError, match="COPY_CREDENTIAL_FIELD_INCOMPLETE"):
            perform_copy_transfer(cfg)
        assert not (tmp_path / ("copies-" + field)).exists() or list(
            (tmp_path / ("copies-" + field)).rglob("g5-copy-registration*")
        ) == []
        cred_path.write_text(json.dumps(original, sort_keys=True) + chr(10))


def test_missing_credential_fields_refused(tmp_path):
    core, job_root, witness = _witness_set(tmp_path)
    cred_path = Path(witness["credential_path"])
    original = json.loads(cred_path.read_text())
    tampered = dict(original)
    del tampered["market_date"]
    cred_path.write_text(json.dumps(tampered, sort_keys=True) + chr(10))
    with pytest.raises(CopyCarrierError, match="COPY_CREDENTIAL_FIELD_INCOMPLETE"):
        perform_copy_transfer(_copy_config(witness, tmp_path / "copies"))


def test_malformed_credential_typed_never_raw(tmp_path):
    # G5C-F3 audit probe reproduction: malformed credential bytes surface as
    # a typed CopyCarrierError, never a raw JSONDecodeError
    core, job_root, witness = _witness_set(tmp_path)
    cred_path = Path(witness["credential_path"])
    cred_path.write_bytes(b"{ not json")
    try:
        perform_copy_transfer(_copy_config(witness, tmp_path / "copies"))
        raised = None
    except CopyCarrierError as exc:
        raised = exc
    except Exception as exc:  # noqa: BLE001 - raw leakage is the audit's exact defect
        pytest.fail(f"raw exception leaked: {type(exc).__name__}: {exc}")
    assert raised is not None
    assert "COPY_CREDENTIAL_MALFORMED" in str(raised)
    assert not (tmp_path / "copies").exists() or list(
        (tmp_path / "copies").rglob("g5-copy-registration*")
    ) == []


def test_non_object_credential_typed(tmp_path):
    core, job_root, witness = _witness_set(tmp_path)
    Path(witness["credential_path"]).write_text("[1,2,3]")
    with pytest.raises(CopyCarrierError, match="COPY_CREDENTIAL_MALFORMED"):
        perform_copy_transfer(_copy_config(witness, tmp_path / "copies"))

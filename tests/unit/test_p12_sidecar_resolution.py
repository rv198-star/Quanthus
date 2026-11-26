"""Round h1-sidecar-wiring-dev1-succ6-r1 / addendum A1: records/ verified
envelope layout resolution, as-of cutoff selection and member-root binding.

Every fixture is byte-constructed in-test following the pinned R2 tree's
envelope/store contract (commit 205463f5789daee9266a4d28f10f6b8b60c41f1d):
records/NNNNNNNN-<record_id hex tail>.json envelopes of schema
quanthus.p10.sidecar-verified-event-envelope.v1 with keys
schema/record/verification.  No publisher module is imported - the consumer
adapter under test is the independent P12 implementation, and the scan is
purely read-only.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from quanthus.p12_daily.consumer_sidecar import (
    ENVELOPE_SCHEMA,
    SidecarError,
    resolve_sidecar_record,
    validate_member_root_binding,
)

TZ = timezone(timedelta(hours=8))
MD = "2026-11-20"
CUTOFF = datetime(2026, 11, 20, 22, 30, tzinfo=TZ)


def _rid(payload):
    body = {k: v for k, v in payload.items() if k != "record_id"}
    canonical = json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _clock(day, hour, minute=0, semantic="consumer_channel_visible"):
    t = f"{day}T{hour:02d}:{minute:02d}:00+08:00"
    return {
        "start": t,
        "end": t,
        "evidence_ref": "proof-" + semantic,
        "semantic": semantic,
    }


def make_record(
    event,
    published_h,
    visible_h,
    *,
    prev=None,
    market_date=MD,
    purpose="production_daily",
    members=None,
    manifest_uri="file:///nonexistent-synthetic/manifest.json",
    manifest_sha="sha256:" + "c" * 64,
):
    if members is None:
        members = [
            {
                "id": "dwd_security_bar",
                "path": "payload/security_market_observation/dwd_security_bar/market_date=" + market_date + "/part-00000.parquet",
                "sha256": "sha256:" + "a" * 64,
                "size_bytes": 100,
                "required": True,
                "source_version": "market_daily_core/daily_ohlcv_none_delta/r1/rev1",
                "state": "PRESENT",
                "unavailable_reason": None,
                "source_available_at": _clock(market_date, 18, 0, "source_artifact_known"),
                "validated_at": _clock(market_date, 18, 30, "validation_complete"),
                "available_at": _clock(market_date, 19, 0),
            }
        ]
    return {
        "schema": "quanthus.p10.daily-consumer-sidecar.v1",
        "record_id": "",
        "evidence_grade": "SOURCE_OBSERVED",
        "event": event,
        "binding": {
            "delivery_id": "delivery-1",
            "purpose_id": purpose,
            "market_date": market_date,
            "decision_cutoff": market_date + "T22:30:00+08:00",
            "consumer_id": "p12-isolated",
            "m0_ref": "sha256:" + "0" * 64,
            "observation_end": market_date + "T15:00:00+08:00",
        },
        "scope": {"intervals": ["1d"], "references": "required_only"},
        "source": {
            "descriptor": {
                "uri": "file:///nonexistent-synthetic/core-receipt.json",
                "sha256": "sha256:" + "b" * 64,
            },
            "manifest": {"uri": manifest_uri, "sha256": manifest_sha},
        },
        "members": members,
        "publication": {
            "publisher": "p10-publisher",
            "channel": "p12-channel",
            "published_at": _clock(market_date, published_h, 0, "publication_commit"),
            "visible_at": _clock(market_date, visible_h, 0) if visible_h is not None else None,
            "covered_inventory_sha256": "sha256:" + "d" * 64,
        },
        "evidence": [],
        "revision": {
            "state": "COMPLETE",
            "source_chain_state": "COMPLETE",
            "previous_record_id": prev,
            "reason": "correction" if prev else None,
            "replaces_descriptor_sha256": "sha256:" + "b" * 64 if prev else None,
        },
        "consumer_receipt": None,
    }


def _verification():
    return {
        "input_identity": "sha256:" + "e" * 64,
        "evidence_id": "validation-1",
        "uri": "file:///nonexistent-synthetic/validation.json",
        "sha256": "sha256:" + "f" * 64,
        "start": MD + "T18:30:00+08:00",
        "end": MD + "T18:30:01+08:00",
    }


def write_envelope(records_dir, ordinal, record, *, verification=None):
    record["record_id"] = _rid(record)
    envelope = {
        "schema": "quanthus.p10.sidecar-verified-event-envelope.v1",
        "record": record,
        "verification": _verification() if verification is None else verification,
    }
    name = f"{ordinal:08d}-{record['record_id'][7:]}.json"
    path = records_dir / name
    path.write_text(json.dumps(envelope, ensure_ascii=False, sort_keys=True))
    return record, path


def make_r2_store(root, events):
    """events: list of (event, published_h, visible_h) oldest-first."""
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    out = []
    prev = None
    for index, (event, ph, vh) in enumerate(events, start=1):
        record = make_record(event, ph, vh, prev=prev)
        record, path = write_envelope(records_dir, index, record)
        prev = record["record_id"]
        out.append((record, path))
    return out


def make_root(tmp_path):
    root = tmp_path / "store"
    root.mkdir(parents=True)
    return root


# ---------------------------------------------------------------------------
# positive selection cases
# ---------------------------------------------------------------------------


def test_r2_pure_store_publish_resolves(tmp_path):
    root = make_root(tmp_path)
    (record, path), = make_r2_store(root, [("PUBLISH", 19, 19)])
    resolved = resolve_sidecar_record(
        root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
    )
    assert resolved.record_id == record["record_id"]
    assert resolved.event == "PUBLISH"
    assert resolved.path == path
    assert resolved.diagnostics["layout"] == "r2_records"
    assert resolved.diagnostics["read_only_scan"] is True
    # original event digest and envelope file digest are kept separately
    envelope_sha = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    assert resolved.diagnostics["selected_envelope_file_sha256"] == envelope_sha
    assert resolved.diagnostics["selected_record_canonical_sha256"] == record["record_id"]
    assert resolved.record_file_sha256 == envelope_sha
    sel = resolved.diagnostics["selection"]
    assert sel["rule"] == "last_visible_before_cutoff"
    assert sel["as_of_cutoff"] == CUTOFF.isoformat()
    assert [v["verdict"] for v in sel["visibility_verdicts"]] == ["visible"]
    # the scan is purely read-only: nothing was created in the root
    assert sorted(p.name for p in root.iterdir()) == ["records"]


def test_r2_late_revise_after_cutoff_selects_original(tmp_path):
    root = make_root(tmp_path)
    (pub, _), (rev, _) = make_r2_store(
        root, [("PUBLISH", 19, 19), ("REVISE", 21, 23)]
    )
    resolved = resolve_sidecar_record(
        root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
    )
    # the late revision visible only after the cutoff never replaces the
    # in-cutoff version
    assert resolved.record_id == pub["record_id"]
    verdicts = {v["event"]: v["verdict"] for v in resolved.diagnostics["selection"]["visibility_verdicts"]}
    assert verdicts == {"PUBLISH": "visible", "REVISE": "not_yet"}


def test_r2_revise_visible_before_cutoff_selects_revision(tmp_path):
    root = make_root(tmp_path)
    (pub, _), (rev, _) = make_r2_store(
        root, [("PUBLISH", 19, 19), ("REVISE", 21, 21)]
    )
    resolved = resolve_sidecar_record(
        root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
    )
    assert resolved.record_id == rev["record_id"]
    assert resolved.event == "REVISE"


def test_r2_withdraw_visible_before_cutoff_blocked(tmp_path):
    root = make_root(tmp_path)
    make_r2_store(root, [("PUBLISH", 19, 19), ("WITHDRAW", 21, 21)])
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "WITHDRAWN_VERSION" in str(err.value)


def test_r2_withdraw_visible_after_cutoff_selects_publish(tmp_path):
    root = make_root(tmp_path)
    (pub, _), _wd = make_r2_store(root, [("PUBLISH", 19, 19), ("WITHDRAW", 21, 23)])
    resolved = resolve_sidecar_record(
        root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
    )
    assert resolved.record_id == pub["record_id"]
    assert resolved.event == "PUBLISH"


def test_r2_crossing_visibility_interval_refused(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record = make_record("PUBLISH", 19, None)
    # a visible interval straddling the 22:30 cutoff is ambiguous - refuse
    record["publication"]["visible_at"] = {
        "start": MD + "T22:00:00+08:00",
        "end": MD + "T23:00:00+08:00",
        "evidence_ref": "proof-consumer_channel_visible",
        "semantic": "consumer_channel_visible",
    }
    write_envelope(records_dir, 1, record)
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "crossing" in str(err.value)


def test_r2_unknown_visibility_refused(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record = make_record("PUBLISH", 19, None)
    record["publication"]["visible_at"] = None
    write_envelope(records_dir, 1, record)
    # single-record chain: unknown visibility defers to the read stage
    # (resolution selects; read enforcement is exercised elsewhere), so the
    # true refusal case is a MULTI-record chain carrying an unknown link.
    resolved = resolve_sidecar_record(
        root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
    )
    assert resolved.diagnostics["selection"].get("note") == (
        "single_record_unknown_visibility_deferred_to_read"
    )
    # multi-record chain with an unknown-visibility revision: ambiguity
    root2 = tmp_path / "store2"
    root2.mkdir()
    rd2 = root2 / "records"
    rd2.mkdir(parents=True)
    pub, _ = write_envelope(rd2, 1, make_record("PUBLISH", 19, 19))
    rev = make_record("REVISE", 21, None, prev=pub["record_id"])
    rev["publication"]["visible_at"] = None
    write_envelope(rd2, 2, rev)
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root2, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "unknown" in str(err.value)


def test_r2_no_visible_version_refused(tmp_path):
    root = make_root(tmp_path)
    make_r2_store(root, [("PUBLISH", 23, 23)])
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "NO_VISIBLE_VERSION" in str(err.value)


def test_r2_cross_day_sequence_and_day_filter(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    other = make_record("PUBLISH", 19, 19, market_date="2026-11-19")
    write_envelope(records_dir, 1, other)
    target, target_path = write_envelope(records_dir, 2, make_record("PUBLISH", 19, 19))
    resolved = resolve_sidecar_record(
        root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
    )
    assert resolved.record_id == target["record_id"]
    assert resolved.diagnostics["skipped_other_market_date"] == 1
    assert resolved.diagnostics["records_store_envelopes"] == 2


# ---------------------------------------------------------------------------
# fail-closed structural cases
# ---------------------------------------------------------------------------


def test_r2_missing_verification_fails_closed(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record = make_record("PUBLISH", 19, 19)
    record["record_id"] = _rid(record)
    envelope = {
        "schema": "quanthus.p10.sidecar-verified-event-envelope.v1",
        "record": record,
    }
    name = f"00000001-{record['record_id'][7:]}.json"
    (records_dir / name).write_text(json.dumps(envelope, sort_keys=True))
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "schema/record/verification" in str(err.value)


def test_r2_malformed_verification_fails_closed(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    bad = dict(_verification())
    bad.pop("input_identity")
    write_envelope(records_dir, 1, make_record("PUBLISH", 19, 19), verification=bad)
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "verification" in str(err.value)


def test_r2_ordinal_gap_fails_closed(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    pub, _ = write_envelope(records_dir, 1, make_record("PUBLISH", 19, 19))
    rev = make_record("REVISE", 21, 21, prev=pub["record_id"])
    write_envelope(records_dir, 3, rev)  # ordinal 2 missing
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "gap" in str(err.value)


def test_r2_filename_record_id_mismatch_fails_closed(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record, path = write_envelope(records_dir, 1, make_record("PUBLISH", 19, 19))
    # rename to a wrong hex tail
    wrong = records_dir / ("00000001-" + "0" * 64 + ".json")
    path.rename(wrong)
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "self-proves" in str(err.value) or "does not agree" in str(err.value)


def test_r2_record_id_selfproof_tamper_fails_closed(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record, path = write_envelope(records_dir, 1, make_record("PUBLISH", 19, 19))
    envelope = json.loads(path.read_text())
    # tamper with the payload without fixing the id
    envelope["record"]["evidence_grade"] = "HISTORICAL_METADATA_ONLY"
    path.write_text(json.dumps(envelope, sort_keys=True))
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "self-prove" in str(err.value)


def test_r2_unexpected_file_fails_closed(tmp_path):
    root = make_root(tmp_path)
    make_r2_store(root, [("PUBLISH", 19, 19)])
    (root / "records" / "notes.txt").write_text("stray")
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "ordinal envelope name" in str(err.value)


def test_r2_broken_chain_fails_closed(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    pub, _ = write_envelope(records_dir, 1, make_record("PUBLISH", 19, 19))
    rev = make_record("REVISE", 21, 21, prev="sha256:" + "9" * 64)  # absent predecessor
    write_envelope(records_dir, 2, rev)
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "broken" in str(err.value) or "no unique terminal" in str(err.value)


def test_r2_forked_chain_fails_closed(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    pub, _ = write_envelope(records_dir, 1, make_record("PUBLISH", 19, 19))
    rev1 = make_record("REVISE", 21, 21, prev=pub["record_id"])
    write_envelope(records_dir, 2, rev1)
    rev2 = make_record("REVISE", 21, 21, prev=pub["record_id"])
    rev2["binding"]["delivery_id"] = "delivery-2"
    write_envelope(records_dir, 3, rev2)
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "fork" in str(err.value) or "no unique terminal" in str(err.value)


def test_mixed_layout_fails_closed(tmp_path):
    root = make_root(tmp_path)
    make_r2_store(root, [("PUBLISH", 19, 19)])
    # a frozen-v1 raw record at the top level beside the records/ store
    v1 = make_record("PUBLISH", 19, 19)
    v1["record_id"] = _rid(v1)
    (root / "publish.json").write_text(json.dumps(v1))
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "mixes" in str(err.value)


def test_v1_layout_backward_compatible_terminal(tmp_path):
    root = make_root(tmp_path)
    pub = make_record("PUBLISH", 19, 19)
    pub["record_id"] = _rid(pub)
    (root / "publish.json").write_text(json.dumps(pub))
    wd = make_record("WITHDRAW", 21, 21, prev=pub["record_id"])
    wd["record_id"] = _rid(wd)
    (root / "withdraw.json").write_text(json.dumps(wd))
    # no-cutoff legacy: terminal selection unchanged
    legacy = resolve_sidecar_record(root, market_date=MD, purpose_id="production_daily")
    assert legacy.event == "WITHDRAW"
    assert legacy.diagnostics["layout"] == "v1_root"
    # cutoff semantics: the in-cutoff-visible withdraw refuses resolution
    with pytest.raises(SidecarError) as err:
        resolve_sidecar_record(
            root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
        )
    assert "WITHDRAWN_VERSION" in str(err.value)


def test_v1_layout_member_clock_fallback_visibility(tmp_path):
    """v1 records carry no publication.visible_at: visibility derives from
    the hard members' consumer_channel_visible clocks."""
    root = make_root(tmp_path)
    pub = make_record("PUBLISH", 19, None)
    del pub["publication"]["visible_at"]  # frozen v1 shape: no event key at all
    pub["record_id"] = _rid(pub)
    (root / "publish.json").write_text(json.dumps(pub))
    resolved = resolve_sidecar_record(
        root, market_date=MD, purpose_id="production_daily", decision_cutoff=CUTOFF,
    )
    assert resolved.record_id == pub["record_id"]
    verdicts = resolved.diagnostics["selection"]["visibility_verdicts"]
    assert verdicts[0]["verdict"] == "visible"


# ---------------------------------------------------------------------------
# member-root binding validation (addendum A1 clause 2)
# ---------------------------------------------------------------------------


def _core_with_manifest(tmp_path, member_rel="payload/x/part-00000.parquet"):
    core = tmp_path / "core"
    payload = core / member_rel
    payload.parent.mkdir(parents=True, exist_ok=True)
    payload.write_bytes(b"member-bytes")
    sha = "sha256:" + hashlib.sha256(b"member-bytes").hexdigest()
    size = len(b"member-bytes")
    manifest = {
        "package_id": "core-test",
        "files": [
            {"path": member_rel, "sha256": sha, "size_bytes": size},
        ],
    }
    mb = json.dumps(manifest, sort_keys=True).encode()
    (core / "manifest.json").write_bytes(mb)
    msha = "sha256:" + hashlib.sha256(mb).hexdigest()
    return core, core / "manifest.json", msha, sha, size, member_rel


def test_member_root_binding_valid_root_passes(tmp_path):
    core, manifest_path, msha, msha_member, size, rel = _core_with_manifest(tmp_path)
    members = [
        {
            "id": "dwd_security_bar",
            "path": rel,
            "sha256": msha_member,
            "size_bytes": size,
            "required": True,
            "source_version": "market_daily_core/x/r1/v1",
            "state": "PRESENT",
            "unavailable_reason": None,
            "source_available_at": _clock(MD, 18, 0, "source_artifact_known"),
            "validated_at": _clock(MD, 18, 30, "validation_complete"),
            "available_at": _clock(MD, 19, 0),
        }
    ]
    record = make_record(
        "PUBLISH", 19, 19,
        members=members,
        manifest_uri="file://" + str(manifest_path),
        manifest_sha=msha,
    )
    root = make_root(tmp_path / "sub")
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record, path = write_envelope(records_dir, 1, record)
    binding = validate_member_root_binding(
        path,
        entitled_core_root=core,
        qualified_manifest_sha256=msha,
        layout="r2_records",
    )
    assert binding is not None
    assert binding.member_root == core.resolve()
    assert binding.manifest_sha256 == msha


def test_member_root_escape_refused(tmp_path):
    core, manifest_path, msha, msha_member, size, rel = _core_with_manifest(tmp_path)
    # a DIFFERENT entitled root: the member root no longer matches
    other_core = tmp_path / "other-core"
    other_core.mkdir()
    members = [
        {
            "id": "dwd_security_bar",
            "path": rel,
            "sha256": msha_member,
            "size_bytes": size,
            "required": True,
            "source_version": "v",
            "state": "PRESENT",
            "unavailable_reason": None,
            "source_available_at": _clock(MD, 18, 0, "source_artifact_known"),
            "validated_at": _clock(MD, 18, 30, "validation_complete"),
            "available_at": _clock(MD, 19, 0),
        }
    ]
    record = make_record(
        "PUBLISH", 19, 19, members=members,
        manifest_uri="file://" + str(manifest_path), manifest_sha=msha,
    )
    root = make_root(tmp_path / "sub2")
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record, path = write_envelope(records_dir, 1, record)
    # manifest sha mismatch against the qualified input is itself fail-closed
    with pytest.raises(SidecarError) as err:
        validate_member_root_binding(
            path,
            entitled_core_root=core,
            qualified_manifest_sha256="sha256:" + "7" * 64,
            layout="r2_records",
        )
    assert "same-batch" in str(err.value)
    # same-batch correct sha but member root escapes the entitled root
    with pytest.raises(SidecarError) as err2:
        validate_member_root_binding(
            path,
            entitled_core_root=other_core,
            qualified_manifest_sha256=msha,
            layout="r2_records",
        )
    assert "escapes the entitled Core root" in str(err2.value)


def test_member_row_mismatch_refused(tmp_path):
    core, manifest_path, msha, msha_member, size, rel = _core_with_manifest(tmp_path)
    members = [
        {
            "id": "dwd_security_bar",
            "path": rel,
            "sha256": "sha256:" + "1" * 64,  # wrong sha vs manifest row
            "size_bytes": size,
            "required": True,
            "source_version": "v",
            "state": "PRESENT",
            "unavailable_reason": None,
            "source_available_at": _clock(MD, 18, 0, "source_artifact_known"),
            "validated_at": _clock(MD, 18, 30, "validation_complete"),
            "available_at": _clock(MD, 19, 0),
        }
    ]
    record = make_record(
        "PUBLISH", 19, 19, members=members,
        manifest_uri="file://" + str(manifest_path), manifest_sha=msha,
    )
    root = make_root(tmp_path / "sub3")
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record, path = write_envelope(records_dir, 1, record)
    with pytest.raises(SidecarError) as err:
        validate_member_root_binding(
            path,
            entitled_core_root=core,
            qualified_manifest_sha256=msha,
            layout="r2_records",
        )
    assert "does not match the bound manifest inventory" in str(err.value)


def test_r2_unresolvable_manifest_refused(tmp_path):
    root = make_root(tmp_path)
    records_dir = root / "records"
    records_dir.mkdir(parents=True)
    record, path = write_envelope(records_dir, 1, make_record("PUBLISH", 19, 19))
    with pytest.raises(SidecarError) as err:
        validate_member_root_binding(
            path,
            entitled_core_root=tmp_path,
            qualified_manifest_sha256="sha256:" + "c" * 64,
            layout="r2_records",
        )
    assert "not a resolvable local file" in str(err.value)


# ---------------------------------------------------------------------------
# job-level integration: R2 envelope store + member-root binding end to end
# ---------------------------------------------------------------------------


def _job_r2_store(tmp_path, market_date, core_manifest_path, core_manifest_sha,
                  member_rel, member_sha, member_size, events):
    """Byte-construct the R2 envelope store in a SEPARATE metadata root whose
    records bind the real core manifest of the job fixture - the store role
    and the member payload role stay on different roots, per addendum A1."""
    store = tmp_path / "metadata-store"
    records_dir = store / "records"
    records_dir.mkdir(parents=True)
    members = [
        {
            "id": "dwd_security_bar",
            "path": member_rel,
            "sha256": member_sha,
            "size_bytes": member_size,
            "required": True,
            "source_version": "market_daily_core/daily_ohlcv_none_delta/r1/rev1",
            "state": "PRESENT",
            "unavailable_reason": None,
            "source_available_at": _clock(market_date, 18, 0, "source_artifact_known"),
            "validated_at": _clock(market_date, 18, 30, "validation_complete"),
            "available_at": _clock(market_date, 19, 0),
        }
    ]
    out = []
    prev = None
    for index, (event, ph, vh) in enumerate(events, start=1):
        record = make_record(
            event, ph, vh, prev=prev, market_date=market_date,
            members=members,
            manifest_uri="file://" + str(core_manifest_path),
            manifest_sha=core_manifest_sha,
        )
        record, path = write_envelope(records_dir, index, record)
        prev = record["record_id"]
        out.append((record, path))
    return store, out


def _core_manifest_facts(job_root, market_date):
    import hashlib as _hl
    dates = json.loads((job_root / "DATES.json").read_text())
    entry = dates["dates"][market_date]
    core = Path(entry["core"])
    manifest_path = core / "manifest.json"
    return core, manifest_path, entry["core_manifest_sha256"]


def test_job_r2_store_publish_member_root_bound(tmp_path):
    """End to end: the R2 envelope store resolves, the member root binds the
    entitled Core root of the same qualified input, the same-batch evidence
    lands on the receipt and the member bytes verify with real consumer
    stamps - the metadata root is never treated as the payload root."""
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        NEXT_SESSION,
        CUTOFF as RT_CUTOFF,
        make_product,
        one_candidate,
    )
    from quanthus.p12_daily.daily_job import run_daily
    from quanthus.p12_daily.rule_runner import SyntheticRuleRunner

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, RT_MD.isoformat())
    core, manifest_path, manifest_sha = _core_manifest_facts(prod, RT_MD.isoformat())
    member_rel = "payload/1d.parquet"
    member_bytes = (core / member_rel).read_bytes()
    member_sha = "sha256:" + hashlib.sha256(member_bytes).hexdigest()
    member_size = len(member_bytes)
    store, _events = _job_r2_store(
        tmp_path, RT_MD.isoformat(), manifest_path, manifest_sha,
        member_rel, member_sha, member_size,
        [("PUBLISH", 19, 19)],
    )
    state = tmp_path / "state"
    runner = SyntheticRuleRunner(candidates=(one_candidate(),))
    receipt = run_daily(
        state_dir=state, job_root=prod, runner=runner,
        market_date=RT_MD, next_session=NEXT_SESSION,
        account_id="SYN-PAPER-A",
        now=datetime(2026, 11, 20, 22, 31, tzinfo=TZ),
        decision_cutoff=RT_CUTOFF,
        holdings=(),
        raw_history={"schema_version": "p11.raw-history-input.v1", "securities": []},
        sidecar_root=store,
    )
    resolution = receipt.get("consumer_sidecar_resolution") or {}
    assert resolution.get("layout") == "r2_records", receipt.get("input_block")
    binding = receipt.get("consumer_sidecar_member_root")
    assert binding is not None
    assert binding["same_batch"] is True
    assert binding["manifest_sha256"] == manifest_sha
    assert Path(binding["member_root"]) == core.resolve()
    assert binding["entitled_core_root"] == str(core)
    cr = receipt.get("consumer_receipt") or {}
    member = next(m for m in cr["members"] if m["member_id"] == "dwd_security_bar")
    assert member["received_at"] is not None
    assert member["first_read_at"] is not None
    assert member["verified_at"] is not None
    assert member["p12_recomputed_sha256"] == member_sha


def test_job_r2_store_member_root_escape_blocked(tmp_path):
    """A record whose manifest resolves outside the entitled Core root of
    the qualified input fails closed - never read as a valid binding."""
    from tests.unit.test_p12_daily_runtime import (
        MARKET_DATE as RT_MD,
        NEXT_SESSION,
        CUTOFF as RT_CUTOFF,
        make_product,
        one_candidate,
    )
    from quanthus.p12_daily.daily_job import run_daily
    from quanthus.p12_daily.rule_runner import SyntheticRuleRunner

    prod = tmp_path / "job"
    prod.mkdir()
    make_product(prod, RT_MD.isoformat())
    # a foreign core package OUTSIDE the job's entitled root
    foreign = tmp_path / "foreign-core"
    (foreign / "payload").mkdir(parents=True)
    member_rel = "payload/1d.parquet"
    (foreign / member_rel).write_bytes(b"foreign-member")
    member_sha = "sha256:" + hashlib.sha256(b"foreign-member").hexdigest()
    foreign_manifest = {
        "package_id": "foreign",
        "files": [
            {"path": member_rel, "sha256": member_sha, "size_bytes": len(b"foreign-member")},
        ],
    }
    fb = json.dumps(foreign_manifest, sort_keys=True).encode()
    (foreign / "manifest.json").write_bytes(fb)
    foreign_sha = "sha256:" + hashlib.sha256(fb).hexdigest()
    store, _events = _job_r2_store(
        tmp_path, RT_MD.isoformat(), foreign / "manifest.json", foreign_sha,
        member_rel, member_sha, len(b"foreign-member"),
        [("PUBLISH", 19, 19)],
    )
    state = tmp_path / "state"
    runner = SyntheticRuleRunner(candidates=(one_candidate(),))
    receipt = run_daily(
        state_dir=state, job_root=prod, runner=runner,
        market_date=RT_MD, next_session=NEXT_SESSION,
        account_id="SYN-PAPER-A",
        now=datetime(2026, 11, 20, 22, 31, tzinfo=TZ),
        decision_cutoff=RT_CUTOFF,
        holdings=(),
        raw_history={"schema_version": "p11.raw-history-input.v1", "securities": []},
        sidecar_root=store,
    )
    assert receipt["status"] == "INPUT_BLOCKED"
    detail = receipt["input_block"]["detail"]
    # the foreign manifest sha never equals the qualified input's manifest:
    # the same-batch refusal fires before the containment check, both being
    # fail-closed member-root binding breaches
    assert "member-root binding" in detail
    assert "consumer_sidecar" in receipt["input_block"]["missing_members"]
